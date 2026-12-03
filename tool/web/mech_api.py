"""Mechanisms and robots in the web UI (tool/mech_rig.py, mech_units.py, mech_templates.py):

«Механический» - a mode of the skeleton step (characters and creatures): the current object's skeleton made a
mechanical rig (rigid plates, joints cut on the grooves with a ball / hinge / sleeve, or a narrow band), its clips put
on the new body, the stretched triangles counted before and after.
«Механизмы» - the units' generator (Models section): class, seed, preview (the unit's GLB with its clip, played in the
page), «В модель» (units onto the chosen bones of a mechanical model: their motion baked into every clip), export (a
unit as a tech prop of its own).

    GET  /api/mech/classes                 the units' classes (labels, which span two bones) and joint pieces
    POST /api/mech/unit      {cls, seed, params}           -> task «mech»: work/mech/units/<cls>_<seed>.glb
    GET  /api/mech/unit?cls=&seed=         a preview made before: {glb, info} or {}
    POST /api/mech/unit_export {cls, seed, params, name}   -> export/prop/<name>/<name>.glb (+ .json)
    GET  /api/mech/state?id=               the object's mechanical files, kind, bones, report, previews
    POST /api/mech/rig       {id, joints?, taper?}         -> task: mech_rig.mechanize
    POST /api/mech/attach    {id, units: [...]}            -> task: the units onto <stem>_mech(_anim|_clips).glb
    GET  /api/mech/targets                 the mechanical models a unit can go onto
mount(app, tasks, Task, _allowed, _char) is called by server.py."""
import json
import shutil
from pathlib import Path

from fastapi import HTTPException, Request

import sf3d_tool as T
import sf3d_ui as UI
from i18n import t as _t


def _MU():
    import mech_units as MU
    return MU


def _MR():
    import mech_rig as MR
    return MR


def _cfg():
    return T.load_config()


def _units_dir() -> Path:
    return Path(_cfg()["work_dir"]) / "mech" / "units"


def classes() -> dict:
    MU = _MU()
    out = []
    for c in list(MU.UNITS) + list(MU.JOINTS):
        u = MU.make(c, 1)
        out.append({"id": c, "label": _t(f"mech.u_{c}"), "about": _t(f"mech.about_{c}"), "span": c in MU.SPAN,
                    "joint": c in MU.JOINTS, "params": u.params, "clips": list(u.clips), "kind": u.info.get("kind")})
    return {"classes": out}


def unit_paths(cls: str, seed: int) -> Path:
    return _units_dir() / f"{cls}_{int(seed)}.glb"


def unit_state(cls: str, seed: int) -> dict:
    g = unit_paths(cls, seed)
    if not g.exists() or not Path(str(g) + ".json").exists():
        return {}
    return {"glb": g.as_posix(), "info": json.loads(Path(str(g) + ".json").read_text(encoding="utf-8"))}


def unit_task(cls: str, seed: int, params: dict):
    def run(task):
        task.set_lines([_t("mech.unit_making", _t(f"mech.u_{cls}"), seed)])
        r = _MR().units_preview(_cfg(), cls, seed, params or {}, _units_dir())
        task.set_lines([_t("mech.unit_made", Path(r["glb"]).name, r["info"]["faces"], ", ".join(r["info"]["clips"]))])
        return {"glb": Path(r["glb"]).as_posix(), "info": r["info"]}
    return run


def unit_export(cls: str, seed: int, params: dict, name: str) -> dict:
    g = unit_paths(cls, seed)
    if not g.exists():
        raise ValueError(_t("mech.unit_first"))
    name = T.slug(name or f"{cls}_{seed}")
    d = Path(_cfg()["export_dir"]) / "prop" / name
    d.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(g, d / f"{name}.glb")
    info = json.loads(Path(str(g) + ".json").read_text(encoding="utf-8"))
    (d / f"{name}.json").write_text(json.dumps({"engine": "mech_units", "mech": info, "source": str(g)}, indent=1), encoding="utf-8")
    return {"ok": True, "glb": (d / f"{name}.glb").as_posix()}


def _files(value: str) -> dict:
    f = UI._char_files(value)
    if not f or not f.get("rigged"):
        raise ValueError(_t("mech.need_rig"))
    return f


def state(value: str) -> dict:
    f = _files(value)
    MR = _MR()
    p = MR.paths(f["rigged"])
    rep = {}
    if p["report"].exists():
        try:
            rep = json.loads(p["report"].read_text(encoding="utf-8"))
        except ValueError:
            rep = {}
    try:
        kind = MR.kind_of(f["rigged"])
    except Exception:  # noqa: BLE001
        kind = "other"
    import landmarks as LM
    j = LM._glb_json(Path(f["rigged"]))
    joints = set()
    for s in j.get("skins", []):
        joints |= set(s.get("joints", []))
    bones = [j["nodes"][i].get("name", "") for i in sorted(joints)]
    have = lambda x: x.as_posix() if x.exists() else None   # noqa: E731
    units = p["units"]
    return {"id": value, "kind": kind, "rigged": Path(f["rigged"]).as_posix(), "bones": bones,
            "clips": have(p["clips"]), "mech": have(p["mech"]), "mech_clips": have(p["mech_clips"]),
            "units_glb": have(units), "units": (json.loads(Path(str(units) + ".json").read_text(encoding="utf-8")).get("units", [])
                                                if units.exists() and Path(str(units) + ".json").exists() else []),
            "report": rep}


def rig_task(value: str, joints: dict, taper: float):
    f = _files(value)

    def run(task):
        lines = []

        def log(s):
            lines.append(s)
            task.set_lines(lines)
        rep = _MR().mechanize(_cfg(), f["rigged"], joints=joints or None, log=log, taper=taper)
        b, a = rep.get("before") or {}, rep.get("after") or {}
        if b and a:
            log(_t("mech.rig_counts", b.get("stretched_any", 0), a.get("stretched_any", 0), b.get("bent_any", 0), a.get("bent_any", 0)))
        r = rep.get("rig", {})
        log(_t("mech.rig_done", r.get("splits", 0), r.get("bands", 0), r.get("pieces", 0)))
        return state(value)
    return run


def attach_task(value: str, units: list):
    f = _files(value)
    MR = _MR()
    p = MR.paths(f["rigged"])
    src = p["mech_clips"] if p["mech_clips"].exists() else p["mech"]
    if not src.exists():
        raise ValueError(_t("mech.need_mech"))

    def run(task):
        task.set_lines([_t("mech.attach_running", len(units), src.name)])
        rep = MR.attach(_cfg(), src, units, p["units"], work=Path(_cfg()["work_dir"]) / "mech" / p["stem"] / "attach")
        task.set_lines([_t("mech.attach_done", rep.get("units", 0) if isinstance(rep, dict) else len(units),
                           rep.get("clips", 0) if isinstance(rep, dict) else 0, p["units"].name)])
        return state(value)
    return run


def targets() -> list:
    """the characters and creatures with a mechanical model"""
    out = []
    cfg = _cfg()
    root = Path(cfg["export_dir"]) / "character"   # (characters and creatures alike: «character/<name>»)
    if root.is_dir():
        for d in sorted(root.iterdir()):
            for m in d.glob("*_mech.glb"):
                try:
                    kind = json.loads(Path(str(m) + ".json").read_text(encoding="utf-8")).get("summary", {}).get("kind", "")
                except (OSError, ValueError):
                    kind = ""
                try:
                    kind = json.loads(m.with_name(m.stem + ".json").read_text(encoding="utf-8")).get("kind", kind)
                except (OSError, ValueError):
                    pass
                out.append({"id": f"character/{d.name}", "dir": d.as_posix(), "mech": m.as_posix(),
                            "label": d.name + (f" · {_t('mech.kind_' + kind)}" if kind else "")})
    return out


def mount(app, tasks, Task, _allowed, _char):
    @app.get("/api/mech/classes")
    def mech_classes():
        return classes()

    @app.get("/api/mech/unit")
    def mech_unit_get(cls: str, seed: int = 1):
        return unit_state(cls, seed)

    @app.post("/api/mech/unit")
    async def mech_unit(req: Request):
        p = await req.json()
        cls, seed = p.get("cls") or "", int(p.get("seed") or 1)
        if cls not in _MU().ALL:
            raise HTTPException(400, f"no class {cls}")
        t = tasks.submit(Task("mech", _t("mech.task_unit") + " · " + _t(f"mech.u_{cls}") + f" #{seed}",
                              unit_task(cls, seed, p.get("params") or {}), meta={"job": "unit", "cls": cls, "seed": seed}))
        return {"ok": True, "task": t.summary()}

    @app.post("/api/mech/unit_export")
    async def mech_unit_export(req: Request):
        p = await req.json()
        try:
            return unit_export(p.get("cls") or "", int(p.get("seed") or 1), p.get("params") or {}, p.get("name") or "")
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/mech/state")
    def mech_state(id: str):
        try:
            return state(_char(id))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/mech/rig")
    async def mech_rig(req: Request):
        p = await req.json()
        v = _char(p.get("id") or "")
        try:
            fn = rig_task(v, p.get("joints") or {}, float(p.get("taper", 1.0)))
        except ValueError as e:
            raise HTTPException(400, str(e))
        t = tasks.submit(Task("mech", _t("mech.task_rig") + " · " + v.split("/", 1)[-1], fn, meta={"job": "rig", "char": v}))
        return {"ok": True, "task": t.summary()}

    @app.post("/api/mech/attach")
    async def mech_attach(req: Request):
        p = await req.json()
        v = _char(p.get("id") or "")
        try:
            fn = attach_task(v, p.get("units") or [])
        except ValueError as e:
            raise HTTPException(400, str(e))
        t = tasks.submit(Task("mech", _t("mech.task_attach") + " · " + v.split("/", 1)[-1], fn, meta={"job": "attach", "char": v}))
        return {"ok": True, "task": t.summary()}

    @app.get("/api/mech/targets")
    def mech_targets():
        return {"list": targets()}
