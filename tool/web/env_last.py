"""The last thing an Environment step made, for its stage before (and between) runs: what is already in export is shown
instead of an empty stage that reads like a stub. last(what) -> {name, when, dir, model, pics: [{path, caption}]} or {}:
  kit   - the dungeon kit (export/modkit/dungeon_kit: kit.glb, preview.png, shots/*.png - the scene's renders);
  surface - the newest seamless material (export/materials/<name>/: the preview and its maps);
  fx    - the newest flipbooks and sprites (export/fx/sf3d_fx/*.png);
  destr - the newest destructible (export/destructible/sf3d_destructibles/<name>/: its GLB and the break's shots);
  veg   - the newest plant (export/vegetation/<name>/<name>.glb)."""
from __future__ import annotations

import time
from pathlib import Path

import sf3d_tool as T

MAPS = ("preview", "albedo", "normal", "roughness", "height", "ao")


def _when(p: Path) -> str:
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(p.stat().st_mtime))


def _newest(d: Path) -> float:
    try:
        return max((x.stat().st_mtime for x in d.rglob("*") if x.is_file()), default=d.stat().st_mtime)
    except OSError:
        return 0.0


def _pic(p: Path, caption: str = "") -> dict:
    return {"path": p.as_posix(), "caption": caption or p.stem}


def last(what: str) -> dict:
    export = Path(T.load_config()["export_dir"])
    if what == "kit":
        d = export / "modkit" / "dungeon_kit"
        glb = d / "kit.glb"
        if not glb.is_file():
            return {}
        pics = ([_pic(d / "preview.png")] if (d / "preview.png").is_file() else []) + \
            [_pic(p) for p in sorted((d / "shots").glob("*.png"))]
        return {"name": d.name, "when": _when(glb), "dir": d.as_posix(), "model": glb.as_posix(), "pics": pics}
    if what == "surface":
        dirs = [x for x in (export / "materials").glob("*") if x.is_dir() and any(x.glob("*_albedo.png"))]
        if not dirs:
            return {}
        d = max(dirs, key=_newest)
        pics = [_pic(p, f"{d.name}: {k}") for k in MAPS for p in [d / f"{d.name}_{k}.png"] if p.is_file()]
        return {"name": d.name, "when": _when(next(iter(d.glob("*_albedo.png")))), "dir": d.as_posix(), "model": None, "pics": pics}
    if what == "fx":
        d = export / "fx" / "sf3d_fx"
        files = sorted(d.glob("*.png"), key=lambda p: p.stat().st_mtime, reverse=True)[:8] if d.is_dir() else []
        if not files:
            return {}
        return {"name": files[0].stem, "when": _when(files[0]), "dir": d.as_posix(), "model": None, "pics": [_pic(p) for p in files]}
    if what == "veg":
        root = export / "vegetation"
        glbs = [x for x in root.rglob("*.glb") if not x.stem.endswith("_rigged")] if root.is_dir() else []
        if not glbs:
            return {}
        glb = max(glbs, key=lambda x: x.stat().st_mtime)
        pics = [_pic(x) for x in sorted(glb.parent.glob("*.png")) if x.stem.endswith(("_icon", "_preview"))][:4]
        return {"name": glb.stem, "when": _when(glb), "dir": glb.parent.as_posix(), "model": glb.as_posix(), "pics": pics}
    if what == "destr":
        root = export / "destructible" / "sf3d_destructibles"
        dirs = [x for x in root.glob("*") if x.is_dir() and any(x.glob("*.glb"))] if root.is_dir() else []
        if not dirs:
            return {}
        d = max(dirs, key=_newest)
        glb = next(iter(sorted(d.glob("*_destructible.glb"))), None) or next(iter(sorted(d.glob("*.glb"))))
        return {"name": d.name, "when": _when(glb), "dir": d.as_posix(), "model": glb.as_posix(),
                "pics": [_pic(p) for p in sorted((d / "shots").glob("*.png"))]}
    return {}
