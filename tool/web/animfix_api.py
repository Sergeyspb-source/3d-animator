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


def mount(app, allowed, char):
    import anim_fix as AF
    import anims as AN
    from pages import inject

    def src_of(cid: str, kind: str) -> Path:
        v = char(cid)
        p = AN._files(v).get("anim" if kind == "anim" else "fbx")
        if not p:
            raise HTTPException(404, _t("cc.none"))
        return Path(allowed(str(p)))

    def page(cid: str, kind: str, clip: str) -> str:
        src = src_of(cid, kind)
        st = AF.state(src)
        data = {"id": cid, "kind": "anim" if kind == "anim" else "fbx", "glb": "/file=" + src.as_posix(), "clip": clip,
                "clips": AF.glb_clips(src), "fix": {n: e["layers"] for n, e in st.items()},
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
