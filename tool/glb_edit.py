"""A skinned GLB's mesh edited in place without Blender: positions, normals, joints/weights and faces of its skinned
primitives as numpy arrays, written back into the same file (pictures, skin, nodes and everything else stay byte for
byte). Used by knife_cloth.py (the cloth finish after the knife's fit).

    J, views, prims = load(path)      # prims: [{p, names, V, F, J, W}] (positions in the file's own frame)
    ... change q["V"], q["J"], q["W"], q["F"] ...
    save(path, J, views, prims)
"""
import numpy as np
from scipy.spatial import cKDTree

import tex_transfer as TT

CT = {5121: np.uint8, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}


def _view(J, views, ai, ncomp):
    a = J["accessors"][ai]
    bv = J["bufferViews"][a["bufferView"]]
    dt = np.dtype(CT[a["componentType"]])
    st = bv.get("byteStride", dt.itemsize * ncomp)
    return a, dt, st, a.get("byteOffset", 0)


def get(J, views, ai, ncomp):
    a, dt, st, off = _view(J, views, ai, ncomp)
    raw = np.frombuffer(views[a["bufferView"]], np.uint8)[off:off + st * a["count"]].reshape(a["count"], st)
    out = raw[:, :dt.itemsize * ncomp].copy().view(dt).reshape(a["count"], ncomp).astype(float)
    if a.get("normalized") and dt != np.float32:
        out /= np.iinfo(dt).max
    return out


def put(J, views, ai, arr, ncomp, minmax=False):
    a, dt, st, off = _view(J, views, ai, ncomp)
    buf = bytearray(views[a["bufferView"]])
    v = np.asarray(arr, float)
    if a.get("normalized") and dt != np.float32:
        v = np.round(v * np.iinfo(dt).max)
    v = v.astype(dt)
    for i in range(len(v)):
        buf[off + i * st: off + i * st + dt.itemsize * ncomp] = v[i].tobytes()
    views[a["bufferView"]] = bytes(buf)
    if minmax:
        a["min"] = v.min(0).tolist()
        a["max"] = v.max(0).tolist()


def indices(J, views, ai):
    a = J["accessors"][ai]
    dt = np.dtype(CT[a["componentType"]])
    off = a.get("byteOffset", 0) // dt.itemsize
    return np.frombuffer(views[a["bufferView"]], dt)[off:off + a["count"]].reshape(-1, 3).astype(np.int64)


def set_indices(J, views, q, F):
    """a primitive's faces replaced (a new buffer view; none left: one degenerate triangle - an empty accessor stops
    Godot loading the file)"""
    F2 = np.asarray(F, np.uint32).reshape(-1)
    if not len(F2):
        F2 = np.zeros(3, np.uint32)
    data = F2.tobytes()
    J["bufferViews"].append({"buffer": 0, "byteLength": len(data), "target": 34963})
    views.append(data)
    J["accessors"][q["p"]["indices"]].update({"bufferView": len(J["bufferViews"]) - 1, "byteOffset": 0, "componentType": 5125,
                                              "count": int(F2.size)})
    for k in ("min", "max"):
        J["accessors"][q["p"]["indices"]].pop(k, None)


def load(path):
    J, views = TT.read_glb(path)
    prims = []
    for n in J["nodes"]:
        if "mesh" not in n or "skin" not in n:
            continue   # (a rig's bone-shape mesh: not the piece)
        names = [J["nodes"][j].get("name", "") for j in J["skins"][n["skin"]]["joints"]]
        for p in J["meshes"][n["mesh"]]["primitives"]:
            at = p["attributes"]
            prims.append({"p": p, "names": names, "V": get(J, views, at["POSITION"], 3), "F": indices(J, views, p["indices"]),
                          "J": get(J, views, at["JOINTS_0"], 4).astype(int), "W": get(J, views, at["WEIGHTS_0"], 4)})
    return J, views, prims


def save(path, J, views, prims, normals=None):
    """positions, joints, weights back; normals: an array for all prims' vertices (or None: kept)"""
    o = 0
    for q in prims:
        at = q["p"]["attributes"]
        n = len(q["V"])
        put(J, views, at["POSITION"], q["V"], 3, True)
        put(J, views, at["JOINTS_0"], q["J"], 4)
        put(J, views, at["WEIGHTS_0"], q["W"], 4)
        if normals is not None and at.get("NORMAL") is not None:
            put(J, views, at["NORMAL"], normals[o:o + n], 3)
        o += n
    TT.write_glb(path, J, views)


def joined(prims):
    """(all positions, all faces) of the prims as one mesh"""
    P = np.vstack([q["V"] for q in prims])
    off = np.cumsum([0] + [len(q["V"]) for q in prims[:-1]])
    F = np.vstack([q["F"] + o for q, o in zip(prims, off)])
    return P, F


def welded_normals(P, F):
    """vertex normals with the vertices at one place welded (a glTF splits every seam); also the weld ids"""
    _, wid = np.unique(np.round(P / 1e-5).astype(np.int64), axis=0, return_inverse=True)
    wid = wid.ravel()
    fn = np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]])
    vn = np.zeros((wid.max() + 1, 3))
    for a in range(3):
        np.add.at(vn, wid[F[:, a]], fn)
    vn = vn[wid]
    return vn / np.maximum(np.linalg.norm(vn, axis=1), 1e-12)[:, None], wid


def first_hit(S0, D, cloud, reach, step=.0015, tol=.003, last=False, layer=.035):
    """along S0 + t D (t in 0..reach): the first t (last=True: the last within `layer` past the first) whose point lies
    within tol of the point cloud; nan where none"""
    tree = cKDTree(cloud)
    hit = np.full(len(S0), np.nan)
    first = np.full(len(S0), np.nan)
    for t in np.arange(0, reach, step):
        todo = (np.isnan(first) | (t <= first + layer)) if last else np.isnan(hit)
        if not todo.any():
            break
        d, _ = tree.query(S0[todo] + t * D[todo], distance_upper_bound=tol)
        idx = np.where(todo)[0][np.isfinite(d)]
        hit[idx] = t
        first[idx] = np.where(np.isnan(first[idx]), t, first[idx])
    return hit
