"""«Character → Shape» in the web UI: the markup editor (tool/landmark_editor.html) opened with mode=shape on the
built character - brushes on the skin at rest, the bones' lengths, the mesh tool - and its requests:

    GET  /editor/shape?id=            the page
    GET  /api/char/shape/state?id=    the bones' lengths kept, the skin's shift from as built (for «before / after»)
    POST /api/char/shape/save         {id, changes?, bones?, reset?} -> face_edits.shape_save (the layer __shape and
                                      «bones» in <stem>_face_edits.json, the model made anew from <rigged>.noedit.glb,
                                      the pieces' masks moved with the skin, the pieces over what changed named)
    POST /api/char/edit_now           the editor's light requests (face_edit, tex_edit, mesh_edit) answered at once,
                                      without the shell's hidden field (the mesh tool «Удалить лишнее» saves through it)

Quick numpy work (a second or two): run in a worker thread, not in the GPU task queue; refused while a task of the
queue works on the same character (a skeleton being built writes the same file).
mount(app, tasks, allowed, char) is called by server.py once its own helpers exist."""
import asyncio
import json
from pathlib import Path

from fastapi import HTTPException, Request

from i18n import t as _t


def mount(app, tasks, allowed, char):
    import face_edits as FE
    import landmarks as LM
    import sf3d_tool as T
    import sf3d_ui as UI
    from pages import inject
    from fastapi.responses import HTMLResponse

    def rigged_of(cid: str) -> Path:
        v = char(cid)
        r = (UI._char_files(v) or {}).get("rigged")
        if not r or not LM.is_rig(r):
            raise HTTPException(409, _t("web.shape_no_rig"))
        return Path(allowed(str(r)))

    def busy(cid: str) -> bool:
        return any((x.get("meta") or {}).get("char") == cid and x.get("status") in ("queued", "running") for x in tasks.list())

    @app.get("/editor/shape")
    def editor_shape(id: str):
        try:
            rigged = rigged_of(id)
            page = LM.editor_page(rigged, LM.rig_state(rigged), rigged, mode="shape", target=LM.TARGET_ID + "_shape")
            return HTMLResponse(inject(page), headers={"Cache-Control": "no-store"})
        except HTTPException as e:
            return HTMLResponse(f"<!doctype html><meta charset=utf-8><body style='background:#1d2126;color:#dde1e5;"
                                f"font:14px system-ui;display:grid;place-items:center;height:100vh;margin:0'>{e.detail}</body>")

    @app.get("/api/char/shape/state")
    async def shape_state(id: str):
        rigged = rigged_of(id)
        return await asyncio.to_thread(FE.shape_state, rigged)

    @app.post("/api/char/shape/save")
    async def shape_save(req: Request):
        p = await req.json()
        cid = p.get("id") or ""
        rigged = rigged_of(cid)
        if busy(cid):
            return {"ok": False, "log": _t("web.shape_busy")}
        try:
            res = await asyncio.to_thread(FE.shape_save, rigged, p.get("changes"), p.get("bones"), bool(p.get("reset")))
        except Exception as e:  # noqa: BLE001 — the editor shows the reason
            return {"ok": False, "log": _t("lm.error", e)}
        return {"ok": True, "log": log_of(res, bool(p.get("reset"))), "v": int(rigged.stat().st_mtime),
                "near": (res.get("masks") or {}).get("near") or [], "bones": res.get("bones_kept") or []}

    @app.post("/api/char/edit_now")
    async def edit_now(req: Request):
        text = (await req.body()).decode("utf-8")
        try:
            r = json.loads(text)
        except ValueError:
            raise HTTPException(400, "bad request")
        if r.get("action") not in ("face_edit", "tex_edit", "mesh_edit"):
            raise HTTPException(400, "not a light request")
        rigged = allowed(r.get("rigged") or "")
        await asyncio.to_thread(LM.wear, T.load_config(), text)
        item = r.get("item") or "item"
        st = LM.WF.status(T.load_config(), rigged, "_wear_" + item)
        try:
            return json.loads(Path(st).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"ok": False, "log": _t("lm.error", st)}

    def log_of(res: dict, reset: bool) -> str:
        m, b = res.get("masks") or {}, res.get("bones") or {}
        parts = [_t("web.shape_reset_done") if reset else _t("web.shape_saved", res.get("shape_points", 0), len(res.get("bones_kept") or []))]
        if res.get("missed"):
            parts.append(_t("lm.face_edits_missed", res["missed"]))
        if b.get("missed"):
            parts.append(_t("web.shape_bones_missed", ", ".join(str(x) for x in b["missed"])))
        if m.get("error"):
            parts.append(_t("web.shape_masks_failed", m["error"]))
        elif m.get("entries"):
            parts.append(_t("web.shape_masks", m["entries"], m["masks"]))
        wear = [x for x in m.get("near") or [] if not x.startswith("weapons/")]
        held = [x.split("/", 1)[1] for x in m.get("near") or [] if x.startswith("weapons/")]
        if wear:   # pieces fitted to the old shape: fit them again; weapons only sit in the hand: look at the grip
            parts.append(_t("web.shape_refit", ", ".join(wear)))
        if held:
            parts.append(_t("web.shape_grip", ", ".join(held)))
        return " ".join(parts)
