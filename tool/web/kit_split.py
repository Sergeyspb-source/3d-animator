"""Models -> Take a kit apart: one GLB holding several separate objects (a Tripo «kit sheet»: a table, mugs and bread
laid out apart; ten relics) split into a model per object.

1) split_task(src, min_verts, joins): tool/blender_split_kit.py in Blender, through the machine-wide heavy lane
   (tool/blender_queue.py), into the kit's work folder work/kit_split/<name>_<hash>/ - part_NN.glb, overview.png
   (numbered), kit.json; nothing is written beside the source yet. joins: [[«part_03», «part_01»], ...] the page's
   «Join with...» (the same run's names);
2) state(src): that split as the page shows it - the parts saved from this kit before (saved_parts: the parts folder
   and its kit_parts.json; the list of kits marks them too), the parts, their sizes, the names to suggest (the item's prompt.txt
   «Kit parts: a; b; c», the order the parts come in: left to right; without it the kit's own name and the part's
   number - crystal cluster 3d model.glb: crystal_cluster_00, base_name), the folder they will go to;
3) save(src, parts, own_tex, to_export, category): the parts kept, under their names, to <the source's folder>/<the
   kit's file name>/<name>.glb (an uploaded file's: the work folder's parts/; a kit saved to <folder>/parts/ before keeps
   it) or the folder the user chose for this kit (set_out: the
   page's «Другая папка…», Windows' own dialog); own_tex - each part's own small texture cut out of the
   kit's whole atlas (glb_own_atlas: a spoon was 4 MB of a 2048 atlas); to_export - each also one of the app's models,
   export/<category>/<name>/ (web/model_import.import_glb: Materials, Release see it).

models_dir(): where the user keeps the generated models (G:/Models) - SF3D_MODELS_DIR, else config «models_dir», else
G:/Models when it is there; never on the test bench (export redirected) unless SF3D_MODELS_DIR says so."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import sf3d_tool as T
from tasks import NO_WINDOW

ROOT = Path(__file__).resolve().parent.parent   # tool/
PROPS = ("prop", "item", "armor", "building", "vegetation")


def models_dir() -> Path | None:
    env = os.environ.get("SF3D_MODELS_DIR")
    if env:
        return Path(env)
    if os.environ.get("SF3D_EXPORT_DIR"):   # (the test bench: the user's own folders are never listed there)
        return None
    cfg = T.load_config()
    for p in (cfg.get("models_dir"), "G:/Models"):
        if p and Path(p).is_dir():
            return Path(p)
    return None


def sources() -> list[dict]:
    """The GLBs to take apart: the models folder's (not the parts made of them) and the export's props and items."""
    out = []
    md = models_dir()
    if md and md.is_dir():
        for p in sorted(md.rglob("*.glb")):
            if not any(_parts_dir(d) for d in p.parents if md in d.parents):
                out.append({"path": p.as_posix(), "label": p.relative_to(md).as_posix(), "group": "models",
                            "saved": len(saved_parts(p))})
    import model_import as MI
    for k, v in MI.export_assets().items():
        if k.split("/", 1)[0] in PROPS:
            out.append({"path": v, "label": k, "group": "export", "saved": len(saved_parts(Path(v)))})
    return out


MANIFEST = "kit_parts.json"   # (in a parts folder: {a kit's file name: [the names of the parts saved from it]})


def _parts_dir(d: Path) -> bool:
    """a folder of parts taken out of kits, not of kits: its list, the old name parts/, or a kit's name beside it"""
    return (d / MANIFEST).is_file() or d.name == "parts" or (d.parent / f"{d.name}.glb").is_file()


def saved_parts(src: Path) -> list[str]:
    """the parts this kit was taken apart into already (its parts folder's GLBs): those the folder's list gives it -
    two kits in one folder share it -, else every GLB there no other kit on the list owns (parts saved before the list)"""
    d = out_dir(src)
    if not d.is_dir():
        return []
    have = {p.stem for p in d.glob("*.glb") if not re.fullmatch(r"part_\d+", p.stem)}   # (not the parts cut, unsaved)
    if not have:
        return []
    mf = {}
    if (d / MANIFEST).is_file():
        try:
            mf = json.loads((d / MANIFEST).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            mf = {}
    if src.name in mf:
        return [n for n in mf[src.name] if n in have]
    others = {n for k, v in mf.items() for n in v}
    return sorted(have - others)


def _work(src: Path) -> Path:
    h = hashlib.sha1(str(src.resolve()).lower().encode()).hexdigest()[:8]
    return Path(T.load_config()["work_dir"]) / "kit_split" / f"{T.slug(src.stem)[:40]}_{h}"


def _uploaded(src: Path) -> bool:
    return (Path(T.load_config()["work_dir"]) / "web_uploads").resolve() in src.resolve().parents


def default_out(src: Path) -> Path:
    """Where the parts go by default: beside the source, a folder named as the kit's file (chainmail armor 3d model.glb
    -> chainmail armor 3d model/): one parts/ for every kit of a folder mixed their parts, chainmail_armor_00 beside
    knight_armor_00, and the cut ones part_00 of two kits overwrote each other (the user, 2026-12-10: «назвать папку
    именем той модели которую разобрали»). A kit saved before keeps the folder whose list names it (parts/, or the
    same folder renamed by hand: parts -> armor9). An uploaded file's folder is not known (the browser sends the file
    alone): into its work folder."""
    if _uploaded(src):
        return _work(src) / "parts"
    own = src.parent / (src.stem.strip(" .") or "parts")
    if (own / MANIFEST).is_file():
        return own
    for m in sorted(src.parent.glob(f"*/{MANIFEST}")):
        try:
            if src.name in json.loads(m.read_text(encoding="utf-8")):
                return m.parent
        except (OSError, ValueError):
            continue
    return own


def out_dir(src: Path) -> Path:
    """Where this kit's parts go: the folder the user chose for it (the work folder's out.txt), else beside it."""
    f = _work(src) / "out.txt"
    if f.is_file():
        t = f.read_text(encoding="utf-8").strip()
        if t:
            return Path(t)
    return default_out(src)


def set_out(src: Path, out: str | None):
    """the folder for this kit's parts (None: beside it again); the parts cut and not saved yet go there with it"""
    old = out_dir(Path(src))
    f = _work(Path(src)) / "out.txt"
    if out:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(str(out), encoding="utf-8")
    else:
        f.unlink(missing_ok=True)
    new = out_dir(Path(src))
    if new.resolve() != old.resolve():
        _move_parts(old, new)


# The parts cut and not saved yet (part_<n>.glb) lie where they are saved to - beside the kit (its own folder), not in the
# work folder: «Сохранить» renames the ones kept and deletes the rest, so no copy of the whole kit stays in work (the
# user, 2026-12-09: «он целиком дублирует расклад модели в work? … рабочие части так же в папке исходной модели»).
# The work folder keeps only the split's list (kit.json), its picture and the chosen folder.
def _move_parts(src_dir: Path, dst_dir: Path):
    dst_dir.mkdir(parents=True, exist_ok=True)
    for f in dst_dir.glob("part_*.glb"):
        f.unlink(missing_ok=True)
    for f in Path(src_dir).glob("part_*.glb"):
        shutil.move(str(f), str(dst_dir / f.name))


def _part_glb(src: Path, name: str) -> Path:
    """a cut part's file: beside the kit (now), else in the work folder (a split made before)"""
    f = out_dir(src) / f"{name}.glb"
    return f if f.is_file() else _work(src) / f"{name}.glb"


def _old_cut(src: Path, kit: Path):
    """the parts cut, not saved, while every kit's went to the folder's parts/: into the kit's own folder - only when
    they are this kit's last split (written just before its kit.json: Blender's export, then the list) and its folder
    has none yet"""
    old, new = src.parent / "parts", out_dir(src)
    if old.resolve() == new.resolve() or any(new.glob("part_*.glb")) or not old.is_dir():
        return
    cut = list(old.glob("part_*.glb"))
    t = kit.stat().st_mtime
    if cut and all(t - 20 < f.stat().st_mtime <= t + 1 for f in cut) and not (_work(src) / "part_00.glb").is_file():
        _move_parts(old, new)
        if not any(old.iterdir()):
            old.rmdir()   # (an empty parts/ left behind)


def kit_names(src: Path) -> list[str]:
    """The names the kit was asked for (prompt.txt beside it: the last «Kit parts: a; b; c»), as file names."""
    p = src.parent / "prompt.txt"
    if not p.is_file():
        return []
    lines = [x for x in p.read_text(encoding="utf-8", errors="replace").splitlines() if x.lower().startswith("kit parts:")]
    if not lines:
        return []
    out = []
    for x in lines[-1].split(":", 1)[1].split(";"):
        x = re.sub(r"\([^)]*\)", "", x).strip()
        if x:
            words = T.slug(x).split("_")
            name = ""
            for w in words:   # (whole words, at most ~32 letters: «wooden_tankard_of_ale_with»)
                if len(name) + len(w) + 1 > 32 and name:
                    break
                name = f"{name}_{w}" if name else w
            out.append(name)
    return out


FILLER = {"3d", "model", "models", "kit", "set", "sheet", "mesh", "textured", "glb", "final", "variant", "variants",
          "pbr", "lowpoly", "low", "poly", "highpoly", "high", "obj", "tripo", "export", "new", "copy", "asset"}


def base_name(src: Path) -> str:
    """the kit's own name for its parts (crystal cluster 3d model.glb -> crystal_cluster): the file's name without the
    words every generated file carries, its folder's when nothing is left (not an upload's: a random name)"""
    for text in (src.stem, "" if "web_uploads" in src.parts else src.parent.name):
        words = [w for w in T.slug(text).split("_") if w and w not in FILLER and not re.fullmatch(r"v?\d+", w)]
        if words:
            return "_".join(words)[:40].strip("_")
    return "part"


def state(src: str) -> dict:
    s = Path(src)
    w = _work(s)
    kit = w / "kit.json"
    names = kit_names(s)
    base = {"src": s.as_posix(), "out": out_dir(s).as_posix(), "out_default": default_out(s).as_posix(),
            "uploaded": _uploaded(s), "names": names, "parts": [], "overview": None, "saved": saved_parts(s)}
    if not kit.is_file():
        return base
    _old_cut(s, kit)
    try:
        d = json.loads(kit.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return base
    parts = []
    own = base_name(s)
    for it in d.get("items", []):
        glb = _part_glb(s, it["name"])
        i = int(it["name"].rsplit("_", 1)[-1]) if it["name"].rsplit("_", 1)[-1].isdigit() else -1   # (by its number:
        if glb.is_file():                                                                            # a join leaves a gap)
            parts.append({"part": it["name"], "glb": glb.as_posix(), "verts": it.get("verts"), "size": it.get("size"),
                          "kb": round(glb.stat().st_size / 1024), "apart": it.get("apart", 0),
                          "name": names[i] if 0 <= i < len(names) else f"{own}_{it['name'].rsplit('_', 1)[-1]}"})
    ov = w / "overview.png"
    return {**base, "parts": parts, "overview": ov.as_posix() if ov.is_file() else None, "work": w.as_posix(),
            "min_verts": d.get("min_verts"), "joins": d.get("joins") or [], "apart": d.get("apart") or []}


def split_task(src: str, min_verts: int = 40, joins=(), apart=()):
    s = Path(src)

    def run(task):
        if not s.is_file():
            raise ValueError(f"no file: {s}")
        w = _work(s)
        for old in list(w.glob("part_*.glb")) + [w / "overview.png", w / "kit.json"]:
            old.unlink(missing_ok=True)
        w.mkdir(parents=True, exist_ok=True)
        args = [str(s), str(w), f"min_verts={int(min_verts)}"]
        j = ",".join(f"{a}:{b}" for a, b in joins or [] if a and b)
        if j:
            args.append(f"join={j}")
        ap = ",".join(x for x in apart or [] if x)
        if ap:   # (the page's «Take apart»: an item's pieces the rules joined, each its own again)
            args.append(f"apart={ap}")
        task.set_lines([f"Blender: {s.name} (min_verts={int(min_verts)}{', join ' + j if j else ''}{', apart ' + ap if ap else ''})"])
        cmd = [sys.executable, str(ROOT / "blender_queue.py"), "--", "-b", "--factory-startup", "-P",
               str(ROOT / "blender_split_kit.py"), "--", *args]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
                           creationflags=NO_WINDOW)
        lines = [x for x in r.stdout.splitlines() if x.startswith("KIT_")]
        if not any(x.startswith("KIT_OK") for x in lines):
            raise RuntimeError(((r.stdout or "") + (r.stderr or ""))[-800:] or f"blender exit {r.returncode}")
        kit = w / "kit.json"
        d = json.loads(kit.read_text(encoding="utf-8"))
        d.update(min_verts=int(min_verts), joins=[list(x) for x in joins or []], apart=[x for x in apart or [] if x])
        kit.write_text(json.dumps(d, indent=2), encoding="utf-8")
        _move_parts(w, out_dir(s))   # (the parts beside the kit, where they are saved)
        task.set_lines(lines)
        return state(str(s))
    return run


def save(src: str, parts: list, own_tex: bool = True, to_export: bool = False, category: str = "prop") -> dict:
    s = Path(src)
    st = state(src)
    have = {p["part"]: p for p in st["parts"]}
    dst_dir = out_dir(s)
    dst_dir.mkdir(parents=True, exist_ok=True)
    saved, exported, used, errors = [], [], set(), []
    for x in parts:
        p = have.get(x.get("part"))
        if not p or not x.get("keep", True):
            continue
        import armour_names as AN   # (a Russian name: by the armour's dictionary, else transliterated - not «asset»)
        base = AN.file_name(x.get("name") or p["part"])[:48] or p["part"]
        name, n = base, 1
        while name in used:
            n += 1
            name = f"{base}_{n}"
        used.add(name)
        dst = dst_dir / f"{name}.glb"
        if Path(p["glb"]).resolve().parent == dst_dir.resolve():   # (cut beside it: renamed, not copied)
            Path(p["glb"]).replace(dst)
        else:
            shutil.copy2(p["glb"], dst)
        if own_tex:
            try:
                import glb_own_atlas as OA
                OA.own_atlas(dst)
            except Exception as e:   # noqa: BLE001  (the part keeps the whole atlas)
                errors.append(f"{name}: {str(e)[:120]}")
        saved.append({"name": name, "path": dst.as_posix(), "kb": round(dst.stat().st_size / 1024)})
        if to_export:
            import model_import as MI
            try:
                exported.append(MI.import_glb(str(dst), category, name)["asset"])
            except ValueError as e:
                errors.append(f"{name}: {e}")
    for f in list(dst_dir.glob("part_*.glb")) + list(_work(s).glob("part_*.glb")):   # (the parts not kept: gone)
        f.unlink(missing_ok=True)
    if saved:   # (the folder's list: which kit these parts came from - the page marks a kit taken apart already)
        m = dst_dir / MANIFEST
        try:
            mf = json.loads(m.read_text(encoding="utf-8")) if m.is_file() else {}
        except (OSError, ValueError):
            mf = {}
        mf[s.name] = [x["name"] for x in saved]
        m.write_text(json.dumps(mf, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ok": bool(saved), "out": dst_dir.as_posix(), "saved": saved, "exported": exported, "errors": errors}
