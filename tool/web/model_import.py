"""The models' files for the web UI's «category/name» pickers, and any GLB taken in as one of the app's models.

asset_paths(): each «category/name» the pickers list -> its GLB (for the thumbnails and the «where is it» line):
  "mat" - Models -> Materials: the models with a post-processing record in work (pp_params.json; the engines write it,
          tripo_import and import_glb below too), the GLB being the record's «final» (the draft or the export file);
  "export" - the export's finished models (Environment -> Destructibles): export_assets(), each id one file.

import_glb(): a GLB from anywhere made one of the app's models - never changed in place (Materials writes into the
model's own file): a copy goes to export/<category>/<name>/<name>.glb (the name from the file, made unique), with the
record work/imported/<category>/<name>/pp_params.json beside the engines' ones and the sidecar <name>.json the model
lists read (engine «import»). Models -> Materials, Check's and Release's lists then see it as any other model."""
from __future__ import annotations

import json
import shutil
import time
from collections import Counter
from pathlib import Path

import sf3d_tool as T


def _records():
    cfg = T.load_config()
    for p in sorted(Path(cfg["work_dir"]).rglob("pp_params.json")):
        try:
            d = json.loads(p.read_text(encoding="utf-8-sig"))
            yield p, d
        except (OSError, ValueError):
            continue


def _export_glbs() -> list[Path]:
    root = Path(T.load_config()["export_dir"])
    return sorted(p for p in root.rglob("*.glb") if not p.stem.endswith("_rigged"))


def export_assets() -> dict:
    """The export's finished models as ids -> their GLB: «category/name» (the folder above the file's folder and its
    name, as the lists always showed them) while that names one file only; when two files share it (boot_L of two
    armour sets, face_parts/eyes of several characters) the file's path under export without «.glb» - each id one
    file, still readable."""
    root = Path(T.load_config()["export_dir"])
    glbs = _export_glbs()
    short = lambda p: f"{p.parent.parent.name}/{p.stem}"   # noqa: E731
    n = Counter(short(p) for p in glbs)
    return {(short(p) if n[short(p)] == 1 else p.relative_to(root).with_suffix("").as_posix()): p.as_posix() for p in glbs}


def resolve(asset: str) -> Path | None:
    """An id of export_assets() back into its GLB - the path form, and the old «category/name» too (settings saved
    before the ids were made unique: the first file of that name)."""
    if not asset or "/" not in asset:
        return None
    root = Path(T.load_config()["export_dir"]).resolve()
    p = (root / f"{asset}.glb").resolve()
    if root in p.parents and p.is_file():
        return p
    got = export_assets().get(asset)
    if got:
        return Path(got)
    cat, _, nm = asset.partition("/")
    return next((g for g in _export_glbs() if g.parent.parent.name == cat and g.stem == nm), None)


def asset_paths() -> dict:
    cfg = T.load_config()
    mat, depth = {}, {}
    for p, d in _records():
        try:
            key = f"{d['category']}/{d['name']}"
        except (KeyError, TypeError):
            continue
        if key in depth and len(p.parts) >= depth[key]:   # (a name met twice: the record nearest work's top, as sf3d_ui._mat_records)
            continue
        depth[key] = len(p.parts)
        final, src = Path(d.get("final") or ""), Path(d.get("src") or "")
        glb = final if final.is_file() else src if src.is_file() and src.suffix.lower() == ".glb" else None
        mat[key] = glb.as_posix() if glb else ""
    return {"mat": mat, "export": export_assets(), "export_dir": Path(cfg["export_dir"]).as_posix(),
            "categories": [c for c in cfg["categories"] if c != "character"]}


def import_glb(path: str, category: str, name: str = "") -> dict:
    """-> {asset, glb, dir}: the copy made and its record (see the module's note)."""
    cfg = T.load_config()
    src = Path(path)
    if not src.is_file() or src.suffix.lower() != ".glb":
        raise ValueError("not a GLB")
    if category not in cfg["categories"] or category == "character":   # (a character has its own way in: Character -> Overview)
        raise ValueError(f"category {category!r}")
    base = T.slug(Path(name or src.name).stem)
    if base == "asset":
        base = "model"
    export, work = Path(cfg["export_dir"]) / category, Path(cfg["work_dir"]) / "imported" / category
    taken = set(asset_paths()["mat"])
    stem, n = base, 1
    while (export / stem).exists() or (work / stem).exists() or f"{category}/{stem}" in taken:
        n += 1
        stem = f"{base}_{n}"
    dst = export / stem / f"{stem}.glb"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    rec = work / stem
    rec.mkdir(parents=True, exist_ok=True)
    # the same record as the engines' (sf3d_ui.save_pp): src and final the copy - Materials reads and writes the copy
    (rec / "pp_params.json").write_text(json.dumps(dict(name=stem, category=category, src=str(dst), final=str(dst),
                                                        pp=dict(materials=None, category=category, imported=True)),
                                                   indent=2, ensure_ascii=False), encoding="utf-8")
    stats = dict(engine="import", origin="import", source=str(rec), category=category, imported_from=Path(name or src.name).name,
                 imported_at=time.strftime("%Y-%m-%d %H:%M"))
    (dst.parent / f"{stem}.json").write_text(json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"asset": f"{category}/{stem}", "glb": dst.as_posix(), "dir": dst.parent.as_posix()}
