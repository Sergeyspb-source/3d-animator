"""The mechanical rig's cut (env sf3d: numpy + scipy; called by blender_mech_rig.py as a subprocess): a skinned
hard-surface model (a Tripo / TRELLIS robot: one ~25-60k triangle shell) taken apart into rigid plates, one bone each.

    python mech_cut.py in.npz plan.json out.npz

in.npz (written by blender_mech_rig.py): V (n,3) rest positions (Blender world, Z up), F (m,3) triangles, W (n,b)
skin weights, heads / tails (b,3), parents (b,) (-1: none), names (b,); plan.json: {"kind", "height", "joints":
{bone: {"mode": auto|split|band, "piece": auto|ball|hinge|sleeve|none, "knife": {...}}}, "ranges": {bone: {"deg",
"axis", "ratio"}} (measured on the clips: blender_mech_measure.py), "taper", "band"}.

What it does
1. Weld by position (a GLB splits its vertices along UV seams), the faces' neighbours across welded edges.
2. Each face to one bone: the vertices' strongest bone, the face's vote; bones that lead too little (a UniRig leaf, a
   fingertip) given to their parent; specks of one bone inside another's area given to the area.
3. Each joint (a bone and the nearest ancestor that leads faces) re-cut by a MINIMUM CUT in a band round the joint: the
   faces of the band are a graph (neighbours across edges), the cost of cutting an edge is its length times how flat it
   is (a concave crease - a groove between two plates - costs up to 30 times less), times a mild pull toward the joint;
   the cheapest closed line round the limb follows the grooves. Or the user's knife (a disc through three points or a
   closed path of points, tool/knife.py's) decides the side of each face in the band.
4. Each joint: SPLIT (the mesh parted along the cut, each side capped, a joint piece from mech_units in the gap: a ball,
   a hinge drum across the bend's axis, a sleeve over a waist) or a narrow flexible BAND (the skin blended over a ring
   a third of the limb's radius wide). Why: a joint that turns less than 8 degrees in the clips (and not on a groove)
   gets a band - a split would only add a seam; a joint that turns more would tear a welded border or stretch a band.
   The piece: none for small parts (fingers, toes) or small turns; a hinge when one axis carries the turn (the
   measured rotations' main axis holds 3/4+: a knee, an elbow); a sleeve along a trunk (the bone goes on in its
   parent's line: a waist, a neck); else a ball.
5. A split's sides are tapered (pulled toward the joint's axis and a little apart over 0.6 of its radius) so each plate
   ENDS like a machined part and the seam reads as a joint.

out.npz: label (m,) bone per face, group (m,) split group per face (the parts that stay welded together), disp_keys
(k,2) (welded vertex, group) + disp (k,3), band_v / band_a / band_b / band_w (vertex, from bone, to bone, its weight),
weld (n,) the welded index of each vertex; and plan.out.json: per joint {mode, piece, why, range, radius, crease,
loop: points per side for the caps, piece placement}.
"""
import json
import math
import re
import sys
from pathlib import Path

import numpy as np

# ---------------------------------------------------------------- defaults by bone name (when no clip was measured)
#  (pattern, degrees, kind of turn: "hinge" one axis, "ball" any, "trunk" along a body's line, "spin" about its own axis)
DEFAULTS = [
    (r"(Up|Upper)Leg|Thigh", 80, "ball"), (r"(Low|Lower)?Leg$|Shin|Calf|Knee", 115, "hinge"), (r"Foot|Ankle", 40, "hinge"),
    (r"Toe", 35, "hinge"), (r"ForeArm|LowerArm|Elbow", 120, "hinge"), (r"(Up|Upper)?Arm$", 100, "ball"),
    (r"Hand$|Wrist", 50, "ball"), (r"Shoulder|Clavicle", 15, "ball"), (r"Spine|Chest|Waist", 12, "trunk"),
    (r"Neck", 25, "trunk"), (r"Head$", 35, "ball"), (r"Thumb|Index|Middle|Ring|Pinky|Finger", 70, "hinge"),
    (r"Jaw", 25, "hinge"),
    # creature templates (creature_templates.py) and UniRig creatures
    (r"leg_[FB][LR]_1$", 15, "ball"), (r"leg_[FB][LR]_2$", 55, "ball"), (r"leg_[FB][LR]_[345]$", 65, "hinge"),
    (r"wing_[LR]_1$", 70, "ball"), (r"wing_[LR]_[23]$", 50, "hinge"),
    (r"^spine_\d+$|^chest$|^hips$", 10, "trunk"), (r"^neck_\d+$", 20, "trunk"), (r"^head$", 30, "ball"),
    (r"^tail_\d+$", 25, "ball"),
    # mechanical templates (drones, turrets)
    (r"^rotor", 360, "spin"), (r"^yaw", 360, "spin"), (r"^pitch|^gun", 30, "hinge"), (r"^thruster", 25, "ball"),
    (r"^ring", 360, "spin"), (r"^barrel|^recoil", 0, "slide"), (r"^lens|^eye", 15, "ball"), (r"^wing", 20, "hinge"),
]


def default_turn(name):
    for pat, deg, kind in DEFAULTS:
        if re.search(pat, name):
            return deg, kind
    return 30, "ball"


# ---------------------------------------------------------------- mesh helpers
def weld(V):
    span = float(np.ptp(V, axis=0).max()) or 1.0
    key = np.round((V - V.min(0)) / span * 2e6).astype(np.int64)
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    return first, inv.ravel()


def adjacency(F):
    """face pairs across shared edges: (fa, fb, edge vertex a, edge vertex b); boundary edges dropped; an edge with
    more than two faces joins each to the next"""
    m = len(F)
    E = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    fid = np.tile(np.arange(m), 3)
    E.sort(axis=1)
    order = np.lexsort((E[:, 1], E[:, 0]))
    E, fid = E[order], fid[order]
    same = np.all(E[1:] == E[:-1], axis=1)
    i = np.nonzero(same)[0]
    return fid[i], fid[i + 1], E[i, 0], E[i, 1]


def components(n, a, b, mask=None):
    """connected components of n nodes over edges a-b (union-find); mask: only these nodes count"""
    parent = np.arange(n)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for x, y in zip(a, b):
        if mask is not None and not (mask[x] and mask[y]):
            continue
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[rx] = ry
    return np.array([find(x) for x in range(n)])


def smoothstep(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3 - 2 * x)


# ---------------------------------------------------------------- the cut
class Model:
    def __init__(self, d, plan):
        self.plan = plan
        self.names = [str(x) for x in d["names"]]
        self.heads, self.tails, self.parents = d["heads"], d["tails"], d["parents"].astype(int)
        V0, F0, W0 = d["V"], d["F"].astype(np.int64), d["W"]
        self.first, self.weld = weld(V0)
        self.V = V0[self.first]
        self.W = W0[self.first]
        F = self.weld[F0]
        self.F0n = len(F)
        self.F = F
        self.nb = len(self.names)
        self.H = float(plan.get("height") or np.ptp(self.V[:, 2]))
        self.fa, self.fb, self.ea, self.eb = adjacency(F)
        a, b, c = self.V[F[:, 0]], self.V[F[:, 1]], self.V[F[:, 2]]
        n = np.cross(b - a, c - a)
        self.area = np.linalg.norm(n, axis=1) / 2
        self.N = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-20)
        self.C = (a + b + c) / 3
        self.frame = {}   # a bone whose joint is framed by another's head and axis (the chest merged down to the waist)
        self.children = {i: [] for i in range(self.nb)}
        for i, p in enumerate(self.parents):
            if p >= 0:
                self.children[p].append(i)

    def subtree(self, i):
        out, st = [], [i]
        while st:
            x = st.pop()
            out.append(x)
            st += self.children[x]
        return out

    # -------------------------------------------------------------- faces to bones
    def label(self):
        W = self.W.copy()
        lead = np.bincount(W.argmax(1), minlength=self.nb)
        small = max(30, int(0.002 * len(self.V)))
        order = sorted(range(self.nb), key=lambda i: -len(self.subtree(i)))   # leaves last: given up first
        self.merged = {}
        for i in reversed(order):
            if 0 < lead[i] < small and self.parents[i] >= 0 and self.plan.get("joints", {}).get(self.names[i], {}).get("mode") != "split":
                p = self.parents[i]
                W[:, p] += W[:, i]
                W[:, i] = 0
                lead[p] += lead[i]
                lead[i] = 0
                self.merged[self.names[i]] = self.names[p]
        vl = W.argmax(1)
        f = self.F
        L = vl[f]
        lab = np.where(L[:, 1] == L[:, 2], L[:, 1], L[:, 0])
        votes = W[f].sum(1)
        odd = (L[:, 0] != L[:, 1]) & (L[:, 1] != L[:, 2]) & (L[:, 0] != L[:, 2])
        lab[odd] = votes[odd].argmax(1)
        self.lab = lab
        self.clean_specks()
        return lab

    def smooth_borders(self, iters=4):
        """a min cut on a triangle mesh zig-zags from edge to edge; a face two of whose three neighbours hold another
        bone takes that bone (a tooth of the line filled in, a notch cut off) - the seam reads as a machined edge, not
        a crack"""
        m = len(self.F)
        nb = -np.ones((m, 3), np.int64)
        cnt = np.zeros(m, np.int64)
        for a, b in zip(self.fa.tolist(), self.fb.tolist()):
            if cnt[a] < 3:
                nb[a, cnt[a]] = b
                cnt[a] += 1
            if cnt[b] < 3:
                nb[b, cnt[b]] = a
                cnt[b] += 1
        flipped = 0
        for _ in range(iters):
            L = self.lab
            NL = np.where(nb >= 0, L[np.maximum(nb, 0)], -1)
            to = np.full(m, -1)
            for i, j in ((0, 1), (0, 2), (1, 2)):
                same = (NL[:, i] == NL[:, j]) & (NL[:, i] >= 0) & (NL[:, i] != L)
                to = np.where(same & (to < 0), NL[:, i], to)
            ch = to >= 0
            if not ch.any():
                break
            self.lab = np.where(ch, to, L)
            flipped += int(ch.sum())
        return flipped

    def clean_specks(self, rounds=3):
        """islands of a bone's faces inside another bone's area (heat weights' speckles): to the area round them"""
        m = len(self.F)
        for _ in range(rounds):
            same = self.lab[self.fa] == self.lab[self.fb]
            comp = components(m, self.fa[same], self.fb[same])
            changed = 0
            sizes = np.bincount(comp, minlength=m)
            for b in np.unique(self.lab):
                cs = np.unique(comp[self.lab == b])
                if len(cs) < 2:
                    continue
                big = cs[np.argmax(sizes[cs])]
                for c in cs:
                    if c == big or sizes[c] > 0.25 * sizes[big]:
                        continue
                    faces = np.nonzero(comp == c)[0]
                    fs = set(faces.tolist())
                    nb = {}
                    for x, y in ((self.fa, self.fb), (self.fb, self.fa)):
                        sel = np.isin(x, faces) & ~np.isin(y, faces)
                        for l in self.lab[y[sel]]:
                            nb[l] = nb.get(l, 0) + 1
                    if nb:
                        self.lab[faces] = max(nb, key=nb.get)
                        changed += len(fs)
            if not changed:
                break

    # -------------------------------------------------------------- a joint's band and min cut
    def owner(self, i):
        """the nearest bone at or above i that leads faces"""
        have = set(np.unique(self.lab).tolist())
        while i >= 0 and i not in have:
            i = self.parents[i]
        return i

    def border(self, P, side):
        """welded edges between faces of bone P and faces of the bone set `side`: (fa, fb, va, vb) with fa on P"""
        la, lb = self.lab[self.fa], self.lab[self.fb]
        s = np.isin(lb, side) & (la == P)
        t = np.isin(la, side) & (lb == P)
        fa = np.r_[self.fa[s], self.fb[t]]
        fb = np.r_[self.fb[s], self.fa[t]]
        return fa, fb, np.r_[self.ea[s], self.ea[t]], np.r_[self.eb[s], self.eb[t]]

    def axis_frame(self, c):
        c = self.frame.get(c, c)
        J = self.heads[c]
        a = self.tails[c] - J
        a = a / (np.linalg.norm(a) or 1.0)
        return J, a

    def radial(self, X, J, a):
        d = X - J
        t = d @ a
        return t, np.linalg.norm(d - np.outer(t, a), axis=1)

    def knife_side(self, knife, X, nrm):
        """+1 / -1 side of each point by the user's knife: a disc through three points ({"p": [a, b, c], "margin"})
        or a closed path of surface points ({"type": "path", "p": [...]}); 0 outside the disc"""
        P = np.array(knife["p"], float)
        if knife.get("type") == "path" or len(P) > 3:
            m = len(P)
            A, B = P, np.roll(P, -1, axis=0)
            best = np.full(len(X), np.inf)
            sign = np.zeros(len(X))
            # each span's plane holds the span and the surface's normal near it (knife_geo.path_cut's rule)
            for k in range(m):
                ab = B[k] - A[k]
                ln = np.linalg.norm(ab) or 1.0
                u = np.clip(((X - A[k]) @ ab) / ln ** 2, 0, 1)
                q = A[k] + np.outer(u, ab)
                dist = np.linalg.norm(X - q, axis=1)
                near = np.argsort(np.linalg.norm(X - (A[k] + B[k]) / 2, axis=1))[:8]
                sn = nrm[near].mean(0)
                pn = np.cross(ab / ln, sn)
                pn /= np.linalg.norm(pn) or 1.0
                s = np.sign((X - A[k]) @ pn)
                take = dist < best
                best[take], sign[take] = dist[take], s[take]
            return sign
        a, b, c = P[:3]
        n = np.cross(b - a, c - a)
        nn = n @ n
        centre = a + (np.cross((c - a) @ (c - a) * n, b - a) + (b - a) @ (b - a) * np.cross(c - a, n)) / (2 * nn)
        n = n / math.sqrt(nn)
        R = np.linalg.norm(a - centre) * (1 + float(knife.get("margin", 0.25)))
        d = X - centre
        h = d @ n
        r = np.linalg.norm(d - np.outer(h, n), axis=1)
        return np.where(r <= R, np.sign(h), 0.0)

    def recut(self, c, P, opts):
        """the border between P's faces and the faces of c's subtree moved onto the cheapest line round the joint"""
        side = [x for x in self.subtree(c)]
        cyl = opts.get("cyl")
        if cyl:   # what spins (a fan in its duct): a cylinder about the bone's axis, out to the rim mark
            J, a = self.axis_frame(c)
            tf, rf = self.radial(self.C, J, a)
            r, h = float(cyl["r"]), float(cyl.get("h", 0.5 * float(cyl["r"])))
            on = np.isin(self.lab, side + [P])
            inside = on & (rf < r) & (np.abs(tf) < h)
            back = on & ~inside & np.isin(self.lab, side)
            self.lab[inside] = c
            self.lab[back] = P
            return {"r": r, "t0": 0.0, "w": h, "faces": int(inside.sum()), "cut": "cylinder", "moved": int(back.sum())}
        fa, fb, va, vb = self.border(P, side)
        if len(fa) == 0:
            return None
        J, a = self.axis_frame(c)
        bv = np.unique(np.r_[va, vb])
        tb, rb = self.radial(self.V[bv], J, a)
        r = float(np.median(rb)) or 0.02 * self.H
        t0 = float(np.median(tb))
        Lc = float(np.linalg.norm(self.tails[c] - self.heads[c]))
        Lp = float(np.linalg.norm(self.tails[P] - self.heads[P])) if P >= 0 else Lc
        w = float(np.clip(0.9 * r, 0.03 * self.H, 0.45 * max(Lc, 1e-3)))
        w = min(w, 0.6 * max(Lp, 1e-3))
        tf, rf = self.radial(self.C, J, a)
        on = np.isin(self.lab, side + [P])
        band = on & (np.abs(tf - t0) <= w) & (rf <= 2.4 * r + 0.01 * self.H)
        idx = np.nonzero(band)[0]
        if len(idx) < 8:
            return {"r": r, "t0": t0, "w": w, "faces": int(len(idx)), "cut": "kept"}
        pos = -np.ones(len(self.F), np.int64)
        pos[idx] = np.arange(len(idx))
        knife = opts.get("knife")
        if knife:
            s = self.knife_side(knife, self.C[idx], self.N[idx])
            tip = self.knife_side(knife, self.tails[c][None], self.N[idx[:1]])[0]
            if tip == 0:
                tip = np.sign(np.mean(s[tf[idx] > t0])) or 1.0
            child = s == tip
            keep = s == 0
            child[keep] = np.isin(self.lab[idx[keep]], side)
            how = "knife"
        else:
            child = self.min_cut(idx, pos, side, P, J, a, t0, w)
            how = "groove"
        f = idx
        was_side = np.isin(self.lab[f], side)
        to_p = was_side & ~child
        to_c = ~was_side & child
        self.lab[f[to_p]] = P
        self.lab[f[to_c]] = c
        return {"r": r, "t0": t0, "w": w, "faces": int(len(idx)), "cut": how,
                "moved": int(to_p.sum() + to_c.sum())}

    def min_cut(self, idx, pos, side, P, J, a, t0, w):
        from scipy.sparse import csr_matrix
        from scipy.sparse.csgraph import maximum_flow
        n = len(idx)
        s, t = n, n + 1
        ina, inb = pos[self.fa] >= 0, pos[self.fb] >= 0
        both = ina & inb
        A, B = pos[self.fa[both]], pos[self.fb[both]]
        ea, eb = self.ea[both], self.eb[both]
        L = np.linalg.norm(self.V[ea] - self.V[eb], axis=1)
        fa, fb = self.fa[both], self.fb[both]
        cosang = np.clip(np.sum(self.N[fa] * self.N[fb], 1), -1, 1)
        ang = np.degrees(np.arccos(cosang))
        concave = (np.sum((self.C[fb] - self.C[fa]) * self.N[fa], 1) > 0) & (np.sum((self.C[fa] - self.C[fb]) * self.N[fb], 1) > 0)
        cost = np.where(concave, np.maximum(0.03, 1 - np.minimum(1, ang / 45.0)) ** 2,
                        np.maximum(0.3, 1 - 0.6 * np.minimum(1, ang / 60.0)))
        mid = (self.V[ea] + self.V[eb]) / 2
        te = (mid - J) @ a
        base = L * cost * (1 + 1.5 * (te / w) ** 2)
        cap = np.maximum(1, np.round(base / max(base.max(), 1e-12) * 2e4)).astype(np.int64)
        # terminals: band faces next to the outside's P faces -> source, next to the subtree's -> sink
        oa = ina & ~inb
        ob = inb & ~ina
        inner = np.r_[pos[self.fa[oa]], pos[self.fb[ob]]]
        outer = np.r_[self.fb[oa], self.fa[ob]]
        src = np.unique(inner[self.lab[outer] == P])
        snk = np.unique(inner[np.isin(self.lab[outer], side)])
        tf = (self.C[idx] - J) @ a
        if len(src) == 0:
            src = np.nonzero(tf < t0 - 0.7 * w)[0]
        if len(snk) == 0:
            snk = np.nonzero(tf > t0 + 0.7 * w)[0]
        both_t = np.intersect1d(src, snk)
        src, snk = np.setdiff1d(src, both_t), np.setdiff1d(snk, both_t)
        if len(src) == 0 or len(snk) == 0:
            return np.isin(self.lab[idx], side)
        big = int(min(2 ** 30, cap.sum() + 1))
        rows = np.r_[A, B, np.full(len(src), s), snk]
        cols = np.r_[B, A, src, np.full(len(snk), t)]
        data = np.r_[cap, cap, np.full(len(src), big), np.full(len(snk), big)]
        G = csr_matrix((data.astype(np.int32), (rows, cols)), shape=(n + 2, n + 2))
        G.sum_duplicates()
        res = maximum_flow(G, s, t)
        flow = res.flow if hasattr(res, "flow") else res.residual
        R = (G - flow).tocsr()
        R.data[R.data < 0] = 0
        R.eliminate_zeros()
        seen = np.zeros(n + 2, bool)
        seen[s] = True
        st = [s]
        indptr, ind = R.indptr, R.indices
        while st:
            x = st.pop()
            for y in ind[indptr[x]:indptr[x + 1]]:
                if not seen[y]:
                    seen[y] = True
                    st.append(y)
        return ~seen[:n]

    # -------------------------------------------------------------- the cut line's measures
    def loop_info(self, P, c):
        side = self.subtree(c)
        fa, fb, va, vb = self.border(P, side)
        if len(fa) == 0:
            return None
        J, a = self.axis_frame(c)
        L = np.linalg.norm(self.V[va] - self.V[vb], axis=1)
        cosang = np.clip(np.sum(self.N[fa] * self.N[fb], 1), -1, 1)
        ang = np.degrees(np.arccos(cosang))
        concave = (np.sum((self.C[fb] - self.C[fa]) * self.N[fa], 1) > 0)
        crease = float(L[(ang > 20) & concave].sum() / max(L.sum(), 1e-12))
        bv = np.unique(np.r_[va, vb])
        tb, rb = self.radial(self.V[bv], J, a)
        return {"edges": (va, vb), "faces": (fa, fb), "length": float(L.sum()), "crease": crease,
                "r": float(np.median(rb)), "t": float(np.median(tb)), "verts": bv,
                "centre": self.V[bv].mean(0)}


def chain_loops(va, vb):
    """closed loops (lists of welded vertex ids) from undirected edges"""
    nb = {}
    for x, y in zip(va.tolist(), vb.tolist()):
        nb.setdefault(x, []).append(y)
        nb.setdefault(y, []).append(x)
    used = set()
    loops = []
    for start in list(nb):
        if start in used:
            continue
        loop = [start]
        used.add(start)
        prev, cur = None, start
        while True:
            nxt = [y for y in nb[cur] if y != prev and (y not in used or (y == start and len(loop) > 2))]
            if not nxt:
                break
            y = nxt[0]
            if y == start:
                break
            loop.append(y)
            used.add(y)
            prev, cur = cur, y
        if len(loop) >= 3:
            loops.append(loop)
    return loops


def decide(M, c, P, info, opts, rng, chain=None):
    """split or band, and which piece, and why (chain: the merged trunk's whole turn, its bones' turns added)"""
    name = M.names[c]
    deg, kind = default_turn(name)
    meas = (M.plan.get("ranges") or {}).get(name) if chain is None else {"deg": chain}
    axis = None
    ratio = None
    if meas:
        deg = float(meas.get("deg", deg))
        axis = meas.get("axis")
        ratio = meas.get("ratio")
    r = info["r"]
    small = r < 0.014 * M.H
    mode = opts.get("mode", "auto")
    why = []
    if mode == "auto":
        if kind == "spin":
            mode = "split"
            why.append("spins about its own axis: a clean cut ring never opens")
        elif deg < 8 and info["crease"] < 0.5:
            mode = "band"
            why.append(f"turns {deg:.0f}° only: a narrow band keeps the shell whole")
        else:
            mode = "split"
            why.append(f"turns {deg:.0f}°: a welded border would tear, a band would stretch")
            if info["crease"] >= 0.5:
                why.append(f"cut on a groove ({info['crease'] * 100:.0f}% of the line in a crease)")
    else:
        why.append("chosen by hand")
    piece = opts.get("piece", "auto")
    cf = M.frame.get(c, c)
    Jd = M.tails[cf] - M.heads[cf]
    Pd = M.tails[P] - M.heads[P] if P >= 0 else Jd
    straight = float(np.dot(Jd, Pd) / ((np.linalg.norm(Jd) * np.linalg.norm(Pd)) or 1.0))
    if mode == "split" and piece == "auto":
        if kind in ("spin", "slide"):
            piece = "none"
            why.append("its own motion keeps the cut closed: no piece")
        elif small or deg < 15:
            piece = "none"
            why.append("small part / small turn: caps only")
        elif kind == "hinge" and (ratio is None or ratio >= 0.75):
            piece = "hinge"
            why.append("one axis carries the turn: a hinge" + (f" ({ratio * 100:.0f}% of it)" if ratio is not None else ""))
        elif kind == "ball" and ratio is not None and ratio >= 0.97 and deg < 30:
            piece = "hinge"
            why.append(f"a ball joint that only swings one way here ({ratio * 100:.0f}%): a hinge")
        elif kind == "trunk" or (straight > 0.85 and r > 0.05 * M.H and deg < 40):
            piece = "sleeve"
            why.append("along the body's line: a sleeve")
        else:
            piece = "ball"
            why.append("turns every way: a ball")
    if mode == "band":
        piece = "none"
    if axis is None:   # the bend's axis by default: square to the bone and to the body's forward (Blender -Y)
        fwd = np.array([0.0, -1.0, 0.0])
        a = Jd / (np.linalg.norm(Jd) or 1.0)
        ax = np.cross(a, fwd)
        if np.linalg.norm(ax) < 0.3:
            ax = np.cross(a, np.array([0, 0, 1.0]))
        axis = (ax / (np.linalg.norm(ax) or 1.0)).tolist()
    return {"mode": mode, "piece": piece, "deg": round(deg, 1), "kind": kind, "axis": axis, "why": "; ".join(why),
            "straight": round(straight, 3)}


def run(inp, plan_path, out):
    d = np.load(inp, allow_pickle=False)
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    M = Model(d, plan)
    M.label()
    rng = np.random.default_rng(1)
    jopts = plan.get("joints") or {}
    # the joints, root first: a bone that leads faces and its nearest ancestor that does
    have = set(np.unique(M.lab).tolist())
    depth = {}
    for i in range(M.nb):
        k, x = 0, i
        while M.parents[x] >= 0:
            x = M.parents[x]
            k += 1
        depth[i] = k
    joints = []
    for c in sorted(have, key=lambda i: depth[i]):
        P = M.owner(M.parents[c]) if M.parents[c] >= 0 else -1
        if P < 0:
            continue
        joints.append((c, P))
    report = {"joints": {}, "merged": M.merged, "faces": int(len(M.F)), "verts": int(len(M.V)), "height": M.H}
    trunk = [c for c in sorted(have, key=lambda i: depth[i]) if re.search(r"(Spine\d*|Chest|UpperChest)$", M.names[c])]
    chest, skip, chain_deg = None, set(), {}
    if plan.get("trunk", "waist" if plan.get("kind") == "humanoid" else "joints") == "waist" and len(trunk) > 1:
        # (a robot's chest is one block on a waist swivel: three cuts across the chest plates read as cracks)
        chest = trunk[-1]
        skip = set(trunk[1:])
        rg = plan.get("ranges") or {}
        chain_deg[chest] = sum(float((rg.get(M.names[b]) or {}).get("deg", default_turn(M.names[b])[0])) for b in trunk)
        report["waist"] = {"chest": M.names[chest], "merged": [M.names[b] for b in trunk[:-1]], "deg": round(chain_deg[chest], 1)}
    # merged joints: the child's plates go to the parent's part, its turn shows at its own children's cuts (a
    # humanoid robot's collarbones: half the chest led by them, a crack down its middle at every shrug)
    merge = {c for c, P in joints if jopts.get(M.names[c], {}).get("mode") == "merge"
             or (plan.get("kind") == "humanoid" and "mode" not in jopts.get(M.names[c], {})
                 and re.search(r"(Shoulder|Clavicle)$", M.names[c]))}
    skip |= merge
    report["merged_joints"] = [M.names[c] for c in merge]
    cuts = {}
    for c, P in joints:
        o = jopts.get(M.names[c], {})
        if o.get("mode") == "none" or c in skip:
            continue
        cuts[c if c != (trunk[0] if chest is not None else -1) else chest] = M.recut(c, P, o)
    for c in sorted(merge, key=lambda i: -depth[i]):
        P = M.owner(M.parents[c])
        if P >= 0:
            M.lab[M.lab == c] = chest if (chest is not None and P in trunk) else P
    if chest is not None or merge:
        if chest is not None:
            M.lab[np.isin(M.lab, trunk[:-1])] = chest
            M.frame[chest] = trunk[0]
        have = set(np.unique(M.lab).tolist())
        joints = []
        for c in sorted(have, key=lambda i: depth[i]):
            P = M.owner(M.parents[c]) if M.parents[c] >= 0 else -1
            if P >= 0:
                joints.append((c, P))
    report["smoothed"] = M.smooth_borders()
    M.clean_specks(rounds=2)
    # decisions on the final lines
    groups_join = []
    dec = {}
    for c, P in joints:
        info = M.loop_info(P, c)
        if info is None:
            continue
        d_ = decide(M, c, P, info, jopts.get(M.names[c], {}), rng, chain_deg.get(c))
        d_.update(radius=round(info["r"], 4), crease=round(info["crease"], 3), cut=(cuts.get(c) or {}).get("cut", "kept"),
                  loop_len=round(info["length"], 4), parent=M.names[P])
        dec[c] = (d_, info, P)
        if d_["mode"] != "split":
            groups_join.append((c, P))
    # split groups: the faces' bones joined across band joints
    lab_ids = np.arange(M.nb)
    g = components(M.nb, [c for c, _ in groups_join], [P for _, P in groups_join])
    group = g[M.lab]
    # taper the split sides; bands' weights
    disp = {}
    band_v, band_a, band_b, band_w, band_g = [], [], [], [], []
    taper = float(plan.get("taper", 1.0))
    bandw = float(plan.get("band", 0.5))
    vgroups = {}   # welded vertex -> the groups whose faces use it
    for f, gg in zip(M.F, group):
        for v in f:
            vgroups.setdefault(int(v), set()).add(int(gg))
    for c, (d_, info, P) in dec.items():
        J, a = M.axis_frame(c)
        r = info["r"]
        side = set(M.subtree(c))
        if d_["mode"] == "split":
            if taper <= 0:
                continue
            # the vertices near the line on each side: pulled toward the axis and away from the line
            bv = info["verts"]
            for sgn, gid in ((1, int(g[c])), (-1, int(g[P]))):
                faces = np.nonzero(group == gid)[0]
                vs = np.unique(M.F[faces])
                X = M.V[vs]
                dmin = np.full(len(vs), np.inf)
                B = M.V[bv]
                for k0 in range(0, len(B), 256):
                    dd = np.linalg.norm(X[:, None, :] - B[None, k0:k0 + 256, :], axis=2).min(1)
                    dmin = np.minimum(dmin, dd)
                reach = 0.6 * r
                near = dmin < reach
                k = (1 - dmin[near] / reach) ** 2
                t, rr = M.radial(X[near], J, a)
                radial = X[near] - J - np.outer(t, a)
                rn = radial / np.maximum(np.linalg.norm(radial, axis=1, keepdims=True), 1e-12)
                move = -rn * (0.06 * r * taper * k)[:, None] + np.outer(sgn * 0.012 * r * taper * k, a)
                for v, mv in zip(vs[near], move):
                    disp[(int(v), gid)] = disp.get((int(v), gid), 0) + mv
        else:
            # band: the child's weight rises across the line over ±bandw·r along the bone's axis
            # every vertex of the two bones' faces near the limb's axis goes by its height along the bone: below the
            # band the parent's, above it the child's, smooth between - the cut line itself no longer matters there
            # (a jagged line wandering out of the band left a neighbour pair on two rigid bones: 75 % stretched)
            bw = max(bandw * r, 0.006 * M.H)
            faces = np.nonzero(np.isin(M.lab, [P, c]) & (group == g[c]))[0]
            vs = np.unique(M.F[faces])
            t, rr = M.radial(M.V[vs], J, a)
            tc = info["t"]
            near = rr < 2.5 * r
            w = smoothstep((t[near] - tc + bw) / (2 * bw))
            band_v += vs[near].tolist()
            band_a += [P] * int(near.sum())
            band_b += [c] * int(near.sum())
            band_w += w.tolist()
            band_g += [int(g[c])] * int(near.sum())   # (only this group's copy of a vertex: a split neighbour keeps its own bone)
    # caps: each split line's loops, per side (positions after the taper)
    joints_out = {}
    for c, (d_, info, P) in dec.items():
        J, a = M.axis_frame(c)
        ent = dict(d_)
        ent["centre"] = J.tolist()
        ent["axis_bone"] = a.tolist()
        if d_["mode"] == "split":
            va, vb = info["edges"]
            loops = chain_loops(va, vb)
            caps = []
            for gid, bone, sgn in ((int(g[c]), c, 1), (int(g[P]), P, -1)):
                for lp in loops:
                    pts = np.array([M.V[v] + disp.get((v, gid), 0) for v in lp])
                    if len(pts) < 3:
                        continue
                    caps.append({"bone": M.names[bone], "sign": sgn, "points": np.round(pts, 6).tolist()})
            ent["caps"] = caps
            ent["loops"] = len(loops)
        joints_out[M.names[c]] = ent
    report["joints"] = joints_out
    report["groups"] = int(len(np.unique(group)))
    report["bands"] = sum(1 for x in dec.values() if x[0]["mode"] == "band")
    report["splits"] = sum(1 for x in dec.values() if x[0]["mode"] == "split")
    keys = np.array(list(disp.keys()), np.int64).reshape(-1, 2)
    vals = np.array([disp[tuple(k)] for k in keys.tolist()], float).reshape(-1, 3)
    np.savez_compressed(out, label=M.lab.astype(np.int32), group=group.astype(np.int32), weld=M.weld.astype(np.int32),
                        disp_keys=keys, disp=vals, band_v=np.array(band_v, np.int64), band_a=np.array(band_a, np.int64),
                        band_b=np.array(band_b, np.int64), band_w=np.array(band_w, float), band_g=np.array(band_g, np.int64))
    Path(str(out) + ".json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("MECH_CUT_OK", json.dumps({k: report[k] for k in ("faces", "groups", "bands", "splits")}))


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2], sys.argv[3])
