"""Hand corrections of a character's shape keys (the face's expressions: jawOpen, mouthSmile, the brows...), made with
the brush in the markup editor's «Pose» mode and kept next to the character, so a rebuilt skeleton gets them again.

    <stem>_face_edits.json   {"version": 1, "keys": {key: [{"mesh": name, "prim": p, "v": [[i, bx, by, bz, ox, oy, oz], ...]}]},
                              "applied": {"size": ..., "mtime_ns": ...}}
    <rigged>.noedit.glb      the model as the build made it (the edits are always laid on this one)

Painted over textures («Поза» → «🖌 Текстура»): a layer per image, <stem>_tex/<image name>.png (RGBA, see-through
where not painted), laid over the model's image of that name (its base colour: the skin, the face mask's own) on the
same model as built, as the shape edits are.

A vertex edit: its index in the primitive, where it stands at rest (glTF, the mesh's own space; to find it again
after a rebuild) and the offset added to the key's displacement there. The key is written back as a sparse accessor
(only the points it moves), its normals' displacement corrected by how the edit turns the surface, so the light
falls as on the model (Blender's export keeps the face's keys sparse too). Plain numpy; no Blender.
"""
import json
import shutil
import struct
from pathlib import Path

import numpy as np

FLOAT, U32 = 5126, 5125
_NP = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
_N = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def read_glb(path):
    b = Path(path).read_bytes()
    n = struct.unpack("<I", b[12:16])[0]
    j = json.loads(b[20:20 + n])
    rest = b[20 + n:]
    bin_ = b""
    if len(rest) >= 8:
        ln, kind = struct.unpack("<II", rest[:8])
        if kind == 0x004E4942:
            bin_ = rest[8:8 + ln]
    return j, bytearray(bin_)


def write_glb(path, j, bin_):
    while len(bin_) % 4:
        bin_ += b"\0"
    j["buffers"][0]["byteLength"] = len(bin_)
    js = json.dumps(j, separators=(",", ":")).encode("utf-8")
    js += b" " * (-len(js) % 4)
    body = struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(bin_), 0x004E4942) + bytes(bin_)
    tmp = Path(str(path) + ".tmp")
    tmp.write_bytes(b"glTF" + struct.pack("<II", 2, 12 + len(body)) + body)
    tmp.replace(path)


def _view(j, bin_, bv, offset, ctype, comps, count):
    v = j["bufferViews"][bv]
    dt = np.dtype(_NP[ctype])
    start = v.get("byteOffset", 0) + offset
    stride = v.get("byteStride") or dt.itemsize * comps
    if stride == dt.itemsize * comps:
        return np.frombuffer(bytes(bin_[start:start + stride * count]), dt).reshape(count, comps).copy()
    raw = np.frombuffer(bytes(bin_[start:start + stride * count]), np.uint8).reshape(count, stride)
    return raw[:, :dt.itemsize * comps].copy().view(dt).reshape(count, comps)


def accessor(j, bin_, idx):
    """The accessor's data (count x components, float), sparse ones expanded."""
    a = j["accessors"][idx]
    comps, count = _N[a["type"]], a["count"]
    out = (_view(j, bin_, a["bufferView"], a.get("byteOffset", 0), a["componentType"], comps, count).astype(np.float64)
           if "bufferView" in a else np.zeros((count, comps)))
    sp = a.get("sparse")
    if sp:
        k = sp["count"]
        ii = _view(j, bin_, sp["indices"]["bufferView"], sp["indices"].get("byteOffset", 0), sp["indices"]["componentType"], 1, k)[:, 0]
        vv = _view(j, bin_, sp["values"]["bufferView"], sp["values"].get("byteOffset", 0), a["componentType"], comps, k)
        out[ii.astype(np.int64)] = vv
    return out


def _append(j, bin_, data: bytes):
    while len(bin_) % 4:
        bin_ += b"\0"
    j["bufferViews"].append({"buffer": 0, "byteOffset": len(bin_), "byteLength": len(data)})
    bin_ += data
    return len(j["bufferViews"]) - 1


def sparse_accessor(j, bin_, arr, eps=1e-9):
    """A new VEC3 float accessor holding arr as a sparse one (the rows that are not zero); its index."""
    nz = np.nonzero(np.abs(arr).max(axis=1) > eps)[0].astype(np.uint32)
    a = {"componentType": FLOAT, "count": int(arr.shape[0]), "type": "VEC3"}
    if len(nz):
        vals = arr[nz].astype(np.float32)
        a["sparse"] = {"count": int(len(nz)),
                       "indices": {"bufferView": _append(j, bin_, nz.tobytes()), "componentType": U32},
                       "values": {"bufferView": _append(j, bin_, vals.tobytes())}}
        a["min"], a["max"] = [float(x) for x in np.minimum(vals.min(axis=0), 0)], [float(x) for x in np.maximum(vals.max(axis=0), 0)]
    else:
        a["min"], a["max"] = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
    j["accessors"].append(a)
    return len(j["accessors"]) - 1


def vertex_normals(pos, tris):
    """Area-weighted vertex normals of a triangle list (unit; zero where a vertex has no triangle)."""
    fn = np.cross(pos[tris[:, 1]] - pos[tris[:, 0]], pos[tris[:, 2]] - pos[tris[:, 0]])
    n = np.zeros_like(pos)
    for k in range(3):
        np.add.at(n, tris[:, k], fn)
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    return np.divide(n, ln, out=np.zeros_like(n), where=ln > 1e-20)


def _tris(j, bin_, prim, count):
    if "indices" in prim:
        return accessor(j, bin_, prim["indices"])[:, 0].astype(np.int64).reshape(-1, 3)
    return np.arange(count, dtype=np.int64).reshape(-1, 3)


def _find(base, pts, idx, tol):
    """For each edited vertex: its index again (the same one if it is still there, else the nearest point within tol;
    -1 when none). base: the primitive's rest positions now."""
    out = np.array(idx, dtype=np.int64)
    ok = (out >= 0) & (out < len(base))
    good = np.zeros(len(out), bool)
    good[ok] = np.linalg.norm(base[out[ok]] - pts[ok], axis=1) < tol * 0.01
    if good.all():
        return out
    try:
        from scipy.spatial import cKDTree
        d, nn = cKDTree(base).query(pts[~good], distance_upper_bound=tol)
        out[~good] = np.where(np.isfinite(d), nn, -1)
    except ImportError:   # no scipy: only the vertices still at their index
        out[~good] = -1
    return out


def _paint(j, bin_, tex_dir: Path | None) -> int:
    """Every painted layer of tex_dir laid over the GLB's image of its name (the new picture appended to the buffer,
    the image pointed at it; the format kept). The count of images painted."""
    if not tex_dir or not tex_dir.is_dir():
        return 0
    from io import BytesIO
    from PIL import Image
    n = 0
    for im in j.get("images", []):
        layer = tex_dir / f"{_safe(im.get('name') or '')}.png"
        if "bufferView" not in im or not layer.exists():
            continue
        v = j["bufferViews"][im["bufferView"]]
        raw = bytes(bin_[v.get("byteOffset", 0):v.get("byteOffset", 0) + v["byteLength"]])
        pic = Image.open(BytesIO(raw)).convert("RGBA")
        top = Image.open(layer).convert("RGBA")
        if top.size != pic.size:
            top = top.resize(pic.size, Image.BILINEAR)
        out = Image.alpha_composite(pic, top)
        buf = BytesIO()
        if im.get("mimeType") == "image/jpeg":
            out.convert("RGB").save(buf, "JPEG", quality=95)
        else:
            out.save(buf, "PNG", optimize=False)
        im["bufferView"] = _append(j, bin_, buf.getvalue())
        n += 1
    return n


def _safe(name: str) -> str:
    import re
    return re.sub(r"[^\w.+-]+", "_", name).strip("_") or "image"


def apply(base_glb, out_glb, edits, tex_dir: Path | None = None) -> dict:
    """Lay every key's edits (and the painted layers of tex_dir) on base_glb and write out_glb.
    {"points": laid, "missed": not found again, "painted": images}. The bones' lengths first (the skeleton's rest made
    anew), then the shape, then the face at rest, then the keys - every edit finds its points by the places as built."""
    j, bin_ = read_glb(base_glb)
    laid = missed = 0
    meshes = {m.get("name"): (mi, m) for mi, m in enumerate(j.get("meshes", []))}
    built = {}   # (mesh, primitive) -> its rest places as built: every edit finds its points by them
    for mi, m in enumerate(j.get("meshes", [])):
        for pi, prim in enumerate(m["primitives"]):
            built[(mi, pi)] = accessor(j, bin_, prim["attributes"]["POSITION"])
    bones = bones_apply(j, bin_, edits.get("bones") or []) if edits.get("bones") else {"bones": 0, "missed": []}
    keys = edits.get("keys") or {}
    for key in sorted(keys, key=lambda k: (k != SHAPE, k != BASIS)):   # the shape, the face at rest: the keys go on top
        for g in keys[key]:
            hit = meshes.get(g.get("mesh"))
            if hit is None:
                missed += len(g.get("v") or [])
                continue
            mi, m = hit
            names = (m.get("extras") or {}).get("targetNames") or []
            rest = key in (BASIS, SHAPE)
            # a key since split into ...Left / ...Right (the mouth's one-sided keys): its edits go to both by side
            split = not rest and key not in names and key + "Left" in names and key + "Right" in names
            if (not rest and key not in names and not split) or g.get("prim", 0) >= len(m["primitives"]):
                missed += len(g.get("v") or [])
                continue
            prim = m["primitives"][g["prim"]]
            base = accessor(j, bin_, prim["attributes"]["POSITION"])
            b0 = built.setdefault((mi, g["prim"]), base.copy())
            rows = np.array(g["v"], dtype=np.float64).reshape(-1, 7)
            if not len(rows) and not (rest and g.get("n")):
                continue
            size = float(np.linalg.norm(b0.max(axis=0) - b0.min(axis=0))) or 1.0
            where = _find(b0, rows[:, 1:4], rows[:, 0].astype(np.int64), 0.002 * size)
            use = where >= 0
            missed += int((~use).sum())
            laid += int(use.sum())
            if rest:   # the shape keeps every key as it is (they are shifts); the face at rest shortens them
                _rest(j, bin_, prim, base, where[use], rows[use, 4:7], keys=key == BASIS)
                if g.get("n") and "NORMAL" in prim["attributes"]:   # the shape's normals as the editor showed them
                    nr = np.array(g["n"], dtype=np.float64).reshape(-1, 7)
                    wn = _find(b0, nr[:, 1:4], nr[:, 0].astype(np.int64), 0.002 * size)
                    ok = wn >= 0
                    if ok.any():
                        nn = accessor(j, bin_, prim["attributes"]["NORMAL"])
                        v = nr[ok, 4:7]
                        nn[wn[ok]] = v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-12)
                        prim["attributes"]["NORMAL"] = dense_accessor(j, bin_, nn)
                continue
            if split:   # the character's left is +x (glTF faces +z); a soft middle as the build splits them
                mid = float(b0[:, 0].min() + b0[:, 0].max()) / 2
                left = np.clip(0.5 + (rows[use, 1] - mid) / (0.008 * size), 0.0, 1.0)
                left = left * left * (3 - 2 * left)
                parts = [(key + "Left", left), (key + "Right", 1.0 - left)]
            else:
                parts = [(key, np.ones(int(use.sum())))]
            for kname, share in parts:
                tg = prim["targets"][names.index(kname)]
                dpos = accessor(j, bin_, tg["POSITION"])
                new = dpos.copy()
                np.add.at(new, where[use], rows[use, 4:7] * share[:, None])
                if "NORMAL" in tg:   # the light: the normals' displacement turned as the edit turns the surface
                    tris = _tris(j, bin_, prim, len(base))
                    dn = accessor(j, bin_, tg["NORMAL"])
                    dn += vertex_normals(base + new, tris) - vertex_normals(base + dpos, tris)
                    tg["NORMAL"] = sparse_accessor(j, bin_, dn, 1e-6)
                tg["POSITION"] = sparse_accessor(j, bin_, new)
    mesh = mesh_apply(j, bin_, edits.get("mesh")) if edits.get("mesh") else {"cut": 0, "filled": 0, "missed": 0}
    painted = _paint(j, bin_, tex_dir)
    write_glb(out_glb, j, bin_)
    return {"points": laid, "missed": missed, "painted": painted, "mesh": mesh, "bones": bones}


BASIS = "__basis"   # the edits of the face at rest (its base shape), under this name among the keys
SHAPE = "__shape"   # the body's shape at rest («Персонаж → Форма»): a nose made smaller, bumps smoothed - no key changed


# ---------------------------------------------------------------- the mesh by hand («Поза» → «▦ Сетка»): torn flaps
# taken away (their triangles), holes patched (a new primitive of its own colour over the hole's rim, its points copied
# from the rim's: weights, keys, normals). Kept by place, so a rebuilt model gets them again.
def raw_accessor(j, bin_, idx):
    """The accessor's data in its own component type (dense; sparse ones expanded)."""
    a = j["accessors"][idx]
    comps, count, dt = _N[a["type"]], a["count"], _NP[a["componentType"]]
    out = _view(j, bin_, a["bufferView"], a.get("byteOffset", 0), a["componentType"], comps, count) if "bufferView" in a \
        else np.zeros((count, comps), dt)
    sp = a.get("sparse")
    if sp:
        k = sp["count"]
        ii = _view(j, bin_, sp["indices"]["bufferView"], sp["indices"].get("byteOffset", 0), sp["indices"]["componentType"], 1, k)[:, 0]
        out[ii.astype(np.int64)] = _view(j, bin_, sp["values"]["bufferView"], sp["values"].get("byteOffset", 0), a["componentType"], comps, k)
    return out


def like_accessor(j, bin_, arr, like_idx, minmax=False):
    """A new dense accessor of arr in the type of accessor like_idx."""
    a = j["accessors"][like_idx]
    arr = np.ascontiguousarray(arr.astype(_NP[a["componentType"]]))
    acc = {"bufferView": _append(j, bin_, arr.tobytes()), "componentType": a["componentType"], "count": int(len(arr)), "type": a["type"]}
    if a.get("normalized"):
        acc["normalized"] = True
    if minmax:
        acc["min"], acc["max"] = [float(x) for x in arr.min(axis=0)], [float(x) for x in arr.max(axis=0)]
    j["accessors"].append(acc)
    return len(j["accessors"]) - 1


def _near(pos, pts, tol):
    """For each point, the vertices of pos within tol (a list of index arrays)."""
    try:
        from scipy.spatial import cKDTree
        t = cKDTree(pos)
        return [np.array(x, dtype=np.int64) for x in t.query_ball_point(pts, tol)]
    except ImportError:
        return [np.nonzero(np.linalg.norm(pos - p, axis=1) < tol)[0] for p in pts]


def _mesh_cut(j, bin_, m, cuts) -> tuple[int, int]:
    """Take the triangles given by their corners' places away (every copy of such a triangle). (taken, missed)."""
    taken = missed = 0
    for c in cuts:
        if c.get("prim", 0) >= len(m["primitives"]):
            missed += len(c.get("tris") or [])
            continue
        prim = m["primitives"][c["prim"]]
        pos = accessor(j, bin_, prim["attributes"]["POSITION"])
        tris = _tris(j, bin_, prim, len(pos))
        size = float(np.linalg.norm(pos.max(axis=0) - pos.min(axis=0))) or 1.0
        pts = np.array(c.get("tris") or [], dtype=np.float64).reshape(-1, 3)
        near = _near(pos, pts, 1e-4 * size)
        at = {}   # vertex -> the corners (cut point ids) it is
        for pi, vs in enumerate(near):
            for v in vs:
                at.setdefault(int(v), set()).add(pi)
        kill = np.zeros(len(tris), bool)
        for ti, (a, b, cc) in enumerate(tris):
            sa, sb, sc = at.get(int(a)), at.get(int(b)), at.get(int(cc))
            if not (sa and sb and sc):
                continue
            for t0 in {p // 3 for p in sa}:   # a cut triangle all three of whose corners are this one's
                if {3 * t0, 3 * t0 + 1, 3 * t0 + 2} <= (sa | sb | sc) and all(any(p // 3 == t0 for p in s) for s in (sa, sb, sc)):
                    kill[ti] = True
                    break
        n_cut = len(pts) // 3
        taken += int(kill.sum())
        missed += max(0, n_cut - int(kill.sum()))
        if kill.any():
            idx = tris[~kill].reshape(-1, 1)
            prim["indices"] = like_accessor(j, bin_, idx, prim["indices"]) if "indices" in prim else \
                like_accessor(j, bin_, idx.astype(np.uint32), _u32_scalar(j))
    return taken, missed


def _u32_scalar(j):
    j["accessors"].append({"componentType": U32, "count": 0, "type": "SCALAR"})   # a pattern only (its type)
    return len(j["accessors"]) - 1


def _mesh_fill(j, bin_, m, fills) -> tuple[int, int]:
    """Every patch: a new primitive over the hole's rim (its points found by place in any primitive of the mesh and
    copied: weights, keys, uv, normals), triangles as the editor made them, a material of the patch's colour."""
    made = missed = 0
    prims = m["primitives"]
    data = []   # per primitive: positions and the size
    for prim in prims:
        p = accessor(j, bin_, prim["attributes"]["POSITION"])
        data.append(p)
    size = float(max(np.linalg.norm(p.max(axis=0) - p.min(axis=0)) for p in data)) or 1.0
    for fl in fills:
        loop = np.array(fl.get("loop") or [], dtype=np.float64).reshape(-1, 3)
        if len(loop) < 3 or not fl.get("tris"):
            missed += 1
            continue
        src = []   # (primitive, vertex) of each rim point
        for q in loop:
            best = None
            for pi, p in enumerate(data):
                d = np.linalg.norm(p - q, axis=1)
                i = int(np.argmin(d))
                if d[i] < 1e-4 * size and (best is None or d[i] < best[2]):
                    best = (pi, i, d[i])
            src.append(best)
        if any(s is None for s in src):
            missed += 1
            continue
        tpl = prims[src[0][0]]
        attrs = {}
        for name, acc in tpl["attributes"].items():
            rows = []
            for pi, vi, _ in src:
                own = prims[pi]["attributes"].get(name)
                rows.append(raw_accessor(j, bin_, own)[vi] if own is not None else raw_accessor(j, bin_, acc)[0] * 0)
            attrs[name] = like_accessor(j, bin_, np.array(rows), acc, minmax=(name == "POSITION"))
        targets = []
        for ti, tg in enumerate(tpl.get("targets", [])):
            t = {}
            for name in tg:
                rows = np.array([accessor(j, bin_, prims[pi]["targets"][ti][name])[vi] if name in prims[pi]["targets"][ti] else np.zeros(3)
                                 for pi, vi, _ in src])
                t[name] = sparse_accessor(j, bin_, rows)
            targets.append(t)
        col = [float(x) for x in (fl.get("colour") or [0.6, 0.5, 0.4])][:3]
        j.setdefault("materials", []).append({"name": "patch", "doubleSided": True,
                                              "pbrMetallicRoughness": {"baseColorFactor": col + [1.0], "metallicFactor": 0.0, "roughnessFactor": 0.75}})
        tri = np.array(fl["tris"], dtype=np.uint32).reshape(-1, 1)
        j["accessors"].append({"bufferView": _append(j, bin_, tri.tobytes()), "componentType": U32, "count": int(len(tri)), "type": "SCALAR"})
        prims.append({"attributes": attrs, "indices": len(j["accessors"]) - 1, "material": len(j["materials"]) - 1, "mode": 4,
                      **({"targets": targets} if targets else {})})
        made += 1
    return made, missed


def mesh_apply(j, bin_, mesh_edits) -> dict:
    meshes = {m.get("name"): m for m in j.get("meshes", [])}
    out = {"cut": 0, "filled": 0, "missed": 0}
    for name, ed in (mesh_edits or {}).items():
        m = meshes.get(name)
        if m is None:
            out["missed"] += len(ed.get("cut", [])) + len(ed.get("fill", []))
            continue
        t, mi = _mesh_cut(j, bin_, m, ed.get("cut", []))
        f, mf = _mesh_fill(j, bin_, m, ed.get("fill", []))
        out["cut"] += t; out["filled"] += f; out["missed"] += mi + mf
    return out


def dense_accessor(j, bin_, arr, minmax=False):
    a = {"bufferView": _append(j, bin_, arr.astype(np.float32).tobytes()), "componentType": FLOAT, "count": int(arr.shape[0]), "type": "VEC3"}
    if minmax:
        a["min"], a["max"] = [float(x) for x in arr.min(axis=0)], [float(x) for x in arr.max(axis=0)]
    j["accessors"].append(a)
    return len(j["accessors"]) - 1


def _rest(j, bin_, prim, base, idx, off, keys=True):
    """The face at rest moved (an eyelid lowered over the iris): the primitive's places and normals, and every key that
    moves a point the same way made shorter by as much, so it still ends where it did (a blink closes the lowered
    lid where it closed before, not into the eyeball). A key moving it the other way keeps its length.
    keys=False (the shape): the keys stay as they are - shifts from wherever the point now is."""
    o = np.zeros_like(base)
    np.add.at(o, idx, off)
    nb = base + o
    tris = _tris(j, bin_, prim, len(base))
    for tg in prim.get("targets", []) if keys else []:
        d = accessor(j, bin_, tg["POSITION"])
        dot, dd = (d * o).sum(axis=1), (d * d).sum(axis=1)
        k = np.where((dot > 0) & (dd > 1e-20), np.minimum(dot / np.maximum(dd, 1e-20), 1.0), 0.0)
        if not np.any(k > 0):
            continue
        dn_ = d * (1 - k)[:, None]
        if "NORMAL" in tg:
            nd = accessor(j, bin_, tg["NORMAL"])
            nd += (vertex_normals(nb + dn_, tris) - vertex_normals(nb, tris)) - (vertex_normals(base + d, tris) - vertex_normals(base, tris))
            tg["NORMAL"] = sparse_accessor(j, bin_, nd, 1e-6)
        tg["POSITION"] = sparse_accessor(j, bin_, dn_)
    if "NORMAL" in prim["attributes"]:
        old = accessor(j, bin_, prim["attributes"]["NORMAL"])
        n = old + vertex_normals(nb, tris) - vertex_normals(base, tris)
        if not keys:   # the shape: the moved points' normals from the surface itself (the model's own normals can carry
            # a crease the shape never had: a skirt's fold smoothed away stayed dark), half way on the ring round them;
            # each the way its old normal pointed (a mesh wound inward). The editor's «Форма» lights them the same way.
            moved = np.linalg.norm(o, axis=1) > 1e-9
            on = np.linalg.norm(old, axis=1, keepdims=True)
            unit = np.divide(old, on, out=np.zeros_like(old), where=on > 1e-12)
            near = np.zeros(len(base), bool)
            near[_welded_ring(nb, tris, moved)] = True
            near &= ~moved
            geo = _side_normals(nb, tris, unit, moved | near)
            n[moved] = geo[moved]
            n[near] = geo[near] + unit[near]
        ln = np.linalg.norm(n, axis=1, keepdims=True)
        prim["attributes"]["NORMAL"] = dense_accessor(j, bin_, np.divide(n, ln, out=np.zeros_like(n), where=ln > 1e-12))
    prim["attributes"]["POSITION"] = dense_accessor(j, bin_, nb, minmax=True)


def _weld(pos):
    """Each vertex's place as one point (the vertices at one place - a UV seam, a lining - share it): point ids."""
    size = float(np.linalg.norm(pos.max(axis=0) - pos.min(axis=0))) or 1.0
    _, inv = np.unique(np.round(pos / (1e-6 * size)).astype(np.int64), axis=0, return_inverse=True)
    return inv.ravel()


def _welded_ring(pos, tris, moved):
    """The vertices on a triangle with a moved place (the vertices at one place counted as one)."""
    inv = _weld(pos)
    hot = np.zeros(inv.max() + 1, bool)
    hot[inv[moved]] = True
    t = hot[inv[tris]].any(axis=1)
    ring_pts = np.zeros_like(hot)
    ring_pts[inv[tris[t]].ravel()] = True
    return ring_pts[inv]


def _side_normals(pos, tris, unit, which):
    """For the vertices `which`: the normal from the triangles round their place (the vertices at one place counted as
    one: no line of light along a UV seam) that face the way the vertex's own triangles do - a skirt's outside and its
    lining at one place, wound the other way, kept apart (their sum is nothing: a normal of chance; the model's own
    normals there were no guide either). The way the model's normals go against the triangles' winding (a mesh wound
    inward, its normals out) is taken once for the whole primitive. The editor's «Форма» (shLight) does the same."""
    inv = _weld(pos)
    fn = np.cross(pos[tris[:, 1]] - pos[tris[:, 0]], pos[tris[:, 2]] - pos[tris[:, 0]])
    own = np.zeros_like(pos)
    for k in range(3):
        np.add.at(own, tris[:, k], fn)
    wind = -1.0 if float((own * unit).sum()) < 0 else 1.0
    P = inv[tris].ravel()
    order = np.argsort(P, kind="stable")
    tri_of, ps = order // 3, P[order]
    out = unit.copy()
    for v in np.nonzero(which)[0]:
        q = inv[v]
        ts = tri_of[np.searchsorted(ps, q):np.searchsorted(ps, q, side="right")]
        f = fn[ts]
        a = f[(f @ own[v]) > 0].sum(axis=0) if len(ts) else own[v]
        if float(a @ a) < 1e-30:
            a = own[v]
        ln = float(np.linalg.norm(a))
        if ln > 1e-15:
            out[v] = wind * a / ln
    return out


# ---------------------------------------------------------------- the bones' lengths («Персонаж → Форма» → «Длина кости»)
# A bone made longer or shorter along itself and the result made the skeleton's rest: the skin under the bone stretches
# along it (by its weights, from the bone's head to its tail), every bone below it and the skin on them move on by the
# difference, the joints' places and their inverse bind matrices are written anew. The keys stay (shifts), the
# weights and the UVs too; nothing is added. Kept as {bone, s, tail (bone-local)} and laid again after a rebuild.
def _local(n):
    if "matrix" in n:
        return np.array(n["matrix"], dtype=np.float64).reshape(4, 4).T
    t = np.array(n.get("translation", [0, 0, 0]), dtype=np.float64)
    x, y, z, w = n.get("rotation", [0, 0, 0, 1])
    s = np.array(n.get("scale", [1, 1, 1]), dtype=np.float64)
    R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    M = np.eye(4)
    M[:3, :3] = R * s
    M[:3, 3] = t
    return M


def _globals(j):
    """Every node's matrix in the scene at rest, and its parent."""
    nodes = j.get("nodes", [])
    parent = {c: i for i, n in enumerate(nodes) for c in n.get("children", [])}
    G = {}

    def g(i):
        if i not in G:
            G[i] = g(parent[i]) @ _local(nodes[i]) if i in parent else _local(nodes[i])
        return G[i]
    for i in range(len(nodes)):
        g(i)
    return G, parent


def _mat4_accessor(j, bin_, mats):
    """A new MAT4 float accessor (glTF's column-major) of (n, 4, 4) row-major matrices."""
    arr = np.ascontiguousarray(np.transpose(mats, (0, 2, 1)).reshape(-1, 16).astype(np.float32))
    j["accessors"].append({"bufferView": _append(j, bin_, arr.tobytes()), "componentType": FLOAT, "count": int(len(arr)), "type": "MAT4"})
    return len(j["accessors"]) - 1


def _skinned(j, bin_):
    """The skinned primitives: [{prim, skin, pos, J (skin-local joint index, n x k), W (n x k)}] (each primitive once)."""
    out, seen = [], set()
    for n in j.get("nodes", []):
        if "mesh" not in n or "skin" not in n:
            continue
        for prim in j["meshes"][n["mesh"]]["primitives"]:
            a = prim["attributes"]
            if id(prim) in seen or "JOINTS_0" not in a or "WEIGHTS_0" not in a:
                continue
            seen.add(id(prim))
            Js, Ws = [accessor(j, bin_, a["JOINTS_0"])], [accessor(j, bin_, a["WEIGHTS_0"])]
            if "JOINTS_1" in a and "WEIGHTS_1" in a:
                Js.append(accessor(j, bin_, a["JOINTS_1"]))
                Ws.append(accessor(j, bin_, a["WEIGHTS_1"]))
            W = np.concatenate(Ws, axis=1)
            W = W / np.maximum(W.sum(axis=1, keepdims=True), 1e-12)
            out.append({"prim": prim, "skin": n["skin"], "pos": accessor(j, bin_, a["POSITION"]),
                        "J": np.concatenate(Js, axis=1).astype(np.int64), "W": W, "moved": False})
    return out


def _set_translation(n, d):
    if "matrix" in n:
        m = list(n["matrix"])
        for k in range(3):
            m[12 + k] = float(m[12 + k] + d[k])
        n["matrix"] = m
    else:
        n["translation"] = [float(x) for x in np.array(n.get("translation", [0, 0, 0]), dtype=np.float64) + d]


def bone_frame(j, bin_, b, tail=None, G=None, kids=None, data=None):
    """(head, unit axis, length) of node b at rest: toward tail (bone-local) when given, else toward the child joint
    most along the bone's own y (Blender's bones point along it), else along y as far as the skin it holds most."""
    if G is None:
        G, parent = _globals(j)
        kids = {}
        for c, p in parent.items():
            kids.setdefault(p, []).append(c)
    Gb = G[b]
    J = Gb[:3, 3]
    if tail is not None:
        T = (Gb @ np.array([*tail, 1.0]))[:3]
    else:
        joints = {x for sk in j.get("skins", []) for x in sk["joints"]}
        y = Gb[:3, 1] / (np.linalg.norm(Gb[:3, 1]) or 1.0)
        ks = [c for c in (kids or {}).get(b, []) if c in joints and np.linalg.norm(G[c][:3, 3] - J) > 1e-6]
        if ks:
            c = max(ks, key=lambda c: float(np.dot((G[c][:3, 3] - J) / np.linalg.norm(G[c][:3, 3] - J), y)))
            T = G[c][:3, 3]
        else:   # a chain's last bone: as far along it as the skin it holds most
            far = 0.0
            for e in data or _skinned(j, bin_):
                sk = j["skins"][e["skin"]]
                if b not in sk["joints"]:
                    continue
                k = sk["joints"].index(b)
                w = (e["W"] * (e["J"] == k)).sum(axis=1)
                if (w > .3).any():
                    far = max(far, float(((e["pos"][w > .3] - J) @ y).max()))
            T = J + y * max(far, 1e-4)
    a = T - J
    L = float(np.linalg.norm(a))
    return J, (a / L if L > 1e-9 else np.array([0.0, 1.0, 0.0])), L


def bones_apply(j, bin_, ops) -> dict:
    """ops: [{bone (node name), s (length factor, 1 = as built), tail (bone-local, optional)}] laid in the skeleton's
    order (a bone's parent first). {"bones": how many, "missed": names not found}."""
    nodes = j.get("nodes", [])
    by = {n.get("name"): i for i, n in enumerate(nodes)}
    G, parent = _globals(j)
    kids = {}
    for c, p in parent.items():
        kids.setdefault(p, []).append(c)
    depth = lambda i: 0 if i not in parent else 1 + depth(parent[i])  # noqa: E731
    data = _skinned(j, bin_)
    skins = [{"joints": np.array(sk["joints"], dtype=np.int64),
              "ibm": (accessor(j, bin_, sk["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
                      if "inverseBindMatrices" in sk else np.tile(np.eye(4), (len(sk["joints"]), 1, 1))),
              "changed": False} for sk in j.get("skins", [])]
    done, missed = 0, []
    for op in sorted(ops, key=lambda o: depth(by[o["bone"]]) if o.get("bone") in by else 0):
        b, s = by.get(op.get("bone")), float(op.get("s", 1.0))
        if b is None:
            missed.append(op.get("bone"))
            continue
        if abs(s - 1.0) < 1e-6:
            continue
        J, a, L = bone_frame(j, bin_, b, op.get("tail"), G, kids, data)
        if L < 1e-6:
            missed.append(op.get("bone"))
            continue
        below = set()
        st = [b]
        while st:
            for c in kids.get(st.pop(), []):
                below.add(c)
                st.append(c)
        d = (s - 1.0) * L * a   # how far everything below the bone goes
        for e in data:
            sk = skins[e["skin"]]
            jn = sk["joints"][e["J"]]   # (n, k) node indices
            wb = (e["W"] * (jn == b)).sum(axis=1)
            wd = (e["W"] * np.isin(jn, list(below))).sum(axis=1) if below else np.zeros(len(jn))
            hit = (wb > 0) | (wd > 0)
            if not hit.any():
                continue
            B = np.stack([G[int(x)] for x in sk["joints"]]) @ sk["ibm"]   # each joint's bind (mesh -> scene at rest)
            Bv = np.einsum("nk,nkij->nij", e["W"][hit], B[e["J"][hit]])
            p = e["pos"][hit]
            world = np.einsum("nij,nj->ni", Bv[:, :3, :3], p) + Bv[:, :3, 3]
            t = np.clip((world - J) @ a, 0.0, L)
            dv = (wb[hit] * (s - 1.0) * t)[:, None] * a[None, :] + wd[hit][:, None] * d[None, :]
            e["pos"][hit] = p + np.linalg.solve(Bv[:, :3, :3], dv[:, :, None])[:, :, 0]
            e["moved"] = True
        if below:
            lin = G[b][:3, :3]
            for c in kids.get(b, []):
                _set_translation(nodes[c], np.linalg.solve(lin, d))
            G2, _ = _globals(j)
            for sk in skins:
                for k, x in enumerate(sk["joints"]):
                    if int(x) in below:
                        sk["ibm"][k] = np.linalg.inv(G2[int(x)]) @ G[int(x)] @ sk["ibm"][k]
                        sk["changed"] = True
            G = G2
        done += 1
    for e in data:
        if not e["moved"]:
            continue
        prim = e["prim"]
        old = accessor(j, bin_, prim["attributes"]["POSITION"])
        if "NORMAL" in prim["attributes"]:
            tris = _tris(j, bin_, prim, len(old))
            n = accessor(j, bin_, prim["attributes"]["NORMAL"]) + vertex_normals(e["pos"], tris) - vertex_normals(old, tris)
            ln = np.linalg.norm(n, axis=1, keepdims=True)
            prim["attributes"]["NORMAL"] = dense_accessor(j, bin_, np.divide(n, ln, out=np.zeros_like(n), where=ln > 1e-12))
        prim["attributes"]["POSITION"] = dense_accessor(j, bin_, e["pos"], minmax=True)
    for sk, raw in zip(skins, j.get("skins", [])):
        if sk["changed"]:
            raw["inverseBindMatrices"] = _mat4_accessor(j, bin_, sk["ibm"])
    return {"bones": done, "missed": missed}


def prim_positions(glb) -> dict:
    """{(mesh name, primitive): rest places} of every primitive of a GLB."""
    j, bin_ = read_glb(glb)
    return {(m.get("name"), pi): accessor(j, bin_, prim["attributes"]["POSITION"])
            for m in j.get("meshes", []) for pi, prim in enumerate(m["primitives"])}


def skin_mesh(pos: dict):
    """The character's skin: the glTF mesh with the most vertices (as the fitting room takes it), its name."""
    tot = {}
    for (m, _), p in pos.items():
        tot[m] = tot.get(m, 0) + len(p)
    return max(tot, key=tot.get) if tot else None


def _as_built(groups, now: dict, built: dict) -> list:
    """The editor's rows find their points again by where they were as built: a row whose sent place is its vertex's
    place in the model shown (now) takes that vertex's place in the model as built (its index is the same), so an edit
    on a point the earlier edits moved is still found after a rebuild."""
    out = []
    for g in groups or []:
        key = (g.get("mesh"), g.get("prim", 0))
        cur, b0 = now.get(key), built.get(key)
        rows = [list(r) for r in g.get("v") or []]
        nrows = [list(r) for r in g.get("n") or []]
        if cur is not None and b0 is not None and len(cur) == len(b0):
            size = float(np.linalg.norm(cur.max(axis=0) - cur.min(axis=0))) or 1.0
            for r in rows + nrows:
                i = int(r[0])
                if 0 <= i < len(cur) and np.linalg.norm(cur[i] - np.array(r[1:4])) < 1e-4 * size:
                    r[1:4] = [round(float(x), 7) for x in b0[i]]
        out.append({**g, "v": rows, **({"n": nrows} if nrows else {})})
    return out


def remask(rigged: Path, before: dict) -> dict:
    """The pieces' masks (<piece>.mask.json beside the character: places of its skin at rest, thousandths) moved with
    the skin: an entry on a vertex the edits moved goes where that vertex is now (the press it carries kept), so a
    helmet still hides the head it hid. {"masks": files changed, "entries": entries moved, "moved": the skin's vertices
    that moved, "near": the pieces lying over the moved skin (to fit again)}."""
    rigged = Path(rigged)
    after = prim_positions(rigged)
    skin = skin_mesh(after)
    olds, news = [], []
    for (m, p), q in after.items():
        if m == skin and (m, p) in before and len(before[(m, p)]) == len(q):
            olds.append(before[(m, p)])
            news.append(q)
    if not olds:
        return {"masks": 0, "entries": 0, "moved": 0, "near": []}
    olds, news = np.concatenate(olds), np.concatenate(news)
    mv = np.linalg.norm(news - olds, axis=1) > 2e-4
    out = {"masks": 0, "entries": 0, "moved": int(mv.sum()), "near": []}
    if not mv.any():
        return out
    from scipy.spatial import cKDTree
    tree = cKDTree(olds[mv] * 1000.0)
    new_k = np.round(news[mv] * 1000.0).astype(np.int64)
    for f in sorted(rigged.parent.glob("*/*.mask.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, list) or not data:
            continue
        pts = np.array([e[:3] for e in data], dtype=np.float64)
        d, k = tree.query(pts, distance_upper_bound=0.75)
        hit = np.nonzero(np.isfinite(d))[0]
        if not len(hit):
            continue
        for i in hit:
            data[i] = [int(x) for x in new_k[k[i]]] + list(data[i][3:])
        f.write_text(json.dumps(data), encoding="utf-8")
        out["masks"] += 1
        out["entries"] += int(len(hit))
    out["near"] = pieces_near(rigged, news[mv], np.linalg.norm(news - olds, axis=1)[mv])
    return out


def pieces_near(rigged: Path, pts, how_far, reach=0.03) -> list:
    """The pieces put on the character (armor/, clothes/, weapons/: <item>.glb) lying within reach (metres) of the skin
    that moved more than 1.5 mm: they were fitted to the old shape - fit them again. Bounding boxes first (the GLB's
    header), the piece's points only when its box is near."""
    pts = np.asarray(pts)[np.asarray(how_far) > 1.5e-3]
    if not len(pts):
        return []
    from scipy.spatial import cKDTree
    tree = cKDTree(pts)
    lo, hi = pts.min(axis=0) - reach, pts.max(axis=0) + reach
    out = []
    for f in sorted(Path(rigged).parent.glob("*/*.glb")):
        if f.name.endswith(".src.glb") or f.parent.name.endswith("_backup"):
            continue
        try:
            with f.open("rb") as fh:
                b = fh.read(20)
                head = json.loads(fh.read(struct.unpack("<I", b[12:16])[0]))
        except (OSError, ValueError, struct.error):
            continue
        boxes = [(np.array(head["accessors"][p["attributes"]["POSITION"]].get("min") or [-1e9] * 3),
                  np.array(head["accessors"][p["attributes"]["POSITION"]].get("max") or [1e9] * 3))
                 for m in head.get("meshes", []) for p in m["primitives"] if "POSITION" in p.get("attributes", {})]
        if not any(((bmax + reach) >= lo).all() and ((bmin - reach) <= hi).all() for bmin, bmax in boxes):
            continue
        q = np.concatenate([x for x in prim_positions(f).values()]) if boxes else np.zeros((0, 3))
        if len(q) and np.isfinite(tree.query(q[:: max(1, len(q) // 20000)], distance_upper_bound=reach)[0]).any():
            out.append(f"{f.parent.name}/{f.stem}")
    return out


def key_data(glb, key) -> list:
    """[{mesh, prim, pi, pd, ni, nd}]: the key's displacement in every primitive, sparse (indices, flat values) for
    positions and normals."""
    j, bin_ = read_glb(glb)
    out = []
    for m in j.get("meshes", []):
        names = (m.get("extras") or {}).get("targetNames") or []
        if key not in names:
            continue
        t = names.index(key)
        for pi, prim in enumerate(m["primitives"]):
            tg = prim["targets"][t]
            g = {"mesh": m.get("name"), "prim": pi}
            for a, (ki, kd) in (("POSITION", ("pi", "pd")), ("NORMAL", ("ni", "nd"))):
                if a in tg:
                    d = accessor(j, bin_, tg[a])
                    nz = np.nonzero(np.abs(d).max(axis=1) > 0)[0]
                    g[ki], g[kd] = nz.tolist(), [round(float(x), 7) for x in d[nz].ravel()]
            out.append(g)
    return out


def paths(rigged: Path):
    rigged = Path(rigged)
    import landmarks as LM
    return rigged.with_name(LM._stem(rigged) + "_face_edits.json"), rigged.with_name(rigged.stem + ".noedit.glb")


def tex_dir(rigged: Path) -> Path:
    import landmarks as LM
    return Path(rigged).with_name(LM._stem(rigged) + "_tex")


def paint_save(rigged: Path, layers: list, reset: bool = False) -> dict:
    """layers: [{name: the image's name, png: base64 RGBA, the strokes since the model was loaded}] laid over the kept
    layer of that image (or the layers all gone: reset); then the model made again from the one as built."""
    import base64
    from io import BytesIO
    from PIL import Image
    rigged = Path(rigged)
    d = tex_dir(rigged)
    if reset and d.is_dir():
        for f in d.glob("*.png"):
            f.unlink()
    for L in layers or []:
        d.mkdir(exist_ok=True)
        top = Image.open(BytesIO(base64.b64decode(L["png"]))).convert("RGBA")
        f = d / f"{_safe(L.get('name') or '')}.png"
        if f.exists():
            old = Image.open(f).convert("RGBA")
            if old.size != top.size:
                old = old.resize(top.size, Image.BILINEAR)
            top = Image.alpha_composite(old, top)
        top.save(f)
    edits = load(rigged)
    base = _base(rigged, edits)
    res = apply(base, rigged, edits, d)
    _mark(edits, rigged)
    paths(rigged)[0].write_text(json.dumps(edits, ensure_ascii=False), encoding="utf-8")
    return {**res, "layers": sorted(f.stem for f in d.glob("*.png")) if d.is_dir() else []}


def _sig(p: Path):
    st = p.stat()
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


def _applied(edits: dict, rigged: Path):
    """The signature of this model file when the edits were last laid on it. The edits file is the character's, shared by
    its two skeletons (<name>_landmarks_rigged.glb and <name>_rigged.glb): each keeps its own ("applied_by"), so laying
    them on one never makes the other's edited model its «as built». Files of before: their one "applied"."""
    by = edits.get("applied_by")
    return by.get(Path(rigged).name) if isinstance(by, dict) else edits.get("applied")


def _mark(edits: dict, rigged: Path):
    s = _sig(Path(rigged))
    edits["applied"] = s
    edits.setdefault("applied_by", {})[Path(rigged).name] = s


def load(rigged: Path) -> dict:
    f = paths(rigged)[0]
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {"version": 1, "keys": {}}
    except (OSError, ValueError):
        return {"version": 1, "keys": {}}


def _base(rigged: Path, edits: dict) -> Path:
    """The model as built: the kept copy, or - when the rigged GLB is not the one the edits were last laid on (a
    rebuild wrote it) - the rigged GLB itself, kept now."""
    noedit = paths(rigged)[1]
    if not noedit.exists() or _applied(edits, rigged) != _sig(rigged):
        shutil.copy2(rigged, noedit)
    return noedit


def merge(edits: dict, key: str, groups: list) -> int:
    """Add the session's offsets (the editor's changes since it loaded the model) to the stored ones of the key."""
    store = edits.setdefault("keys", {}).setdefault(key, [])
    n = 0
    for g in groups:
        old = next((x for x in store if x["mesh"] == g["mesh"] and x["prim"] == g["prim"]), None)
        if old is None:
            old = {"mesh": g["mesh"], "prim": g["prim"], "v": []}
            store.append(old)
        by = {int(r[0]): r for r in old["v"]}
        for r in g.get("v") or []:
            i = int(r[0])
            if i in by:
                by[i] = by[i][:4] + [round(by[i][4 + k] + r[4 + k], 7) for k in range(3)]
            else:
                by[i] = [i] + [round(x, 7) for x in r[1:7]]
            n += 1
        old["v"] = [r for r in by.values() if max(abs(x) for x in r[4:7]) > 1e-9]
        if g.get("n"):   # the shape's normals as the editor showed them: the newest one of a vertex wins
            byn = {int(r[0]): r for r in old.get("n") or []}
            for r in g["n"]:
                byn[int(r[0])] = [int(r[0])] + [round(float(x), 7) for x in r[1:7]]
            old["n"] = list(byn.values())
    edits["keys"][key] = [g for g in store if g["v"] or g.get("n")]
    if not edits["keys"][key]:
        del edits["keys"][key]
    return n


def save(rigged: Path, changes: dict, reset=None) -> dict:
    """changes: {key: [groups]} from the editor (offsets since it loaded the model); reset: keys whose edits go.
    Writes the edits file and the rigged GLB with every edit laid on the model as built."""
    rigged = Path(rigged)
    edits = load(rigged)
    base = _base(rigged, edits)
    for k in reset or []:
        (edits.get("keys") or {}).pop(k, None)
    now, built = prim_positions(rigged), prim_positions(base)
    n = sum(merge(edits, k, _as_built(g, now, built)) for k, g in (changes or {}).items())
    res = apply(base, rigged, edits, tex_dir(rigged))
    _mark(edits, rigged)
    paths(rigged)[0].write_text(json.dumps(edits, ensure_ascii=False), encoding="utf-8")
    try:   # the face at rest moved: the pieces' masks follow the skin
        res["masks"] = remask(rigged, now)
    except Exception as e:  # noqa: BLE001 — the edits are saved; a mask left as it was only shows the skin there
        res["masks"] = {"error": str(e)}
    return {**res, "sent": n, "keys": sorted(edits.get("keys") or {})}


def shape_save(rigged: Path, changes=None, bones=None, reset: bool = False) -> dict:
    """«Персонаж → Форма»: changes - the shape's rows from the editor ([{mesh, prim, v}], offsets since it loaded the
    model); bones - the bones' lengths, the whole list ([{bone, s, tail}], None: as they were); reset - the shape and
    the bones as built. The model made again from the one as built, the pieces' masks moved with the skin.
    {..., "sent", "masks": remask's answer, "bones": the list kept}."""
    rigged = Path(rigged)
    edits = load(rigged)
    base = _base(rigged, edits)
    if reset:
        (edits.get("keys") or {}).pop(SHAPE, None)
        edits.pop("bones", None)
    if bones is not None:
        keep = [{"bone": str(b["bone"]), "s": round(float(b.get("s", 1.0)), 5),
                 **({"tail": [round(float(x), 6) for x in b["tail"]]} if b.get("tail") is not None else {})}
                for b in bones if b.get("bone") and abs(float(b.get("s", 1.0)) - 1.0) > 1e-4]
        if keep:
            edits["bones"] = keep
        else:
            edits.pop("bones", None)
    now, built = prim_positions(rigged), prim_positions(base)
    n = merge(edits, SHAPE, _as_built(changes, now, built)) if changes else 0
    res = apply(base, rigged, edits, tex_dir(rigged))
    _mark(edits, rigged)
    paths(rigged)[0].write_text(json.dumps(edits, ensure_ascii=False), encoding="utf-8")
    try:
        masks = remask(rigged, now)
    except Exception as e:  # noqa: BLE001
        masks = {"error": str(e), "near": []}
    return {**res, "sent": n, "masks": masks, "bones_kept": edits.get("bones") or [],
            "shape_points": sum(len(g["v"]) for g in (edits.get("keys") or {}).get(SHAPE, []))}


def shape_state(rigged: Path) -> dict:
    """What the editor needs to show «before / after»: the bones' lengths kept, and how far each skin vertex is now
    from where it was as built (sparse: indices and float32 shifts in base64, per primitive of the skin)."""
    import base64
    rigged = Path(rigged)
    edits = load(rigged)
    noedit = paths(rigged)[1]
    out = {"bones": edits.get("bones") or [], "shape_points": sum(len(g["v"]) for g in (edits.get("keys") or {}).get(SHAPE, [])),
           "delta": []}
    if not noedit.exists() or _applied(edits, rigged) != _sig(rigged):
        return out   # (the model is as built: no shift)
    now, built = prim_positions(rigged), prim_positions(noedit)
    nown, builtn = prim_normals(rigged), prim_normals(noedit)
    skin = skin_mesh(now)
    b64 = lambda a: base64.b64encode(np.ascontiguousarray(a).tobytes()).decode("ascii")  # noqa: E731
    for (m, p), q in now.items():
        b0 = built.get((m, p))
        if m != skin or b0 is None or len(b0) != len(q):
            continue
        d = q - b0
        nz = np.nonzero(np.abs(d).max(axis=1) > 1e-7)[0].astype(np.uint32)
        g = {"mesh": m, "prim": p, "i": b64(nz), "d": b64(d[nz].astype(np.float32))}
        n1, n0 = nown.get((m, p)), builtn.get((m, p))
        if n1 is not None and n0 is not None and len(n1) == len(n0):   # and the normals as built where they changed
            nn = np.nonzero(np.abs(n1 - n0).max(axis=1) > 1e-5)[0].astype(np.uint32)
            g.update(ni=b64(nn), n=b64(n0[nn].astype(np.float32)))
        if len(nz) or g.get("ni"):
            out["delta"].append(g)
    return out


def prim_normals(glb) -> dict:
    """{(mesh name, primitive): normals} of every primitive of a GLB that has them."""
    j, bin_ = read_glb(glb)
    return {(m.get("name"), pi): accessor(j, bin_, prim["attributes"]["NORMAL"])
            for m in j.get("meshes", []) for pi, prim in enumerate(m["primitives"]) if "NORMAL" in prim["attributes"]}


def mesh_save(rigged: Path, cut: dict, fill: dict, reset: bool = False) -> dict:
    """cut: {mesh: [{prim, tris: flat corner places}]}, fill: {mesh: [{loop, tris, colour}]} from the editor, added to
    the kept ones (or all gone: reset); the model made again from the one as built."""
    rigged = Path(rigged)
    edits = load(rigged)
    base = _base(rigged, edits)
    if reset:
        edits.pop("mesh", None)
    store = edits.setdefault("mesh", {})
    n = 0
    for name, cs in (cut or {}).items():
        store.setdefault(name, {}).setdefault("cut", []).extend(cs); n += sum(len(c.get("tris") or []) // 3 for c in cs)
    for name, fs in (fill or {}).items():
        store.setdefault(name, {}).setdefault("fill", []).extend(fs); n += len(fs)
    if not store:
        edits.pop("mesh", None)
    res = apply(base, rigged, edits, tex_dir(rigged))
    _mark(edits, rigged)
    paths(rigged)[0].write_text(json.dumps(edits, ensure_ascii=False), encoding="utf-8")
    return {**res, "sent": n}


def reapply(rigged: Path):
    """After a rebuild: the edits kept for this character laid on the new model (their points found by place).
    None when there are none."""
    rigged = Path(rigged)
    edits = load(rigged)
    painted = tex_dir(rigged).is_dir() and any(tex_dir(rigged).glob("*.png"))
    if not edits.get("keys") and not painted and not edits.get("mesh") and not edits.get("bones"):
        return None
    base = _base(rigged, edits)
    res = apply(base, rigged, edits, tex_dir(rigged))
    _mark(edits, rigged)
    paths(rigged)[0].write_text(json.dumps(edits, ensure_ascii=False), encoding="utf-8")
    return {**res, "keys": sorted(edits.get("keys") or {})}
