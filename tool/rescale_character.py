"""A whole character (its export folder) made taller or shorter by one factor, losslessly and without Blender:
the model, the rigged model, the clips, every worn piece (.glb and .src.glb), the masks of what a piece hides, and the
markup (<name>_landmarks.json). Everything keeps matching everything, as if the character had been made that tall.

A GLB is scaled about the origin (the feet stay on the floor): vertex positions and morph-target position moves,
node translations, the skins' inverse bind matrices' translations, the clips' translation keys, and the min / max the
accessors carry. Rotations, scales, normals, UVs, weights and textures stay as they are.

A mask (godot/sf3d_equip.gd, body_mask.py) names skin vertices by their positions in thousandths of a unit (or a
given unit): each key is moved to the key the same vertex has in the scaled model, worked out from the vertices
themselves, so the game finds them exactly; the press moves (6-number entries) grow by the factor too.

The folder is copied first to <work_dir>/backup_rescale/<name>_<time>/ (rescale(..., backup=False) skips it).
The caches made from the character (the fitting room's copy, the animation gallery's clips) are rebuilt on their
own: they compare times with the rigged model, which is newer now.

    python rescale_character.py <character folder> --height 1.8     (or --factor 1.8)"""
from __future__ import annotations

import argparse
import json
import shutil
import struct
import time
from pathlib import Path

import numpy as np

_CT = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
_NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}


# ------------------------------------------------------------------ GLB in and out
def read_glb(path) -> tuple[dict, bytearray]:
    b = Path(path).read_bytes()
    if b[:4] != b"glTF":
        raise ValueError(f"{Path(path).name}: not a GLB")
    n = struct.unpack("<I", b[12:16])[0]
    j = json.loads(b[20:20 + n])
    rest = 20 + n
    binary = bytearray()
    if rest + 8 <= len(b):
        m, kind = struct.unpack("<II", b[rest:rest + 8])
        if kind == 0x004E4942:
            binary = bytearray(b[rest + 8:rest + 8 + m])
    return j, binary


def write_glb(path, j: dict, binary: bytes):
    js = json.dumps(j, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    js += b" " * (-len(js) % 4)
    binary = bytes(binary) + b"\0" * (-len(binary) % 4)
    total = 12 + 8 + len(js) + (8 + len(binary) if binary else 0)
    out = struct.pack("<4sII", b"glTF", 2, total) + struct.pack("<II", len(js), 0x4E4F534A) + js
    if binary:
        out += struct.pack("<II", len(binary), 0x004E4942) + binary
    tmp = Path(str(path) + ".rescale.tmp")
    tmp.write_bytes(out)
    tmp.replace(path)


def _view(j, binary, acc: dict) -> np.ndarray | None:
    """An accessor's dense data as a writable (count, n) array over binary (None: no bufferView, zeros)."""
    if "bufferView" not in acc:
        return None
    bv = j["bufferViews"][acc["bufferView"]]
    if bv.get("buffer", 0) != 0:
        raise ValueError("a GLB with more than one buffer")
    dt = np.dtype(_CT[acc["componentType"]])
    n = _NC[acc["type"]]
    off = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    stride = bv.get("byteStride") or dt.itemsize * n
    count = acc["count"]
    return np.ndarray((count, n), dtype=dt, buffer=binary, offset=off, strides=(stride, dt.itemsize))


def _sparse_values(j, binary, acc: dict) -> np.ndarray | None:
    sp = acc.get("sparse")
    if not sp:
        return None
    bv = j["bufferViews"][sp["values"]["bufferView"]]
    dt = np.dtype(_CT[acc["componentType"]])
    n = _NC[acc["type"]]
    off = bv.get("byteOffset", 0) + sp["values"].get("byteOffset", 0)
    return np.ndarray((sp["count"], n), dtype=dt, buffer=binary, offset=off)


def positions(j, binary, acc_i: int) -> np.ndarray:
    """An accessor's values as float (count, n), sparse substitution included (a copy)."""
    acc = j["accessors"][acc_i]
    v = _view(j, binary, acc)
    out = np.zeros((acc["count"], _NC[acc["type"]]), np.float64) if v is None else v.astype(np.float64)
    sp = acc.get("sparse")
    if sp:
        ibv = j["bufferViews"][sp["indices"]["bufferView"]]
        idt = np.dtype(_CT[sp["indices"]["componentType"]])
        idx = np.ndarray((sp["count"],), dtype=idt, buffer=binary,
                         offset=ibv.get("byteOffset", 0) + sp["indices"].get("byteOffset", 0))
        out[idx.astype(np.int64)] = _sparse_values(j, binary, acc)
    return out


# ------------------------------------------------------------------ scaling a GLB
def scale_glb(path, s: float, out=None) -> dict:
    """Every length in the GLB times s (about the origin) -> {"accessors": n, "nodes": n}. Written to out or in place."""
    j, binary = read_glb(path)
    accs = j.get("accessors", [])
    pos, ibm, trans = set(), set(), set()
    for m in j.get("meshes", []):
        for p in m.get("primitives", []):
            if "POSITION" in p.get("attributes", {}):
                pos.add(p["attributes"]["POSITION"])
            for t in p.get("targets", []) or []:
                if "POSITION" in t:
                    pos.add(t["POSITION"])
    for sk in j.get("skins", []):
        if "inverseBindMatrices" in sk:
            ibm.add(sk["inverseBindMatrices"])
    other_out = set()
    for a in j.get("animations", []):
        for c in a.get("channels", []):
            smp = a["samplers"][c["sampler"]]
            (trans if c["target"].get("path") == "translation" else other_out).add(smp["output"])
    if trans & other_out:
        raise ValueError(f"{Path(path).name}: a clip's keys are shared by a translation and something else")
    groups = (pos | trans, ibm)
    if groups[0] & groups[1]:
        raise ValueError(f"{Path(path).name}: an accessor is both a position and a bind matrix")
    # (the same bytes must not be scaled twice: two accessors over one range would be)
    spans = []
    for i in sorted(groups[0] | groups[1]):
        acc = accs[i]
        if acc["componentType"] != 5126:
            raise ValueError(f"{Path(path).name}: quantised positions (accessor {i}) are not handled")
        for v in (_view(j, binary, acc), _sparse_values(j, binary, acc)):
            if v is not None and v.size:
                a0 = v.__array_interface__["data"][0] - np.frombuffer(binary, np.uint8).__array_interface__["data"][0]
                spans.append((a0, a0 + (v.shape[0] - 1) * v.strides[0] + v.shape[1] * v.itemsize, i))
    spans.sort()
    for (a0, a1, i), (b0, b1, k) in zip(spans, spans[1:]):
        if b0 < a1 and i != k:
            raise ValueError(f"{Path(path).name}: accessors {i} and {k} share their bytes")
    for i in groups[0]:
        acc = accs[i]
        for v in (_view(j, binary, acc), _sparse_values(j, binary, acc)):
            if v is not None:
                v *= np.float32(s)
        for k in ("min", "max"):
            if k in acc:
                acc[k] = [float(np.float32(x * s)) for x in acc[k]]
    for i in groups[1]:   # (column-major 4x4: the translation is elements 12, 13, 14)
        acc = accs[i]
        v = _view(j, binary, acc)
        if v is not None:
            v[:, 12:15] *= np.float32(s)
        for k in ("min", "max"):
            if k in acc and len(acc[k]) == 16:
                acc[k] = [float(np.float32(x * s)) if 12 <= n < 15 else x for n, x in enumerate(acc[k])]
    nodes = 0
    for nd in j.get("nodes", []):
        if "matrix" in nd:
            m = list(nd["matrix"])
            m[12:15] = [x * s for x in m[12:15]]
            nd["matrix"] = m
            nodes += 1
        elif "translation" in nd:
            nd["translation"] = [x * s for x in nd["translation"]]
            nodes += 1
    for mat in j.get("materials", []):   # (lengths in the volume extension: how deep light goes)
        vol = (mat.get("extensions") or {}).get("KHR_materials_volume")
        if vol:
            if "thicknessFactor" in vol:
                vol["thicknessFactor"] *= s
            if "attenuationDistance" in vol:
                vol["attenuationDistance"] *= s
    for cam in j.get("cameras", []):
        if cam.get("type") == "perspective":
            for k in ("znear", "zfar"):
                if k in cam["perspective"]:
                    cam["perspective"][k] *= s
    write_glb(out or path, j, binary)
    return {"accessors": len(groups[0]) + len(groups[1]), "nodes": nodes}


def height(path) -> float:
    """How tall a model stands (Y up): the meshes' bounds placed by their nodes (a skinned mesh: as bound)."""
    j, binary = read_glb(path)
    nodes = j.get("nodes", [])
    parent = {c: i for i, nd in enumerate(nodes) for c in nd.get("children", [])}

    def local(nd):
        if "matrix" in nd:
            return np.array(nd["matrix"], float).reshape(4, 4).T
        x, y, z, w = nd.get("rotation", [0, 0, 0, 1])
        r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                      [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                      [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
        m = np.eye(4)
        m[:3, :3] = r * np.array(nd.get("scale", [1, 1, 1]))
        m[:3, 3] = nd.get("translation", [0, 0, 0])
        return m

    def world(i):
        m = local(nodes[i])
        while i in parent:
            i = parent[i]
            m = local(nodes[i]) @ m
        return m

    lo, hi = np.inf, -np.inf
    for i, nd in enumerate(nodes):
        if "mesh" not in nd:
            continue
        w = np.eye(4) if "skin" in nd else world(i)
        for p in j["meshes"][nd["mesh"]]["primitives"]:
            acc = j["accessors"][p["attributes"]["POSITION"]]
            if "min" in acc and "max" in acc:
                c = np.array([[x, y, z, 1] for x in (acc["min"][0], acc["max"][0]) for y in (acc["min"][1], acc["max"][1])
                              for z in (acc["min"][2], acc["max"][2])]) @ w.T
            else:
                v = positions(j, binary, p["attributes"]["POSITION"])
                c = np.c_[v, np.ones(len(v))] @ w.T
            lo, hi = min(lo, c[:, 1].min()), max(hi, c[:, 1].max())
    if hi < lo:
        raise ValueError(f"{Path(path).name}: no meshes")
    return float(hi - lo)


# ------------------------------------------------------------------ masks and markup
def _vertex_keys(paths, s: float, unit: float) -> dict:
    """{old key: new key} of every vertex of these GLBs: a position in units, before and after times s."""
    out = {}
    for p in paths:
        j, binary = read_glb(p)
        seen = set()
        for m in j.get("meshes", []):
            for pr in m.get("primitives", []):
                i = pr.get("attributes", {}).get("POSITION")
                if i is None or i in seen:
                    continue
                seen.add(i)
                v = positions(j, binary, i)
                old = np.round(v / unit).astype(np.int64)
                new = np.round((v.astype(np.float32) * np.float32(s)).astype(np.float64) / unit).astype(np.int64)
                for a, b in zip(map(tuple, old), map(tuple, new)):
                    out.setdefault(a, b)
    return out


def scale_mask(path, s: float, keys, out=None) -> dict:
    """A mask's vertex keys moved (keys: unit -> {old: new}, made lazily), its press moves times s -> counts.
    Written to out or in place."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    hit = miss = 0

    def move(entry, unit):
        nonlocal hit, miss
        k = tuple(int(x) for x in entry[:3])
        new = keys(unit).get(k)
        if new is None:
            miss += 1
            new = tuple(int(round(x * s)) for x in k)
        else:
            hit += 1
        rest = [round(x * s, 2) for x in entry[3:]]
        return [*map(int, new), *rest]

    if isinstance(data, list):
        data = [move(e, 1e-3) for e in data]
    elif isinstance(data, dict) and isinstance(data.get("covers"), dict):
        u = float(data.get("unit", 1e-3))
        data["covers"] = {part: [move(e, u) for e in lst] for part, lst in data["covers"].items()}
    else:
        return {"hit": 0, "miss": 0, "skipped": True}
    Path(out or path).write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) if isinstance(data, list)
                                 else json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return {"hit": hit, "miss": miss}


_POINT_GROUPS = ("marks", "joints", "fmarks", "face")


def scale_markup(path, s: float, out=None):
    """<name>_landmarks.json: its points and the height times s (the fist's turns stay)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for g in _POINT_GROUPS:
        for k, v in (data.get(g) or {}).items():
            if isinstance(v, list) and len(v) == 3 and all(isinstance(x, (int, float)) for x in v):
                data[g][k] = [round(x * s, 6) for x in v]
    for k in ("height", "center_x"):
        if isinstance(data.get(k), (int, float)):
            data[k] = round(data[k] * s, 6)
    Path(out or path).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _pts(v, s):
    """a point [x, y, (z)] or a list of them (any depth) times s; anything else as it is"""
    if isinstance(v, list) and v and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v):
        return [round(x * s, 6) for x in v]
    if isinstance(v, list):
        return [_pts(x, s) for x in v]
    return v


def scale_passport(path, s: float, out=None) -> bool:
    """A creature's passport (<name>_rig.json, "kind": "creature"): what it keeps in the model's units times s - the jaw
    (its side-view points, cx, half width, floor, fade, the mouth's marks and its hand-painted skin), the eyes' outlines
    (and a visor's slit), the bones' ends, the template's joints and cx, the paint's hand-picked parts, the mouth line's
    and the hinge's moves (line_mm, hinge_mm: thousandths of a unit). Angles, colours, ratios stay. False (untouched)
    for any other rig file: a character's rig.json holds names and counts only."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("kind") != "creature":
        return False
    jaw = data.get("jaw")
    if isinstance(jaw, dict):
        for k in ("jaw_front", "jaw_corner", "hinge", "chin"):
            if k in jaw:
                jaw[k] = _pts(jaw[k], s)
        for k in ("cx", "half_width", "floor", "fade"):
            if isinstance(jaw.get(k), (int, float)):
                jaw[k] = round(jaw[k] * s, 6)
        mouth = jaw.get("mouth")
        if isinstance(mouth, dict):
            for k in ("hinge", "corner", "upper", "lower"):
                if k in mouth:
                    mouth[k] = _pts(mouth[k], s)
            if isinstance(mouth.get("paint"), dict):
                mouth["paint"] = {k: _pts(v, s) for k, v in mouth["paint"].items()}
    eyes = data.get("eyes")
    if isinstance(eyes, dict):
        for k in ("L", "R", "slit"):
            if k in eyes:
                eyes[k] = _pts(eyes[k], s)
    if isinstance(data.get("ends"), dict):
        data["ends"] = {b: _pts(p, s) for b, p in data["ends"].items()}
    tpl = data.get("template")
    if isinstance(tpl, dict):
        if isinstance(tpl.get("cx"), (int, float)):
            tpl["cx"] = round(tpl["cx"] * s, 6)
        if isinstance(tpl.get("joints"), dict):
            tpl["joints"] = {b: _pts(p, s) for b, p in tpl["joints"].items()}
    for paint in (data.get("paints") or {}).values():
        for part in ((paint or {}).get("params") or {}).get("parts") or []:
            if isinstance(part, dict) and "pts" in part:
                part["pts"] = _pts(part["pts"], s)
    for k in ("line_mm", "hinge_mm"):
        if isinstance(data.get(k), (int, float)):
            data[k] = round(data[k] * s, 4)
    Path(out or path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return True


# ------------------------------------------------------------------ the whole character
def model_of(folder: Path) -> Path | None:
    """The model whose height is the character's: the rigged one, else <name>.glb, else any top-level GLB."""
    name = folder.name
    for cand in (folder / f"{name}_landmarks_rigged.glb", folder / f"{name}_rigged.glb", folder / f"{name}.glb"):
        if cand.exists():
            return cand
    return next(iter(sorted(folder.glob("*.glb"))), None)


def rescale(folder, factor: float | None = None, to_height: float | None = None, backup_root=None, log=print) -> dict:
    folder = Path(folder)
    ref = model_of(folder)
    if ref is None:
        raise FileNotFoundError(f"{folder}: no model")
    was = height(ref)
    s = factor if factor else (to_height / was if to_height and was > 1e-6 else None)
    if not s or not (0.005 <= s <= 200):   # (0.01: a model made in centimetres read as metres - 84.5 «m» tall)
        raise ValueError(f"a factor between 0.005 and 200 is needed (got {s})")
    if abs(s - 1) < 1e-4:
        return {"ok": True, "factor": 1.0, "was": was, "now": was, "files": 0, "backup": None}
    glbs = sorted(p for p in folder.rglob("*.glb") if ".rescale" not in p.name)
    masks = sorted(folder.rglob("*.mask.json"))
    markup = sorted(folder.glob("*_landmarks.json"))
    rigs = sorted(folder.glob("*_rig.json"))   # (a creature's passport: its jaw, eyes, ends... - scale_passport)
    backup = None
    if backup_root:
        backup = Path(backup_root) / f"{folder.name}_{time.strftime('%Y%m%d_%H%M%S')}"
        shutil.copytree(folder, backup)
        log(f"backup: {backup}")
    # the masks' keys from the skin as it is now (before any GLB is touched)
    skins = [p for p in glbs if p.parent == folder]
    cache: dict = {}

    def keys(unit):
        if unit not in cache:
            cache[unit] = _vertex_keys(skins, s, unit)
        return cache[unit]

    # everything into <file>.rescaled first; the files are replaced only when all of them are made
    made = []
    tmp = lambda p: p.with_name(p.name + ".rescaled")
    try:
        for m in masks:
            r = scale_mask(m, s, keys, tmp(m))
            made.append(m)
            log(f"mask {m.relative_to(folder)}: {r}")
        for g in glbs:
            r = scale_glb(g, s, tmp(g))
            made.append(g)
            log(f"glb {g.relative_to(folder)}: {r['accessors']} accessors, {r['nodes']} nodes")
        for mk in markup:
            scale_markup(mk, s, tmp(mk))
            made.append(mk)
            log(f"markup {mk.name}")
        for rj in rigs:
            if scale_passport(rj, s, tmp(rj)):
                made.append(rj)
                log(f"passport {rj.name}")
    except Exception:
        for p in [*masks, *glbs, *markup, *rigs]:
            tmp(p).unlink(missing_ok=True)
        raise
    for p in made:
        tmp(p).replace(p)
    now = height(ref)
    return {"ok": True, "factor": s, "was": was, "now": now, "files": len(made),
            "backup": str(backup) if backup else None}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("folder")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--height", type=float, help="the new height, metres")
    g.add_argument("--factor", type=float)
    ap.add_argument("--backup", help="the folder for the copy (default: none)")
    a = ap.parse_args()
    r = rescale(a.folder, a.factor, a.height, a.backup)
    print(json.dumps(r, ensure_ascii=False))


if __name__ == "__main__":
    main()
