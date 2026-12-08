"""The clip editor's files («Character → Animations → Edit», page anim_fix_editor.html): fix layers kept BESIDE a
character's clip file and the fixed clips baked from them - the clip file itself is never changed.

  <stem>_<kind>.glb               the character's clips (kind: anim = the procedural ones, fbx = Mixamo's), as before
  <stem>_<kind>.fix.json          {"version": 1, "clips": {name: {"layers": [...], "time": {start, end, speed, mirror,
                                  name}, "baked": [...], "baked_time": {...}}}}
  <stem>_<kind>_fix.glb (+ .json) the fixed clips under their own names: the skeleton without a mesh, like a gallery
                                  block; the Godot fitting room lists it as the block «Fixed clips»

The bake runs anim_fix_bake.mjs in node (the same anim_fix_core.mjs the editor previews with: what is seen is what is
baked; the bones' axes and the other channels stay as they were - no Blender round trip, ~1 s a clip).
CLI: python anim_fix.py bake <clips.glb> | state <clips.glb> | blocks <folder> <stem>"""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
if str(Path(__file__).resolve().parent) not in sys.path:   # run as a script with -I
    sys.path.append(str(Path(__file__).resolve().parent))
import sf3d_paths as _P  # noqa: E402

ROOT = Path(__file__).resolve().parent
KINDS = ("anim", "fbx")
KINDS_L = ("bone", "ik", "floor", "lock", "grip", "fingers", "seam", "ground")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Clips:
    """a gallery block's clips (anim_gallery: the character's skeleton, no mesh, in the gallery's cache) edited on the
    character's model; its fixes are named as a clip file beside the character, base = <folder>/<stem>_gal_<group>.glb
    (not a file itself): <stem>_gal_<group>.fix.json, <stem>_gal_<group>_fix.glb"""
    def __init__(self, base, clips, model):
        self.base, self.clips, self.model = Path(base), Path(clips), Path(model)


def _base(src) -> Path:
    return src.base if isinstance(src, Clips) else Path(src)


def _clips(src) -> Path:   # (the file the clips are read from)
    return src.clips if isinstance(src, Clips) else Path(src)


def gallery(rigged, group: str, cfg=None) -> "Clips":
    """the gallery block <group> of the character (made: anim_gallery.build_block) as an editable clip set"""
    import anim_gallery as AG
    import landmarks as LM
    import sf3d_tool as T
    rigged = Path(rigged)
    glb = AG._work(cfg or T.load_config(), AG._name(rigged)) / "blocks" / f"{group}.glb"
    return Clips(rigged.parent / f"{LM._stem(rigged)}_gal_{group}.glb", glb, rigged)


def fix_json(src) -> Path:
    src = _base(src)
    return src.with_name(src.stem + ".fix.json")


def fix_glb(src) -> Path:
    src = _base(src)
    return src.with_name(src.stem + "_fix.glb")


def glb_clips(glb) -> list:
    """[{name, loop}] of a clip GLB: its own list (<glb>.json) when there is one, else the animations' names"""
    glb = Path(glb)
    try:
        meta = json.loads(Path(str(glb) + ".json").read_text(encoding="utf-8"))
        meta = meta if isinstance(meta, list) else meta.get("clips") or []
    except (OSError, ValueError):
        meta = []
    b = glb.read_bytes()
    n = struct.unpack("<I", b[12:16])[0]
    names = [a.get("name") or f"clip{i}" for i, a in enumerate(json.loads(b[20:20 + n]).get("animations") or [])]
    loop = {m.get("name"): bool(m.get("loop")) for m in meta if isinstance(m, dict)}
    return [{"name": nm, "loop": loop.get(nm, nm.endswith("_loop") or nm.endswith("-loop"))} for nm in names]


def load(src) -> dict:
    try:
        d = json.loads(fix_json(src).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    clips = d.get("clips") if isinstance(d, dict) and isinstance(d.get("clips"), dict) else {}
    out = {"version": 1, "clips": clips}
    if isinstance(d, dict) and isinstance(d.get("game"), str):
        out["game"] = d["game"]   # (the game's GLB the fixed clips went into last time)
    return out


def _write(src, d: dict) -> None:
    p = fix_json(src)
    if not d["clips"] and not d.get("game"):
        p.unlink(missing_ok=True)
        return
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _nums(v, n):
    if not isinstance(v, (list, tuple)) or len(v) != n:
        return None
    try:
        out = [float(x) for x in v]
    except (TypeError, ValueError):
        return None
    return out if all(abs(x) < 1e6 for x in out) else None


def clean_layers(layers) -> list:
    """only what a layer can hold (the page's JSON is not trusted blindly)"""
    out = []
    for L in layers if isinstance(layers, list) else []:
        if not isinstance(L, dict) or L.get("kind") not in KINDS_L:
            continue
        o = {"id": str(L.get("id") or f"l{len(out)}")[:24], "kind": L["kind"], "on": L.get("on") is not False}
        for k in ("a", "b", "ein", "eout", "key", "ref", "from"):
            if isinstance(L.get(k), (int, float)):
                o[k] = int(round(L[k]))
        o.setdefault("a", 0)
        o.setdefault("b", o["a"])
        for k in ("name", "color"):
            if isinstance(L.get(k), str):
                o[k] = L[k][:60]
        if L["kind"] == "bone":
            if not isinstance(L.get("bone"), str):
                continue
            o["bone"] = L["bone"][:120]
            for k, n in (("rot", 4), ("pos", 3)):
                v = _nums(L.get(k), n)
                if v:
                    o[k] = v
        elif L["kind"] == "fingers":
            o["side"] = "R" if L.get("side") == "R" else "L"
            o["pose"] = L.get("pose") if L.get("pose") in ("fist", "open", "curl") else "fist"
            o["amount"] = _num(L.get("amount"), 1.0, 0.0, 1.0)
        elif L["kind"] == "seam":
            o["travel"] = L.get("travel") is True
        elif L["kind"] == "ground":
            o["band"] = _num(L.get("band"), 0.05, 0.0, 0.5)
            o["stick"] = _num(L.get("stick"), 0.015, 0.0, 0.1)
            o["feet"] = L.get("feet") is not False
        elif L["kind"] in ("floor", "lock", "grip"):
            if L.get("limb") not in ("hand_L", "hand_R", "foot_L", "foot_R"):
                continue
            o["limb"] = L["limb"]
            if L["kind"] == "floor":
                o["band"] = _num(L.get("band"), 0.0, 0.0, 0.1)
                o["clear"] = _num(L.get("clear"), 0.0, -0.05, 0.05)
            elif L["kind"] == "lock":
                o["vel"] = _nums(L.get("vel"), 3) or [0.0, 0.0, 0.0]
                o["turn"] = L.get("turn") is not False
            else:
                if not isinstance(L.get("to"), str):
                    continue
                o["to"] = L["to"][:120]
        else:
            if L.get("limb") not in ("hand_L", "hand_R", "foot_L", "foot_R"):
                continue
            o["limb"] = L["limb"]
            o["off"] = _nums(L.get("off"), 3) or [0.0, 0.0, 0.0]
            o["space"] = "world" if L.get("space") == "world" else "body"
            o["twist"] = float(L["twist"]) if isinstance(L.get("twist"), (int, float)) else 0.0
            o["keep"] = L.get("keep") is not False
            v = _nums(L.get("rot"), 4)
            if v:
                o["rot"] = v
        out.append(o)
    return out


def _num(v, default, lo, hi):
    return min(hi, max(lo, float(v))) if isinstance(v, (int, float)) else default


def clean_time(t) -> dict:
    """the clip's time: trim (source frames), speed, mirror, the baked clip's name; {} = as it is"""
    if not isinstance(t, dict):
        return {}
    o = {}
    for k in ("start", "end"):
        if isinstance(t.get(k), (int, float)):
            o[k] = max(0, int(round(t[k])))
    if isinstance(t.get("speed"), (int, float)) and abs(float(t["speed"]) - 1) > 1e-6:
        o["speed"] = _num(t["speed"], 1.0, 0.05, 20.0)
    if t.get("mirror") is True:
        o["mirror"] = True
    if isinstance(t.get("name"), str) and t["name"].strip():
        o["name"] = re.sub(r"[^0-9A-Za-z_.-]+", "_", t["name"].strip())[:80]
    if t.get("loop") is True:
        o["loop"] = True
    return o


def state(src) -> dict:
    """{clip: {"layers": [...], "time": {...}, "baked": [...] | None, "baked_time": {...}}}"""
    return {n: {"layers": e.get("layers") or [], "time": e.get("time") or {}, "baked": e.get("baked"),
                "baked_time": e.get("baked_time") or {}} for n, e in load(src)["clips"].items()}


def save(src, clips: dict, times: dict | None = None) -> dict:
    d = load(src)
    times = times or {}
    for name in set(clips or {}) | set(times):
        e = d["clips"].setdefault(str(name), {})
        if name in (clips or {}):
            e["layers"] = clean_layers(clips[name])
        if name in times:
            e["time"] = clean_time(times[name])
        e.setdefault("layers", [])
        if not e.get("time"):
            e.pop("time", None)
        if not e["layers"] and not e.get("time") and not e.get("baked"):
            d["clips"].pop(str(name))
    _write(src, d)
    return state(src)


def _wanted(e) -> bool:   # a clip baked: it has layers or its time changed
    return bool(e.get("layers") or e.get("time"))


def rigged_of(src):
    """the character's skeleton model beside its clip file (<stem>_landmarks_rigged.glb or <stem>_rigged.glb)"""
    src = _base(src)
    stem = re.sub(r"_(anim|fbx|gal_.+)$", "", src.stem)
    for n in (f"{stem}_landmarks_rigged.glb", f"{stem}_rigged.glb"):
        if (src.parent / n).exists():
            return src.parent / n
    return None


def fist_of(src) -> dict:
    """the character's own fist (its markup's «Remember the fist»), as the editor and the bake read it; {} without one"""
    rig = rigged_of(src)
    if not rig:
        return {}
    try:
        import landmarks as LM
        return LM.fist_hand(rig) or {}
    except Exception:  # noqa: BLE001  (no markup, an old rig: the plain fist)
        return {}


def _node() -> str:
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        for p in (_P.get("node_exe"), r"C:\Program Files\nodejs\node.exe"):
            if p and Path(p).is_file():
                return p
        raise RuntimeError("node.js is not found (it bakes the fixed clips)")
    return node


def bake(src, log=print) -> dict:
    """every clip with layers baked into <stem>_<kind>_fix.glb (made anew: a clip whose layers were all taken off
    leaves it); the layers baked are remembered per clip (the page shows «baked» while they are unchanged). A gallery
    block (Clips) is baked on the character's model"""
    src = src if isinstance(src, Clips) else Path(src)
    d = load(src)
    todo = [{"name": n, "layers": e.get("layers") or [], "time": e.get("time") or {}} for n, e in d["clips"].items() if _wanted(e)]
    out = fix_glb(src)
    meta = Path(str(out) + ".json")
    if not todo:
        out.unlink(missing_ok=True)
        meta.unlink(missing_ok=True)
        for n in list(d["clips"]):
            for k in ("baked", "baked_time", "baked_at"):
                d["clips"][n].pop(k, None)
            if not _wanted(d["clips"][n]):
                d["clips"].pop(n)
        _write(src, d)
        return {"file": None, "path": None, "clips": [], "baked": {}}
    with tempfile.TemporaryDirectory(prefix="anim_fix_") as tmp:
        job = Path(tmp) / "job.json"
        job.write_text(json.dumps({"src": str(_clips(src)), "out": str(out), "clips": todo, "fist": fist_of(src) or None,
                                   **({"model": str(src.model)} if isinstance(src, Clips) else {})}), encoding="utf-8")
        t0 = time.time()
        r = subprocess.run([_node(), str(ROOT / "anim_fix_bake.mjs"), str(job)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600, creationflags=NO_WINDOW)
    line = next((x for x in r.stdout.splitlines() if x.startswith("ANIM_FIX_OK ")), None)
    if r.returncode or not line:
        raise RuntimeError("bake failed: " + (r.stdout + r.stderr)[-800:])
    res = json.loads(line[len("ANIM_FIX_OK "):])
    loops = {c["name"]: c["loop"] for c in glb_clips(_clips(src))}
    info = [c for c in res["clips"] if not c.get("error")]
    by = {t["name"]: t for t in todo}
    meta.write_text(json.dumps([{"name": c["name"], "frames": c["frames"], "seconds": c["seconds"],
                                 "loop": bool(loops.get(c["source"], False) or c.get("seam") or by[c["source"]]["time"].get("loop")),
                                 "source": _clips(src).name, "source_clip": c["source"], "layers": len(by[c["source"]]["layers"]),
                                 "time": by[c["source"]]["time"], "bad_before": c["bad_before"], "bad_after": c["bad_after"],
                                 "under_before": c.get("under_before"), "under_after": c.get("under_after")} for c in info],
                               ensure_ascii=False, indent=1), encoding="utf-8")
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    for t in todo:
        e = d["clips"][t["name"]]
        if any(c["source"] == t["name"] for c in info):
            e["baked"] = t["layers"]
            e["baked_time"] = t["time"]
            e["baked_at"] = now
    for n, e in d["clips"].items():   # (a clip with nothing left to change is no longer in the file)
        if not _wanted(e):
            for k in ("baked", "baked_time", "baked_at"):
                e.pop(k, None)
    _write(src, d)
    log(f"anim_fix: {len(info)} clip(s) -> {out.name} in {time.time() - t0:.1f} s")
    return {"file": out.name, "path": str(out), "clips": res["clips"], "baked": {t["name"]: t["layers"] for t in todo},
            "baked_time": {t["name"]: t["time"] for t in todo}}


def revert(src, clip: str) -> dict:
    """«Back to the original»: the clip's layers dropped, the fixed file made again without it"""
    d = load(src)
    d["clips"].pop(clip, None)
    _write(src, d)
    return bake(src)


def _work() -> Path:
    import sf3d_tool as T
    w = Path(T.load_config()["work_dir"]) / "anim_fix"
    w.mkdir(parents=True, exist_ok=True)
    return w


def _inject(target, fixed, out, loops) -> dict:
    """the fixed clips put into target (anim_fix_bake.mjs inject): same names replaced, new ones added -> {replaced, added}"""
    with tempfile.TemporaryDirectory(prefix="anim_fix_") as tmp:
        lf = Path(tmp) / "loops.json"
        lf.write_text(json.dumps(sorted(loops)), encoding="utf-8")
        r = subprocess.run([_node(), str(ROOT / "anim_fix_bake.mjs"), "inject", str(target), str(fixed), str(out), str(lf)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, creationflags=NO_WINDOW)
    line = next((x for x in r.stdout.splitlines() if x.startswith("ANIM_FIX_INJECT ")), None)
    if r.returncode or not line:
        raise RuntimeError("inject failed: " + (r.stdout + r.stderr)[-800:])
    return json.loads(line[len("ANIM_FIX_INJECT "):])


def _fixed_meta(src) -> list:
    try:
        return json.loads(Path(str(fix_glb(src)) + ".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def viewed(src):
    """the clip file as «Watch the clips» shows it: the fixed clips in place of their originals, the new ones added
    (a copy in work_dir/anim_fix, made again when the clips or their fixes change) -> (glb, {name: "fixed"|"added"});
    the clip file itself when nothing is baked"""
    src = Path(src)
    fix, meta = fix_glb(src), _fixed_meta(src)
    if not fix.exists() or not meta:
        return src, {}
    out = _work() / f"{src.parent.name}__{src.stem}_view.glb"
    note = Path(str(out) + ".json")
    newest = max(src.stat().st_mtime, fix.stat().st_mtime, (ROOT / "anim_fix_core.mjs").stat().st_mtime)
    if not out.exists() or not note.exists() or out.stat().st_mtime < newest:
        r = _inject(src, fix, out, {c["name"] for c in meta if c.get("loop")})
        note.write_text(json.dumps({"fixed": r["replaced"], "added": r["added"]}), encoding="utf-8")
    n = json.loads(note.read_text(encoding="utf-8"))
    return out, {**{k: "fixed" for k in n.get("fixed", [])}, **{k: "added" for k in n.get("added", [])}}


def godot_project(path):
    """the Godot project a file is in (the folder holding project.godot), or None"""
    for d in Path(path).resolve().parents:
        if (d / "project.godot").exists():
            return d
    return None


def to_game(src, target) -> dict:
    """«To the game»: the fixed clips put into the game's GLB of this body (the one with its skin and clips - e.g. the
    archers' assets/models/goblin_archers/bodies/wiry.glb): a clip of the same name replaced under the game's own name
    (its «_loop» kept), a new one added; the body, the textures and the game's code untouched. A file not there yet is
    made of the character's whole clip file. The game's old file is kept in work_dir/anim_fix/backups first."""
    src, target = Path(src), Path(str(target).strip().strip('"'))
    if target.suffix.lower() != ".glb":
        raise ValueError("not a .glb: " + str(target))
    proj = godot_project(target)
    if proj is None:
        raise ValueError("not inside a Godot project (no project.godot above it): " + str(target))
    fix, meta = fix_glb(src), _fixed_meta(src)
    if not fix.exists() or not meta:
        raise ValueError("nothing baked yet: «Apply» first")
    backup = None
    if target.exists():
        bdir = _work() / "backups"
        bdir.mkdir(exist_ok=True)
        backup = bdir / f"{time.strftime('%Y%m%d_%H%M%S')}_{target.parent.name}_{target.name}"
        shutil.copy2(target, backup)
    base = target if target.exists() else (src.model if isinstance(src, Clips) else src)
    tmp = target.with_name(target.name + ".sf3d_part")
    try:
        r = _inject(base, fix, tmp, {c["name"] for c in meta if c.get("loop")})
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    d = load(src)
    d["game"] = str(target)
    _write(src, d)
    return {"target": str(target), "project": str(proj), "replaced": r["replaced"], "added": r["added"],
            "bytes": r["bytes"], "backup": str(backup) if backup else None, "new": base != target}


def blocks(folder, stem: str) -> list:
    """the fitting room's blocks of fixed clips (sf3d_wardrobe.gd reads gallery.json): ready, nothing to make"""
    out = []
    gal = sorted(Path(folder).glob(f"{stem}_gal_*_fix.glb"))
    for kind, glb in [(k, Path(folder) / f"{stem}_{k}_fix.glb") for k in KINDS] + [("gal", g) for g in gal]:
        meta = Path(str(glb) + ".json")
        if not glb.exists() or not meta.exists():
            continue
        try:
            clips = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        group = glb.name[len(stem) + 5:-len("_fix.glb")] if kind == "gal" else ""
        try:
            from i18n import t as _t
            label = _t("af.block_gal", _t("anim." + group)) if kind == "gal" else _t("af.block_" + kind)
        except Exception:  # noqa: BLE001  (outside the app: no texts)
            label = f"fixed ({group or kind})"
        out.append({"key": f"fix_gal_{group}" if kind == "gal" else f"fix_{kind}", "label": label, "weapons": [],
                    "clips": [{"id": c["name"], "label": c["name"] + " ✎", "loop": bool(c.get("loop"))} for c in clips],
                    "glb": str(glb), "ready": True, "cmd": []})
    return out


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "bake":
        print(json.dumps(bake(sys.argv[2]), ensure_ascii=False, indent=1))
    elif cmd == "state":
        print(json.dumps(state(sys.argv[2]), ensure_ascii=False, indent=1))
    elif cmd == "blocks":
        print(json.dumps(blocks(sys.argv[2], sys.argv[3]), ensure_ascii=False, indent=1))
    else:
        print(__doc__)
