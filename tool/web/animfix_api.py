"""The clip editor in the web UI («Character → Animations → Edit»): the page tool/anim_fix_editor.html at
/editor/animfix (its layers' code /editor/animfix/core.mjs = tool/anim_fix_core.mjs, the same the bake runs), its
requests /api/animfix/* answered by tool/anim_fix.py (layers beside the clip file, the bake into <stem>_<kind>_fix.glb).
mount(app, allowed, char) is called by server.py once its own helpers exist."""
import json
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

import i18n
from i18n import t as _t

TOOL = Path(__file__).resolve().parent.parent
PAGE = TOOL / "anim_fix_editor.html"
CORE = TOOL / "anim_fix_core.mjs"


def mount(app, allowed, char, tasks=None, Task=None):
    import anim_fix as AF
    import anims as AN
    import sf3d_ui as UI
    from pages import inject

    def rigged(cid: str) -> Path:
        r = UI._rigged_path(char(cid))
        if not r or not Path(r).exists():
            raise HTTPException(404, _t("cc.none"))
        return Path(r)

    def src_of(cid: str, kind: str):
        """the clips to edit: the character's clip file (anim / fbx) or a gallery block «gal:<group>» on its model"""
        if kind.startswith("gal:"):
            c = AF.gallery(rigged(cid), kind[4:])
            if not c.clips.exists() or not Path(str(c.clips) + ".done").exists():
                raise HTTPException(404, _t("af.gal_missing", kind[4:]))
            allowed(str(c.clips))
            return c
        v = char(cid)
        p = AN._files(v).get("anim" if kind == "anim" else "fbx")
        if not p:
            raise HTTPException(404, _t("cc.none"))
        return Path(allowed(str(p)))

    def page(cid: str, kind: str, clip: str) -> str:
        src = src_of(cid, kind)
        st = AF.state(src)
        gal = isinstance(src, AF.Clips)
        data = {"id": cid, "kind": kind if gal else ("anim" if kind == "anim" else "fbx"),
                "glb": "/file=" + (src.model if gal else src).as_posix(), "clipsGlb": "/file=" + src.clips.as_posix() if gal else None,
                "clip": clip, "clips": AF.glb_clips(AF._clips(src)), "fix": {n: e["layers"] for n, e in st.items()},
                "time": {n: e["time"] for n, e in st.items() if e.get("time")},
                "baked": {n: e["baked"] for n, e in st.items() if e.get("baked") is not None},
                "baked_time": {n: e["baked_time"] for n, e in st.items() if e.get("baked") is not None},
                "fist": AF.fist_of(src) or None, "game": AF.load(src).get("game") or "",
                "core": "/editor/animfix/core.mjs", "api": "/api/animfix",
                "tx": {k: v for k, v in i18n.catalog().items() if k.startswith("af.")}}
        text = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
        return inject(i18n.fill(PAGE.read_text(encoding="utf-8")).replace("@@DATA@@", text))

    @app.get("/editor/animfix")
    def editor_animfix(id: str, kind: str = "fbx", clip: str = ""):
        try:
            return HTMLResponse(page(id, kind, clip), headers={"Cache-Control": "no-store"})
        except HTTPException as e:
            return HTMLResponse(f"<!doctype html><meta charset=utf-8><body style='background:#1d2126;color:#dde1e5;"
                                f"font:14px system-ui;display:grid;place-items:center;height:100vh;margin:0'>{e.detail}</body>")

    @app.get("/editor/animfix/core.mjs")
    def editor_animfix_core():
        return FileResponse(CORE, media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    @app.get("/api/animfix/state")
    def animfix_state(id: str):
        out = {}
        for kind in AF.KINDS:
            try:
                src = src_of(id, kind)
            except HTTPException:
                continue
            st = AF.state(src)
            out[kind] = {"clips": {n: {"layers": len(e["layers"]), "time": bool(e.get("time")),
                                       "baked": e.get("baked") is not None and e["baked"] == e["layers"] and e["baked_time"] == e["time"]}
                                   for n, e in st.items()},
                         "file": AF.fix_glb(src).name if AF.fix_glb(src).exists() else None}
        return out

    @app.get("/api/animfix/gallery")
    def animfix_gallery(id: str):
        """the character's gallery groups: made (editable) or not, how many of their clips are fixed"""
        import anim_gallery as AG
        import sf3d_tool as T
        r = rigged(id)
        out = []
        for b in AG.blocks(T.load_config(), r):
            c = AF.gallery(r, b["key"])
            made = c.clips.exists() and Path(str(c.clips) + ".done").exists()
            st = AF.state(c) if made else {}
            out.append({"key": b["key"], "label": b["label"], "clips": len(b["clips"]), "made": made, "fresh": bool(b.get("ready")),
                        "fixed": len([n for n, e in st.items() if e.get("layers") or e.get("time")])})
        return {"groups": out}

    @app.post("/api/animfix/build_block")
    async def animfix_build_block(req: Request):
        """a gallery group made on the character (Blender retargets its clips, ~1 min per 50) - in the app's queue"""
        import anim_gallery as AG
        import sf3d_tool as T
        p = await req.json()
        cid, group = p.get("id") or "", str(p.get("group") or "")
        r = rigged(cid)

        def run(task):
            task.set_lines([_t("af.gal_building", group)])
            glb = AG.build_block(T.load_config(), r, group, log=lambda m: task.set_lines([str(m)]))
            return {"glb": str(glb), "group": group}
        if tasks is None or Task is None:
            return {"error": "no task queue"}
        t = tasks.submit(Task("char", _t("af.gal_task") + " · " + group, run, meta={"char": cid, "what": "anim_block", "group": group}))
        return {"ok": True, "task": t.summary()}

    @app.post("/api/animfix/save")
    async def animfix_save(req: Request):
        p = await req.json()
        src = src_of(p.get("id") or "", p.get("kind") or "fbx")
        return {"ok": True, "state": AF.save(src, p.get("clips") or {}, p.get("times") or {})}

    @app.post("/api/animfix/apply")
    async def animfix_apply(req: Request):
        import asyncio
        p = await req.json()
        src = src_of(p.get("id") or "", p.get("kind") or "fbx")
        AF.save(src, p.get("clips") or {}, p.get("times") or {})
        try:
            res = await asyncio.to_thread(AF.bake, src)
        except RuntimeError as e:
            return {"error": str(e)}
        return {"ok": True, **res}

    @app.post("/api/animfix/to_game")
    async def animfix_to_game(req: Request):
        import asyncio
        p = await req.json()
        src = src_of(p.get("id") or "", p.get("kind") or "fbx")
        try:
            res = await asyncio.to_thread(AF.to_game, src, str(p.get("target") or ""))
        except (ValueError, RuntimeError, OSError) as e:
            return {"error": str(e)}
        return {"ok": True, **res}

    @app.post("/api/animfix/revert")
    async def animfix_revert(req: Request):
        import asyncio
        p = await req.json()
        src = src_of(p.get("id") or "", p.get("kind") or "fbx")
        try:
            res = await asyncio.to_thread(AF.revert, src, str(p.get("clip") or ""))
        except RuntimeError as e:
            return {"error": str(e)}
        return {"ok": True, **res}
