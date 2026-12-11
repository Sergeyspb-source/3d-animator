"""3d-animator's web UI: the app's Python (sf3d_ui and the other modules) behind a FastAPI server, the page built by Vite
(tool/web/front -> front/dist). The app's interface, on its own port (7890 by default; 3d-animator.vbs / 3d-animator.bat start it):

    D:\\conda\\envs\\sf3d\\python.exe tool\\web\\server.py [--port 7890]

Test bench: SF3D_EXPORT_DIR / SF3D_WORK_DIR point export and work elsewhere (the user's export is never touched),
and the language is then not saved into config.json.

API: /api/state, /api/i18n, /api/gpu, /api/events (SSE: task, log, gpu), /api/tasks, /api/upload, /api/file,
/api/open, /api/objects, /api/models/... ."""
import argparse
import asyncio
import json
import mimetypes
import os
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent
sys.path.insert(0, str(TOOL))
sys.path.insert(0, str(HERE))

import uvicorn  # noqa: E402
from fastapi import FastAPI, File, HTTPException, Request, UploadFile  # noqa: E402
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

import models as M  # noqa: E402  (patches sf3d_tool.load_config first)
import equip as EQ  # noqa: E402
import character as CH  # noqa: E402
import face as FC  # noqa: E402
import anims as AN  # noqa: E402
import creature as CRW  # noqa: E402
import env as EV  # noqa: E402
import tools_api as TA  # noqa: E402
import remove as RM  # noqa: E402

for k, env in (("export_dir", "SF3D_EXPORT_DIR"), ("work_dir", "SF3D_WORK_DIR")):
    if os.environ.get(env):
        M.ENV_OVER[k] = os.environ[env]
TEST_BENCH = bool(M.ENV_OVER)

import i18n  # noqa: E402
import sf3d_tool as T  # noqa: E402
import sf3d_ui as UI  # noqa: E402
from i18n import t as _t  # noqa: E402
from tasks import Bus, Task, TaskQueue, NO_WINDOW  # noqa: E402

DIST = HERE / "front" / "dist"
bus = Bus()
tasks = TaskQueue(bus)
app = FastAPI(title="3d-animator", docs_url=None, redoc_url=None)
for ext, typ in ((".glb", "model/gltf-binary"), (".gltf", "model/gltf+json"), (".webp", "image/webp"), (".json", "application/json")):
    mimetypes.add_type(typ, ext)


# ------------------------------------------------------------------ paths the page may read
def _roots():
    cfg = T.load_config()
    roots = [Path(cfg["export_dir"]), Path(cfg["work_dir"])]
    if cfg.get("input_dir"):
        roots.append(Path(cfg["input_dir"]))
    import kit_split as KS   # (the folder of the user's generated models, G:/Models: Models -> Take a kit apart)
    if KS.models_dir():
        roots.append(KS.models_dir())
    roots += [Path(x) for x in _picked() if Path(x).is_dir()]   # (folders the user chose in Windows' own dialog)
    return [r.resolve() for r in roots]


def _picked_file() -> Path:
    return Path(T.load_config()["work_dir"]) / "picked.json"


def _picked() -> list:
    """the files and folders the user chose in Windows' own dialog (/api/pick): the page may read those files and
    write into those folders though they are outside export / work / input (a kit in Downloads, its parts beside it)"""
    try:
        return json.loads(_picked_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _remember_pick(path: str):
    got = [x for x in _picked() if x != path] + [path]
    _picked_file().parent.mkdir(parents=True, exist_ok=True)
    _picked_file().write_text(json.dumps(got[-200:], ensure_ascii=False, indent=1), encoding="utf-8")


def _allowed(path: str) -> Path:
    try:
        p = Path(path).resolve()
    except (OSError, ValueError):
        raise HTTPException(400, "bad path")
    if not any(p == r or r in p.parents for r in _roots()) and str(p) not in {str(Path(x).resolve()) for x in _picked()}:
        raise HTTPException(403, "outside export / work / input")
    return p


# Windows' own «Open» / «Choose a folder» dialog, on this machine (the server and the app window are on the same one):
# a file the browser uploads loses its folder, so a kit's parts could not go beside it. A small Python of its own
# (tkinter), so the server's loop is not held; the dialog stays on top of the app window.
PICK_SCRIPT = r"""
import sys, tkinter as tk
from tkinter import filedialog as fd
kind, initial, title = sys.argv[1], sys.argv[2], sys.argv[3]
r = tk.Tk(); r.withdraw(); r.attributes("-topmost", True); r.update()
if kind == "dir":
    p = fd.askdirectory(parent=r, title=title, initialdir=initial or None, mustexist=True)
else:
    p = fd.askopenfilename(parent=r, title=title, initialdir=initial or None, filetypes=[("GLB", "*.glb"), ("*", "*.*")])
print(p or "")
"""


def _native_pick(kind: str, initial: str, title: str) -> str | None:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    r = subprocess.run([sys.executable, "-c", PICK_SCRIPT, kind, initial or "", title or ""], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=1800, env=env)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "")[-300:] or f"exit {r.returncode}")
    p = r.stdout.strip().splitlines()[-1].strip() if r.stdout.strip() else ""
    return str(Path(p)) if p else None


@app.post("/api/pick")
async def pick(req: Request):
    """{kind: glb | dir, initial, title} -> {path} (None: cancelled)"""
    p = await req.json()
    kind = "dir" if p.get("kind") == "dir" else "glb"
    initial = str(p.get("initial") or "")
    if initial and not Path(initial).is_dir():
        initial = str(Path(initial).parent) if Path(initial).parent.is_dir() else ""
    try:
        path = await asyncio.to_thread(_native_pick, kind, initial, str(p.get("title") or ""))
    except Exception as e:  # noqa: BLE001  (no tkinter, no desktop: the page falls back to an upload)
        raise HTTPException(500, f"no dialog: {e}")
    if path:
        _remember_pick(path)
    return {"path": Path(path).as_posix() if path else None}


# ------------------------------------------------------------------ GPU
GPU = {"used": None, "total": None, "free": None, "util": None, "sf3d": False, "t": 0}


def _gpu_read():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total,utilization.gpu", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW).stdout
        used, total, util = (int(x) for x in out.strip().splitlines()[0].split(","))
        return {"used": used, "total": total, "free": total - used, "util": util}
    except Exception:  # noqa: BLE001
        return {"used": None, "total": None, "free": None, "util": None}


def _gpu_loop():
    while True:
        g = {**_gpu_read(), "sf3d": bool(UI._state.get("model") is not None and UI._state.get("on_gpu"))}
        changed = any(g[k] != GPU.get(k) for k in g)
        GPU.update(g, t=time.time())
        if changed:
            bus.publish({"type": "gpu", "gpu": dict(GPU)})
        time.sleep(3)


threading.Thread(target=_gpu_loop, name="gpu-monitor", daemon=True).start()


# ------------------------------------------------------------------ state, texts, events
# The server's own Python changed after it started (an update, a fix): the page says so. A window opened again while an
# old server still holds the port only attaches to it (3d-animator.bat / launch_ui.ps1 reuse a running server), so a
# fix seemed not to work (the user, 2026-12-10: «я уже 2 раз перезапускаю и все равно не делит шапку от туловища»).
# Each module of the tool is noted with its file's time when first seen (at start, or when imported later on).
_CODE_SEEN: dict[str, float] = {}


def _code_files():
    for m in list(sys.modules.values()):
        f = getattr(m, "__file__", None)
        if f and f.endswith(".py"):
            p = Path(f).resolve()
            if TOOL in p.parents:
                yield p


@app.get("/api/code")
def code_state():
    stale = []
    for p in _code_files():
        try:
            t = p.stat().st_mtime
        except OSError:
            continue
        seen = _CODE_SEEN.setdefault(str(p), t)
        if t > seen + 1:
            stale.append(p.name)
    return {"stale": sorted(set(stale))}


@app.get("/api/state")
def state():
    cfg = T.load_config()
    return {"lang": i18n.LANG, "langs": i18n.LANGS, "test_bench": TEST_BENCH,
            "export_dir": cfg["export_dir"], "work_dir": cfg["work_dir"], "input_dir": cfg.get("input_dir"),
            "drafts_dir": M.drafts_root(cfg).as_posix(),
            "has_openrouter_key": bool(cfg.get("openrouter_key") or os.environ.get("OPENROUTER_API_KEY")),
            "gpu": dict(GPU), "tasks": tasks.list(),
            "bridges": {"equip": [UI.armour_gen_ui.TARGET_ID, UI.armour_gen_ui.GO_ID],
                        "markup": UI.landmarks.TARGET_ID, "pose": UI.landmarks.TARGET_ID + "_pose",
                        "rigface": UI.landmarks.TARGET_ID + "_rigface",
                        "creature": [UI.CR.REQ_ID, UI.CR.REQ_GO], "paint": [UI.CR.PAINT_ID, UI.CR.PAINT_GO],
                        "wear": list(CH.wear_ids())}}


def _lang_file(code):
    try:
        return json.loads((TOOL / "lang" / f"{code}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


@app.get("/api/i18n")
def texts(lang: str = ""):
    code = lang if lang in i18n.LANGS else i18n.LANG
    return {"lang": code, "text": {**_lang_file(i18n.DEFAULT), **_lang_file(code)}}


@app.post("/api/lang")
async def set_lang(req: Request):
    code = (await req.json()).get("lang")
    if code not in i18n.LANGS:
        raise HTTPException(400, "unknown language")
    # the server's own messages switch at once; the setting is config.json "lang" (the handler modules read it too)
    i18n.LANG = code
    i18n._TEXT = i18n._load(code)
    i18n._BASE = i18n._TEXT if code == i18n.DEFAULT else i18n._load(i18n.DEFAULT)
    if not TEST_BENCH:
        i18n.set_lang(code)
    return {"ok": True, "lang": code}


@app.get("/api/gpu")
def gpu():
    return dict(GPU)


@app.post("/api/gpu/unload")
def gpu_unload():
    if tasks.running is not None and tasks.running.meta.get("engine") == "sf3d":
        return {"ok": False, "log": _t("web.busy")}
    return {"ok": True, "log": UI.unload_model()}


@app.get("/api/events")
async def events(request: Request):
    loop = asyncio.get_running_loop()
    q = bus.subscribe(loop)

    async def stream():
        try:
            yield "retry: 2000\n\n"
            yield "data: " + json.dumps({"type": "hello", "tasks": tasks.list(), "gpu": dict(GPU)}, ensure_ascii=False) + "\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                    yield "data: " + json.dumps(ev, ensure_ascii=False) + "\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            bus.unsubscribe(q)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------ tasks
@app.get("/api/tasks")
def task_list():
    return tasks.list()


@app.get("/api/tasks/{tid}")
def task_get(tid: str):
    t = tasks.get(tid)
    if t is None:
        raise HTTPException(404, "no such task")
    return {**t.summary(), "lines": t.lines}


@app.post("/api/tasks/{tid}/cancel")
def task_cancel(tid: str):
    return {"ok": tasks.cancel(tid)}


# ------------------------------------------------------------------ files
@app.post("/api/upload")
async def upload(files: list[UploadFile] = File(...)):
    cfg = T.load_config()
    folder = Path(cfg["work_dir"]) / "web_uploads" / time.strftime("%Y%m%d") / uuid.uuid4().hex[:8]
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for f in files:
        name = Path(f.filename or "file").name
        stem, suf = Path(name).stem, Path(name).suffix.lower()
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in stem)[:60] or "file"
        dst = folder / f"{safe}{suf}"
        dst.write_bytes(await f.read())
        out.append({"name": name, "path": dst.as_posix()})
    return out


@app.get("/api/file")
def file(path: str):
    p = _allowed(path)
    if not p.is_file():
        raise HTTPException(404, "no such file")
    return FileResponse(p, headers={"Cache-Control": "no-cache"}, content_disposition_type="inline")


# ------------------------------------------------------------------ the model picker (front: components/ModelPicker.tsx)
# Our own «Open» window for GLB models with a live 3D view (Windows' own dialog shows none: no GLB preview handler):
# the places it starts from and one folder's subfolders and models, only inside the folders the page may read
@app.get("/api/browse/roots")
def browse_roots():
    import kit_split as KS
    cfg = T.load_config()
    out, seen = [], set()

    def add(kind: str, p):
        if not p:
            return
        q = Path(p)
        if q.is_dir() and str(q.resolve()) not in seen:
            seen.add(str(q.resolve()))
            out.append({"kind": kind, "path": q.resolve().as_posix()})
    add("models", KS.models_dir())
    add("export", cfg.get("export_dir"))
    add("work", cfg.get("work_dir"))
    add("input", cfg.get("input_dir"))
    for x in reversed(_picked()):   # (folders chosen in Windows' own dialog, the latest first)
        if len(out) >= 10:
            break
        add("picked", x if Path(x).is_dir() else Path(x).parent)
    return out


@app.get("/api/browse")
def browse(dir: str):
    d = _allowed(dir)
    if not d.is_dir():
        raise HTTPException(404, "no such folder")
    dirs, files = [], []
    try:
        for e in sorted(d.iterdir(), key=lambda x: x.name.lower()):
            if e.name.startswith((".", "$")):
                continue
            if e.is_dir():
                dirs.append({"name": e.name, "path": e.as_posix()})
            elif e.suffix.lower() == ".glb":
                st = e.stat()
                files.append({"name": e.name, "path": e.as_posix(), "size": st.st_size, "mtime": int(st.st_mtime)})
    except PermissionError:
        pass
    parent = d.parent if d.parent != d else None
    try:
        if parent is not None:
            _allowed(str(parent))
    except HTTPException:
        parent = None
    return {"dir": d.as_posix(), "parent": parent.as_posix() if parent else None, "dirs": dirs, "files": files}


@app.post("/api/open")
async def open_folder(req: Request):
    p = _allowed((await req.json()).get("path") or "")
    if p.is_file():
        p = p.parent
    if not p.exists():
        raise HTTPException(404, "no such folder")
    os.startfile(str(p))  # noqa: S606  (Windows: the folder in Explorer)
    return {"ok": True}


# ------------------------------------------------------------------ the current object (character / creature)
def _obj(value, as_character=False, as_creature=False):
    """One model of the scene, once: «creature» is what its passport says (the group it is listed under);
    as_character / as_creature: the sections it works in. A model can be both: one of export/character with no
    skeleton yet (either may take it), a creature with a humanoid's skeleton (its jaw there, its clips and armour here)."""
    f = UI._char_files(value)
    if not f:
        return None
    creature = UI.CR.is_creature(f["dir"], f["name"])
    clips, worn = UI._char_counts(f)
    return {"id": value, "name": f["name"], "creature": creature, "as_character": as_character, "as_creature": as_creature,
            "dir": f["dir"].as_posix(),
            "rigged": f["rigged"].as_posix() if f["rigged"] else None,
            "source": f["source"].as_posix() if f["source"] else None,
            "landmark": bool(f["landmark"]), "auto": bool(f["auto"]), "parts": bool(f["parts"]),
            "speech": clips, "worn": worn,
            "tags": UI._char_tags(f) if not creature else (UI.CR_ICON["rig"] if f["rigged"] else UI.ICON["none"])}


def _kinds() -> tuple:
    """The ids the «Character» sections take and the ids the «Creatures» section takes (they may share some)."""
    return [v for _, v in UI._characters()], [v for _, v in UI._characters(True)]


@app.get("/api/objects")
def objects():
    chars, crs = _kinds()
    sc, sr = set(chars), set(crs)
    objs = [o for o in (_obj(v, v in sc, v in sr) for v in dict.fromkeys(chars + crs)) if o]
    ids = {o["id"] for o in objs}
    try:   # the one current object of the web UI (a character or a creature), else the handler modules' current character
        cur = _web_memo().read_text(encoding="utf-8").strip()
    except OSError:
        cur = ""
    return {"characters": [o for o in objs if not o["creature"]], "creatures": [o for o in objs if o["creature"]],
            "current": cur if cur in ids else UI._char_default()}


def _web_memo() -> Path:
    return Path(T.load_config()["work_dir"]) / "web_current_object.txt"


@app.post("/api/objects/current")
async def object_current(req: Request):
    v = (await req.json()).get("id")
    if not v:
        return {"ok": False}
    _web_memo().write_text(v, encoding="utf-8")
    # the handler modules' own memo of each kind it is (their «current character» / «current creature»)
    chars, crs = _kinds()
    if v in crs:
        UI.creature_remember(v)
    if v in chars or v not in crs:
        UI.char_remember(v)
    return {"ok": True}


# ------------------------------------------------------------------ «Models»
ENGINE_NAMES = {"sf3d": "SF3D", "hunyuan": "Hunyuan3D", "trellis": "TRELLIS.2", "pixal3d": "Pixal3D"}


@app.get("/api/models/options")
def model_options():
    return M.options(T.load_config())


@app.post("/api/models/generate")
async def model_generate(req: Request):
    p = await req.json()
    engine = p.get("engine") or "sf3d"
    if engine not in M.ENGINES:
        raise HTTPException(400, "unknown engine")
    for f in [*(p.get("files") or []), *((p.get("views") or {}).values())]:
        if f:
            _allowed(f)
    if engine == "pixal3d":   # optional engine: greyed out on the page when missing, refused here too
        ready = M.engines_ready(T.load_config())["pixal3d"]
        if not ready["ok"]:
            return JSONResponse({"ok": False, "log": "Pixal3D: " + ready["why"]})
    by_views = engine in ("hunyuan", "pixal3d")   # (front / back / left / right slots)
    if by_views and not (p.get("views") or {}).get("front"):
        return JSONResponse({"ok": False, "log": _t("ui.at_least_the_front_picture_is_needed")})
    if not by_views and not p.get("files"):
        return JSONResponse({"ok": False, "log": _t("ui.add_at_least_one_picture_first")})
    name = (p.get("name") or "").strip() or Path((p.get("files") or [None])[0] or (p.get("views") or {}).get("front") or "model").stem
    title = f"{ENGINE_NAMES[engine]} · {name}"
    t = tasks.submit(Task("model", title, M.generate_task(p), meta={"engine": engine, "name": name, "category": p.get("category")}))
    return {"ok": True, "task": t.summary()}


@app.get("/api/models/drafts")
def model_drafts():
    return M.drafts()


@app.get("/api/models/released")
def model_released():
    return M.released()


@app.post("/api/models/release")
async def model_release(req: Request):
    p = await req.json()
    return M.release(p.get("category") or "", p.get("stem") or "", bool(p.get("replace")))


@app.post("/api/models/discard")
async def model_discard(req: Request):
    p = await req.json()
    return M.discard(p.get("category") or "", p.get("stem") or "")


# ------------------------------------------------------------------ deleting models (web/remove.py): into the Recycle Bin
def _active_tasks() -> list:
    return [t for t in list(tasks.tasks.values()) if t.status in ("queued", "running")]


@app.post("/api/models/remove/plan")
async def model_remove_plan(req: Request):
    """items [{id: "<category>/<name>", draft}]: every path each would take, the sizes, a task on it, the game's copies."""
    return await asyncio.to_thread(RM.plan, (await req.json()).get("items") or [], _active_tasks())


@app.post("/api/models/remove")
async def model_remove(req: Request):
    r = await asyncio.to_thread(RM.remove, (await req.json()).get("items") or [], _active_tasks())
    bus.publish({"type": "objects"})   # (the pages' lists and the current object read again)
    return r


@app.post("/api/wear/delete")
async def wear_delete(req: Request):
    """{rigged, item}: a piece saved for a character (in «Броня» of Equipment: its .glb, .src.glb, .mask.json, .fit.json in
    the character's armor/clothes/weapons folder) into the Recycle Bin. The export's armour is a model of its own
    (/api/models/remove)."""
    import re
    import wear_files as WF
    p = await req.json()
    rigged = _allowed(str(p.get("rigged") or ""))
    item = str(p.get("item") or "")
    if not re.fullmatch(r"[\w-][\w.-]*", item):
        raise HTTPException(400, "bad item")
    files = [f for f in (WF.path(rigged, item, x) for x in WF.SUFFIXES)
             if f.is_file() and f.parent.parent == rigged.parent and f.parent.name in WF.CATS]
    if not files:
        return {"ok": False, "files": []}
    try:
        await asyncio.to_thread(RM.to_bin, files)
    except OSError as e:
        return {"ok": False, "files": [], "log": str(e)}
    return {"ok": True, "files": [f.name for f in files]}


@app.post("/api/wear/glove_cut")
async def glove_cut(req: Request):
    """{glb: the piece (base64), cuts: [{top, bottom}] (its own space, glTF), gap, centre}: a glove's fingers cut
    apart in Blender (model_improve.cut_piece_fingers) -> {ok, glb (base64), log}. CPU, about half a minute"""
    import base64
    import model_improve as MI
    p = await req.json()
    cuts = p.get("cuts") or []
    if not cuts or not p.get("glb"):
        raise HTTPException(400, "no cuts or no piece")
    cfg = T.load_config()
    work = Path(cfg["work_dir"]) / "wear" / f"glove_cut_{time.strftime('%Y%m%d_%H%M%S')}"
    work.mkdir(parents=True, exist_ok=True)
    src, out = work / "in.glb", work / "out.glb"
    src.write_bytes(base64.b64decode(p["glb"]))
    try:
        res = await asyncio.to_thread(MI.cut_piece_fingers, src, cuts, float(p.get("gap") or 0.002), p.get("centre") or [0, 0, 0], out, cfg)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "log": str(e)[-500:]}
    return {"ok": True, "glb": base64.b64encode(out.read_bytes()).decode(), "res": res}


# ------------------------------------------------------------------ «Models → Improve» (web/improve.py, tool/model_improve.py)
import improve as IM  # noqa: E402


@app.get("/api/models/improve/status")
def improve_status(category: str, stem: str):
    return IM.status(category, stem)


@app.post("/api/models/improve/run")
async def improve_run(req: Request):
    t = tasks.submit(IM.run_task(await req.json()))
    return {"ok": True, "task": t.summary()}


@app.post("/api/models/improve/detail")
async def improve_detail(req: Request):
    """«Детализация формы (Direct3D-V3)»: refused here too when it is not installed (greyed out on the page)"""
    p = await req.json()
    ready = IM.status(p.get("category") or "", p.get("stem") or "").get("d3") or {}
    if not ready.get("ok"):
        return JSONResponse({"ok": False, "log": "Direct3D-V3: " + (ready.get("why") or "")})
    t = tasks.submit(IM.detail_task(p))
    return {"ok": True, "task": t.summary()}


@app.post("/api/models/improve/detail_undo")
async def improve_detail_undo(req: Request):
    p = await req.json()
    return await asyncio.to_thread(IM.detail_undo, p.get("category") or "", p.get("stem") or "")


@app.post("/api/models/improve/retexture")
async def improve_retexture(req: Request):
    """«Текстурировать готовую модель» (trellis2.c): the variants made aside, the model unchanged until one is kept"""
    p = await req.json()
    ready = IM.status(p.get("category") or "", p.get("stem") or "").get("rt") or {}
    if not ready.get("ok"):
        return JSONResponse({"ok": False, "log": "trellis2.c: " + (ready.get("why") or "")})
    t = tasks.submit(IM.retexture_task(p))
    return {"ok": True, "task": t.summary()}


@app.post("/api/models/improve/retexture_keep")
async def improve_retexture_keep(req: Request):
    p = await req.json()
    return await asyncio.to_thread(IM.retexture_keep, p.get("category") or "", p.get("stem") or "", p.get("choice") or "before")


@app.post("/api/models/improve/retexture_restore")
async def improve_retexture_restore(req: Request):
    p = await req.json()
    return await asyncio.to_thread(IM.retexture_restore, p.get("category") or "", p.get("stem") or "")


@app.post("/api/models/improve/codex")
async def improve_codex(req: Request):
    p = await req.json()
    if not p.get("views"):
        return JSONResponse({"ok": False, "log": ""})
    t = tasks.submit(IM.codex_task(p))
    return {"ok": True, "task": t.summary()}


@app.get("/api/models/improve/align")
async def improve_align(category: str, stem: str, view: str):
    return await asyncio.to_thread(IM.align, category, stem, view)


@app.post("/api/models/improve/pins")
async def improve_pins(req: Request):
    p = await req.json()
    return IM.pins(p["category"], p["stem"], p["view"], p.get("pins") or [], p.get("marks"), p.get("brush"))


@app.post("/api/models/improve/mark3d")
async def improve_mark3d(req: Request):
    p = await req.json()
    return await asyncio.to_thread(IM.mark3d, p["category"], p["stem"], p["view"], p["name"], p["x"], p["y"], bool(p.get("mirror")))


@app.post("/api/models/improve/picture")
async def improve_picture(req: Request):
    p = await req.json()
    path = p.get("path")
    if path:
        _allowed(path)
    return IM.picture(p["category"], p["stem"], p["view"], path)


@app.get("/api/models/improve/brush3d")
async def improve_brush3d_get(category: str, stem: str):
    return IM.brush3d_get(category, stem)


@app.post("/api/models/improve/brush3d")
async def improve_brush3d_set(req: Request):
    p = await req.json()
    return IM.brush3d_set(p["category"], p["stem"], p.get("strokes") or [])


@app.post("/api/models/improve/codex_view")
async def improve_codex_view(req: Request):
    t = tasks.submit(IM.closeup_task(await req.json()))
    return {"ok": True, "task": t.summary()}


@app.post("/api/models/improve/brush3d_drop_head")
async def improve_brush3d_drop_head(req: Request):
    p = await req.json()
    return IM.brush3d_drop_head(p["category"], p["stem"])


@app.get("/api/models/improve/skin_export")
async def improve_skin_export(category: str, stem: str, view: str):
    return await asyncio.to_thread(IM.skin_export, category, stem, view)


@app.post("/api/models/improve/skin_ai")
async def improve_skin_ai(req: Request):
    p = await req.json()
    return await asyncio.to_thread(IM.skin_ai, p["category"], p["stem"], p["view"], p.get("path"))


@app.post("/api/models/improve/skin_ai_codex")
async def improve_skin_ai_codex(req: Request):
    p = await req.json()
    return {"ok": True, "task": tasks.submit(IM.skin_ai_task(p)).summary()}


@app.post("/api/models/improve/codex_accept")
async def improve_codex_accept(req: Request):
    p = await req.json()
    return IM.codex_accept(p["category"], p["stem"], p["view"], bool(p.get("accept")))


@app.get("/api/models/improve/ai_frames")
async def improve_ai_frames(category: str, stem: str):
    return await asyncio.to_thread(IM.ai_frames, category, stem)


@app.post("/api/models/improve/codex_colour")
async def improve_codex_colour(req: Request):
    p = await req.json()
    return await asyncio.to_thread(IM.codex_colour, p["category"], p["stem"], p["view"], p.get("color") or "concept")


@app.post("/api/models/improve/fingers")
async def improve_fingers_save(req: Request):
    p = await req.json()
    return IM.fingers_save(p["category"], p["stem"], p.get("fingers") or {})


@app.post("/api/models/improve/fingers_cut")
async def improve_fingers_cut(req: Request):
    p = await req.json()
    if p.get("fingers") is not None:   # (the marks as the screen has them, then the cut)
        IM.fingers_save(p["category"], p["stem"], p["fingers"])
    return {"ok": True, "task": tasks.submit(IM.fingers_task(p)).summary()}


@app.post("/api/models/improve/fingers_restore")
async def improve_fingers_restore(req: Request):
    p = await req.json()
    return IM.fingers_restore(p["category"], p["stem"])


@app.post("/api/models/improve/undo")
async def improve_undo(req: Request):
    p = await req.json()
    return IM.undo(p["category"], p["stem"])


@app.get("/api/models/improve/characters")
def improve_characters():
    """the released characters «Improve» takes too (category export:character)"""
    return IM.characters()


@app.post("/api/models/improve/holes")
async def improve_holes(req: Request):
    """«Заделать дыры»: small holes in the model closed by their own edge"""
    p = await req.json()
    return await asyncio.to_thread(IM.holes, p["category"], p["stem"])


@app.post("/api/models/improve/original")
async def improve_original(req: Request):
    """«Вернуть как было»: a released character's model as it was before «Improve»"""
    p = await req.json()
    return await asyncio.to_thread(IM.original, p["category"], p["stem"])


# ------------------------------------------------------------------ «Equipment» and «Looks»: the procedural editor
@app.get("/editor/equip")
def editor_equip(rigged: str):
    p = _allowed(rigged)
    if not p.is_file():
        raise HTTPException(404, "no such model")
    return HTMLResponse(EQ.page(str(p)), headers={"Cache-Control": "no-store"})


@app.get("/api/equip/made")
def equip_made(rigged: str, hair: int = 0):
    """the character's pieces (hair=1: its hair and beards - the Fitting room shows both)"""
    _allowed(rigged)
    return EQ.made(rigged, hair=bool(hair))


@app.get("/api/equip/qa")
def equip_qa(rigged: str, item: str):
    _allowed(rigged)
    return EQ.qa_report(rigged, item)


@app.post("/api/equip/action")
async def equip_action(req: Request):
    text = (await req.body()).decode("utf-8")
    try:
        r = EQ.parse(text)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _allowed(r["rigged"])
    key = EQ.heavy(r)
    if key:   # long: into the GPU queue (the editor waits for its answer file meanwhile)
        def job(task):
            res = EQ.run(text)
            task.set_lines(str(res.get("log") or "").splitlines())   # (the editor's answer, in the dock's log too)
            return res
        t = tasks.submit(Task("equip", EQ.title(r, key), job,
                              meta={"action": r.get("action") or "generate", "rigged": r["rigged"], "item": EQ.item_of(r)}))
        return {"ok": True, "queued": True, "task": t.summary()}
    return {"ok": True, **(await asyncio.wrap_future(EQ.quick(text)))}


# ------------------------------------------------------------------ «Character»
def _char(value: str) -> str:
    if not value or UI._char_files(value) is None or not UI._char_files(value)["dir"].is_dir():
        raise HTTPException(404, "no such character")
    return value


def _page_or_note(make):
    """An editor's page, or a short page saying why it cannot open (shown in the frame)."""
    try:
        return HTMLResponse(make(), headers={"Cache-Control": "no-store"})
    except ValueError as e:
        return HTMLResponse(f"<!doctype html><meta charset=utf-8><body style='background:#1d2126;color:#dde1e5;"
                            f"font:14px system-ui;display:grid;place-items:center;height:100vh;margin:0'>{e}</body>")


def _char_task(key, value, fn, what):
    t = tasks.submit(Task("char", _t(key) + " · " + value.split("/", 1)[-1], fn, meta={"char": value, "what": what}))
    return {"ok": True, "task": t.summary()}


@app.get("/api/char/overview")
def char_overview(id: str):
    return CH.overview(_char(id))


@app.post("/api/char/add")
async def char_add(req: Request):
    return CH.add(str(_allowed((await req.json()).get("path") or "")))


@app.post("/api/char/rescale")
async def char_rescale(req: Request):
    p = await req.json()
    return await asyncio.to_thread(CH.rescale, _char(p.get("id") or ""), p.get("height"), _active_tasks(), p.get("factor"))


@app.post("/api/char/delete")
async def char_delete(req: Request):
    return CH.delete(_char((await req.json()).get("id") or ""), _active_tasks())


@app.post("/api/char/rig")
async def char_rig(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    return _char_task("web.task_rig", v, CH.rig_task(v, p.get("naming") or "mixamo", p.get("tries") or 3), "rig")


@app.post("/api/char/seams")
async def char_seams(req: Request):
    v = _char((await req.json()).get("id") or "")
    return _char_task("web.task_seams", v, CH.seams_task(v), "seams")


@app.post("/api/char/split")
async def char_split(req: Request):
    v = _char((await req.json()).get("id") or "")
    return _char_task("web.task_split", v, CH.split_task(v), "split")


@app.get("/api/char/options")
def char_options():
    return CH.options()


@app.post("/api/char/options")
async def char_options_save(req: Request):
    return CH.save_options(await req.json())


@app.get("/editor/landmarks")
def editor_landmarks(id: str, mode: str = "markup"):
    v = _char(id)
    return _page_or_note(lambda: CH.landmarks_page(v, mode if mode in ("markup", "pose", "view") else "markup"))


@app.post("/api/char/landmark_build")
async def char_landmark_build(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    return _char_task("web.task_landmarks", v, CH.landmark_build_task(v, p.get("markup") or "", p.get("options") or {}), "landmarks")


@app.post("/api/char/keep_fist")
async def char_keep_fist(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    try:
        if p.get("rig"):
            return {"ok": True, "log": CH.keep_rig_fist(v, p.get("markup") or "")}
        return {"ok": CH.keep_fist(v, p.get("markup") or "")}
    except Exception as e:  # noqa: BLE001  (the markup's own field: never in the way of editing)
        return {"ok": False, "log": str(e)}


@app.get("/api/char/fist_sources")
def char_fist_sources():
    return CH.fist_sources()


@app.post("/api/char/fist_capture")
async def char_fist_capture(req: Request):
    import hand_pose as HP
    p = await req.json()
    v = _char(p.get("id") or "")
    root = HP.SOURCE_DIR.resolve()
    files = []
    for f in p.get("files") or []:   # (only pictures / videos from the hand's folder, or export / work / input)
        q = Path(f).resolve()
        files.append(str(q if (q == root or root in q.parents) else _allowed(f)))
    if not files:
        raise HTTPException(400, "no files")
    return _char_task("web.task_fistcap", v, CH.fist_capture_task(v, files, bool(p.get("knuckles", True))), "fistcap")


@app.post("/api/char/fist_undo")
async def char_fist_undo(req: Request):
    p = await req.json()
    return {"ok": CH.fist_undo(_char(p.get("id") or ""))}


@app.post("/api/char/finger_weights")
async def char_finger_weights(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    return _char_task("web.task_fingers", v, CH.finger_weights_task(v), "fingers")


@app.post("/api/char/finger_weights_undo")
async def char_finger_weights_undo(req: Request):
    p = await req.json()
    return CH.finger_weights_undo(_char(p.get("id") or ""))


@app.get("/editor/wear")
def editor_wear(id: str):
    v = _char(id)
    return _page_or_note(lambda: CH.wear_page(v))


@app.post("/api/char/wear")
async def char_wear(req: Request):
    text = (await req.body()).decode("utf-8")
    try:
        r = json.loads(text)
    except ValueError:
        raise HTTPException(400, "bad request")
    _allowed(r.get("rigged") or "")
    v = next((c for _, c in UI._characters() if (UI._char_files(c) or {}).get("rigged") and
              Path(UI._char_files(c)["rigged"]).resolve() == Path(r["rigged"]).resolve()), "")
    key = "web.task_wardrobe" if r.get("action") == "wardrobe" else "web.task_wear"
    t = tasks.submit(Task("char", _t(key) + " · " + str(r.get("item") or Path(r["rigged"]).stem), CH.wear_task(text),
                          meta={"char": v, "what": "wear"}))
    return {"ok": True, "task": t.summary()}


@app.post("/api/outfit/scan")
async def outfit_scan(req: Request):
    model = str(_allowed((await req.json()).get("model") or ""))
    return await asyncio.to_thread(CH.outfit_scan, model)


@app.post("/api/outfit/run")
async def outfit_run(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    model = str(_allowed(p.get("model") or ""))
    return _char_task("web.task_outfit", v, CH.outfit_task(v, model, p.get("set_name") or "", p.get("names") or [], p.get("slots") or []), "outfit")


import knife_api as KA  # noqa: E402  (the knife: a piece cut out of a dressed model, /editor/knife and /api/knife/*)
KA.mount(app, tasks, Task, _allowed, _char)
import animfix_api as AFA  # noqa: E402  (the clip editor: fix layers over a clip, /editor/animfix and /api/animfix/*)
AFA.mount(app, _allowed, _char, tasks, Task)
import shape_api as SHA  # noqa: E402  (the character's shape by hand: /editor/shape and /api/char/shape/*)
SHA.mount(app, tasks, _allowed, _char)
import caves_api as CVA  # noqa: E402  («Environment → Caves»: /api/caves/*)
CVA.mount(app, tasks, Task)
import mech_api as MCH  # noqa: E402  (mechanisms and robots: /api/mech/*)
MCH.mount(app, tasks, Task, _allowed, _char)


@app.get("/editor/bones")
def editor_bones(id: str):
    v = _char(id)
    return _page_or_note(lambda: CH.bones_page(v))


@app.post("/api/char/weights")
async def char_weights(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    return _char_task("web.task_weights", v, CH.weights_task(v, p.get("mesh") or "", p.get("group") or "",
                                                            p.get("strength", 1.0), p.get("size", 1.0)), "weights")


@app.post("/api/char/wardrobe")
async def char_wardrobe(req: Request):
    v = _char((await req.json()).get("id") or "")
    return _char_task("web.task_wardrobe", v, CH.wardrobe_task(v), "wardrobe")


# ------------------------------------------------------------------ «Character → Face»
@app.get("/api/face/state")
def face_state(id: str):
    return FC.state(_char(id))


@app.get("/editor/face")
def editor_face(id: str, mode: str = "mark", clip: str = ""):
    v = _char(id)
    return _page_or_note(lambda: FC.say_page(v, clip) if mode == "say" else FC.magic_page(v) if mode == "magic" else FC.mark_page(v))


@app.post("/api/face/build")
async def face_build(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    return _char_task("web.task_face", v, FC.build_task(v, p.get("markup") or ""), "face")


@app.post("/api/face/magic")
async def face_magic(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    return _char_task("web.task_magic_eyes", v, FC.magic_task(v, p.get("text") or "{}"), "magic")


@app.post("/api/face/magic_godot")
async def face_magic_godot(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    return _char_task("web.task_wardrobe", v, FC.magic_godot_task(v), "wardrobe")


@app.post("/api/face/parts/preview")
async def face_parts_preview(req: Request):
    r = FC.preview(await req.json())
    return r if isinstance(r, dict) else await asyncio.wrap_future(r)


@app.post("/api/face/parts/save")
async def face_parts_save(req: Request):
    p = await req.json()
    name = (p.get("name") or "face_parts").strip()
    t = tasks.submit(Task("face_parts", _t("web.task_face_parts") + " · " + name, FC.save_task(p.get("params") or {}, name),
                          meta={"name": name}))
    return {"ok": True, "task": t.summary()}


@app.post("/api/face/lipsync")
async def face_lipsync(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    audio = str(_allowed(p.get("audio") or ""))
    return _char_task("web.task_lipsync", v, FC.lipsync_task(v, audio, p.get("text") or "", p.get("lang") or "ru"), "lipsync")


@app.post("/api/face/mocap")
async def face_mocap(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    video = str(_allowed(p.get("video") or ""))
    return _char_task("web.task_mocap", v, FC.mocap_task(v, video, (p.get("name") or "").strip(), bool(p.get("sound", True)),
                                                         float(p.get("strength") or 1.0), float(p.get("rest") or 1.0),
                                                         bool(p.get("lipsync")), (p.get("text") or "").strip(),
                                                         p.get("lang") or "ru"), "mocap")


@app.post("/api/face/godot")
async def face_godot(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    return _char_task("web.task_wardrobe", v, FC.godot_task(v, (p.get("clip") or "").strip()), "wardrobe")


# ------------------------------------------------------------------ «Character → Animations»
@app.get("/api/anim/options")
def anim_options():
    return AN.options()


@app.get("/api/anim/state")
def anim_state(id: str):
    return AN.state(_char(id))


@app.post("/api/anim/procedural")
async def anim_procedural(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    return _char_task("web.task_anim", v, AN.procedural_task(v, p.get("clips") or [], p.get("manner") or "normal",
                                                              str(p.get("seed") or ""), p.get("death") or "back"), "anim")


@app.post("/api/anim/check")
async def anim_check(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    kind = "fbx" if p.get("kind") == "fbx" else "anim"
    return _char_task("web.task_clipcheck", v, AN.check_task(v, kind), "clipcheck")


def _fbx_folder(path: str) -> Path:
    """a folder of FBX clips: under export / work / input, or the clips made from FreeMoCap recordings"""
    import freemocap_link as FL
    p = Path(path).resolve()
    if p == FL.CLIPS.resolve():
        return p
    return _allowed(path)


@app.get("/api/anim/fbx_table")
def anim_fbx_table(folder: str = ""):
    if folder:
        _fbx_folder(folder)
    return AN.fbx_table(folder)


@app.post("/api/anim/fbx_save")
async def anim_fbx_save(req: Request):
    p = await req.json()
    if p.get("folder"):
        _fbx_folder(p["folder"])
    return AN.fbx_save(p.get("folder") or "", p.get("rows") or [])


@app.post("/api/anim/fbx")
async def anim_fbx(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    if p.get("folder"):
        _fbx_folder(p["folder"])
    return _char_task("web.task_fbx", v, AN.fbx_task(v, p.get("folder") or "", p.get("rows") or [], p.get("weapon") or ""), "fbx")


def _fmc_allowed(path: str) -> Path:
    """a FreeMoCap recording (only its output_data is read): under export / work / input or FreeMoCap's own folders"""
    import freemocap_link as FL
    try:
        p = Path(path).resolve()
    except (OSError, ValueError):
        raise HTTPException(400, "bad path")
    roots = _roots() + [r.resolve() for r in FL.ROOTS + [FL.VIDEO_DIR]]
    if not any(p == r or r in p.parents for r in roots):
        raise HTTPException(403, "outside export / work / input / FreeMoCap recordings")
    return p


@app.get("/api/anim/freemocap_list")
def anim_freemocap_list(extra: str = ""):
    if extra:
        _fmc_allowed(extra)
    return AN.freemocap_list(extra)


@app.post("/api/anim/freemocap")
async def anim_freemocap(req: Request):
    p = await req.json()
    v = _char(p.get("id") or "")
    rec = str(_fmc_allowed(p.get("recording") or ""))
    return _char_task("web.task_freemocap", v, AN.freemocap_task(v, rec, p.get("name") or "", p.get("start"), p.get("end"),
                                                                  p.get("smooth")), "freemocap")


@app.get("/editor/clips")
def editor_clips(id: str, kind: str = "fbx", weapon: str = ""):
    v = _char(id)
    return _page_or_note(lambda: AN.viewer_page(v, "anim" if kind == "anim" else "fbx", weapon))


# ------------------------------------------------------------------ «Creatures»
@app.get("/api/cr/overview")
def cr_overview(id: str):
    return CRW.overview(_char(id))


@app.post("/api/cr/add")
async def cr_add(req: Request):
    return CRW.add(str(_allowed((await req.json()).get("path") or "")))


def _cr_post(key, what, make):
    async def handler(req: Request):
        p = await req.json()
        v = _char(p.get("id") or "")
        return _char_task(key, v, make(v, p), what)
    return handler


app.post("/api/cr/rig")(_cr_post("web.task_cr_rig", "rig", lambda v, p: CRW.rig_task(v)))
app.post("/api/cr/straighten")(_cr_post("web.task_cr_straighten", "straighten", lambda v, p: CRW.straighten_task(v)))
app.post("/api/cr/restore")(_cr_post("web.task_cr_restore", "restore", lambda v, p: CRW.restore_task(v)))
app.post("/api/cr/request")(_cr_post("web.task_cr_markup", "markup", lambda v, p: CRW.request_task(v, p.get("text") or "{}")))
app.post("/api/cr/animate")(_cr_post("web.task_cr_clips", "clips", lambda v, p: CRW.animate_task(v, p.get("picks") or {})))
app.post("/api/cr/check")(_cr_post("web.task_clipcheck", "clipcheck", lambda v, p: CRW.check_task(v)))
app.post("/api/cr/godot")(_cr_post("web.task_cr_godot", "godot", lambda v, p: CRW.godot_task(v)))
app.post("/api/cr/paint")(_cr_post("web.task_cr_paint", "paint", lambda v, p: CRW.paint_task(v, p.get("text") or "{}")))
app.post("/api/cr/mend")(_cr_post("web.task_cr_mend", "mend", lambda v, p: CRW.mend_task(v, "normals" if p.get("what") == "normals" else "holes")))
app.post("/api/cr/template")(_cr_post("ct.task_template", "template", lambda v, p: CRW.template_task(v, p.get("text") or "{}")))


@app.get("/api/cr/clip_options")
def cr_clip_options(id: str):
    return CRW.clip_options(_char(id))


@app.get("/editor/creature")
def editor_creature(id: str, what: str = "viewer", current: str = ""):
    v = _char(id)
    make = {"viewer": lambda: CRW.viewer_page(v), "clips": lambda: CRW.clips_page(v),
            "paint": lambda: CRW.paint_page(v, current), "template": lambda: CRW.template_page(v)}.get(what, lambda: CRW.viewer_page(v))
    return _page_or_note(make)


@app.post("/upload")
async def page_upload(files: list[UploadFile] = File(...)):
    """/upload as the colouring page uses it (the form Gradio had): the files land in creatures.upload_root()
    (paint_save takes pictures only from there) and their paths come back as a list."""
    import creatures as CR
    root = CR.upload_root() / uuid.uuid4().hex[:12]
    root.mkdir(parents=True, exist_ok=True)
    out = []
    for f in files:
        name = "".join(c if c.isalnum() or c in "-_." else "_" for c in Path(f.filename or "file").name)[:80] or "file"
        dst = root / name
        dst.write_bytes(await f.read())
        out.append(str(dst))
    return out


# ------------------------------------------------------------------ «Environment», «Models → Reference / Model materials»
ENV_JOBS = {"surface": ("web.task_surface", EV.surface_task), "fx_flip": ("web.task_fx", EV.fx_flip_task),
            "fx_sprite": ("web.task_fx_sprite", EV.fx_sprite_task), "fx_scenes": ("web.task_fx_scenes", EV.fx_scenes_task),
            "kit_build": ("web.task_kit", EV.kit_build_task), "kit_scene": ("web.task_kit_scene", EV.kit_scene_task),
            "destr": ("web.task_destr", EV.destr_task), "ref": ("web.task_ref", EV.ref_task), "ref_views": ("web.task_ref_views", EV.ref_views_task)}


@app.get("/api/env/options")
def env_options():
    return EV.options()


@app.post("/api/ref/own")
async def ref_own(req: Request):
    p = await req.json()
    _allowed(p.get("path") or "")
    return EV.ref_own(p)


@app.post("/api/ref/delete")
async def ref_delete(req: Request):
    p = await req.json()
    return EV.ref_delete(str(_allowed(p.get("path") or "")))


@app.get("/api/ref/spent")
async def ref_spent():
    return await asyncio.to_thread(EV.ref_spent)


@app.post("/api/env/{job}")
async def env_job(job: str, req: Request):
    if job not in ENV_JOBS:
        raise HTTPException(404, "no such job")
    p = await req.json()
    for k in ("own", "front", "subject"):
        if p.get(k):
            _allowed(p[k])
    for f in p.get("style_files") or []:
        _allowed(f)
    key, make = ENV_JOBS[job]
    what = (p.get("name") or p.get("asset") or p.get("obj") or p.get("desc") or "").strip()[:40]
    t = tasks.submit(Task("env", _t(key) + (f" · {what}" if what else ""), make(p), meta={"job": job}))
    return {"ok": True, "task": t.summary()}


@app.get("/api/env/last")
def env_last(what: str):
    """The last thing an Environment step made (web/env_last.py), shown on its stage until a new one comes."""
    import env_last as EL
    return EL.last(what)


@app.get("/api/env/asset_model")
def env_asset_model(asset: str):
    return {"model": EV.asset_model(asset)}


@app.post("/api/ref/describe")
async def ref_describe(req: Request):
    p = await req.json()
    for f in p.get("files") or []:
        _allowed(f)
    return await asyncio.to_thread(EV.ref_describe, p)


@app.post("/api/ref/style_save")
async def ref_style_save(req: Request):
    p = await req.json()
    for f in p.get("files") or []:
        _allowed(f)
    return EV.ref_style_save(p)


@app.get("/api/mat/analyze")
def mat_analyze(asset: str):
    return EV.mat_analyze(asset)


@app.post("/api/mat/apply")
async def mat_apply(req: Request):
    p = await req.json()
    t = tasks.submit(Task("env", _t("web.task_mat") + " · " + (p.get("asset") or ""), EV.mat_apply_task(p.get("asset") or "", p.get("values") or []),
                          meta={"job": "mat"}))
    return {"ok": True, "task": t.summary()}


# ------------------------------------------------------------------ batch, video memory, settings
@app.post("/api/models/release_all")
def model_release_all():
    return M.release_all()


@app.get("/api/batch/scan")
def batch_scan(root: str = "", category: str = "prop"):
    if root:
        _allowed(root)
    return TA.batch_scan(root or (T.load_config().get("input_dir") or ""), category)


@app.post("/api/batch/run")
async def batch_run(req: Request):
    p = await req.json()
    if p.get("root"):
        _allowed(p["root"])
    t = tasks.submit(Task("model", _t("web.task_batch") + " · " + Path(p.get("root") or "").name, TA.batch_task(p), meta={"engine": "batch"}))
    return {"ok": True, "task": t.summary()}


@app.get("/api/gpu/holders")
async def gpu_holders():
    return await asyncio.to_thread(TA.gpu_holders)


@app.post("/api/gpu/close")
async def gpu_close(req: Request):
    p = await req.json()
    return await asyncio.to_thread(TA.gpu_close, int(p.get("pid") or 0), bool(p.get("force")))


@app.get("/api/settings")
def settings_get():
    return TA.settings()


@app.post("/api/settings")
async def settings_save(req: Request):
    return TA.save_settings(await req.json(), TEST_BENCH)


# ------------------------------------------------------------------ model thumbnails for the pickers (web/thumbs.py: F3D)
@app.get("/api/thumb")
async def model_thumb(path: str, alt: str = "", wait: float = 180):
    """A GLB's thumbnail (about 256 px, rendered once, kept in work/thumbs); alt: another file of the same model to
    render when this one cannot be (a source model for a rigged one). 404: none can be made. wait=0 (the web UI):
    never held - 202 while it is being rendered (asked again a moment later), so a list of models asking holds none
    of the browser's few connections."""
    import thumbs as TH
    from concurrent.futures import Future
    from fastapi.responses import Response
    p = _allowed(path)
    alts = []
    for a in alt.split("|"):   # (an alternative that cannot be used - not a GLB, outside the folders - is left out)
        if a.lower().endswith(".glb"):
            try:
                alts.append(_allowed(a))
            except HTTPException:
                pass
    out = TH.request(p, alts)   # (a made one at once; else its render awaited, no thread held meanwhile)
    if isinstance(out, Future) and wait <= 0:
        return Response(status_code=202, headers={"Cache-Control": "no-store"})
    if isinstance(out, Future):
        try:
            out = await asyncio.wait_for(asyncio.wrap_future(out), 180)
        except Exception:  # noqa: BLE001
            out = None
    if not out:
        raise HTTPException(404, "no thumbnail")
    return FileResponse(out, media_type="image/png", headers={"Cache-Control": "no-cache"})  # revalidated (ETag): a model changed shows anew


@app.get("/api/knife/recent")
def knife_recent():
    """The dressed models the knife has worked on (its work folders' prep.json), the newest first: {name, path, light}."""
    out = []
    d = Path(T.load_config()["work_dir"]) / "knife"
    for meta in sorted(d.glob("*/prep.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:12]:
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        src = Path(m.get("source") or "")
        if src.is_file():
            out.append({"name": src.name, "path": src.as_posix(), "light": m.get("preview") or ""})
    return out



# ------------------------------------------------------------------ the «category/name» pickers' files; any GLB taken in
@app.get("/api/models/asset_paths")
def model_asset_paths():
    """Each «category/name» of the pickers -> its GLB (web/model_import.py): {mat, export, export_dir, categories}."""
    import model_import as MI
    return MI.asset_paths()


@app.post("/api/models/import_glb")
async def model_import_glb(req: Request):
    """A GLB (uploaded) copied into export/<category>/<name>/ as one of the app's models: {asset, glb, dir}."""
    import model_import as MI
    p = await req.json()
    try:
        return MI.import_glb(str(_allowed(p.get("path") or "")), p.get("category") or "prop", p.get("name") or "")
    except ValueError as e:
        raise HTTPException(400, str(e))


# ------------------------------------------------------------------ Models -> Take a kit apart (web/kit_split.py)
@app.get("/api/kit/sources")
def kit_sources():
    import kit_split as KS
    md = KS.models_dir()
    return {"models_dir": md.as_posix() if md else None, "list": KS.sources()}


@app.get("/api/kit/names")
def kit_names_table():
    """the armour's names, Russian -> English (web/armour_names.py), for the parts' name field's suggestions"""
    import armour_names as AN
    return AN.table()


@app.get("/api/kit/state")
def kit_state(src: str):
    import kit_split as KS
    return KS.state(str(_allowed(src)))


@app.post("/api/kit/split")
async def kit_split(req: Request):
    import kit_split as KS
    p = await req.json()
    src = _allowed(p.get("src") or "")
    t = tasks.submit(Task("kit", _t("web.kit_task") + " · " + src.stem, KS.split_task(str(src), int(p.get("min_verts") or 40), p.get("joins") or [], p.get("apart") or []),
                          meta={"job": "kit", "src": src.as_posix()}))
    return {"ok": True, "task": t.summary()}


@app.post("/api/kit/out")
async def kit_out(req: Request):
    """{src, out}: where this kit's parts go - a folder the user chose in Windows' dialog, or null: beside the kit"""
    import kit_split as KS
    p = await req.json()
    src = _allowed(p.get("src") or "")
    out = p.get("out")
    if out:
        o = Path(out).resolve()
        if str(o) not in {str(Path(x).resolve()) for x in _picked()} and not any(o == r or r in o.parents for r in _roots()):
            raise HTTPException(403, "a folder not chosen in the dialog")
        out = str(o)
    KS.set_out(src, out or None)
    return KS.state(str(src))


@app.post("/api/kit/save")
async def kit_save(req: Request):
    import kit_split as KS
    p = await req.json()
    src = _allowed(p.get("src") or "")
    return await asyncio.to_thread(KS.save, str(src), p.get("parts") or [], bool(p.get("own_tex", True)),
                                   bool(p.get("to_export")), p.get("category") or "prop")

# ------------------------------------------------------------------ the styles' pictures (hair, beards: on their buttons)
STYLE_THUMBS = HERE / "style_thumbs"


@app.get("/api/style_thumbs")
def style_thumbs():
    return sorted(p.stem for p in STYLE_THUMBS.glob("*.webp"))


@app.get("/style-thumbs/{name}")
def style_thumb(name: str):
    p = STYLE_THUMBS / name
    if not (name.endswith(".webp") and p.parent == STYLE_THUMBS and p.is_file()):
        raise HTTPException(404, "no such picture")
    return FileResponse(p, media_type="image/webp", headers={"Cache-Control": "max-age=3600"})


@app.post("/api/dev/style_thumb")
async def style_thumb_save(req: Request):
    """A style's picture made on the test bench (the editor's own render, cropped to the head) - nowhere else."""
    if not TEST_BENCH:
        raise HTTPException(403, "test bench only")
    import base64
    import io
    import re
    from PIL import Image
    p = await req.json()
    key = str(p.get("key") or "")
    if not re.fullmatch(r"[a-z0-9_]{1,60}", key):
        raise HTTPException(400, "bad key")
    im = Image.open(io.BytesIO(base64.b64decode(str(p.get("png") or "").split(",")[-1]))).convert("RGB")
    STYLE_THUMBS.mkdir(exist_ok=True)
    im.resize((96, 96), Image.LANCZOS).save(STYLE_THUMBS / f"{key}.webp", quality=82)
    return {"ok": True}


@app.get("/api/settings/openrouter_models")
async def openrouter_models():
    try:
        return await asyncio.to_thread(TA.openrouter_models)
    except Exception as e:  # noqa: BLE001
        return JSONResponse({"error": str(e)}, status_code=502)


@app.get("/file={rest:path}")
def page_file(rest: str):
    """The paths the app's editors ask for (/file=<absolute path>, the form Gradio had): export, work, input only."""
    p = _allowed(rest)
    if not p.is_file():
        raise HTTPException(404, "no such file")
    return FileResponse(p, headers={"Cache-Control": "no-cache"}, content_disposition_type="inline")


# ------------------------------------------------------------------ the page
if (DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/{rest:path}")
def page(rest: str = ""):
    f = DIST / rest
    if rest and f.is_file() and DIST in f.resolve().parents:
        return FileResponse(f)
    index = DIST / "index.html"
    if not index.exists():
        return JSONResponse({"error": "the page is not built: cd tool\\web\\front && npm install && npm run build"}, 503)
    return FileResponse(index, headers={"Cache-Control": "no-cache"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("SF3D_WEB_PORT", 7890)))
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    code_state()   # (the code's times as this server starts)
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
