"""A multi-legged creature's joints placed on its model by its shape (creature_templates.multileg): the first guess the
user moves on the markup page.

The model is filled as voxels (its surface rasterised, the inside filled); each voxel's distance to the outside tells a
thick body from a thin leg. From the body's thickest voxel on the middle line the cheapest ways through the volume
(cost 1 / thickness^2: a way keeps to a limb's middle) run out to the creature's tips - the far ends of those ways
(local maxima of the distance along them). The tips are sorted: the lowest ones on each side are the feet (front to
back the pairs), the front-most low ones the pincers' tips when it has pincers, the far end on the middle line behind
the body the stinger. Along a leg's way from the body: where it leaves the thick body is the coxa (the leg's root),
the way's top (its arch) the knee, its bend nearest the foot the ankle, the foot the tip on the ground. The head, the
trunk and the abdomen: the thick part along the middle line, between the front legs' roots (the trunk) and in front of
them (the head), behind the hind ones (the abdomen).

Coordinates are glTF (Y up), the creature turned to look along +Z (its left +X) by `yaw`, as creature_templates' are.

    guess(glb, opts, yaw=None, auto_pairs=False) -> {"template": "multileg", "yaw", "cx", "joints", "opts", "height", "length"}
    (auto_pairs: a centipede's pairs counted from the model - the tips on the ground on each side, the fewer side's
    count, six and more; fewer - the pairs asked: pincers and mandibles lying on the ground count as feet too)
"""
import math
from pathlib import Path

import numpy as np

RES = 140   # voxels along the model's longest side


def load_mesh(glb: Path):
    """(vertices, faces) of every mesh of a GLB in glTF world space"""
    import trimesh
    sc = trimesh.load(str(glb), force="scene", process=False, skip_materials=True)
    vs, fs, n = [], [], 0
    for node in sc.graph.nodes_geometry:
        T, gname = sc.graph[node]
        g = sc.geometry[gname]
        if not hasattr(g, "faces") or len(g.vertices) == 0:
            continue
        v = trimesh.transform_points(np.asarray(g.vertices, dtype=np.float64), T)
        vs.append(v)
        fs.append(np.asarray(g.faces, dtype=np.int64) + n)
        n += len(v)
    if not vs:
        raise RuntimeError("no meshes")
    return np.concatenate(vs), np.concatenate(fs)


def turn(P, yaw):
    a = math.radians(yaw)
    c, s = math.cos(a), math.sin(a)
    out = P.copy()
    out[:, 0] = c * P[:, 0] + s * P[:, 2]
    out[:, 2] = -s * P[:, 0] + c * P[:, 2]
    return out


def guess_yaw(V):
    """the long axis along Z; its rear is the higher end (a spider's abdomen, a scorpion's tail, a beetle's dome)"""
    best = None
    for yaw in (0.0, 90.0, 180.0, 270.0):
        Q = turn(V, yaw)
        lx, lz = np.ptp(Q[:, 0]), np.ptp(Q[:, 2])
        z0, z1 = Q[:, 2].min(), Q[:, 2].max()
        q = 0.3 * (z1 - z0)
        front, back = Q[Q[:, 2] > z1 - q], Q[Q[:, 2] < z0 + q]
        if not len(front) or not len(back):
            continue
        score = (np.percentile(back[:, 1], 97) - np.percentile(front[:, 1], 97)) + (0 if lz >= 0.8 * lx else -1e3)
        if best is None or score > best[0]:
            best = (score, yaw)
    return best[1] if best else 0.0


class Vol:
    """the model as filled voxels: occupancy, thickness (distance to the outside), index <-> point"""

    def __init__(self, V, F):
        from scipy import ndimage
        lo, hi = V.min(0), V.max(0)
        self.pitch = float((hi - lo).max()) / RES
        self.lo = lo - 2 * self.pitch
        shape = np.ceil((hi - self.lo) / self.pitch).astype(int) + 3
        occ = np.zeros(shape, dtype=bool)
        # the surface rasterised: points on every triangle, as dense as a voxel
        A, B, C = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
        edge = np.maximum(np.linalg.norm(B - A, axis=1), np.linalg.norm(C - A, axis=1))
        k = np.clip(np.ceil(edge / (0.5 * self.pitch)).astype(int), 1, 40)
        for kk in np.unique(k):
            sel = k == kk
            u, v = np.meshgrid(np.linspace(0, 1, kk + 1), np.linspace(0, 1, kk + 1))
            m = (u + v) <= 1.0
            u, v = u[m], v[m]
            pts = (A[sel, None, :] + (B[sel] - A[sel])[:, None, :] * u[None, :, None]
                   + (C[sel] - A[sel])[:, None, :] * v[None, :, None]).reshape(-1, 3)
            idx = np.floor((pts - self.lo) / self.pitch).astype(int)
            occ[idx[:, 0], idx[:, 1], idx[:, 2]] = True
        occ = ndimage.binary_dilation(occ, iterations=1)
        self.occ = ndimage.binary_fill_holes(occ)
        self.edt = ndimage.distance_transform_edt(self.occ) * self.pitch

    def idx(self, p):
        return tuple(np.clip(np.floor((np.asarray(p) - self.lo) / self.pitch).astype(int), 0, np.array(self.occ.shape) - 1))

    def pt(self, i):
        return self.lo + (np.asarray(i, dtype=float) + 0.5) * self.pitch

    def nearest_in(self, p, r=4):
        """the occupied voxel nearest a point (within r voxels), else the point's own"""
        i = np.array(self.idx(p))
        lo, hi = np.maximum(i - r, 0), np.minimum(i + r + 1, self.occ.shape)
        sub = self.occ[lo[0]:hi[0], lo[1]:hi[1], lo[2]:hi[2]]
        w = np.argwhere(sub)
        if not len(w):
            return tuple(i)
        w = w + lo
        return tuple(w[np.argmin(((w - i) ** 2).sum(1))])


def guess(glb: Path, opts: dict, yaw=None, auto_pairs=False) -> dict:
    from scipy import ndimage
    from skimage.graph import MCP_Geometric
    V0, F = load_mesh(Path(glb))
    if yaw is None:
        yaw = guess_yaw(V0)
    V = turn(V0, yaw)
    lo, hi = V.min(0), V.max(0)
    cx = float((lo[0] + hi[0]) / 2)
    y0, H = float(lo[1]), float(hi[1] - lo[1])
    z0, z1 = float(lo[2]), float(hi[2])
    L, W = z1 - z0, float(hi[0] - lo[0])
    vol = Vol(V, F)
    occ, edt = vol.occ, vol.edt
    N = int(opts["pairs"])

    # the body's core: the thickest voxel near the middle line
    ii = np.argwhere(occ)
    P = vol.pt(ii)
    mid = np.abs(P[:, 0] - cx) < 0.12 * W
    core = tuple(ii[mid][np.argmax(edt[tuple(ii[mid].T)])])
    body_r = float(edt[core])
    # the middle line's thickness along the body (z) and its middle's height there; a pinch between two thick parts is
    # the waist (a spider's pedicel: the legs' cephalothorax in front of it, the abdomen behind)
    xi = vol.idx([cx, 0, 0])[0]
    slab = edt[max(xi - 1, 0):xi + 2].max(axis=0)            # (y, z)
    r_z = ndimage.uniform_filter1d(slab.max(axis=0), 5)
    y_z = vol.pt(np.c_[np.zeros(slab.shape[1]), slab.argmax(axis=0), np.zeros(slab.shape[1])])[:, 1]
    zi_body = np.where(r_z >= 0.3 * r_z.max())[0]
    pinch_zi = None
    if len(zi_body) > 10:
        lo_i, hi_i = zi_body.min(), zi_body.max()
        best = None
        for zi in range(lo_i + int(0.15 * (hi_i - lo_i)), hi_i - int(0.15 * (hi_i - lo_i))):
            q = r_z[zi] / max(min(r_z[lo_i:zi].max(), r_z[zi + 1:hi_i + 1].max()), 1e-9)
            if best is None or q < best[0]:
                best = (q, zi)
        if best and best[0] < 0.8:
            pinch_zi = best[1]
    z_of = lambda zi: float(vol.pt([0, 0, zi])[2])  # noqa: E731
    zi_of = lambda z: int(np.clip(vol.idx([0, 0, z])[2], 0, len(r_z) - 1))  # noqa: E731
    if pinch_zi is not None:   # (the legs' ways run to the trunk's core in front of the waist)
        front = [(r_z[zi], zi) for zi in range(pinch_zi + 1, len(r_z))]
        zc = max(front)[1] if front else zi_of((z0 + z1) / 2)
        trunk_core = vol.nearest_in([cx, y_z[zc], z_of(zc)], 6)
    else:
        trunk_core = core

    # the ways out from the core: through the volume, keeping to the limbs' middles (a limb's thickness counts up to
    # three voxels: a thick body is no shortcut)
    cost = np.where(occ, 1.0 / (np.minimum(edt / vol.pitch, 3.0) + 0.5), np.inf)
    mcp = MCP_Geometric(cost, fully_connected=True)
    dist, _ = mcp.find_costs([trunk_core])
    # the plain length of the ways too (the tips: where the volume's ways end)
    mcp_len = MCP_Geometric(np.where(occ, 1.0, np.inf), fully_connected=True)
    glen, _ = mcp_len.find_costs([core])
    glen = np.where(np.isfinite(glen), glen, 0.0)
    peak = (glen == ndimage.maximum_filter(glen, size=7)) & occ & (glen > 0.18 * glen.max())
    lab, nl = ndimage.label(ndimage.binary_dilation(peak, iterations=2), structure=np.ones((3, 3, 3)))
    tips = []
    for k in range(1, nl + 1):
        w = np.argwhere(lab == k)
        j = tuple(w[np.argmax(glen[tuple(w.T)])])
        tips.append({"i": j, "p": vol.pt(j), "len": float(glen[j]) * vol.pitch})
    # (tips nearer each other than a share of the feet's spacing: one tip - a centipede's feet stand 7 cm apart)
    if auto_pairs:   # (the pairs: the feet on the ground, counted on each side with a fine merge)
        on = [t for t in tips if t["p"][1] < y0 + 0.04 * H and abs(t["p"][0] - cx) > 0.06 * W]
        kept0 = []
        for t in sorted(on, key=lambda t: -t["len"]):
            if all(np.linalg.norm(t["p"] - u["p"]) > 0.025 * L for u in kept0):
                kept0.append(t)
        n_l = sum(t["p"][0] > cx for t in kept0)
        n_r = len(kept0) - n_l
        if min(n_l, n_r) >= 6:   # (a centipede's; fewer - pincers, mandibles on the ground counted too: the 4 asked)
            N = int(max(2, min(20, min(n_l, n_r))))
            opts = {**opts, "pairs": N}
    tips.sort(key=lambda t: -t["len"])
    kept = []
    r_same = min(0.06, 0.5 / (N + 2)) * L
    for t in tips:
        if all(np.linalg.norm(t["p"] - u["p"]) > r_same for u in kept):
            kept.append(t)
    tips = kept

    def way(t):
        """the way from the core out to tip t: its points (core .. tip) and their thickness"""
        path = np.array(mcp.traceback(t["i"]))
        return vol.pt(path), edt[tuple(path.T)]

    # the feet: per side the lowest tips (front to back); the pincers' tips first (the front-most low ones)
    side = {"L": [t for t in tips if t["p"][0] > cx + 0.06 * W], "R": [t for t in tips if t["p"][0] < cx - 0.06 * W]}
    claws, feet = {}, {}
    for s, ts in side.items():
        low = sorted(ts, key=lambda t: t["p"][1])
        if opts.get("claws"):
            # the pincer: a front tip whose way runs forward from the body (low or not)
            fwd = sorted(ts, key=lambda t: -t["p"][2])
            if fwd:
                claws[s] = fwd[0]
                low = [t for t in low if t is not fwd[0]]
        lows = [t for t in low if t["p"][1] < y0 + 0.25 * H] or low
        feet[s] = sorted(lows[:N], key=lambda t: -t["p"][2])
    # the sides' counts made equal: the side with fewer feet takes the other's mirrored
    for s, o in (("L", "R"), ("R", "L")):
        while len(feet[s]) < N and len(feet[o]) > len(feet[s]):
            m = feet[o][len(feet[s])]
            p = m["p"].copy()
            p[0] = 2 * cx - p[0]
            feet[s].append({"i": vol.nearest_in(p), "p": p, "len": m["len"], "mirror": True})
        feet[s].sort(key=lambda t: -t["p"][2])
    if len(feet["L"]) < N:   # (fewer feet found than pairs asked: spaced along the body as the found ones are)
        zs = sorted([t["p"][2] for t in feet["L"]] or [z0 + 0.3 * L, z1 - 0.3 * L])
        for s in "LR":
            while len(feet[s]) < N:
                k = len(feet[s])
                z = zs[-1] + (zs[0] - zs[-1]) * k / max(N - 1, 1)
                p = np.array([cx + (1 if s == "L" else -1) * 0.4 * W, y0, z])
                feet[s].append({"i": vol.nearest_in(p, 8), "p": p, "len": 0.0, "guessed": True})
            feet[s].sort(key=lambda t: -t["p"][2])

    J = {}
    thick = 0.45 * body_r   # (thicker than this: the body)

    def limb(t, n_seg):
        """a limb's way from its root on the body to its tip: from the tip back toward the core, the first point at the
        trunk's side (as near its middle line as the trunk is thick there; in front of the waist) is the root"""
        pts, th = way(t)
        n = len(pts)
        k = 0
        for i in range(n - 1, -1, -1):
            p = pts[i]
            zi = zi_of(p[2])
            if pinch_zi is not None and zi <= pinch_zi:
                continue
            if math.hypot(p[0] - cx, p[1] - y_z[zi]) <= 1.15 * max(r_z[zi], 2 * vol.pitch):
                k = i
                break
        out = pts[k:].copy()
        # (a root on the middle line - a way that came in through the waist: moved out to the trunk's side)
        zi = zi_of(out[0][2])
        side_x = 0.6 * max(r_z[zi], 2 * vol.pitch)
        if abs(out[0][0] - cx) < side_x:
            out[0][0] = cx + math.copysign(side_x, t["p"][0] - cx)
        return out

    def arc_at(way_pts, share):
        seg = np.r_[0, np.cumsum(np.linalg.norm(np.diff(way_pts, axis=0), axis=1))]
        s = share * seg[-1]
        return np.array([np.interp(s, seg, way_pts[:, i]) for i in range(3)])

    def far_from_chord(way_pts, a, b, lo_share=0.15, hi_share=0.85):
        seg = np.r_[0, np.cumsum(np.linalg.norm(np.diff(way_pts, axis=0), axis=1))]
        tot = max(seg[-1], 1e-9)
        best, bi = -1.0, None
        for i, p in enumerate(way_pts):
            if not (lo_share <= seg[i] / tot <= hi_share):
                continue
            ab = b - a
            u = np.clip(np.dot(p - a, ab) / max(np.dot(ab, ab), 1e-12), 0, 1)
            d = np.linalg.norm(p - (a + ab * u))
            if d > best:
                best, bi = d, i
        return way_pts[bi] if bi is not None else arc_at(way_pts, 0.5)

    for i in range(1, N + 1):
        t = feet["L"][i - 1]
        if t.get("guessed") or t.get("mirror"):
            # (no way traced: a plain leg from the body's side out to the foot)
            foot = np.array([t["p"][0], y0, t["p"][2]])
            root = np.array([cx + 0.18 * W, y0 + 0.4 * H, t["p"][2] * 0.6 + (z0 + z1) / 2 * 0.4])
            pts = np.array([root, (root + foot) / 2 + np.array([0, 0.25 * H, 0]), foot])
        else:
            pts = limb(t, 4)
            if len(pts) < 3:
                pts = np.array([pts[0], (pts[0] + pts[-1]) / 2, pts[-1]])
        coxa, foot = pts[0].copy(), pts[-1].copy()
        foot[1] = y0
        top = int(np.argmax(pts[:, 1]))
        knee = pts[top] if 0.12 < top / max(len(pts) - 1, 1) < 0.8 and pts[top][1] > coxa[1] + 0.02 * H else far_from_chord(pts, coxa, foot)
        kk = int(np.argmin(np.linalg.norm(pts - knee, axis=1)))
        lower = pts[kk:]
        ankle = far_from_chord(lower, knee, foot, 0.3, 0.85) if len(lower) > 4 else knee + 0.65 * (foot - knee)
        femur = coxa + 0.3 * (knee - coxa) if np.linalg.norm(knee - coxa) > 0.05 * L else coxa + 0.35 * (knee - coxa)
        J[f"coxa_{i}_L"], J[f"femur_{i}_L"], J[f"knee_{i}_L"], J[f"ankle_{i}_L"], J[f"toe_{i}_L"] = coxa, femur, knee, ankle, foot
    # the right side: its own ways when traced (a creature is not quite symmetric), else the left's mirror
    for i in range(1, N + 1):
        t = feet["R"][i - 1]
        if t.get("guessed") or t.get("mirror"):
            continue
        pts = limb(t, 4)
        if len(pts) < 3:
            continue
        coxa, foot = pts[0].copy(), pts[-1].copy()
        foot[1] = y0
        top = int(np.argmax(pts[:, 1]))
        knee = pts[top] if 0.12 < top / max(len(pts) - 1, 1) < 0.8 and pts[top][1] > coxa[1] + 0.02 * H else far_from_chord(pts, coxa, foot)
        kk = int(np.argmin(np.linalg.norm(pts - knee, axis=1)))
        lower = pts[kk:]
        ankle = far_from_chord(lower, knee, foot, 0.3, 0.85) if len(lower) > 4 else knee + 0.65 * (foot - knee)
        femur = coxa + 0.3 * (knee - coxa)
        J[f"coxa_{i}_R"], J[f"femur_{i}_R"], J[f"knee_{i}_R"], J[f"ankle_{i}_R"], J[f"toe_{i}_R"] = coxa, femur, knee, ankle, foot

    # the body along the middle line: at a z, the height of its thickest point (a tail curled above the abdomen is
    # thinner: not taken for its middle)
    def mid_y(z, default=None):
        zi = zi_of(z)
        return float(y_z[zi]) if r_z[zi] > 0 else (default if default is not None else y0 + 0.4 * H)

    cz = [J[f"coxa_{i}_L"][2] for i in range(1, N + 1)]
    zf, zb = max(cz), min(cz)
    span = max(zf - zb, 0.05 * L)
    zs = np.arange(len(r_z))
    front_part = zs > pinch_zi if pinch_zi is not None else zs >= 0
    r_trunk = float(r_z[front_part].max()) if front_part.any() else body_r
    tz = zs[front_part & (r_z >= 0.35 * r_trunk)]
    tz1 = z_of(tz.max()) if len(tz) else z1
    head_z = max(min(zf + 0.15 * span + 0.02 * L, tz1 - 0.02 * L), zf + 0.01 * L)
    face_strip = P[(np.abs(P[:, 0] - cx) < 0.1 * W) & (P[:, 2] > head_z) & (np.abs(P[:, 1] - mid_y(head_z)) < 0.25 * H)]
    face_z = float(np.percentile(face_strip[:, 2], 98)) if len(face_strip) > 10 else tz1
    face_z = max(face_z, head_z + 0.03 * L)
    waist_z = z_of(pinch_zi) if pinch_zi is not None else zb - 0.08 * span - 0.01 * L
    waist_z = min(waist_z, zb - 0.01 * L)
    back_part = zs < zi_of(waist_z)
    r_abd = float(r_z[back_part].max()) if back_part.any() else 0.0
    az = zs[back_part & (r_z >= 0.35 * max(r_abd, 1e-9))]
    abd_z = z_of(az.min()) if len(az) and z_of(az.min()) < waist_z - 0.03 * L else waist_z - 0.06 * L
    J["head"] = [cx, mid_y(head_z), head_z]
    J["face"] = [cx, mid_y(face_z - 0.02 * L, J["head"][1]), face_z]
    J["waist"] = [cx, mid_y(waist_z), waist_z]
    J["abd_end"] = [cx, mid_y(abd_z + 0.02 * L, J["waist"][1]), abd_z]
    tail_way = None
    if opts.get("tail"):
        # the stinger: the far tip on the middle line behind the waist or above the body; its way from the trunk's
        # core runs through the abdomen (thick) into the tail (thinner): the abdomen ends where the way thins
        used = {id(t) for ts in feet.values() for t in ts} | {id(t) for t in claws.values()}
        top_y = J["head"][1] + 0.1 * H
        cand = [t for t in tips if id(t) not in used and abs(t["p"][0] - cx) < 0.15 * W and (t["p"][2] < waist_z or t["p"][1] > top_y)]
        if cand:
            pts, th = way(max(cand, key=lambda t: t["len"]))
            k0 = next((i for i, q in enumerate(pts) if q[2] < waist_z), None)
            if k0 is not None and len(pts) - k0 > 6:
                th_b = th[k0:]
                thick_b = float(th_b[: max(2, len(th_b) // 3)].max())
                k1 = next((i for i in range(len(th_b)) if i > 2 and th_b[i] < 0.55 * thick_b), len(th_b) // 3)
                k1 = min(max(k1, 2), len(th_b) - 4)
                ab = pts[k0:k0 + k1 + 1]
                J["abd_end"] = [cx, float(ab[-1][1]), float(ab[-1][2])]
                tail_way = pts[k0 + k1:]
    K = __import__("creature_templates").multileg_trunk(N)
    for i in range(1, K):
        p = np.array(J["waist"]) + (np.array(J["head"]) - np.array(J["waist"])) * i / K
        p[1] = mid_y(p[2], p[1])
        J[f"trunk_{i}"] = p
    a1 = (np.array(J["waist"]) + np.array(J["abd_end"])) / 2
    a1[1] = mid_y(a1[2], a1[1]) if tail_way is None else a1[1]
    J["abd_1"] = a1
    # the head's width and height (for its small parts)
    hx = P[(np.abs(P[:, 2] - head_z) < 0.03 * L)]
    hw = float(np.percentile(np.abs(hx[:, 0] - cx), 60)) if len(hx) else 0.08 * W
    hh = float(np.ptp(hx[:, 1])) if len(hx) else 0.2 * H
    hy = J["head"][1]
    J["mand_L"] = [cx + 0.35 * hw, hy - 0.15 * hh, face_z - 0.05 * L]
    J["mtip_L"] = [cx + 0.2 * hw, hy - 0.25 * hh, face_z + 0.01 * L]
    if opts.get("antennae"):
        # (no antenna's tip found: a short one up and forward, inside the model's box)
        top_y = min(hy + 0.3 * hh + 0.12 * H, y0 + H)
        J["ant_L"] = [cx + 0.35 * hw, hy + 0.3 * hh, face_z - 0.03 * L]
        J["amid_L"] = [cx + 0.6 * hw, (hy + 0.3 * hh + top_y) / 2, min(face_z + 0.03 * L, z1)]
        J["atip_L"] = [cx + 0.85 * hw, top_y, min(face_z + 0.06 * L, z1)]
        up = [t for t in tips if t["p"][2] > head_z and t["p"][1] > hy and t["p"][0] > cx + 0.03 * W]
        if up:   # (an antenna's tip found: the far tip in front, above the head)
            tip = max(up, key=lambda t: t["p"][2])["p"]
            J["atip_L"] = tip
            J["amid_L"] = (np.array(J["ant_L"]) + tip) / 2 + np.array([0.02 * W, 0.04 * H, 0])
    if opts.get("wings"):
        top = P[(np.abs(P[:, 0] - cx) < 0.25 * W)]
        ty = float(np.percentile(top[:, 1], 97)) if len(top) else y0 + H
        bw = float(np.percentile(np.abs(P[np.abs(P[:, 2] - (zf + zb) / 2) < 0.05 * L][:, 0] - cx), 50)) if len(P) else 0.2 * W
        J["wbase_L"] = [cx + 0.35 * bw, ty - 0.12 * H, zf - 0.05 * L]
        J["wmid_L"] = [cx + 0.55 * bw, ty - 0.05 * H, (zf + J["abd_end"][2]) / 2]
        J["wtip_L"] = [cx + 0.35 * bw, ty - 0.2 * H, J["abd_end"][2] + 0.02 * L]
    if opts.get("claws"):
        for s, sgn in (("L", 1), ("R", -1)):
            t = claws.get(s)
            if t is None:
                continue
            pts = limb(t, 3)
            if len(pts) < 3:
                continue
            tip = pts[-1]
            root = pts[0]
            elbow = far_from_chord(pts, root, tip, 0.15, 0.6)
            # the wrist: where the way thickens into the hand (from the tip back), else at two thirds
            th = np.array([edt[vol.idx(p)] for p in pts])
            far = th[len(th) // 2:]
            k = len(th) // 2 + int(np.argmax(far)) if len(far) else int(0.65 * len(pts))
            wrist = pts[max(min(k, len(pts) - 2), 1)]
            wrist = wrist + 0.35 * (pts[max(1, int(0.55 * len(pts)))] - wrist) if np.linalg.norm(tip - wrist) < 0.05 * L else wrist
            hand = tip - wrist
            hinge = wrist + 0.45 * hand
            out = np.array([sgn, 0.0, 0.0])
            pinch = tip + out * 0.25 * np.linalg.norm(hand) - 0.1 * hand
            J[f"palp_{s}"], J[f"pelbow_{s}"], J[f"pwrist_{s}"] = root, elbow, wrist
            J[f"claw_{s}"], J[f"hinge_{s}"], J[f"pinch_{s}"] = tip, hinge, pinch
        if "palp_L" not in J:   # (no pincer's tip found: a guessed arm in front)
            J["palp_L"] = [cx + 0.3 * hw, hy - 0.1 * hh, head_z]
            J["pelbow_L"] = [cx + 0.9 * hw, hy - 0.05 * hh, face_z]
            J["pwrist_L"] = [cx + 0.9 * hw, hy - 0.2 * hh, face_z + 0.12 * L]
            J["claw_L"] = [cx + 0.6 * hw, y0 + 0.05 * H, face_z + 0.3 * L]
            J["hinge_L"] = list(np.array(J["pwrist_L"]) + 0.45 * (np.array(J["claw_L"]) - np.array(J["pwrist_L"])))
            J["pinch_L"] = [cx + 0.85 * hw, y0 + 0.05 * H, face_z + 0.28 * L]
    if opts.get("tail"):
        _tail(J, tail_way, cx, H, L)
    J = {k: [round(float(v[0]), 5), round(float(v[1]), 5), round(float(v[2]), 5)] for k, v in J.items()}
    import creature_templates as CT
    return {"template": "multileg", "yaw": yaw, "cx": round(cx, 5), "joints": CT.mirrored(J, cx), "mouth": None,
            "opts": opts, "height": round(H, 5), "length": round(L, 5)}


def _tail(J, way_pts, cx, H, L):
    """a scorpion's tail: along its way (the abdomen's end .. the stinger's tip), its points spaced evenly, the
    stinger's base at 85 % of it; no way found - a tail curled up and forward over the back"""
    import creature_templates as CT
    T = CT.MULTILEG_TAIL_N
    base = np.array(J["abd_end"], dtype=float)
    pts = way_pts
    if pts is None or len(pts) < 4:
        a = np.linspace(0, math.pi * 0.9, 12)
        R = 0.25 * L
        pts = np.array([[cx, base[1] + R * math.sin(t), base[2] - R * 0.3 * math.sin(t) - R * 0.2 * (1 - math.cos(t))] for t in a])
    seg = np.r_[0, np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]

    def at(share):
        return np.array([np.interp(share * seg[-1], seg, pts[:, i]) for i in range(3)])
    for i in range(1, T + 2):
        p = at(0.85 * (i - 1) / T)
        J[f"tail_{i}"] = [cx, p[1], p[2]]
    tip = at(1.0)
    J["sting"] = [cx, tip[1], tip[2]]
