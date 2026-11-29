"""Pixal3D engine of «Models → Make a model»: the most exact SHAPE by 4 views (front, left, back, right), its colour
from TRELLIS.2. Chosen by the test in docs/Solve problems/2026-11-29_pixal3d-exact-shape (silhouette IoU from the
side .86 vs .80-.82 for TRELLIS.2 / Hunyuan3D; by one picture the depth is guessed badly - a knight leaned 12 deg).

One task, in order:
  1. the views: background cut (alpha kept / flat colour / rembg u2net), every view scaled to one object height and
     centred, cameras at azimuth 0/90/180/270 with 20 deg FOV (Pixal3D's own convention) -> work/mv/transforms.json;
  2. the machine-wide heavy lane (named mutex Local\\GameProjectGodot_Lane_heavy, shared with tool/blender_queue.py
     and the game's run_queued.ps1): held for the whole job - GPU (Pixal3D, TRELLIS.2) and Blender;
  3. Pixal3D in WSL (tool/pixal3d/run.sh -> shape.py, Linux-only deps): shape 512 -> 1024, remeshed and simplified to
     the face budget like TRELLIS.2's own export; its stages are this task's progress; «Cancel» stops it inside WSL;
  4. TRELLIS.2 (trellis-cli) paints a copy from the front view; Blender unwraps our shape (blender_draft_unwrap.py) and
     tex_transfer.py bakes the copy's colour / metal / roughness into that unwrap (no paint: a grey draft with UV);
  5. the app's own post-processing (pp_call: category preset, pivot, palette from the front picture), preview, icon,
     optional skeleton. The draft's «source» is the work folder with the cut views, so «Improve» finds all four.
OPTIONAL: the app runs without it. Paths come from tool/config.json (pixal3d_distro, pixal3d_root, pixal3d_weights,
pixal3d_dino: written by pixal3d-install.ps1 / pixal3d-weights.ps1) or the environment (SF3D_PIXAL3D_DISTRO,
SF3D_PIXAL3D_ROOT, SF3D_PIXAL3D_WEIGHTS, SF3D_PIXAL3D_DINO; SF3D_PIXAL3D_WSL = the wsl.exe to use - a path that is not
there hides WSL, the fresh-install test). Nothing set or found -> the engine is listed as «not installed», never fails.
"""
import ctypes
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from collections import deque
from ctypes import wintypes
from pathlib import Path

import numpy as np
from PIL import Image

import sf3d_tool as T
from i18n import t as _t

ROOT = Path(__file__).resolve().parent
P3 = ROOT / "pixal3d"
KEYS = ("pixal3d_distro", "pixal3d_root", "pixal3d_weights", "pixal3d_dino")
VRAM_MB = 5000                  # torch peak 4.4 GB on the RTX 4060 (2026-11-29) + the CUDA context
VIEWS = ("front", "left", "back", "right")
AZ = {"front": 0, "left": 90, "back": 180, "right": 270}   # left = the object's own left (camera at +X)
SIZE, FILL, FOV, DIST = 1024, 0.80, 0.3490658503988659, 3.1192049980163574
FLOWS = {"mv": ["ss_flow_img_dit_1_3B_64_bf16_mv", "slat_flow_img2shape_dit_1_3B_512_bf16_mv",
                "slat_flow_img2shape_dit_1_3B_1024_bf16_mv"],
         "single": ["ss_flow_img_dit_1_3B_64_bf16", "slat_flow_img2shape_dit_1_3B_512_bf16",
                    "slat_flow_img2shape_dit_1_3B_1024_bf16"]}
DECODERS = ["ss_dec_conv3d_16l8_fp16", "shape_dec_next_dc_f16c32_fp16"]
STEPS = 9   # views, lane, structure, 512, 1024, decode + clean, unwrap, paint, post-processing
LANE = r"Local\GameProjectGodot_Lane_heavy"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BELOW_NORMAL = 0x00004000


def opt(cfg, k):
    """a path / name: the environment (SF3D_PIXAL3D_ROOT ...) first, then tool/config.json; "" when neither"""
    v = os.environ.get("SF3D_" + k.upper()) or cfg.get(k) or ""
    return v or ("Ubuntu" if k == "pixal3d_distro" else "")


def wsl_exe():
    """wsl.exe, or None: SF3D_PIXAL3D_WSL names it (a missing path = no WSL, for testing a machine without it)"""
    v = os.environ.get("SF3D_PIXAL3D_WSL")
    if v:
        return v if Path(v).exists() else None
    return shutil.which("wsl.exe")


def wsl_path(p) -> str:
    s = str(Path(p).resolve()).replace("\\", "/")
    return f"/mnt/{s[0].lower()}{s[2:]}" if len(s) > 1 and s[1] == ":" else s


def ready(cfg) -> dict:
    """Can it run here? -> {"ok", "why"} (why: the page shows it under a greyed-out «Pixal3D»). Never raises."""
    try:
        if not wsl_exe():
            return {"ok": False, "why": _t("web.p3_why_wsl")}
        root, w, dino = (opt(cfg, k) for k in ("pixal3d_root", "pixal3d_weights", "pixal3d_dino"))
        if not (root and w and dino):
            return {"ok": False, "why": _t("web.p3_why_setup")}
        root, w = Path(root), Path(w)
        if not (root / "envs" / "pixal3d" / "bin" / "python3.10").exists() or not (root / "src" / "Pixal3D" / "pixal3d").exists():
            return {"ok": False, "why": _t("web.p3_why_install")}
        miss = [n for n in FLOWS["mv"] + FLOWS["single"]
                if not ((w / "ckpts_bf16" / f"{n}.safetensors").exists() or (w / "ckpts" / f"{n}.safetensors").exists())]
        miss += [n for n in DECODERS if not (w / "ckpts" / f"{n}.safetensors").exists()]
        miss += [n for n in ("pipeline.json", "pipeline_mv.json") if not (w / n).exists()]
        if not (Path(dino) / "model.safetensors").exists():
            miss.append("DINOv3")
        if miss:
            return {"ok": False, "why": _t("web.p3_why_weights", ", ".join(miss[:3]) + (" ..." if len(miss) > 3 else ""))}
        return {"ok": True, "why": ""}
    except Exception as e:   # noqa: BLE001  (the «Make a model» panel must open whatever happens here)
        return {"ok": False, "why": f"{type(e).__name__}: {e}"}


# ------------------------------------------------------------------ the views
def _flat_cut(im):
    """the plain one-colour background flooded from the border (as tool/hy_pipeline.py), or None"""
    from scipy import ndimage
    a = np.asarray(im.convert("RGB")).astype(np.float32)
    border = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    ref = np.median(border, 0)
    if np.percentile(np.linalg.norm(border - ref, axis=1), 90) > 12:
        return None
    near = np.linalg.norm(a - ref, axis=2) < 26
    lab, _ = ndimage.label(near)
    edge = np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))
    bg = np.isin(lab, edge[edge > 0])
    sizes = ndimage.sum(near, lab, index=np.arange(lab.max() + 1))
    big = np.flatnonzero(sizes > 0.0003 * near.size)
    bg |= np.isin(lab, big[big > 0])
    fg = ~ndimage.binary_opening(bg, iterations=1)
    if fg.mean() < 0.02:
        return None
    alpha = ndimage.gaussian_filter(fg.astype(np.float32), 0.7)
    return Image.fromarray(np.dstack([a, np.clip(alpha * 255, 0, 255)]).astype(np.uint8), "RGBA")


def _cut(path, session, neural=False):
    im = Image.open(path).convert("RGBA")
    if im.getextrema()[3][0] < 255:
        return im, session, "alpha"
    flat = None if neural else _flat_cut(im)
    if flat is not None:
        return flat, session, "flat"
    import rembg
    session = session or rembg.new_session("u2net", providers=["CPUExecutionProvider"])
    return rembg.remove(im.convert("RGB"), session=session).convert("RGBA"), session, "rembg"


def _clean_alpha(im):
    """stray specks off (blobs under 1 % of the biggest); -> image, mask"""
    from scipy import ndimage
    a = np.asarray(im).copy()
    m = a[..., 3] >= 128
    lab, n = ndimage.label(m)
    if n:
        sizes = ndimage.sum(m, lab, index=np.arange(1, n + 1))
        m = np.isin(lab, np.flatnonzero(sizes >= 0.01 * sizes.max()) + 1)
    a[..., 3] = np.where(m, a[..., 3], 0)
    return Image.fromarray(a, "RGBA"), m


def _c2w(az_deg):
    t = math.radians(az_deg)
    pos = np.array([math.sin(t), -math.cos(t), 0.0]) * DIST
    fwd = -pos / np.linalg.norm(pos)
    right = np.cross(fwd, [0.0, 0.0, 1.0])
    right /= np.linalg.norm(right)
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2], m[:3, 3] = right, np.cross(right, fwd), -fwd, pos
    return m


def prepare_views(views: dict, work: Path) -> dict:
    """cut views as given (work/view_<v>.png: «Improve» reads them) + Pixal3D's framed set (work/mv)"""
    session, out, how = None, {}, {}
    # one way for the whole set: when a view's background is not one flat colour (a gradient, a floor shadow), every
    # view goes through the neural cut - the flat cut passed a back view with its floor shadow still under the feet
    neural = any(Image.open(views[v]).convert("RGBA").getextrema()[3][0] == 255
                 and _flat_cut(Image.open(views[v])) is None for v in VIEWS if views.get(v))
    for v in VIEWS:
        if not views.get(v):
            continue
        im, session, how[v] = _cut(views[v], session, neural)
        im, m = _clean_alpha(im)
        if not m.any():
            continue
        im.save(work / f"view_{v}.png")
        ys, xs = np.nonzero(m)
        out[v] = (im, (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1))
    mv = work / "mv"
    mv.mkdir(exist_ok=True)
    ext = max(max((b[2] - b[0]) / (b[3] - b[1]) for _, b in out.values()), 1.0)
    target_h = FILL * SIZE / ext
    frames = []
    for v in VIEWS:
        if v not in out:
            continue
        im, (x0, y0, x1, y1) = out[v]
        s = target_h / (y1 - y0)
        w, h = max(1, round((x1 - x0) * s)), max(1, round((y1 - y0) * s))
        sq = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
        sq.alpha_composite(im.crop((x0, y0, x1, y1)).resize((w, h), Image.Resampling.LANCZOS), ((SIZE - w) // 2, (SIZE - h) // 2))
        sq.save(mv / f"view_{v}.png")
        frames.append({"file_path": f"view_{v}.png", "name": v, "transform_matrix": _c2w(AZ[v]).round(10).tolist()})
    (mv / "transforms.json").write_text(json.dumps({"camera_angle_x": FOV, "mesh_scale": 1.0, "frames": frames}, indent=1),
                                        encoding="utf-8")
    return {"views": [v for v in VIEWS if v in out], "cut": how}


# ------------------------------------------------------------------ the heavy lane
def _k32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = wintypes.HANDLE
    k.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k.ReleaseMutex.argtypes = [wintypes.HANDLE]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    return k


def lane_take(log, live, emit):
    """Generator: waits (cancellable at every yield) for the machine-wide heavy lane; returns its handle."""
    k = _k32()
    h = k.CreateMutexW(None, False, LANE)
    if not h:
        return None
    t0, said = time.time(), False
    while True:
        r = k.WaitForSingleObject(h, 2000)
        if r in (0x0, 0x80):
            live[0] = ""
            if said:
                log.append(_t("web.p3_lane_taken", int(time.time() - t0)))
            return h
        if not said:
            log.append(_t("web.p3_lane_wait"))
            said = True
        live[0] = _t("web.p3_lane_waiting", int(time.time() - t0))
        yield emit()


def lane_give(h):
    if h:
        k = _k32()
        k.ReleaseMutex(h)
        k.CloseHandle(h)


# ------------------------------------------------------------------ Pixal3D in WSL
_SAMPLE = re.compile(r"(\d+)%\|")


def _bar(frac, n=12):
    """a stage's own progress as a text bar: the task's progress is read from the log's last lines, and digits there
    («75%», «5 of 12») would replace the whole task's «step 3 of 9»"""
    k = max(0, min(n, round(frac * n)))
    return "▰" * k + "▱" * (n - k)


def _trellis_paint(cmd, env, cwd, log, live, emit):
    """trellis-cli for the colour copy (sf3d_ui._tr_run without its «step 5 of 12» live line, see _bar).
    Generator; returns (exit code, the last lines of its output)."""
    tail = deque(maxlen=25)
    flow = re.compile(r"\[flow\]\s+\[[#.]*\]\s+(\d+)/(\d+)")
    proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    for line in proc.stdout:
        s = line.strip()
        m = flow.search(s)
        if m:
            live[0] = _t("web.p3_sampling", _bar(int(m.group(1)) / max(1, int(m.group(2)))))
            yield emit()
        elif s and not s.startswith("[trellis:dbg]"):
            tail.append(s)
    return proc.wait(), tail


def _wsl_shape(cfg, mode, inp, out_glb, faces, seed, log, live, emit, step):
    """Generator: one shape.py run; returns (exit code, tail, info from P3DONE)."""
    distro = opt(cfg, "pixal3d_distro")
    run_id = f"sf3dp3_{int(time.time() * 1000)}"
    env = [f"P3_ROOT={wsl_path(opt(cfg, 'pixal3d_root'))}", f"P3_WEIGHTS={wsl_path(opt(cfg, 'pixal3d_weights'))}",
           f"P3_DINO={wsl_path(opt(cfg, 'pixal3d_dino'))}"]
    wsl = wsl_exe() or "wsl.exe"
    cmd = [wsl, "-d", distro, "--", "env", *env, "bash", wsl_path(P3 / "run.sh"), mode, wsl_path(inp),
           wsl_path(out_glb), "--faces", str(int(faces)), "--seed", str(int(seed)), "--run-id", run_id]
    stage_text = {1: "web.p3_stage_structure", 2: "web.p3_stage_512", 3: "web.p3_stage_1024", 4: "web.p3_stage_decode",
                  5: "web.p3_stage_clean"}
    tail, info = deque(maxlen=30), {}
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", creationflags=NO_WINDOW)
    try:
        for raw in proc.stdout:
            s = raw.replace("\x00", "").strip()
            if not s:
                continue
            if s.startswith("P3STEP "):
                i = int(s.split()[1].split("/")[0])
                live[0] = ""
                if i in stage_text:
                    log.append(step({1: 3, 2: 4, 3: 5, 4: 6, 5: 6}[i], _t(stage_text[i])))
                yield emit()
                continue
            if s.startswith("P3DONE "):
                info = json.loads(s[7:])
                continue
            m = _SAMPLE.search(s)
            if m and ("Sampling" in s or "HR shape" in s):
                live[0] = _t("web.p3_sampling", _bar(int(m.group(1)) / 100))
                yield emit()
                continue
            if s.startswith("[") and "peak" in s:
                live[0] = s
                yield emit()
            if "localhost" not in s:
                tail.append(s)
        return proc.wait(), tail, info
    finally:
        if proc.poll() is None:   # (cancelled: wsl.exe dies with the task, the Linux process might not)
            proc.kill()
        subprocess.run([wsl, "-d", distro, "--", "pkill", "-f", run_id], capture_output=True, creationflags=NO_WINDOW)


# ------------------------------------------------------------------ the task
def generate_pixal3d(views, category_label, name, height, width, depth, pivot_label, collision_label, override,
                     metallic, roughness, overwrite, make_preview=False, color_match=1.0, saturation=1.0,
                     brightness=1.0, auto_materials=False, auto_rig=False, rig_naming_label=None, rig_tries=3,
                     p3_faces=50000, p3_seed=42, paint=True, paint_res=512):
    """Generator for the «Make a model» task (yields (log text, results, last glb, previews) like generate_trellis).
    views: {"front": path, "left": ..., "back": ..., "right": ...}; the front is needed."""
    import sf3d_ui as UI
    cfg = T.load_config()
    category = UI.LABEL_TO_KEY[category_label]
    preset = cfg["categories"][category]
    log, results, last_glb, previews = [], [], None, []
    live = [""]

    def emit():
        lines = log + ([live[0]] if live[0] else [])
        return "\n".join(lines), results, last_glb, previews

    def step(i, text):
        return _t("web.p3_step", i, STEPS, text)

    views = {k: v for k, v in (views or {}).items() if v}
    if not views.get("front"):
        log.append(_t("web.p3_need_front"))
        yield emit()
        return
    r = ready(cfg)
    if not r["ok"]:
        log.append(_t("web.engine_missing", r["why"]))
        yield emit()
        return
    stem = T.slug(name or Path(views["front"]).stem)
    work = Path(cfg["work_dir"]) / "pixal3d" / category / stem
    final = Path(cfg["export_dir"]) / category / stem / f"{stem}.glb"
    if final.exists() and not overwrite:
        log.append(_t("ui.skip_already_exported_turn_on", stem))
        last_glb = str(final)
        yield emit()
        return
    t0 = time.time()
    work.mkdir(parents=True, exist_ok=True)
    for old in work.glob("view_*.png"):
        old.unlink()
    log.append(step(1, _t("web.p3_views")))
    yield emit()
    prep = prepare_views(views, work)
    mode = "mv" if len(prep["views"]) > 1 else "single"
    log.append(_t("web.p3_views_done", ", ".join(_t(f"web.p3_view_{v}") for v in prep["views"])))
    if mode == "single":
        log.append(_t("web.p3_one_view"))
    elif not ({"left", "right"} & set(prep["views"]) and "back" in prep["views"]):
        log.append(_t("web.p3_some_views"))
    yield emit()
    UI.unload_model()
    lane = None
    try:
        log.append(step(2, _t("web.p3_lane")))
        yield emit()
        lane = yield from lane_take(log, live, emit)
        if not (yield from UI.vram_gate(VRAM_MB, log, emit, stem)):
            raise RuntimeError(_t("ui.not_enough_free_video_memory"))
        shape = work / "shape.glb"
        if shape.exists():
            shape.unlink()
        inp = work / "mv" if mode == "mv" else work / "view_front.png"
        t1 = time.time()
        code, tail, info = yield from _wsl_shape(cfg, mode, inp, shape, p3_faces, p3_seed, log, live, emit, step)
        live[0] = ""
        if code != 0 or not shape.exists():
            log.append(_t("web.p3_failed", code))
            log += [f"  {x}" for x in list(tail)[-10:]]
            yield emit()
            return
        run = json.loads((work / "shape.glb.run.json").read_text(encoding="utf-8"))
        shape_s = round(time.time() - t1, 1)
        log.append(_t("web.p3_shape_done", shape_s, info.get("faces", "?"),
                      max(s["torch_peak_gb"] for s in run["stages"])))
        yield emit()

        src_glb = work / "uv.glb"
        log.append(step(7, _t("web.p3_unwrap")))
        yield emit()
        r = subprocess.run([cfg["blender_exe"], "-b", "-noaudio", "-t", "6", "--python-exit-code", "1", "-P",
                            str(ROOT / "blender_draft_unwrap.py"), "--", str(shape), str(src_glb), f"faces={int(p3_faces)}"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=NO_WINDOW | BELOW_NORMAL)
        if r.returncode or not src_glb.exists():
            log.append(_t("web.p3_failed", r.returncode))
            log += [f"  {x}" for x in (r.stdout + r.stderr).splitlines()[-8:]]
            yield emit()
            return
        paint_note = None
        if paint:
            exe = Path(cfg.get("trellis_exe") or UI.TRELLIS_EXE)
            models = Path(cfg.get("trellis_models") or UI.TRELLIS_MODELS)
            res = 1024 if int(paint_res) == 1024 and all((models / f"{w}.gguf").exists() for w in UI.TRELLIS_CASCADE_WEIGHTS) else 512
            if not exe.exists() or any(not (models / f"{w}.gguf").exists() for w in UI.TRELLIS_WEIGHTS):
                log.append(_t("web.p3_no_trellis"))
            else:
                log.append(step(8, _t("web.p3_paint", res)))
                yield emit()
                copy = work / "paint.glb"
                for old in (copy, work / "paint.ply"):
                    if old.exists():
                        old.unlink()
                env = dict(os.environ,   # TMP / TEMP: the launcher's own, as for every engine
                           PATH=str(cfg.get("trellis_cuda_bin") or UI.TRELLIS_CUDA_BIN) + os.pathsep + os.environ.get("PATH", ""))
                cmd = [str(exe), str(work / "view_front.png"), str(copy), "--models", str(models), "--res", str(res),
                       "--faces", "50000", "--seed", str(int(p3_seed)), "--webp", "off", "--require-gpu"]
                code, tail = yield from _trellis_paint(cmd, env, work, log, live, emit)
                live[0] = ""
                if (work / "paint.ply").exists():
                    (work / "paint.ply").unlink()
                if code != 0 or not copy.exists():
                    log.append(_t("web.p3_paint_failed", code))
                else:
                    log.append(_t("web.p3_transfer"))
                    yield emit()
                    painted = work / "painted.glb"
                    r = subprocess.run([sys.executable, str(ROOT / "tex_transfer.py"), str(src_glb), str(copy), str(painted)],
                                       capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
                    if r.returncode or not painted.exists():
                        log.append(_t("web.p3_paint_failed", r.returncode))
                        log += [f"  {x}" for x in (r.stdout + r.stderr).splitlines()[-6:]]
                    else:
                        fit = next((x for x in r.stdout.splitlines() if x.startswith(("fit:", "draft:"))), "")
                        log.append(_t("web.p3_transfer_done", fit.replace("%", " pct")))   # (a «%» moves the progress)
                        src_glb = painted
                        paint_note = f"trellis2 {res} + tex_transfer"
        else:
            log.append(_t("web.p3_no_paint"))
        yield emit()
    finally:
        lane_give(lane)

    log.append(step(9, _t("web.p3_post")))
    yield emit()
    ref = work / "view_front.png"
    pp = dict(height=height if height and height > 0 else None, pivot=UI.PIVOT_LABELS[pivot_label],
              metallic=metallic if override else None, roughness=roughness if override else None,
              width=width if width and width > 0 else None, depth=depth if depth and depth > 0 else None,
              collision=UI.COLLISION_LABELS[collision_label], collision_faces=cfg.get("collision_faces", 800),
              rotate_y=0.0, color_refs=[str(ref)] if paint_note else [], color_strength=color_match if paint_note else 0.0,
              saturation=saturation, brightness=brightness, materials="auto" if auto_materials else None,
              category=category)
    stats = UI.pp_call(src_glb, final, preset, pp)
    UI.save_pp(work, stem, category, src_glb, final, pp)
    stats.update(engine="pixal3d", shape=f"pixal3d {mode}", views=prep["views"], paint=paint_note,
                 source=str(work), category=category, seconds=round(time.time() - t0, 1), shape_seconds=shape_s,
                 peak_vram_mb=int(max(s["torch_peak_gb"] for s in run["stages"]) * 1024), faces_target=int(p3_faces),
                 seed=int(p3_seed))
    (final.parent / f"{stem}.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    last_glb = str(final)
    results.append([stem, category_label, stats["faces"], " x ".join(map(str, stats["size_m"])), stats["seconds"], str(final)])
    log.append(_t("web.p3_done", stats["seconds"], stats["faces"], final))
    yield emit()
    if make_preview:
        previews += UI.make_previews(final, work, stem, cfg, log)
        yield emit()
    if auto_rig:
        if category == "character":
            rigged = yield from UI.rig_queue_run([(final, stem)], cfg, rig_naming_label, rig_tries, log, emit)
            if rigged:
                last_glb = rigged[-1]
        else:
            log.append(_t("ui.skeletons_are_made_only_for_the", stem))
    log.append(_t("ui.done"))
    yield emit()
