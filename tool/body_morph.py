"""A body morph (a glTF morph target, e.g. «muscle») for a landmark-rigged character, made from another body of the
same character with another build (a wiry archer and his muscular twin), and carried onto the pieces he wears - so the
game turns one dial (MeshInstance3D.set_blend_shape_value by the target's name on the body and on every piece).
Pilot 2026-12-03 (docs/Solve problems/2026-12-03_muscle-morph); no Blender, numpy + scipy (env sf3d).

    python body_morph.py register <thin rigged.glb> <other rigged.glb> <out dir>     -> <out>/reg.npz, report.json
    python body_morph.py body <rigged or clips.glb> <out.glb> <out dir> [name=muscle]   the body's GLB + the target
    python body_morph.py piece <piece.glb> <out.glb> <out dir> cloth|rigid [name]       a worn piece + the target

register: the other body carried onto the thin one's skeleton by its own skin weights (each bone's head onto the other's,
turned onto its direction, stretched along it: the morph adds volume, never moves a joint), then the thin body's own
mesh brought onto that surface by non-rigid ICP (Amberg et al. 2007: an affine per vertex, neighbours alike), weighted:
both ways (each thin vertex to the other surface along its normal, each of the other body's points pulling the thin
surface: grooves between the abdominals are reached), rings of landmarks round the joints and along the limbs (rays
from the bone line on both bodies), the face, the hands and the feet held (3 cm fall-off along the skin), stiff to soft.
Then where a triangle turned over (a loincloth's edges in other places) the deltas there are smoothed till none does.
Measured on archer_wiry_1 / man_muscul: 0.33 mm from the thin morph to the muscular body, 0.46 mm back, 0 folds, ~80 s.
body: the target appended to every primitive of the body mesh (dense POSITION + NORMAL), name to targetNames; the
other targets (the face's) and meshes as they were. A glTF vertex finds its delta by its rest place (within 0.01 mm).
piece: cloth = the nearest skin's deltas (8 points, inverse distance), full within 4 cm of the skin, none past 8 cm,
smoothed over the piece; rigid (a plate on one bone) = one smooth taper field fitted to those deltas (scale across and
in depth about the piece's middle, linear in height, depth shift, height shift) plus the 98th percentile of what the
skin under it still needs outward - it never bulges, its straps and buckles go with it.
"""
import json
import struct
import sys
import time
from pathlib import Path

import numpy as np
import scipy.sparse as sp
from scipy.sparse.csgraph import connected_components, dijkstra  # noqa: F401
from scipy.sparse.linalg import factorized
from scipy.spatial import cKDTree

CT = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


class GLB:
    def __init__(self, path):
        b = open(path, "rb").read()
        n = struct.unpack("<I", b[12:16])[0]
        self.j = json.loads(b[20:20 + n])
        off = 20 + n
        bn = struct.unpack("<I", b[off:off + 4])[0]
        self.bin = bytearray(b[off + 8:off + 8 + bn])

    def _view(self, bv_i, ctype, count, ncomp, byte_offset=0):
        bv = self.j["bufferViews"][bv_i]
        dt = np.dtype(CT[ctype])
        start = bv.get("byteOffset", 0) + byte_offset
        stride = bv.get("byteStride", 0)
        esz = dt.itemsize * ncomp
        if stride and stride != esz:
            raw = np.frombuffer(self.bin, dtype=np.uint8, count=stride * (count - 1) + esz, offset=start)
            out = np.empty((count, ncomp), dt)
            for i in range(count):
                out[i] = np.frombuffer(raw[i * stride:i * stride + esz].tobytes(), dt)
            return out
        return np.frombuffer(self.bin, dtype=dt, count=count * ncomp, offset=start).reshape(count, ncomp).copy()

    def acc(self, i):
        a = self.j["accessors"][i]
        nc = NC[a["type"]]
        if "bufferView" in a:
            arr = self._view(a["bufferView"], a["componentType"], a["count"], nc, a.get("byteOffset", 0))
        else:
            arr = np.zeros((a["count"], nc), CT[a["componentType"]])
        if a.get("normalized") and arr.dtype != np.float32:
            arr = arr.astype(np.float32) / np.iinfo(arr.dtype).max
        if "sparse" in a:
            s = a["sparse"]
            idx = self._view(s["indices"]["bufferView"], s["indices"]["componentType"], s["count"], 1,
                             s["indices"].get("byteOffset", 0))[:, 0]
            val = self._view(s["values"]["bufferView"], a["componentType"], s["count"], nc, s["values"].get("byteOffset", 0))
            arr = arr.astype(val.dtype) if arr.dtype != val.dtype else arr
            arr[idx.astype(np.int64)] = val
        return arr

    def add_buffer_view(self, data, target=None):
        data = np.ascontiguousarray(data)
        while len(self.bin) % 4:
            self.bin.append(0)
        off = len(self.bin)
        self.bin += data.tobytes()
        bv = {"buffer": 0, "byteOffset": off, "byteLength": data.nbytes}
        if target:
            bv["target"] = target
        self.j["bufferViews"].append(bv)
        return len(self.j["bufferViews"]) - 1

    def add_accessor(self, arr, minmax=False):
        arr = np.ascontiguousarray(arr, dtype=np.float32)
        bv = self.add_buffer_view(arr, 34962)
        a = {"bufferView": bv, "componentType": 5126, "count": int(arr.shape[0]), "type": {1: "SCALAR", 2: "VEC2", 3: "VEC3", 4: "VEC4"}[arr.shape[1]]}
        if minmax:
            a["min"] = [float(x) for x in arr.min(0)]
            a["max"] = [float(x) for x in arr.max(0)]
        self.j["accessors"].append(a)
        return len(self.j["accessors"]) - 1

    def save(self, path):
        self.j["buffers"][0]["byteLength"] = len(self.bin)
        js = json.dumps(self.j, separators=(",", ":")).encode()
        js += b" " * ((4 - len(js) % 4) % 4)
        binb = bytes(self.bin) + b"\0" * ((4 - len(self.bin) % 4) % 4)
        total = 12 + 8 + len(js) + 8 + len(binb)
        with open(path, "wb") as f:
            f.write(struct.pack("<III", 0x46546C67, 2, total))
            f.write(struct.pack("<II", len(js), 0x4E4F534A)); f.write(js)
            f.write(struct.pack("<II", len(binb), 0x004E4942)); f.write(binb)

    # ---- helpers
    def node_world(self):
        """world matrix of every node (column vectors)"""
        nodes = self.j["nodes"]
        parent = {}
        for i, n in enumerate(nodes):
            for c in n.get("children", []):
                parent[c] = i
        def local(n):
            if "matrix" in n:
                return np.array(n["matrix"], float).reshape(4, 4).T
            t = np.array(n.get("translation", [0, 0, 0]), float)
            q = np.array(n.get("rotation", [0, 0, 0, 1]), float)
            s = np.array(n.get("scale", [1, 1, 1]), float)
            x, y, z, w = q
            R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                          [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                          [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
            M = np.eye(4); M[:3, :3] = R * s; M[:3, 3] = t
            return M
        W = [None] * len(nodes)
        def get(i):
            if W[i] is None:
                W[i] = (get(parent[i]) if i in parent else np.eye(4)) @ local(nodes[i])
            return W[i]
        for i in range(len(nodes)):
            get(i)
        return W, parent

    def prim(self, mi, pi):
        p = self.j["meshes"][mi]["primitives"][pi]
        A = p["attributes"]
        out = {k: self.acc(v) for k, v in A.items()}
        out["indices"] = self.acc(p["indices"])[:, 0].astype(np.int64).reshape(-1, 3)
        out["targets"] = [{k: self.acc(v) for k, v in t.items()} for t in p.get("targets", [])]
        return out


HELD = ("Head", "Jaw", "Eye", "lip", "Hand", "Foot", "ToeBase", "Heel")   # bones whose skin is kept as the thin body's


def body_of(g):
    """(mesh index, primitives) of the body: the mesh with the face keys and most vertices"""
    best = None
    for mi, m in enumerate(g.j["meshes"]):
        n = sum(g.j["accessors"][p["attributes"]["POSITION"]]["count"] for p in m["primitives"])
        if best is None or n > best[1]:
            best = (mi, n)
    return best[0]


def skin_joints(g):
    sk = g.j["skins"][0]
    names = [g.j["nodes"][k]["name"] for k in sk["joints"]]
    ibm = g.acc(sk["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
    pos = np.array([np.linalg.inv(m)[:3, 3] for m in ibm])
    kids = {i: [] for i in range(len(names))}
    node2j = {k: i for i, k in enumerate(sk["joints"])}
    for i, k in enumerate(sk["joints"]):
        for c in g.j["nodes"][k].get("children", []):
            if c in node2j:
                kids[i].append(node2j[c])
    par = {c: i for i, cs in kids.items() for c in cs}
    return names, pos, kids, par


def weld(P, tol=1e-6):
    key = np.round(P / tol).astype(np.int64)
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    return first, inv.reshape(-1)


def vnormals(V, F):
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    n = np.zeros_like(V)
    for k in range(3):
        np.add.at(n, F[:, k], fn)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12), fn


def rot_between(a, b):
    a = a / np.linalg.norm(a); b = b / np.linalg.norm(b)
    v = np.cross(a, b); c = float(a @ b)
    if np.linalg.norm(v) < 1e-9:
        return np.eye(3)
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + vx + vx @ vx / (1 + c)


def kabsch(A, B):
    H = A.T @ B
    U, S, Vt = np.linalg.svd(H)
    d = np.sign(np.linalg.det(Vt.T @ U.T))
    return Vt.T @ np.diag([1, 1, d]) @ U.T


def carry(names, pm, pw, kids, par, P, J, Wt):
    """the muscular body carried onto the wiry skeleton by its own weights (LBS of per-bone maps)"""
    n = len(names)
    T = [None] * n
    R = [None] * n
    order = []
    seen = set()
    def visit(i):
        if i in seen:
            return
        if i in par:
            visit(par[i])
        seen.add(i); order.append(i)
    for i in range(n):
        visit(i)
    for i in order:
        ks = kids[i]
        body_ks = [k for k in ks if not names[k].split(":")[-1].startswith(("lip", "Jaw", "LeftEye", "RightEye"))]
        if names[i].endswith(("Head",)):
            body_ks = []
        if len(body_ks) == 1:
            dm, dw = pm[body_ks[0]] - pm[i], pw[body_ks[0]] - pw[i]
            Ri = rot_between(dm, dw)
            a = dm / np.linalg.norm(dm)
            s = np.linalg.norm(dw) / np.linalg.norm(dm)
            S = np.eye(3) + (s - 1) * np.outer(a, a)
            M3 = Ri @ S
        elif len(body_ks) >= 2:
            A = np.array([pm[k] - pm[i] for k in body_ks]); B = np.array([pw[k] - pw[i] for k in body_ks])
            Ri = kabsch(A, B); M3 = Ri
        else:
            Ri = R[par[i]] if i in par else np.eye(3); M3 = Ri
        R[i] = Ri
        M = np.eye(4); M[:3, :3] = M3; M[:3, 3] = pw[i] - M3 @ pm[i]
        T[i] = M
    T = np.array(T)
    Ph = np.c_[P, np.ones(len(P))]
    out = np.zeros_like(P)
    for k in range(J.shape[1]):
        w = Wt[:, k:k + 1]
        out += w * np.einsum("nij,nj->ni", T[J[:, k]][:, :3, :], Ph)
    sw = Wt.sum(1, keepdims=True)
    return out / np.maximum(sw, 1e-9)


class Surface:
    """closest points on a triangle mesh: dense samples in a k-d tree, then exact projection on the candidates' triangles"""
    def __init__(self, V, F, n=1_500_000, seed=0):
        self.V, self.F = V, F
        a = np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1) / 2
        rng = np.random.default_rng(seed)
        fi = rng.choice(len(F), n, p=a / a.sum())
        r1, r2 = rng.random(n), rng.random(n)
        s = np.sqrt(r1)
        bc = np.c_[1 - s, s * (1 - r2), s * r2]
        pts = (V[F[fi]] * bc[:, :, None]).sum(1)
        self.fi = np.r_[fi, np.repeat(np.arange(len(F)), 1)]
        self.tree = cKDTree(np.r_[pts, V[F].mean(1)])
        fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
        self.fn = fn / np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)

    def closest(self, Q, k=6):
        _, idx = self.tree.query(Q, k=k)
        best_d = np.full(len(Q), np.inf); best_p = np.zeros_like(Q); best_f = np.zeros(len(Q), int)
        for c in range(k):
            f = self.fi[idx[:, c]]
            p = closest_on_tri(Q, self.V[self.F[f, 0]], self.V[self.F[f, 1]], self.V[self.F[f, 2]])
            d = np.linalg.norm(p - Q, axis=1)
            b = d < best_d
            best_d[b], best_p[b], best_f[b] = d[b], p[b], f[b]
        self.last_f = best_f
        return best_p, best_d, self.fn[best_f]


def closest_on_tri(p, a, b, c):
    """Ericson's closest point on triangle, vectorised"""
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = (ab * ap).sum(1), (ac * ap).sum(1)
    bp = p - b; d3, d4 = (ab * bp).sum(1), (ac * bp).sum(1)
    cp = p - c; d5, d6 = (ab * cp).sum(1), (ac * cp).sum(1)
    vc = d1 * d4 - d3 * d2; vb = d5 * d2 - d1 * d6; va = d3 * d6 - d5 * d4
    out = np.empty_like(p)
    done = np.zeros(len(p), bool)
    def put(m, val):
        m = m & ~done
        out[m] = val[m]; done[:] |= m
    put((d1 <= 0) & (d2 <= 0), a)
    put((d3 >= 0) & (d4 <= d3), b)
    v = d1 / np.where(d1 - d3 == 0, 1e-30, d1 - d3)
    put((vc <= 0) & (d1 >= 0) & (d3 <= 0), a + v[:, None] * ab)
    put((d6 >= 0) & (d5 <= d6), c)
    w = d2 / np.where(d2 - d6 == 0, 1e-30, d2 - d6)
    put((vb <= 0) & (d2 >= 0) & (d6 <= 0), a + w[:, None] * ac)
    w2 = (d4 - d3) / np.where((d4 - d3) + (d5 - d6) == 0, 1e-30, (d4 - d3) + (d5 - d6))
    put((va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0), b + w2[:, None] * (c - b))
    den = 1.0 / np.where(va + vb + vc == 0, 1e-30, va + vb + vc)
    vv, ww = vb * den, vc * den
    put(np.ones(len(p), bool), a + ab * vv[:, None] + ac * ww[:, None])
    return out


def ray_hits(O, D, V, F, chunk=64):
    """first hit (t, point, face normal) of each ray against a mesh, brute force (Moller-Trumbore)"""
    v0, e1, e2 = V[F[:, 0]], V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]
    fn = np.cross(e1, e2); fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
    T = np.full(len(O), np.inf); N = np.zeros_like(O)
    for s in range(0, len(O), chunk):
        o, d = O[s:s + chunk, None, :], D[s:s + chunk, None, :]
        pv = np.cross(d, e2[None])
        det = (e1[None] * pv).sum(-1)
        inv = 1.0 / np.where(np.abs(det) < 1e-12, np.nan, det)
        tv = o - v0[None]
        u = (tv * pv).sum(-1) * inv
        qv = np.cross(tv, e1[None])
        v = (d * qv).sum(-1) * inv
        t = (e2[None] * qv).sum(-1) * inv
        ok = (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-5)
        t = np.where(ok, t, np.inf)
        k = np.argmin(t, axis=1)
        T[s:s + chunk] = t[np.arange(len(k)), k]
        N[s:s + chunk] = fn[k]
    return T, N


def ring_landmarks(names, pw, kids, Vs, Fs, Vt, Ft, ns):
    """rays out from the bone line, round it (8 ways) at the joint and along the bone: where each meets the wiry body (its
    nearest vertex) and the muscular one (the point) - pairs on the same ray. Head, hands, feet left out (held)."""
    O, D = [], []
    for i, nm in enumerate(names):
        short = nm.split(":")[-1]
        if short.startswith(("Head", "Neck", "lip", "Jaw", "LeftEye", "RightEye", "LeftHand", "RightHand", "LeftFoot",
                             "RightFoot", "LeftToe", "RightToe", "LeftHeel", "RightHeel", "LeftShoulder", "RightShoulder")):
            continue
        ks = [k for k in kids[i] if not names[k].split(":")[-1].startswith(("lip", "Jaw", "LeftEye", "RightEye", "LeftShoulder", "RightShoulder", "LeftUpLeg", "RightUpLeg"))]
        if not ks:
            continue
        k = ks[0]
        a = pw[k] - pw[i]; L = np.linalg.norm(a); a /= L
        u = np.cross(a, [0, 0, 1.0]) if abs(a[2]) < .9 else np.cross(a, [1.0, 0, 0]); u /= np.linalg.norm(u)
        w = np.cross(a, u)
        for f in (0.0, 0.33, 0.66):
            c = pw[i] + a * L * f
            for t in np.arange(8) * np.pi / 4:
                O.append(c); D.append(np.cos(t) * u + np.sin(t) * w)
    O, D = np.array(O), np.array(D)
    ts, nsrc = ray_hits(O, D, Vs, Fs)
    tt, ntgt = ray_hits(O, D, Vt, Ft)
    ok = np.isfinite(ts) & np.isfinite(tt) & ((nsrc * D).sum(1) > .6) & ((ntgt * D).sum(1) > .6) & (ts < .12) & (tt < .12) & (np.abs(tt - ts) < .04)
    hs = O + D * ts[:, None]; ht = O + D * tt[:, None]
    tree = cKDTree(Vs)
    _, vi = tree.query(hs[ok])
    return vi, ht[ok], O[ok], D[ok]


def bary(p, a, b, c):
    v0, v1, v2 = b - a, c - a, p - a
    d00, d01, d11 = (v0 * v0).sum(1), (v0 * v1).sum(1), (v1 * v1).sum(1)
    d20, d21 = (v2 * v0).sum(1), (v2 * v1).sum(1)
    den = np.where(np.abs(d00 * d11 - d01 * d01) < 1e-30, 1e-30, d00 * d11 - d01 * d01)
    v = (d11 * d20 - d01 * d21) / den
    w = (d00 * d21 - d01 * d20) / den
    return np.clip(np.c_[1 - v - w, v, w], 0, 1)


def nricp(V, F, edges, surf, mask, lm_idx, lm_pos, steps, gamma=1.0, stay=10.0, max_d=.05, cos_min=np.cos(np.radians(70)),
          log=print, plane=True, Vt=None, Ft=None, back=1.0):
    n = len(V)
    Vh = np.c_[V, np.ones(n)]
    # D: n x 4n
    rows = np.repeat(np.arange(n), 4); cols = (np.arange(n)[:, None] * 4 + np.arange(4)).ravel()
    Dm = sp.csr_matrix((Vh.ravel(), (rows, cols)), shape=(n, 4 * n))
    ne = len(edges)
    G = np.array([1, 1, 1, gamma])
    r = np.repeat(np.arange(ne * 4), 2)
    ci = np.c_[edges[:, 0:1] * 4 + np.arange(4), edges[:, 1:2] * 4 + np.arange(4)]   # (ne, 8)
    cc = np.stack([ci[:, :4], ci[:, 4:]], axis=2).reshape(-1)
    vv = np.tile(np.stack([G, -G], axis=1).reshape(-1), ne)
    MG = sp.csr_matrix((vv, (r, cc)), shape=(ne * 4, 4 * n))
    MGtMG = (MG.T @ MG).tocsc()
    X = np.zeros((4 * n, 3))
    X[0::4, 0] = 1; X[1::4, 1] = 1; X[2::4, 2] = 1
    DL = Dm[lm_idx]
    held = 1.0 - mask
    report = []
    snaps = []
    fb = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    ntv = vnormals(Vt, Ft)[0] if Vt is not None else None
    for alpha, beta, iters in steps:
        for it in range(iters):
            cur = Dm @ X
            nc, _ = vnormals(cur, F)
            cp, d, tn = surf.closest(cur)
            ok = (d < max_d) & ((nc * tn).sum(1) > cos_min)
            wd = mask * ok
            # data + stay rows: per vertex weight wd (to the closest point) and stay*held (to its own place)
            w1, w2 = wd, stay * held
            Wsum = w1 ** 2 + w2 ** 2
            tgt = np.zeros((n, 3))
            nz = Wsum > 0
            cpl = cur + tn * ((cp - cur) * tn).sum(1, keepdims=True) if plane else cp   # (point-to-plane: only the way across the surface)
            tgt[nz] = ((w1 ** 2)[:, None] * cpl + (w2 ** 2)[:, None] * V)[nz] / Wsum[nz, None]
            Wd = sp.diags(Wsum)
            A = (alpha ** 2) * MGtMG + Dm.T @ Wd @ Dm + (beta ** 2) * (DL.T @ DL)
            b = Dm.T @ (Wsum[:, None] * tgt) + (beta ** 2) * (DL.T @ lm_pos)
            if Vt is not None and back > 0:   # the muscular body's own points pull the nearest point of the wiry surface (grooves)
                ss = Surface(cur, F, n=500_000, seed=it + 7)
                q, dq, nq = ss.closest(Vt)
                fq = ss.last_f
                bq = bary(q, cur[F[fq, 0]], cur[F[fq, 1]], cur[F[fq, 2]])
                mq = (bq * mask[F[fq]]).sum(1)
                okq = (dq < max_d) & ((nq * ntv).sum(1) > cos_min) & (mq > .5)
                wq = back * mq * okq
                tq = q + ntv * ((Vt - q) * ntv).sum(1, keepdims=True) if plane else Vt
                m_ = len(Vt)
                rr = np.repeat(np.arange(m_), 12)
                vk = F[fq]                                   # (m, 3)
                cc = (vk[:, :, None] * 4 + np.arange(4)).reshape(m_, 12)
                vals = (bq[:, :, None] * np.c_[V, np.ones(n)][vk]).reshape(m_, 12)
                B = sp.csr_matrix((vals.ravel(), (rr, cc.ravel())), shape=(m_, 4 * n))
                A = A + B.T @ sp.diags(wq ** 2) @ B
                b = b + B.T @ ((wq ** 2)[:, None] * tq)
            t0 = time.time()
            solve = factorized(A.tocsc())
            Xn = np.column_stack([solve(b[:, k]) for k in range(3)])
            dx = np.abs(Xn - X).max()
            X = Xn
            cur = Dm @ X
            _, d2, _ = surf.closest(cur)
            m = mask > .99
            rec = {"alpha": alpha, "beta": beta, "it": it, "valid": float(ok[m].mean()), "dist_mean_mm": float(d2[m].mean() * 1000),
                   "dist_p95_mm": float(np.percentile(d2[m], 95) * 1000), "dx": float(dx), "solve_s": round(time.time() - t0, 1)}
            report.append(rec)
            log(json.dumps(rec))
            if dx < 1e-4:
                break
        cur = Dm @ X
        fm_ = np.cross(cur[F[:, 1]] - cur[F[:, 0]], cur[F[:, 2]] - cur[F[:, 0]])
        report[-1]["flipped"] = int(((fb * fm_).sum(1) < 0).sum())
        log("stage flips %d" % report[-1]["flipped"])
        snaps.append(cur.copy())
    return Dm @ X, report, snaps


def flipped(V, D, F):
    a = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    W = V + D
    b = np.cross(W[F[:, 1]] - W[F[:, 0]], W[F[:, 2]] - W[F[:, 0]])
    return (a * b).sum(1) <= 0


def unfold(V, F, D, mask, rounds=80, log=print):
    n = len(V)
    E = np.r_[F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]
    A = sp.csr_matrix((np.ones(len(E) * 2), (np.r_[E[:, 0], E[:, 1]], np.r_[E[:, 1], E[:, 0]])), shape=(n, n))
    A.data[:] = 1
    deg = np.asarray(A.sum(1)).ravel()
    D = D.copy()
    hist = []
    for r in range(rounds):
        fl = flipped(V, D, F)
        hist.append(int(fl.sum()))
        if not fl.any():
            break
        sel = np.zeros(n, bool); sel[F[fl].ravel()] = True
        for _ in range(2 + r // 10):
            sel = sel | (A @ sel.astype(float) > 0)
        sel &= mask > 0
        for _ in range(5):
            avg = (A @ D) / np.maximum(deg, 1)[:, None]
            D[sel] = .5 * D[sel] + .5 * avg[sel]
    log(json.dumps({"flips_by_round": hist[:12] + (["..."] if len(hist) > 12 else []) + hist[-1:]}))
    return D, hist


def conform(P, V, D, k=8, soft=.003, full=.04, fade=.08):
    tree = cKDTree(V)
    d, idx = tree.query(P, k=k)
    w = 1.0 / (d ** 2 + soft ** 2)
    w /= w.sum(1, keepdims=True)
    out = (w[:, :, None] * D[idx]).sum(1)
    x = np.clip((d[:, 0] - full) / (fade - full), 0, 1)
    f = 1 - x * x * (3 - 2 * x)
    return out * f[:, None], d[:, 0]


def smooth_on(Pw, Fw, X, iters=3, lam=.5):
    n = len(Pw)
    E = np.r_[Fw[:, [0, 1]], Fw[:, [1, 2]], Fw[:, [2, 0]]]
    A = sp.csr_matrix((np.ones(len(E) * 2), (np.r_[E[:, 0], E[:, 1]], np.r_[E[:, 1], E[:, 0]])), shape=(n, n))
    A.data[:] = 1
    deg = np.maximum(np.asarray(A.sum(1)).ravel(), 1)
    for _ in range(iters):
        X = (1 - lam) * X + lam * (A @ X) / deg[:, None]
    return X


def taper_fit(P, C, wts):
    """least squares of the taper field to the conform deltas C; returns a function of places and the parameters"""
    yc = (P[:, 1].min() + P[:, 1].max()) / 2
    zc = (P[:, 2].min() + P[:, 2].max()) / 2
    xc = (P[:, 0].min() + P[:, 0].max()) / 2
    def feats(Q):
        x, y, z = Q[:, 0] - xc, Q[:, 1] - yc, Q[:, 2] - zc
        one = np.ones(len(Q))
        return (np.c_[x, x * y], np.c_[one, y, z, z * y], np.c_[one, y])
    fx, fz, fy = feats(P)
    sw = np.sqrt(wts)[:, None]
    ax = np.linalg.lstsq(fx * sw, C[:, 0] * sw[:, 0], rcond=None)[0]
    az = np.linalg.lstsq(fz * sw, C[:, 2] * sw[:, 0], rcond=None)[0]
    ay = np.linalg.lstsq(fy * sw, C[:, 1] * sw[:, 0], rcond=None)[0]
    def field(Q):
        gx, gz, gy = feats(Q)
        return np.c_[gx @ ax, gy @ ay, gz @ az]
    return field, {"x_scale": ax.tolist(), "z": az.tolist(), "y": ay.tolist(), "centre": [xc, yc, zc]}


STEPS = [(10, 3, 3), (5, 2, 3), (2, 1, 3), (1, .5, 3), (.5, .2, 3), (.25, .1, 3), (.1, 0, 4)]   # (stiffness, landmarks, iterations)


def register(thin, other, out, steps=STEPS, log=print):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    gw, gm = GLB(thin), GLB(other)
    names_w, pw, kids, par = skin_joints(gw)
    names_m, pm, _, _ = skin_joints(gm)
    if names_w != names_m:
        raise ValueError("the two skeletons differ")
    pw0, pm0 = gw.prim(body_of(gw), 0), gm.prim(body_of(gm), 0)
    Pm = carry(names_w, pm, pw, kids, par, pm0["POSITION"].astype(float), pm0["JOINTS_0"].astype(int), pm0["WEIGHTS_0"].astype(float))
    fm, invm = weld(Pm)
    Vt, Ft = Pm[fm], invm[pm0["indices"]]
    Ft = Ft[(Ft[:, 0] != Ft[:, 1]) & (Ft[:, 1] != Ft[:, 2]) & (Ft[:, 0] != Ft[:, 2])]
    P = pw0["POSITION"].astype(float)
    first, inv = weld(P)
    V, F = P[first], inv[pw0["indices"]]
    F = F[(F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 0] != F[:, 2])]
    n = len(V)
    J, Wt = pw0["JOINTS_0"].astype(int), pw0["WEIGHTS_0"].astype(float)
    heldb = np.array([any(h in nm.split(":")[-1] for h in HELD) for nm in names_w])
    h = (Wt * heldb[J]).sum(1) / np.maximum(Wt.sum(1), 1e-9)
    hu = np.zeros(n); np.maximum.at(hu, inv, h)
    E = np.unique(np.sort(np.r_[F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]], axis=1), axis=0)
    el = np.linalg.norm(V[E[:, 0]] - V[E[:, 1]], axis=1)
    Gr = sp.csr_matrix((np.r_[el, el], (np.r_[E[:, 0], E[:, 1]], np.r_[E[:, 1], E[:, 0]])), shape=(n, n))
    dist = dijkstra(Gr, directed=False, indices=np.where(hu > .5)[0], min_only=True)
    x = np.clip(dist / .03, 0, 1)
    mask = x * x * (3 - 2 * x)
    mask[hu > .5] = 0
    nV, _ = vnormals(V, F)
    lm_idx, lm_pos, _, _ = ring_landmarks(names_w, pw, kids, V, F, Vt, Ft, nV)
    keep = mask[lm_idx] > .99
    lm_idx, lm_pos = lm_idx[keep], lm_pos[keep]
    surf = Surface(Vt, Ft)
    t0 = time.time()
    Vr, rep, _ = nricp(V, F, E, surf, mask, lm_idx, lm_pos, steps, Vt=Vt, Ft=Ft, log=log)
    d = (Vr - V) * np.clip(mask * 4, 0, 1)[:, None]
    d, hist = unfold(V, F, d, mask, log=log)
    Vm = V + d
    _, dd, _ = surf.closest(Vm)
    m = mask > .99
    ssf = Surface(Vm, F, n=800_000)
    qb, dqb, _ = ssf.closest(Vt)
    mqb = (bary(qb, Vm[F[ssf.last_f, 0]], Vm[F[ssf.last_f, 1]], Vm[F[ssf.last_f, 2]]) * mask[F[ssf.last_f]]).sum(1) > .99
    dl = np.linalg.norm(d, axis=1)
    res = {"verts": int(n), "faces": int(len(F)), "landmarks": int(len(lm_idx)), "seconds": round(time.time() - t0),
           "delta_mm": {"mean": float(dl[m].mean() * 1000), "p95": float(np.percentile(dl[m], 95) * 1000), "max": float(dl.max() * 1000)},
           "to_other_mm": {"mean": float(dd[m].mean() * 1000), "p95": float(np.percentile(dd[m], 95) * 1000)},
           "other_to_morph_mm": {"mean": float(dqb[mqb].mean() * 1000), "p95": float(np.percentile(dqb[mqb], 95) * 1000)},
           "before_mm": float(surf.closest(V)[1][m].mean() * 1000), "folds_left": int(hist[-1]), "steps": rep,
           "joint_offset_mm": {nm.split(":")[-1]: [round(float(c) * 1000, 1) for c in (pm[i] - pw[i])] for i, nm in enumerate(names_w)
                               if not nm.split(":")[-1].startswith(("lip", "LeftHand", "RightHand")) or nm.endswith("Hand")}}
    np.savez_compressed(out / "reg.npz", V=V, F=F, d=d, mask=mask, Vt=Vt, Ft=Ft)
    (out / "report.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    log("REG_OK " + json.dumps({k: res[k] for k in ("delta_mm", "to_other_mm", "other_to_morph_mm", "before_mm", "folds_left", "seconds")}))
    return res


def body(src, dst, reg, name="muscle"):
    r = np.load(Path(reg) / "reg.npz")
    V, F, D = r["V"], r["F"], r["d"]
    nb, _ = vnormals(V, F)
    nm, _ = vnormals(V + D, F)
    tree = cKDTree(V)
    g = GLB(src)
    mesh = g.j["meshes"][body_of(g)]
    names = mesh.setdefault("extras", {}).setdefault("targetNames", [])
    if name in names:
        raise ValueError(f"{name} is there already")
    stats = []
    for pi, p in enumerate(mesh["primitives"]):
        P = g.acc(p["attributes"]["POSITION"]).astype(float)
        N = g.acc(p["attributes"]["NORMAL"]).astype(float)
        dd, idx = tree.query(P)
        idx[dd > 1e-5] = -1   # (a re-export rounds the places by ~1e-6: found by the nearest)
        dp, dn = np.zeros_like(P), np.zeros_like(P)
        hit = idx >= 0
        dp[hit] = D[idx[hit]]
        nn = N[hit] + (nm[idx[hit]] - nb[idx[hit]])
        nn /= np.maximum(np.linalg.norm(nn, axis=1, keepdims=True), 1e-12)
        dn[hit] = nn - N[hit]
        dn[np.linalg.norm(dp, axis=1) < 1e-7] = 0
        p.setdefault("targets", []).append({"POSITION": g.add_accessor(dp, minmax=True), "NORMAL": g.add_accessor(dn)})
        stats.append({"prim": pi, "verts": int(len(P)), "found": int(hit.sum()), "moved": int((np.linalg.norm(dp, axis=1) > 1e-6).sum())})
    names.append(name)
    if "weights" in mesh:
        mesh["weights"].append(0.0)
    g.save(dst)
    return {"out": str(dst), "targets": len(names), "prims": stats}


def piece(src, dst, reg, mode, name="muscle"):
    r = np.load(Path(reg) / "reg.npz")
    V, D = r["V"], r["d"]
    g = GLB(src)
    mesh = g.j["meshes"][0]
    prims = mesh["primitives"]
    Ps = [g.acc(p["attributes"]["POSITION"]).astype(float) for p in prims]
    Ns = [g.acc(p["attributes"]["NORMAL"]).astype(float) for p in prims]
    Fs = [g.acc(p["indices"])[:, 0].astype(np.int64).reshape(-1, 3) for p in prims]
    P = np.concatenate(Ps)
    offs = np.cumsum([0] + [len(x) for x in Ps])
    first, inv = weld(P)
    Pw = P[first]
    Fw = inv[np.concatenate([f + o for f, o in zip(Fs, offs[:-1])])]
    Fw = Fw[(Fw[:, 0] != Fw[:, 1]) & (Fw[:, 1] != Fw[:, 2]) & (Fw[:, 0] != Fw[:, 2])]
    C, dmin = conform(Pw, V, D)
    info = {"piece": Path(src).name, "mode": mode, "verts": int(len(P))}
    if mode == "cloth":
        Dw = smooth_on(Pw, Fw, C)
    else:
        field, par = taper_fit(Pw, C, np.exp(-(dmin / .02) ** 2))
        Dw = field(Pw)
        xc, yc, zc = par["centre"]
        rad = np.c_[Pw[:, 0] - xc, np.zeros(len(Pw)), Pw[:, 2] - zc]
        rad /= np.maximum(np.linalg.norm(rad, axis=1, keepdims=True), 1e-9)
        need = ((C - Dw) * rad).sum(1)
        near = dmin < .02
        margin = float(max(0.0, np.percentile(need[near], 98))) if near.any() else 0.0
        Dw = Dw + rad * margin
        par["margin_mm"] = round(margin * 1000, 2)
        info["taper"] = par
    nb, _ = vnormals(Pw, Fw)
    nm, _ = vnormals(Pw + Dw, Fw)
    dl = np.linalg.norm(Dw, axis=1)
    info["delta_mm"] = {"mean": round(float(dl.mean() * 1000), 2), "max": round(float(dl.max() * 1000), 2)}
    for pi, p in enumerate(prims):
        sl = slice(offs[pi], offs[pi + 1])
        nn = Ns[pi] + (nm[inv[sl]] - nb[inv[sl]])
        nn /= np.maximum(np.linalg.norm(nn, axis=1, keepdims=True), 1e-12)
        p["targets"] = p.get("targets", []) + [{"POSITION": g.add_accessor(Dw[inv[sl]], minmax=True), "NORMAL": g.add_accessor(nn - Ns[pi])}]
    ex = mesh.setdefault("extras", {})
    ex["targetNames"] = ex.get("targetNames", []) + [name]
    mesh["weights"] = mesh.get("weights", [0.0] * (len(prims[0]["targets"]) - 1)) + [0.0]
    g.save(dst)
    return info


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) >= 4 and a[0] == "register":
        register(a[1], a[2], a[3])
    elif len(a) >= 4 and a[0] == "body":
        print("BODY_MORPH_OK " + json.dumps(body(a[1], a[2], a[3], *(a[4:5] or []))))
    elif len(a) >= 5 and a[0] == "piece":
        print("PIECE_MORPH_OK " + json.dumps(piece(a[1], a[2], a[3], a[4], *(a[5:6] or []))))
    else:
        sys.exit(__doc__)
