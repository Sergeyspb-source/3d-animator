"""«Environment → Caves» in the web UI: the plan editor's data and the build task (tool/cave.py).

    GET  /api/caves/options   the rock surfaces, the two sample plans, the caves built so far (plan, GLB, shots)
    POST /api/caves/random    {settings} -> a plan made by chance (cave.random_plan), shown in the editor to adjust
    POST /api/caves/random_city  {settings} -> an underground town by chance (floors, halls, streets, ramps, shafts)
    POST /api/caves/build     {plan} -> a task «env» / job «cave»: field -> Blender -> sidecar -> Godot scene + shots
mount(app, tasks, Task) is called by server.py once its own helpers exist."""
import json
from pathlib import Path

from fastapi import HTTPException, Request

import sf3d_tool as T
from i18n import t as _t

ROCKY = ("rock", "stone", "cave", "cliff", "dungeon_wall", "dungeon_block")


def _cv():
    import cave as CV
    return CV


def _caves_dir() -> Path:
    return Path(T.load_config()["export_dir"]) / "cave"


def built() -> list:
    out = []
    d = _caves_dir()
    if not d.is_dir():
        return out
    for side in sorted(d.glob("*/*.cave.json"), key=lambda f: f.stat().st_mtime, reverse=True):
        try:
            s = json.loads(side.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        folder = side.parent
        glb = folder / s.get("glb", "")
        shots = sorted(str(x.as_posix()) for x in (folder / "shots").glob("*.png")) if (folder / "shots").is_dir() else []
        prev = folder / "preview.png"
        side_ = folder / "preview_side.png"
        out.append({"name": s.get("name") or folder.name, "plan": s.get("plan"), "glb": glb.as_posix() if glb.exists() else None,
                    "preview": prev.as_posix() if prev.exists() else None,
                    "preview_side": side_.as_posix() if side_.exists() else None, "shots": shots, "walk": s.get("walk"),
                    "made": s.get("made"), "tris": s.get("tris"), "kind": (s.get("entrance") or {}).get("kind"),
                    "folder": folder.as_posix(), "when": int(side.stat().st_mtime)})
    return out


def options() -> dict:
    import sf3d_ui as UI
    mats = UI._mat_folders()
    rock = [m for m in mats if any(k in m.lower() for k in ROCKY)]
    return {"materials": rock + [m for m in mats if m not in rock], "rocky": rock, "samples": _cv().SAMPLES,
            "random": _cv().RANDOM, "city": _cv().CITY, "caves": built()}


def build_task(plan: dict):
    def run(task):
        lines = []

        def log(s):
            lines.append(str(s))
            task.set_lines(lines)
        CV = _cv()
        side = CV.build(plan, T.load_config(), log=log)
        folder = _caves_dir() / side["name"]
        pics = ([{"path": (folder / "preview.png").as_posix(), "caption": _t("web.cave_preview_cap")}]
                if (folder / "preview.png").exists() else [])
        if (folder / "preview_side.png").exists():
            pics.append({"path": (folder / "preview_side.png").as_posix(), "caption": _t("web.cave_side_cap")})
        pics += [{"path": Path(s).as_posix(), "caption": Path(s).stem.split("_", 1)[-1].replace("_", " ")} for s in side.get("shots") or []]
        return {"model": (folder / side["glb"]).as_posix(), "pics": pics, "walk": side.get("walk"), "name": side["name"],
                "folder": folder.as_posix(), "tris": side.get("tris")}
    return run


def mount(app, tasks, Task):
    @app.get("/api/caves/options")
    def caves_options():
        return options()

    @app.post("/api/caves/random")
    async def caves_random(req: Request):
        p = await req.json()
        try:
            return {"plan": _cv().random_plan(p)}
        except (ValueError, KeyError, TypeError) as e:
            raise HTTPException(400, str(e))

    @app.post("/api/caves/random_city")
    async def caves_random_city(req: Request):
        p = await req.json()
        try:
            return {"plan": _cv().random_city(p)}
        except (ValueError, KeyError, TypeError) as e:
            raise HTTPException(400, str(e))

    @app.post("/api/caves/build")
    async def caves_build(req: Request):
        p = await req.json()
        plan = p.get("plan") or {}
        try:
            name = _cv().normalize(plan)["name"]          # (only checked here: build() normalizes it itself)
        except (ValueError, KeyError, TypeError) as e:
            raise HTTPException(400, str(e))
        t = tasks.submit(Task("env", _t("web.task_cave") + " · " + name, build_task(plan), meta={"job": "cave", "name": name}))
        return {"ok": True, "task": t.summary()}
