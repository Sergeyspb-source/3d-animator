"""The clip editor's files («Character → Animations → Edit», page anim_fix_editor.html): fix layers kept BESIDE a
character's clip file and the fixed clips baked from them - the clip file itself is never changed.

  <stem>_<kind>.glb               the character's clips (kind: anim = the procedural ones, fbx = Mixamo's), as before
  <stem>_<kind>.fix.json          {"version": 1, "clips": {name: {"layers": [...], "baked": [...]}}}
  <stem>_<kind>_fix.glb (+ .json) the fixed clips under their own names: the skeleton without a mesh, like a gallery
                                  block; the Godot fitting room lists it as the block «Fixed clips»

The bake runs anim_fix_bake.mjs in node (the same anim_fix_core.mjs the editor previews with: what is seen is what is
baked; the bones' axes and the other channels stay as they were - no Blender round trip, ~1 s a clip).
CLI: python anim_fix.py bake <clips.glb> | state <clips.glb> | blocks <folder> <stem>"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
KINDS = ("anim", "fbx")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def fix_json(src) -> Path:
    src = Path(src)
    return src.with_name(src.stem + ".fix.json")


def fix_glb(src) -> Path:
    src = Path(src)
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
    return {"version": 1, "clips": clips}


def _write(src, d: dict) -> None:
    p = fix_json(src)
    if not d["clips"]:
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
        if not isinstance(L, dict) or L.get("kind") not in ("bone", "ik"):
            continue
        o = {"id": str(L.get("id") or f"l{len(out)}")[:24], "kind": L["kind"], "on": L.get("on") is not False}
        for k in ("a", "b", "ein", "eout", "key"):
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


def state(src) -> dict:
    """{clip: {"layers": [...], "baked": [...] | None}}"""
    return {n: {"layers": e.get("layers") or [], "baked": e.get("baked")} for n, e in load(src)["clips"].items()}


def save(src, clips: dict) -> dict:
    d = load(src)
    for name, layers in (clips or {}).items():
        e = d["clips"].setdefault(str(name), {})
        e["layers"] = clean_layers(layers)
        if not e["layers"] and not e.get("baked"):
            d["clips"].pop(str(name))
    _write(src, d)
    return state(src)


def _node() -> str:
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        for p in (r"C:\Program Files\nodejs\node.exe", r"D:\nodejs\node.exe"):
            if Path(p).exists():
                return p
        raise RuntimeError("node.js is not found (it bakes the fixed clips)")
    return node


def bake(src, log=print) -> dict:
    """every clip with layers baked into <stem>_<kind>_fix.glb (made anew: a clip whose layers were all taken off
    leaves it); the layers baked are remembered per clip (the page shows «baked» while they are unchanged)"""
    src = Path(src)
    d = load(src)
    todo = [{"name": n, "layers": e["layers"]} for n, e in d["clips"].items() if e.get("layers")]
    out = fix_glb(src)
    meta = Path(str(out) + ".json")
    if not todo:
        out.unlink(missing_ok=True)
        meta.unlink(missing_ok=True)
        for n in list(d["clips"]):
            d["clips"][n].pop("baked", None)
            d["clips"][n].pop("baked_at", None)
            if not d["clips"][n].get("layers"):
                d["clips"].pop(n)
        _write(src, d)
        return {"file": None, "path": None, "clips": [], "baked": {}}
    with tempfile.TemporaryDirectory(prefix="anim_fix_") as tmp:
        job = Path(tmp) / "job.json"
        job.write_text(json.dumps({"src": str(src), "out": str(out), "clips": todo}), encoding="utf-8")
        t0 = time.time()
        r = subprocess.run([_node(), str(ROOT / "anim_fix_bake.mjs"), str(job)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600, creationflags=NO_WINDOW)
    line = next((x for x in r.stdout.splitlines() if x.startswith("ANIM_FIX_OK ")), None)
    if r.returncode or not line:
        raise RuntimeError("bake failed: " + (r.stdout + r.stderr)[-800:])
    res = json.loads(line[len("ANIM_FIX_OK "):])
    loops = {c["name"]: c["loop"] for c in glb_clips(src)}
    info = [c for c in res["clips"] if not c.get("error")]
    meta.write_text(json.dumps([{"name": c["name"], "frames": c["frames"], "seconds": c["seconds"],
                                 "loop": loops.get(c["name"], False), "source": src.name,
                                 "layers": len(next(t["layers"] for t in todo if t["name"] == c["name"])),
                                 "bad_before": c["bad_before"], "bad_after": c["bad_after"]} for c in info],
                               ensure_ascii=False, indent=1), encoding="utf-8")
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    for t in todo:
        e = d["clips"][t["name"]]
        if any(c["name"] == t["name"] for c in info):
            e["baked"] = t["layers"]
            e["baked_at"] = now
    for n, e in d["clips"].items():   # (a clip with no layers left is no longer in the file)
        if not e.get("layers"):
            e.pop("baked", None)
            e.pop("baked_at", None)
    _write(src, d)
    log(f"anim_fix: {len(info)} clip(s) -> {out.name} in {time.time() - t0:.1f} s")
    return {"file": out.name, "path": str(out), "clips": res["clips"], "baked": {t["name"]: t["layers"] for t in todo}}


def revert(src, clip: str) -> dict:
    """«Back to the original»: the clip's layers dropped, the fixed file made again without it"""
    d = load(src)
    d["clips"].pop(clip, None)
    _write(src, d)
    return bake(src)


def blocks(folder, stem: str) -> list:
    """the fitting room's blocks of fixed clips (sf3d_wardrobe.gd reads gallery.json): ready, nothing to make"""
    out = []
    for kind in KINDS:
        glb = Path(folder) / f"{stem}_{kind}_fix.glb"
        meta = Path(str(glb) + ".json")
        if not glb.exists() or not meta.exists():
            continue
        try:
            clips = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        try:
            from i18n import t as _t
            label = _t("af.block_" + kind)
        except Exception:  # noqa: BLE001  (outside the app: no texts)
            label = f"fixed ({kind})"
        out.append({"key": f"fix_{kind}", "label": label, "weapons": [],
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
