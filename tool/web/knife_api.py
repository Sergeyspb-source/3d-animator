"""The knife in the web UI («Equipment → Workshop → Off a dressed model» → «Cut with the knife»): the page
tool/knife_editor.html served at /editor/knife, its requests (/api/knife/*) answered by tool/knife.py. The long ones
(rigging the dressed model, the exact cut, the fit, the check in motion) go into the task queue; the page polls the
task. mount(app, ...) is called by server.py once its own helpers exist."""
import json
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse

import i18n
import sf3d_tool as T
from i18n import t as _t

TOOL = Path(__file__).resolve().parent.parent
PAGE = TOOL / "knife_editor.html"


def _kn():
    import knife as KN
    return KN


def _labels():
    KN = _kn()
    return [[k, _t(f"knife.k_{k}"), sided] for k, (sided, _b) in KN.KINDS.items()]


def mount(app, tasks, Task, allowed, char):
    import sf3d_ui as UI
    from pages import inject

    def rigged_of(cid):
        if not cid:
            return None
        files = UI._char_files(char(cid)) or {}
        return Path(files["rigged"]) if files.get("rigged") else None

    def pieces_of(rigged):
        if not rigged:
            return []
        import wear_files as WF
        out = []
        for cat in WF.CATS:
            d = Path(rigged).parent / cat
            if d.is_dir():
                out += sorted(p.stem for p in d.glob("*.glb") if not p.name.endswith(".src.glb"))
        return out

    def rig_with_unirig(cfg, stem):
        """knife.prepare's rig(src, dst): the GUI's own UniRig rigging (VRAM gate, retries), as outfit.py's."""
        def rig(src, dst):
            log = []
            gen = UI.rig_core(src, dst, "dressed_" + T.slug(stem), cfg, UI.RIG_NAMINGS[list(UI.RIG_NAMINGS)[0]], 3, log,
                              lambda: ("\n".join(log), None, None))
            try:
                while True:
                    next(gen)
            except StopIteration as e:
                if not e.value:   # (UniRig's own reason in the task's error, not only «could not be rigged»)
                    tail = [x.strip() for x in log if x.strip()][-3:]
                    raise RuntimeError(_t("knife.rig_failed", " / ".join(tail) or "—")) from None
                return True
        return rig

    @app.get("/editor/knife")
    def knife_page(model: str, id: str = "", theme: str = "dark"):
        cfg = T.load_config()
        m = allowed(model)
        KN = _kn()
        w = KN.work_of(cfg, m)
        meta = w / "prep.json"
        if not meta.exists():
            raise HTTPException(409, "prepare the model first")
        p = json.loads(meta.read_text(encoding="utf-8"))
        joints = json.loads((w / "joints.json").read_text(encoding="utf-8"))
        rigged = rigged_of(id) if id else None
        state = json.loads((w / "state.json").read_text(encoding="utf-8")) if (w / "state.json").exists() else None
        cut = None
        seg = w / "cut" / "segment_preview.glb"
        if seg.exists() and (w / "cut" / "edges.json").exists():
            cut = {"preview": seg.as_posix(), "edges": json.loads((w / "cut" / "edges.json").read_text(encoding="utf-8")),
                   "stamp": int(seg.stat().st_mtime)}
        data = {"model": m.as_posix(), "preview": "/file=" + p["preview"] + f"?v={int(Path(p['preview']).stat().st_mtime)}",
                "joints": joints.get("joints") or [], "height": joints.get("height") or 1.0,
                "rigged": rigged.as_posix() if rigged else None, "char": id or None, "name": KN.slug(m.stem)[:24],
                "kinds": _labels(), "pieces": pieces_of(rigged), "state": state, "cut": cut}
        html = i18n.fill(PAGE.read_text(encoding="utf-8")).replace("/*KNIFE_DATA*/{}", json.dumps(data, ensure_ascii=False))
        return HTMLResponse(inject(html), headers={"Cache-Control": "no-store"})

    @app.post("/api/knife/prepare")
    async def knife_prepare(req: Request):
        p = await req.json()
        m = allowed(p.get("model") or "")
        KN = _kn()
        cfg = T.load_config()
        w = KN.work_of(cfg, m)
        # checked before any task: a model that is no standing figure (a prop, a pack of skulls) failed only after
        # minutes of UniRig, with «could not be rigged» (the user, 03.12)
        bad = KN.not_a_figure(m)
        if bad:
            raise HTTPException(400, _t("knife.not_figure", m.name, round(100 * bad[0] / max(bad[1], 1e-9))))
        twin = rigged_of(p.get("twin")) if p.get("twin") else None   # (the same character bare: the dressed model put onto it)
        if p.get("twin") and (twin is None or KN.twin_landmarks(twin) is None):
            raise HTTPException(400, _t("knife.twin_needs_marks"))
        if (w / "prep.json").exists():   # ready already (the same file, the same twin): no task
            meta = json.loads((w / "prep.json").read_text(encoding="utf-8"))
            if meta.get("stamp") == KN.prep_stamp(m, twin) and Path(meta.get("preview", "")).exists():
                return {"ok": True, "ready": True, "twin_report": meta.get("twin_report")}

        def run(task):
            task.set_lines([_t("knife.preparing")])
            res = KN.prepare(T.load_config(), m, rig_with_unirig(T.load_config(), m.stem),
                             log=lambda s: task.set_lines([_t("knife.twinning" if s == "twin" else "knife.rigging")]), twin=twin)
            return {"ready": True, "info": res.get("info"), "twin_report": res.get("twin_report")}
        t = tasks.submit(Task("equip", _t("knife.task_prepare") + " · " + m.stem, run, meta={"what": "knife_prep"}))
        return {"ok": True, "task": t.summary()}

    @app.post("/api/knife/state")
    async def knife_state(req: Request):
        p = await req.json()
        m = allowed(p.get("model") or "")
        w = _kn().work_of(T.load_config(), m)
        w.mkdir(parents=True, exist_ok=True)
        (w / "state.json").write_text(json.dumps(p.get("state") or {}, ensure_ascii=False), encoding="utf-8")
        return {"ok": True}

    @app.post("/api/knife/cut")
    async def knife_cut(req: Request):
        p = await req.json()
        p["model"] = str(allowed(p.get("model") or ""))

        def run(task):
            task.set_lines([_t("knife.cutting")])
            return _kn().cut(T.load_config(), p)
        t = tasks.submit(Task("equip", _t("knife.task_cut") + " · " + Path(p["model"]).stem, run, gpu=False, meta={"what": "knife_cut"}))
        return {"ok": True, "task": t.summary()}

    def piece_task(p, what):
        rigged = rigged_of(p.get("id"))
        if rigged is None:
            raise HTTPException(400, _t("knife.no_char"))
        p["model"] = str(allowed(p.get("model") or ""))
        return rigged

    @app.post("/api/knife/fit")
    async def knife_fit(req: Request):
        p = await req.json()
        rigged = piece_task(p, "fit")

        def run(task):
            task.set_lines([_t("knife.fitting")])
            res = _kn().fit(T.load_config(), p, rigged)
            rep = res.get("report") or {}
            mask = rep.get("mask") or {}
            res["log"] = _t("knife.fit_log", res["item"], ", ".join(f"{k.split('_')[-1]}: {v['tris']}" for k, v in rep.items() if k.startswith("Wear_")),
                            mask.get("hidden", 0), mask.get("moved", 0))
            return res
        t = tasks.submit(Task("equip", _t("knife.task_fit") + " · " + (p.get("item") or p.get("kind") or ""), run, gpu=False,
                              meta={"what": "knife_fit", "char": p.get("id")}))
        return {"ok": True, "task": t.summary()}

    @app.post("/api/knife/ready")
    async def knife_ready(req: Request):
        p = await req.json()
        rigged = piece_task(p, "ready")
        return _kn().save_ready(T.load_config(), p, rigged)

    @app.post("/api/knife/qa")
    async def knife_qa(req: Request):
        p = await req.json()
        rigged = rigged_of(p.get("id"))
        if rigged is None:
            raise HTTPException(400, _t("knife.no_char"))

        def run(task):
            task.set_lines([_t("knife.checking")])
            return _kn().qa(T.load_config(), rigged, p.get("item") or "", p.get("kind") or "")
        t = tasks.submit(Task("equip", _t("web.eq_qa") + " · " + (p.get("item") or ""), run, gpu=False,
                              meta={"what": "knife_qa", "char": p.get("id")}))
        return {"ok": True, "task": t.summary()}
