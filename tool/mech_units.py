"""Mechanism units for the tech world: procedural, seed-based parts that WORK - each unit is a few rigid pieces on its
own small skeleton with its own clip (gears that mesh, a chain that runs round its sprockets, a piston that strokes, a
rotor that spins, a core that pulses...). The look is the tech world's queue style: white alloy plates, gunmetal
mechanics, glowing cyan / amber lines (materials mech_alloy, mech_gunmetal, mech_glow_cyan, mech_glow_amber,
mech_dark; Godot's tool/godot/sf3d_mech.gd pulses the glow ones).

Pure numpy geometry here (no bpy at import): a unit is

    unit = make(cls, seed, **params) -> Unit(cls, seed, mesh, bones, clips, info)

    mesh   Mesh: vertices, faces (+ material per face), per-vertex bone weights (rigid pieces: one bone each; a spring's
           coil shares the two plates' bones by height)
    bones  [(name, head, tail, parent, z_axis)] in Blender's frame (Z up, the unit's front is -Y); a bone's local Y
           runs head -> tail, local Z as close to z_axis as the roll allows
    clips  {name: Clip(frames, loop, fn)}; fn(phase 0..1) -> {bone: {"loc": local xyz, "rot": (local axis, angle),
           "scale": xyz} or {"mat": 4x4 in the unit's space}}; a loop's last key is its first
    info   what the attaching needs: {"kind": spin | slide | span | aim | pulse | clamp, "anchor": the bone that sits
           on the robot's bone, "end": a span unit's far bone, "length": a span's rest length, "size": a measure ...}

In Blender (tool/blender_mech_units.py, blender_mech_rig.py): `to_blender(unit, name)` makes the armature + the
skinned mesh, `key_clips(arm, unit)` keys every clip as an NLA track (exported as glTF animations).

Units (UNITS): gear_pair, chain_drive, spring, hydraulic, strut, gun_barrel, bolt_carrier, revolver_drum,
rotary_barrels, turret_ring, rotor, hover_thruster, energy_core, docking_clamp, solar_panel. Joint pieces for the
mechanical rig (no clip of their own; they ride a bone): joint_ball, joint_hinge, joint_sleeve.
"""
import math
import random

import numpy as np

MATS = ["mech_alloy", "mech_gunmetal", "mech_glow_cyan", "mech_glow_amber", "mech_dark"]
ALLOY, GUN, CYAN, AMBER, DARK = range(5)
MAT_LOOK = {   # base colour (linear), metallic, roughness, emission (linear rgb, strength)
    "mech_alloy": ((0.80, 0.82, 0.85), 0.55, 0.32, None),
    "mech_gunmetal": ((0.075, 0.08, 0.09), 0.9, 0.38, None),
    "mech_glow_cyan": ((0.02, 0.35, 0.45), 0.0, 0.25, ((0.10, 0.85, 1.0), 6.0)),
    "mech_glow_amber": ((0.45, 0.22, 0.02), 0.0, 0.25, ((1.0, 0.55, 0.08), 6.0)),
    "mech_dark": ((0.015, 0.016, 0.02), 0.6, 0.55, None),
}
FPS = 30
TAU = 2 * math.pi


# ---------------------------------------------------------------- small linear algebra
def rot(axis, a):
    """3x3 rotation about an axis by a radians (Rodrigues)"""
    x, y, z = np.asarray(axis, float) / (np.linalg.norm(axis) or 1.0)
    c, s, C = math.cos(a), math.sin(a), 1 - math.cos(a)
    return np.array([[c + x * x * C, x * y * C - z * s, x * z * C + y * s],
                     [y * x * C + z * s, c + y * y * C, y * z * C - x * s],
                     [z * x * C - y * s, z * y * C + x * s, c + z * z * C]])


def z_to(d):
    """the rotation taking +Z onto the direction d"""
    d = np.asarray(d, float)
    d = d / np.linalg.norm(d)
    z = np.array([0.0, 0.0, 1.0])
    c = float(z @ d)
    if c > 1 - 1e-9:
        return np.eye(3)
    if c < -1 + 1e-9:
        return rot((1, 0, 0), math.pi)
    ax = np.cross(z, d)
    return rot(ax, math.acos(max(-1.0, min(1.0, c))))


def xf(V, R=None, t=None, s=None):
    V = np.asarray(V, float)
    if s is not None:
        V = V * s
    if R is not None:
        V = V @ np.asarray(R).T
    if t is not None:
        V = V + np.asarray(t, float)
    return V


def mat4(R=None, t=None):
    M = np.eye(4)
    if R is not None:
        M[:3, :3] = R
    if t is not None:
        M[:3, 3] = t
    return M


# ---------------------------------------------------------------- the mesh being built
class Mesh:
    def __init__(self):
        self.V, self.F, self.M, self.W = [], [], [], []
        self.n = 0

    def add(self, VF, mat, bone, weights=None, R=None, t=None, s=None):
        """a piece: (V, F) moved by R, t (s first), all of it on one bone (or weights: one {bone: w} per vertex)"""
        V, F = VF
        V = xf(V, R, t, s)
        base = self.n
        self.V.append(V)
        for f in F:
            self.F.append(tuple(base + i for i in f))
            self.M.append(mat)
        self.W += weights if weights is not None else [{bone: 1.0}] * len(V)
        self.n += len(V)
        return range(base, base + len(V))

    def arrays(self):
        V = np.concatenate(self.V) if self.V else np.zeros((0, 3))
        return V, self.F, self.M, self.W


# ---------------------------------------------------------------- primitives (axis +Z unless said)
def lathe(profile, n=24, closed=False, phase=0.0):
    """a surface of revolution about Z: profile [(r, z), ...] from the bottom up along the outside (a hole's wall
    top-down); closed = the profile's last point joins its first (a ring with a hole); ends with r > 0 get flat caps,
    r = 0 a single point"""
    V, F, rings = [], [], []
    ang = [phase + TAU * i / n for i in range(n)]
    for r, z in profile:
        if r <= 1e-9:
            rings.append([len(V)])
            V.append((0.0, 0.0, z))
        else:
            rings.append(list(range(len(V), len(V) + n)))
            V += [(r * math.cos(a), r * math.sin(a), z) for a in ang]
    m = len(rings)
    pairs = [(k, k + 1) for k in range(m - 1)] + ([(m - 1, 0)] if closed else [])
    for a, b in pairs:
        A, B = rings[a], rings[b]
        if len(A) == 1 and len(B) == 1:
            continue
        if len(A) == 1:
            F += [(A[0], B[i], B[(i + 1) % n]) for i in range(n)]
        elif len(B) == 1:
            F += [(A[i], A[(i + 1) % n], B[0]) for i in range(n)]
        else:
            F += [(A[i], A[(i + 1) % n], B[(i + 1) % n], B[i]) for i in range(n)]
    if not closed:
        if len(rings[0]) > 1:
            F.append(tuple(reversed(rings[0])))
        if len(rings[-1]) > 1:
            F.append(tuple(rings[-1]))
    return np.array(V), F


def cyl(r, z0, z1, n=24, ch=0.0, r1=None):
    """a cylinder (a frustum with r1) with a chamfer ch at both ends"""
    r1 = r if r1 is None else r1
    if ch > 0:
        return lathe([(r - ch, z0), (r, z0 + ch), (r1, z1 - ch), (r1 - ch, z1)], n)
    return lathe([(r, z0), (r1, z1)], n)


def tube(ro, ri, z0, z1, n=24):
    """a thick ring: outer wall up, top inward, inner wall down, bottom outward"""
    return lathe([(ri, z0), (ro, z0), (ro, z1), (ri, z1)], n, closed=True)


def sphere(r, nu=24, nv=12):
    prof = [(r * math.sin(math.pi * k / nv), -r * math.cos(math.pi * k / nv)) for k in range(nv + 1)]
    prof[0], prof[-1] = (0.0, -r), (0.0, r)
    return lathe(prof, nu)


def torus(R, r, nu=32, nv=10):
    V, F = [], []
    for i in range(nu):
        a = TAU * i / nu
        for j in range(nv):
            b = TAU * j / nv
            rr = R + r * math.cos(b)
            V.append((rr * math.cos(a), rr * math.sin(a), r * math.sin(b)))
    for i in range(nu):
        for j in range(nv):
            a, b = i * nv + j, ((i + 1) % nu) * nv + j
            c, d = ((i + 1) % nu) * nv + (j + 1) % nv, i * nv + (j + 1) % nv
            F.append((a, b, c, d))
    return np.array(V), F


def box(sx, sy, sz, c=(0, 0, 0)):
    hx, hy, hz = sx / 2, sy / 2, sz / 2
    V = np.array([(-hx, -hy, -hz), (hx, -hy, -hz), (hx, hy, -hz), (-hx, hy, -hz),
                  (-hx, -hy, hz), (hx, -hy, hz), (hx, hy, hz), (-hx, hy, hz)]) + np.asarray(c, float)
    F = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    return V, F


def cbox(sx, sy, sz, ch, c=(0, 0, 0)):
    """a box with its vertical edges chamfered (8-sided in plan)"""
    hx, hy = sx / 2, sy / 2
    ch = min(ch, hx * 0.9, hy * 0.9)
    poly = [(-hx + ch, -hy), (hx - ch, -hy), (hx, -hy + ch), (hx, hy - ch), (hx - ch, hy), (-hx + ch, hy), (-hx, hy - ch), (-hx, -hy + ch)]
    V, F = prism(poly, -sz / 2, sz / 2)
    return V + np.asarray(c, float), F


def prism(poly, z0, z1):
    """a polygon (counter-clockwise from +Z) pushed from z0 to z1"""
    n = len(poly)
    V = [(x, y, z0) for x, y in poly] + [(x, y, z1) for x, y in poly]
    F = [tuple(reversed(range(n))), tuple(range(n, 2 * n))]
    F += [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n)]
    return np.array(V, float), F


def prism_holed(outer, inner, z0, z1):
    """a polygon with a hole (inner has as many points as outer, at the same angles), pushed from z0 to z1"""
    n = len(outer)
    V = [(x, y, z0) for x, y in outer] + [(x, y, z1) for x, y in outer]
    V += [(x, y, z0) for x, y in inner] + [(x, y, z1) for x, y in inner]
    o0, o1, i0, i1 = 0, n, 2 * n, 3 * n
    F = []
    for i in range(n):
        j = (i + 1) % n
        F.append((o0 + i, o0 + j, o1 + j, o1 + i))          # outer wall
        F.append((i0 + j, i0 + i, i1 + i, i1 + j))          # inner wall
        F.append((o1 + i, o1 + j, i1 + j, i1 + i))          # top
        F.append((o0 + j, o0 + i, i0 + i, i0 + j))          # bottom
    return np.array(V, float), F


def sweep(path, r, n=8, closed=False):
    """a round tube along a polyline (parallel-transported frames)"""
    P = np.asarray(path, float)
    m = len(P)
    T = np.gradient(P, axis=0) if not closed else (np.roll(P, -1, 0) - np.roll(P, 1, 0))
    T /= np.linalg.norm(T, axis=1, keepdims=True)
    up = np.array([0, 0, 1.0]) if abs(T[0, 2]) < 0.9 else np.array([1.0, 0, 0])
    N = np.cross(T[0], up)
    N /= np.linalg.norm(N)
    V, F = [], []
    for k in range(m):
        if k:
            N = N - T[k] * (N @ T[k])
            N /= np.linalg.norm(N)
        B = np.cross(T[k], N)
        for i in range(n):
            a = TAU * i / n
            V.append(P[k] + r * (math.cos(a) * N + math.sin(a) * B))
    rows = m if closed else m - 1
    for k in range(rows):
        k2 = (k + 1) % m
        for i in range(n):
            j = (i + 1) % n
            F.append((k * n + i, k * n + j, k2 * n + j, k2 * n + i))
    if not closed:
        F.append(tuple(reversed(range(n))))
        F.append(tuple(range((m - 1) * n, m * n)))
    return np.array(V), F


def gear_profile(teeth, r_root, r_tip, hole, phase=0.0):
    """a spur gear's outline (trapezoid teeth) and its hole's matching points"""
    p = TAU / teeth
    outer, inner = [], []
    for k in range(teeth):
        a = phase + k * p
        for da, r in ((-0.30, r_root), (-0.13, r_tip), (0.13, r_tip), (0.30, r_root)):
            ang = a + da * p
            outer.append((r * math.cos(ang), r * math.sin(ang)))
            inner.append((hole * math.cos(ang), hole * math.sin(ang)))
    return outer, inner


# ---------------------------------------------------------------- a unit
class Clip:
    def __init__(self, frames, loop, fn):
        self.frames, self.loop, self.fn = frames, loop, fn


class Unit:
    def __init__(self, cls, seed, params):
        self.cls, self.seed, self.params = cls, seed, params
        self.mesh = Mesh()
        self.bones = []
        self.clips = {}
        self.info = {}

    def bone(self, name, head, tail, parent=None, z_axis=(0, 0, 1)):
        self.bones.append((name, tuple(map(float, head)), tuple(map(float, tail)), parent, tuple(map(float, z_axis))))

    def describe(self):
        return {"class": self.cls, "seed": self.seed, "params": self.params, "info": self.info,
                "bones": [b[0] for b in self.bones],
                "clips": {k: {"frames": c.frames, "seconds": round(c.frames / FPS, 3), "loop": c.loop} for k, c in self.clips.items()},
                "vertices": self.mesh.n, "faces": len(self.mesh.F)}


def _p(params, key, default):
    return params.get(key, default) if params else default


def _glow(rng, params):
    g = _p(params, "glow", None)
    if g in ("cyan", "amber"):
        return CYAN if g == "cyan" else AMBER
    return CYAN if rng.random() < 0.7 else AMBER


def _ease(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def _wave(ph, terms):
    """a seamless wobble: sum of a·sin(2π(k·ph) + φ) with whole k"""
    return sum(a * math.sin(TAU * k * ph + f) for a, k, f in terms)


# ---------------------------------------------------------------- the units
def u_gear_pair(u, rng, P):
    m = _p(P, "module", rng.uniform(0.010, 0.015))
    na = int(_p(P, "teeth_a", rng.choice([12, 14, 16, 18])))
    nb = int(_p(P, "teeth_b", rng.choice([20, 24, 28, 32])))
    th = _p(P, "thickness", rng.uniform(0.02, 0.03))
    glow = _glow(rng, P)
    ra, rb = m * na / 2, m * nb / 2
    cx = ra + rb + 0.15 * m
    face = z_to((0, -1, 0))   # the gears face the front: their axles along -Y
    for name, n, r, x, phase in (("gear_a", na, ra, 0.0, 0.0), ("gear_b", nb, rb, cx, (math.pi / nb if nb % 2 == 0 else 0.0) + math.pi)):
        o, i = gear_profile(n, r - 1.25 * m, r + m, 0.32 * r, phase if name == "gear_b" else 0.0)
        u.mesh.add(prism_holed(o, i, -th / 2, th / 2), ALLOY, name, R=face, t=(x, 0, 0))
        u.mesh.add(tube(0.42 * r, 0.30 * r, -th / 2 - 0.006, th / 2 + 0.006, 24), GUN, name, R=face, t=(x, 0, 0))
        u.mesh.add(torus(0.36 * r, 0.012 * r + 0.002, 24, 6), glow, name, R=face, t=(x, -th / 2 - 0.007, 0))
        u.mesh.add(cyl(0.30 * r, -th / 2 - 0.004, th / 2 + 0.03, 16), GUN, name, R=face, t=(x, 0, 0))
        u.bone(name, (x, 0, 0), (x, -0.06, 0), "frame", (0, 0, 1))
    # the frame behind: a plate holding both axles, a glowing line along it
    w = cx + ra + rb + 0.06
    u.mesh.add(cbox(w, 0.025, 2.2 * max(ra, rb) * 0.55, 0.02), ALLOY, "frame", t=(cx / 2, th / 2 + 0.045, 0))
    u.mesh.add(box(w * 0.8, 0.004, 0.006), glow, "frame", t=(cx / 2, th / 2 + 0.031, -0.5 * max(ra, rb) * 0.45))
    for x in (0.0, cx):
        u.mesh.add(cyl(0.012, 0, 0.05, 12), GUN, "frame", R=z_to((0, 1, 0)), t=(x, th / 2, 0))
    u.bone("frame", (cx / 2, 0.1, 0), (cx / 2, 0.1, 0.08), None, (0, -1, 0))
    teeth = int(_p(P, "teeth_per_loop", 4))
    u.clips["spin_loop"] = Clip(36, True, lambda ph: {
        "gear_a": {"rot": ((0, 1, 0), teeth * TAU / na * ph)},
        "gear_b": {"rot": ((0, 1, 0), -teeth * TAU / nb * ph)}})
    u.info = {"kind": "spin", "anchor": "frame", "size": w, "ratio": nb / na}
    return dict(module=m, teeth_a=na, teeth_b=nb, thickness=th)


def u_chain_drive(u, rng, P):
    pitch = _p(P, "pitch", rng.uniform(0.022, 0.03))
    ns = int(_p(P, "teeth_small", rng.choice([10, 12, 14])))
    nl = int(_p(P, "teeth_large", rng.choice([18, 22, 26])))
    gap = _p(P, "distance", rng.uniform(0.35, 0.55))
    glow = _glow(rng, P)
    rs, rl = ns * pitch / TAU, nl * pitch / TAU

    def length(D):
        phi = math.asin((rl - rs) / D)
        return rs * (math.pi - 2 * phi) + rl * (math.pi + 2 * phi) + 2 * math.sqrt(D * D - (rl - rs) ** 2)
    n_links = int(round(length(gap) / pitch))
    D = gap
    for _ in range(40):   # the distance that makes the loop exactly n_links pitches long
        f = length(D) - n_links * pitch
        if abs(f) < 1e-9:
            break
        D -= f / 2.0
    # the path in the XZ plane: the small sprocket at x=0, the large at x=D (the chain runs over the top to the right)
    phi = math.asin((rl - rs) / D)
    pts = []
    # build the loop counter-clockwise seen from the front (-Y): top run left->right, round the large, bottom back
    a0 = math.pi / 2 + phi        # the top tangent point's angle on both circles (common outer tangent)
    top_s = np.array([rs * math.cos(a0), rs * math.sin(a0)])
    top_l = np.array([D + rl * math.cos(a0), rl * math.sin(a0)])
    for t in np.linspace(0, 1, 40, endpoint=False):
        pts.append(top_s + (top_l - top_s) * t)
    for a in np.linspace(a0, -a0, 80, endpoint=False):          # round the large one, clockwise over its right
        pts.append(np.array([D + rl * math.cos(a), rl * math.sin(a)]))
    bot_l = np.array([D + rl * math.cos(-a0), rl * math.sin(-a0)])
    bot_s = np.array([rs * math.cos(-a0), rs * math.sin(-a0)])
    for t in np.linspace(0, 1, 40, endpoint=False):
        pts.append(bot_l + (bot_s - bot_l) * t)
    for a in np.linspace(TAU - a0, a0, 60, endpoint=False):    # round the small one over its left
        pts.append(np.array([rs * math.cos(a), rs * math.sin(a)]))
    Pp = np.array(pts)
    seg = np.linalg.norm(np.roll(Pp, -1, 0) - Pp, axis=1)
    s = np.r_[0, np.cumsum(seg)]
    total = s[-1]
    loop = np.vstack([Pp, Pp[:1]])

    def at(d):
        d = d % total
        x = float(np.interp(d, s, loop[:, 0]))
        z = float(np.interp(d, s, loop[:, 1]))
        x2 = float(np.interp((d + 1e-3) % total, s, loop[:, 0]))
        z2 = float(np.interp((d + 1e-3) % total, s, loop[:, 1]))
        return np.array([x, 0.0, z]), math.atan2(z2 - z, x2 - x)
    step = total / n_links
    face = z_to((0, -1, 0))
    for name, n, r, x in (("sprocket_a", ns, rs, 0.0), ("sprocket_b", nl, rl, D)):
        o, i = gear_profile(n, r - 0.28 * pitch, r + 0.28 * pitch, 0.35 * r)
        u.mesh.add(prism_holed(o, i, -0.006, 0.006), GUN, name, R=face, t=(x, 0, 0))
        u.mesh.add(cyl(0.38 * r, -0.016, 0.016, 20, ch=0.003), ALLOY, name, R=face, t=(x, 0, 0))
        u.mesh.add(torus(0.3 * r, 0.004, 20, 6), glow, name, R=face, t=(x, -0.017, 0))
        u.bone(name, (x, 0, 0), (x, -0.05, 0), "frame", (0, 0, 1))
    rests = []
    for k in range(n_links):
        p, a = at(k * step)
        rests.append((p, a))
        nm = f"link_{k:02d}"
        R = rot((0, 1, 0), -a)            # the link's long side along the path
        plate = cbox(step * 1.18, 0.004, 0.42 * pitch, 0.18 * pitch)
        for y in (-0.011, 0.011):
            u.mesh.add(plate, ALLOY if k % 2 else GUN, nm, R=R, t=p + np.array([0, y, 0]))
        u.mesh.add(cyl(0.12 * pitch, -0.014, 0.014, 8), GUN, nm, R=R @ z_to((0, 1, 0)), t=p + R @ np.array([step / 2, 0, 0]))
        u.bone(nm, p, p + np.array([0, -0.02, 0]), "frame", (0, 0, 1))
    # the frame: a strap from axle to axle behind
    u.mesh.add(cbox(D + 0.1, 0.02, 0.06, 0.02), ALLOY, "frame", t=(D / 2, 0.05, 0))
    u.mesh.add(box(D * 0.85, 0.004, 0.006), glow, "frame", t=(D / 2, 0.039, 0.0))
    u.bone("frame", (D / 2, 0.1, 0), (D / 2, 0.1, 0.08), None, (0, -1, 0))

    def pose(ph):
        # the chain runs clockwise seen from the front; the sprockets' bones point at the viewer: a negative turn
        out = {"sprocket_a": {"rot": ((0, 1, 0), -step / rs * ph)}, "sprocket_b": {"rot": ((0, 1, 0), -step / rl * ph)}}
        for k, (p0, a0_) in enumerate(rests):
            p, a = at(k * step + ph * step)
            out[f"link_{k:02d}"] = {"mat": mat4(rot((0, 1, 0), -(a - a0_)), p)}
        return out
    u.clips["run_loop"] = Clip(12, True, pose)
    u.info = {"kind": "spin", "anchor": "frame", "size": D + rl + rs, "links": n_links}
    return dict(pitch=pitch, teeth_small=ns, teeth_large=nl, distance=round(D, 4), links=n_links)


def u_spring(u, rng, P):
    R = _p(P, "radius", rng.uniform(0.035, 0.06))
    wire = _p(P, "wire", R * rng.uniform(0.12, 0.18))
    turns = _p(P, "turns", rng.choice([5, 6, 7, 8]))
    H = _p(P, "height", R * rng.uniform(3.5, 5.0))
    glow = _glow(rng, P)
    pl = 0.018
    t = np.linspace(0, 1, int(turns * 24) + 1)
    path = np.c_[R * np.cos(TAU * turns * t), R * np.sin(TAU * turns * t), pl + wire + (H - 2 * pl - 2 * wire) * t]
    V, F = sweep(path, wire, 8)
    w = np.clip((V[:, 2] - pl) / (H - 2 * pl), 0, 1)
    u.mesh.add((V, F), GUN, None, weights=[{"base": 1 - x, "top": x} if 0 < x < 1 else ({"base": 1.0} if x <= 0 else {"top": 1.0}) for x in w])
    for z0, bone in ((0.0, "base"), (H - pl, "top")):
        u.mesh.add(cyl(R * 1.35, z0, z0 + pl, 28, ch=0.004), ALLOY, bone)
        u.mesh.add(torus(R * 1.1, 0.0035, 28, 6), glow, bone, t=(0, 0, z0 + (pl if bone == "top" else 0) + (0.002 if bone == "top" else -0.002)))
        u.mesh.add(cyl(R * 0.35, z0 - 0.02 if bone == "base" else z0 + pl, z0 if bone == "base" else z0 + pl + 0.02, 12), GUN, bone)
    u.bone("base", (0, 0, 0), (0, 0, pl), None, (0, -1, 0))
    u.bone("top", (0, 0, H - pl), (0, 0, H), "base", (0, -1, 0))
    amp = _p(P, "compress", 0.3) * (H - 2 * pl)
    u.clips["compress_loop"] = Clip(40, True, lambda ph: {"top": {"loc": (0, -amp * (0.5 - 0.5 * math.cos(TAU * ph)), 0)}})
    u.info = {"kind": "span", "anchor": "base", "end": "top", "length": H, "size": H, "radius": R}
    return dict(radius=R, wire=wire, turns=turns, height=H)


def _hydraulic(u, rng, P, strut=False):
    L = _p(P, "length", rng.uniform(0.38, 0.6))
    rb = _p(P, "radius", L * rng.uniform(0.07, 0.1))
    glow = _glow(rng, P)
    rr = rb * 0.45
    Lb = L * 0.56
    eye = rb * 0.8
    # base: its eye (a lug across X), the barrel, the gland collar, glowing bands
    u.mesh.add(cyl(eye, -rb * 0.9, rb * 0.9, 16), GUN, "base", R=z_to((1, 0, 0)))
    u.mesh.add(cyl(rb, eye * 0.6, Lb, 24, ch=rb * 0.12), ALLOY, "base")
    u.mesh.add(cyl(rb * 1.12, Lb - rb * 0.6, Lb + rb * 0.15, 24, ch=rb * 0.08), GUN, "base")
    for z in (Lb * 0.35, Lb * 0.6):
        u.mesh.add(torus(rb * 1.005, rb * 0.05, 24, 6), glow, "base", t=(0, 0, z))
    # rod: from inside the barrel to the end eye
    u.mesh.add(cyl(rr, Lb * 0.4, L - eye * 0.5, 16), GUN if strut else ALLOY, "rod")
    u.mesh.add(cyl(eye, -rb * 0.9, rb * 0.9, 16), GUN, "rod", R=z_to((1, 0, 0)), t=(0, 0, L))
    u.mesh.add(cyl(rr * 1.6, L - eye * 1.4, L - eye * 0.6, 16), GUN, "rod")
    if strut:   # a spring round the body between two plates
        R = rb * 1.7
        lo, hi = Lb * 0.45, L - eye * 1.6
        u.mesh.add(cyl(R * 1.15, lo - 0.012, lo, 24, ch=0.003), ALLOY, "base")
        u.mesh.add(cyl(R * 1.15, hi, hi + 0.012, 24, ch=0.003), ALLOY, "rod")
        turns = 6
        tt = np.linspace(0, 1, turns * 20 + 1)
        wire = R * 0.13
        path = np.c_[R * np.cos(TAU * turns * tt), R * np.sin(TAU * turns * tt), lo + wire + (hi - lo - 2 * wire) * tt]
        V, F = sweep(path, wire, 8)
        w = np.clip((V[:, 2] - lo) / (hi - lo), 0, 1)
        u.mesh.add((V, F), AMBER if glow == CYAN else GUN, None, weights=[{"base": 1 - x, "rod": x} for x in w])
    u.bone("base", (0, 0, 0), (0, 0, Lb), "root", (0, -1, 0))
    u.bone("rod", (0, 0, L), (0, 0, L - Lb * 0.5), "root", (0, -1, 0))
    u.bone("root", (0, 0, -0.05), (0, 0, 0), None, (0, -1, 0))
    amp = _p(P, "stroke", 0.25) * L
    name = "bounce_loop" if strut else "stroke_loop"
    u.clips[name] = Clip(48 if not strut else 30, True,
                         lambda ph: {"rod": {"loc": (0, amp * (0.5 - 0.5 * math.cos(TAU * ph)) * (1 if strut else -1), 0)}})
    u.info = {"kind": "span", "anchor": "base", "end": "rod", "length": L, "size": L, "radius": rb}
    return dict(length=L, radius=rb)


def u_hydraulic(u, rng, P):
    return _hydraulic(u, rng, P, False)


def u_strut(u, rng, P):
    return _hydraulic(u, rng, P, True)


def u_gun_barrel(u, rng, P):
    rb = _p(P, "radius", rng.uniform(0.02, 0.035))
    L = _p(P, "length", rb * rng.uniform(14, 22))
    rings = int(_p(P, "rings", rng.choice([3, 4, 5])))
    glow = _glow(rng, P)
    fwd = z_to((0, -1, 0))
    # the mount: a housing the barrel slides in
    u.mesh.add(cbox(rb * 5, rb * 9, rb * 5, rb * 1.2), ALLOY, "mount", t=(0, rb * 1.5, 0))
    u.mesh.add(box(rb * 5.2, rb * 6, rb * 0.25), glow, "mount", t=(0, rb * 1.5, rb * 1.4))
    u.mesh.add(cbox(rb * 3, rb * 3, rb * 3, rb * 0.6), GUN, "mount", t=(0, rb * 1.5, -rb * 3.6))
    # the barrel: breech, tube, cooling rings, muzzle brake, the bore's dark end
    prof = [(rb * 1.9, -rb * 2), (rb * 1.9, rb * 2), (rb * 1.2, rb * 2.6), (rb, rb * 3), (rb, L - rb * 2.5),
            (rb * 1.55, L - rb * 2.4), (rb * 1.55, L), (rb * 0.6, L)]
    u.mesh.add(lathe(prof, 24), GUN, "barrel", R=fwd)
    for k in range(rings):
        z = rb * 4 + (L - rb * 8) * (k + 0.5) / rings
        u.mesh.add(cyl(rb * 1.35, z - rb * 0.3, z + rb * 0.3, 24, ch=rb * 0.1), ALLOY, "barrel", R=fwd)
        u.mesh.add(torus(rb * 1.05, rb * 0.12, 24, 6), glow, "barrel", R=fwd, t=(0, -(z + rb * 0.75), 0))
    u.mesh.add(cyl(rb * 0.6, L - rb * 0.6, L - rb * 0.05, 16), DARK, "barrel", R=fwd)
    # the flash: tiny at rest (the bone scales it up in the shot)
    fl = lathe([(0.0, 0.0), (rb * 1.6, rb * 1.5), (rb * 0.8, rb * 5), (0.0, rb * 7)], 12)
    u.mesh.add(fl, glow, "flash", R=fwd, s=0.01, t=(0, -L, 0))   # (at the muzzle: the bone scales it about its head)
    u.bone("mount", (0, rb * 4, 0), (0, rb * 6, 0), None, (0, 0, 1))
    u.bone("barrel", (0, 0, 0), (0, -L * 0.3, 0), "mount", (0, 0, 1))
    u.bone("flash", (0, -L, 0), (0, -L - rb * 3, 0), "barrel", (0, 0, 1))
    kick = rb * 2.5

    def shot(ph):   # back in 2 frames, home again eased, the flash for 2 frames
        if ph < 0.12:
            b = ph / 0.12
        else:
            b = 1 - _ease((ph - 0.12) / 0.6)
        f = 100.0 if ph < 0.1 else 1.0
        return {"barrel": {"loc": (0, -kick * b, 0)}, "flash": {"scale": (f, f * (1.2 if ph < 0.05 else 0.9), f)}}
    u.clips["fire"] = Clip(15, False, shot)
    u.clips["fire_loop"] = Clip(10, True, shot)
    u.info = {"kind": "slide", "anchor": "mount", "size": L, "radius": rb, "muzzle": "flash"}
    return dict(radius=rb, length=L, rings=rings)


def u_bolt_carrier(u, rng, P):
    s = _p(P, "size", rng.uniform(0.18, 0.28))
    glow = _glow(rng, P)
    fwd_len = s
    # receiver: an open-topped trough along -Y with a dark port on its right side
    w, h = s * 0.28, s * 0.22
    u.mesh.add(cbox(w, s, h * 0.35, w * 0.15), ALLOY, "receiver", t=(0, 0, -h * 0.42))
    for x in (-w * 0.45, w * 0.45):
        u.mesh.add(box(w * 0.1, s, h), ALLOY, "receiver", t=(x, 0, -h * 0.05))
    u.mesh.add(box(w * 0.02, s * 0.35, h * 0.5), DARK, "receiver", t=(w * 0.51, -s * 0.1, 0))
    u.mesh.add(box(w * 0.02, s * 0.8, h * 0.06), glow, "receiver", t=(-w * 0.51, 0, h * 0.25))
    # the bolt: a block, a charging handle sticking out right, an amber line
    u.mesh.add(cbox(w * 0.75, s * 0.42, h * 0.6, w * 0.1), GUN, "bolt", t=(0, -s * 0.18, h * 0.02))
    u.mesh.add(cyl(h * 0.09, 0, w * 0.55, 10), GUN, "bolt", R=z_to((1, 0, 0)), t=(w * 0.3, -s * 0.05, h * 0.1))
    u.mesh.add(sphere(h * 0.13, 10, 6), ALLOY, "bolt", t=(w * 0.85, -s * 0.05, h * 0.1))
    u.mesh.add(box(w * 0.5, s * 0.36, h * 0.04), AMBER if glow == CYAN else CYAN, "bolt", t=(0, -s * 0.18, h * 0.33))
    u.bone("receiver", (0, s * 0.5, -h * 0.4), (0, s * 0.5, h * 0.2), None, (0, -1, 0))
    u.bone("bolt", (0, -s * 0.18, 0), (0, -s * 0.4, 0), "receiver", (0, 0, 1))
    travel = s * 0.42

    def cyc(ph):
        b = _ease(ph / 0.35) if ph < 0.35 else 1 - _ease((ph - 0.35) / 0.5)
        return {"bolt": {"loc": (0, -travel * b, 0)}}   # local -Y = back toward +Y world
    u.clips["cycle_loop"] = Clip(12, True, cyc)
    u.info = {"kind": "slide", "anchor": "receiver", "size": fwd_len}
    return dict(size=s)


def u_revolver_drum(u, rng, P):
    n = int(_p(P, "chambers", rng.choice([5, 6, 7, 8])))
    rd = _p(P, "radius", rng.uniform(0.05, 0.08))
    ln = _p(P, "length", rd * rng.uniform(1.3, 1.8))
    glow = _glow(rng, P)
    fwd = z_to((0, -1, 0))
    rc = rd * 0.62
    cr = min(rd * 0.22, rc * math.sin(math.pi / n) * 0.75)
    u.mesh.add(cyl(rd, 0, ln, 32, ch=rd * 0.08), ALLOY, "drum", R=fwd)
    for k in range(n):
        a = TAU * k / n
        c = np.array([rc * math.cos(a), 0, rc * math.sin(a)])
        u.mesh.add(cyl(cr, ln - 0.002, ln + 0.002, 12), DARK, "drum", R=fwd, t=c * [1, 1, 1])
        u.mesh.add(cyl(cr * 0.55, ln, ln + 0.004, 10), glow, "drum", R=fwd, t=c)
        u.mesh.add(box(rd * 0.06, ln * 0.6, rd * 0.06), DARK, "drum",
                   R=rot((0, 1, 0), -(a + math.pi / n)), t=np.array([rd * math.cos(a + math.pi / n), -ln / 2, rd * math.sin(a + math.pi / n)]) * [1.0, 1, 1.0])
    u.mesh.add(cyl(rd * 0.16, -0.02, ln + 0.02, 12), GUN, "frame", R=fwd)
    # the frame: a top strap and a barrel at the top chamber, a back plate
    u.mesh.add(cbox(rd * 0.5, ln * 2.6, rd * 0.35, rd * 0.1), GUN, "frame", t=(0, -ln * 0.75, rd + rd * 0.28))
    u.mesh.add(cyl(cr * 1.3, ln, ln * 2.4, 16), GUN, "frame", R=fwd, t=(0, 0, rc))
    u.mesh.add(torus(cr * 1.32, cr * 0.15, 16, 6), glow, "frame", R=fwd, t=(0, -ln * 2.0, rc))
    u.mesh.add(cbox(rd * 1.6, rd * 0.3, rd * 2.4, rd * 0.3), ALLOY, "frame", t=(0, rd * 0.2, 0.1 * rd))
    u.bone("frame", (0, rd * 0.4, -rd), (0, rd * 0.4, rd), None, (0, -1, 0))
    u.bone("drum", (0, 0, 0), (0, -ln, 0), "frame", (0, 0, 1))
    u.clips["fire_loop"] = Clip(15, True, lambda ph: {"drum": {"rot": ((0, 1, 0), TAU / n * _ease(min(1.0, ph / 0.5)))}})
    u.info = {"kind": "spin", "anchor": "frame", "size": ln * 2.6, "chambers": n}
    return dict(chambers=n, radius=rd, length=ln)


def u_rotary_barrels(u, rng, P):
    n = int(_p(P, "barrels", rng.choice([3, 4, 6])))
    rb = _p(P, "radius", rng.uniform(0.012, 0.02))
    L = _p(P, "length", rb * rng.uniform(22, 30))
    glow = _glow(rng, P)
    fwd = z_to((0, -1, 0))
    rc = rb * (2.6 if n > 4 else 2.2)
    for k in range(n):
        a = TAU * k / n
        c = np.array([rc * math.cos(a), 0, rc * math.sin(a)])
        u.mesh.add(lathe([(rb, 0), (rb, L), (rb * 0.55, L)], 12), GUN, "cluster", R=fwd, t=c)
    for z, r in ((L * 0.1, rc + rb * 1.6), (L * 0.55, rc + rb * 1.3), (L * 0.95, rc + rb * 1.4)):
        u.mesh.add(cyl(r, z - rb * 0.6, z + rb * 0.6, 24, ch=rb * 0.2), ALLOY, "cluster", R=fwd)
        u.mesh.add(torus(r * 1.0, rb * 0.15, 24, 6), glow, "cluster", R=fwd, t=(0, -z, 0))
    u.mesh.add(cyl(rb * 0.9, -0.01, L * 0.96, 12), DARK, "cluster", R=fwd)
    # the housing: a motor drum behind
    u.mesh.add(cyl(rc + rb * 2.2, -L * 0.3, 0, 28, ch=rb * 0.5), ALLOY, "housing", R=fwd)
    u.mesh.add(torus(rc + rb * 2.25, rb * 0.18, 28, 6), glow, "housing", R=fwd, t=(0, L * 0.15, 0))
    u.mesh.add(cyl(rc * 0.6, -L * 0.42, -L * 0.3, 16), GUN, "housing", R=fwd)
    u.bone("housing", (0, L * 0.45, 0), (0, L * 0.3, 0), None, (0, 0, 1))
    u.bone("cluster", (0, 0, 0), (0, -L * 0.3, 0), "housing", (0, 0, 1))
    steps = int(_p(P, "steps_per_loop", 2))
    u.clips["spin_loop"] = Clip(8, True, lambda ph: {"cluster": {"rot": ((0, 1, 0), steps * TAU / n * ph)}})
    u.info = {"kind": "spin", "anchor": "housing", "size": L * 1.4}
    return dict(barrels=n, radius=rb, length=L)


def u_turret_ring(u, rng, P):
    R = _p(P, "radius", rng.uniform(0.18, 0.3))
    glow = _glow(rng, P)
    h = R * 0.22
    u.mesh.add(tube(R * 1.08, R * 0.6, 0, h * 0.5, 40), GUN, "base")
    u.mesh.add(lathe([(R * 1.15, 0), (R * 1.15, h * 0.2), (R * 1.05, h * 0.32)], 40), ALLOY, "base")
    u.mesh.add(cyl(R, h * 0.5, h, 40, ch=h * 0.1), ALLOY, "yaw")
    u.mesh.add(torus(R * 1.0, h * 0.06, 40, 6), glow, "yaw", t=(0, 0, h * 0.75))
    for x in (-R * 0.55, R * 0.55):   # the trunnion cheeks
        u.mesh.add(cbox(R * 0.16, R * 0.7, R * 0.6, R * 0.05), ALLOY, "yaw", t=(x, 0, h + R * 0.3))
        u.mesh.add(box(R * 0.17, R * 0.5, h * 0.12), glow, "yaw", t=(x, 0, h + R * 0.45))
    pz = h + R * 0.42
    u.mesh.add(cbox(R * 0.85, R * 0.75, R * 0.4, R * 0.08), GUN, "pitch", t=(0, 0, pz))
    u.mesh.add(cyl(R * 0.12, -R * 0.62, R * 0.62, 16), GUN, "pitch", R=z_to((1, 0, 0)), t=(0, 0, pz))
    u.mesh.add(lathe([(R * 0.13, R * 0.3), (R * 0.1, R * 0.4), (R * 0.1, R * 1.4), (R * 0.15, R * 1.42), (R * 0.15, R * 1.6), (R * 0.06, R * 1.6)], 16),
               GUN, "pitch", R=z_to((0, -1, 0)), t=(0, 0, pz))
    u.mesh.add(torus(R * 0.105, R * 0.02, 16, 6), glow, "pitch", R=z_to((0, -1, 0)), t=(0, -R * 1.2, pz))
    u.bone("base", (0, 0, 0), (0, 0, h * 0.5), None, (0, -1, 0))
    u.bone("yaw", (0, 0, h * 0.5), (0, 0, h), "base", (0, -1, 0))
    u.bone("pitch", (0, 0, pz), (0, -R * 0.4, pz), "yaw", (0, 0, 1))
    u.clips["aim_sweep_loop"] = Clip(120, True, lambda ph: {
        "yaw": {"rot": ((0, 1, 0), math.radians(50) * math.sin(TAU * ph))},
        "pitch": {"rot": ((1, 0, 0), math.radians(12) * math.sin(TAU * 2 * ph))}})
    u.info = {"kind": "aim", "anchor": "base", "yaw": "yaw", "pitch": "pitch", "size": R * 2.3}
    return dict(radius=R)


def u_rotor(u, rng, P):
    n = int(_p(P, "blades", rng.choice([2, 3, 4, 5])))
    R = _p(P, "radius", rng.uniform(0.15, 0.3))
    shroud = bool(_p(P, "shroud", rng.random() < 0.5))
    glow = _glow(rng, P)
    hub = R * 0.14
    # the motor and its mount arm (static)
    u.mesh.add(cyl(hub * 1.25, -hub * 1.8, 0, 20, ch=hub * 0.2), ALLOY, "mount")
    u.mesh.add(torus(hub * 1.27, hub * 0.07, 20, 6), glow, "mount", t=(0, 0, -hub * 0.9))
    u.mesh.add(cbox(hub * 1.2, R * (1.3 if shroud else 1.0), hub * 0.8, hub * 0.3), GUN, "mount", t=(0, R * (0.65 if shroud else 0.5), -hub * 1.2))
    if shroud:   # a ducted fan: the ring and its stator struts are static
        u.mesh.add(tube(R * 1.12, R * 1.04, -hub * 1.0, hub * 1.2, 48), ALLOY, "mount")
        u.mesh.add(torus(R * 1.125, hub * 0.07, 48, 6), glow, "mount", t=(0, 0, hub * 1.0))
        for k in range(3):
            a = TAU * k / 3 + math.pi / 2
            u.mesh.add(box(R * 0.95, hub * 0.15, hub * 0.5), GUN, "mount", R=rot((0, 0, 1), a),
                       t=(R * 0.55 * math.cos(a), R * 0.55 * math.sin(a), -hub * 0.7))
    # the rotor: a hub cone and twisted blades
    u.mesh.add(lathe([(hub, 0), (hub, hub * 0.6), (hub * 0.55, hub * 1.1), (0.0, hub * 1.3)], 20), GUN, "rotor")
    chord = R * (0.32 if n <= 3 else 0.24)
    for k in range(n):
        a = TAU * k / n
        blade = prism([(hub * 0.6, -chord * 0.35), (R * 0.97, -chord * 0.18), (R, chord * 0.12), (hub * 0.6, chord * 0.5)],
                      -hub * 0.06, hub * 0.06)
        Rb = rot((0, 0, 1), a) @ rot((1, 0, 0), math.radians(18))
        u.mesh.add(blade, ALLOY, "rotor", R=Rb, t=(0, 0, hub * 0.4))
        u.mesh.add(box(R * 0.25, chord * 0.08, hub * 0.13), glow, "rotor", R=rot((0, 0, 1), a), t=(R * 0.82 * math.cos(a), R * 0.82 * math.sin(a), hub * 0.4))
    u.bone("mount", (0, 0, -hub * 2), (0, 0, -hub), None, (0, -1, 0))
    u.bone("rotor", (0, 0, 0), (0, 0, hub * 1.3), "mount", (0, -1, 0))
    steps = int(_p(P, "steps_per_loop", 1))
    u.clips["spin_loop"] = Clip(6, True, lambda ph: {"rotor": {"rot": ((0, 1, 0), steps * TAU / n * ph)}})
    u.info = {"kind": "spin", "anchor": "mount", "size": 2 * R * (1.12 if shroud else 1.0), "blades": n}
    return dict(blades=n, radius=R, shroud=shroud)


def u_hover_thruster(u, rng, P):
    r = _p(P, "radius", rng.uniform(0.06, 0.1))
    glow = _glow(rng, P)
    # the mount: a yoke over the gimbal ring
    u.mesh.add(cbox(r * 3.2, r * 0.6, r * 0.5, r * 0.15), ALLOY, "mount", t=(0, 0, r * 1.9))
    for x in (-r * 1.45, r * 1.45):
        u.mesh.add(cbox(r * 0.3, r * 0.5, r * 1.4, r * 0.08), ALLOY, "mount", t=(x, 0, r * 1.2))
    u.mesh.add(torus(r * 1.35, r * 0.12, 32, 8), GUN, "gimbal", R=z_to((0, 0, 1)), t=(0, 0, r * 0.6))
    for x in (-r * 1.4, r * 1.4):
        u.mesh.add(cyl(r * 0.13, -r * 0.1, r * 0.1, 10), GUN, "gimbal", R=z_to((1, 0, 0)), t=(x, 0, r * 0.6))
    # the nozzle: a bell pointing down, its throat dark, the glow disc inside
    u.mesh.add(lathe([(r * 0.5, r * 1.1), (r * 0.75, r * 0.9), (r * 1.15, r * 0.2), (r * 1.25, -r * 0.4), (r * 1.18, -r * 0.45),
                      (r * 1.0, r * 0.05), (r * 0.55, r * 0.6)], 32, closed=True), GUN, "gimbal")
    u.mesh.add(torus(r * 1.22, r * 0.05, 32, 6), glow, "gimbal", t=(0, 0, -r * 0.3))
    u.mesh.add(cyl(r * 0.6, r * 0.55, r * 0.62, 24), glow, "gimbal")
    u.mesh.add(cyl(r * 0.55, r * 1.05, r * 1.2, 20), ALLOY, "gimbal")
    # the flame: a long soft cone out of the bell (its own bone: scaled along its length in the clip)
    u.mesh.add(lathe([(r * 0.95, 0), (r * 0.7, -r * 1.2), (r * 0.3, -r * 3.0), (0.0, -r * 4.2)][::-1], 20), glow, "flame",
               t=(0, 0, -r * 0.35))
    u.bone("mount", (0, 0, r * 1.9), (0, 0, r * 2.4), None, (0, -1, 0))
    u.bone("gimbal", (0, 0, r * 0.6), (0, -r * 0.6, r * 0.6), "mount", (0, 0, 1))
    u.bone("flame", (0, 0, -r * 0.35), (0, 0, -r * 1.35), "gimbal", (0, -1, 0))
    u.clips["thrust_loop"] = Clip(60, True, lambda ph: {
        "gimbal": {"rot": ((1, 0, 0), math.radians(_wave(ph, ((6, 1, 0.0), (2, 3, 1.0)))))},
        "flame": {"scale": (1 + _wave(ph, ((0.04, 7, 0.3),)), 1 + _wave(ph, ((0.12, 5, 0.0), (0.06, 11, 2.0))), 1 + _wave(ph, ((0.04, 7, 0.3),)))}})
    u.info = {"kind": "pulse", "anchor": "mount", "size": r * 3.2, "radius": r}
    return dict(radius=r)


def u_energy_core(u, rng, P):
    r = _p(P, "radius", rng.uniform(0.06, 0.1))
    rings = int(_p(P, "rings", rng.choice([2, 3])))
    glow = _glow(rng, P)
    u.mesh.add(sphere(r, 24, 14), glow, "core", t=(0, 0, r * 2.4))
    # the cradle: a stepped base with glowing ports and four claws holding the core
    u.mesh.add(lathe([(r * 2.0, 0), (r * 2.0, r * 0.35), (r * 1.6, r * 0.55), (r * 1.1, r * 0.7), (r * 0.6, r * 0.9), (0.0, r * 0.9)], 32), ALLOY, "base")
    u.mesh.add(torus(r * 1.75, r * 0.06, 32, 6), glow, "base", t=(0, 0, r * 0.42))
    for k in range(4):
        a = TAU * k / 4 + math.pi / 4
        c = np.array([math.cos(a), math.sin(a), 0])
        u.mesh.add(cbox(r * 0.25, r * 0.25, r * 1.3, r * 0.06), GUN, "base", R=rot(np.cross((0, 0, 1), c), math.radians(-18)),
                   t=c * r * 1.15 + np.array([0, 0, r * 1.25]))
    for i in range(rings):
        R = r * (1.55 + 0.32 * i)
        nm = f"ring_{i + 1}"
        u.mesh.add(torus(R, r * 0.07, 40, 8), ALLOY, nm, R=rot((1, 0, 0), math.pi / 2) if i % 2 else None, t=(0, 0, r * 2.4))
        u.mesh.add(torus(R * 1.0, r * 0.075 * 0.55, 40, 6), glow, nm, R=rot((1, 0, 0), math.pi / 2) if i % 2 else None,
                   t=(0, 0, r * 2.4), s=(1.0, 1.0, 1.6))
        u.bone(nm, (0, 0, r * 2.4), (0, 0, r * 2.4 + R * 0.3) if i % 2 == 0 else (R * 0.3, 0, r * 2.4), "base" if i == 0 else f"ring_{i}", (0, -1, 0))
    u.bone("base", (0, 0, 0), (0, 0, r * 0.9), None, (0, -1, 0))
    u.bone("core", (0, 0, r * 2.4), (0, 0, r * 3.0), "base", (0, -1, 0))

    def pulse(ph):
        s = 1 + 0.07 * math.sin(TAU * 2 * ph)
        out = {"core": {"scale": (s, s, s), "rot": ((0, 1, 0), TAU * ph)}}
        for i in range(rings):
            out[f"ring_{i + 1}"] = {"rot": ((0, 1, 0), TAU * ph * (1 if i % 2 == 0 else -2))}
        return out
    u.clips["pulse_loop"] = Clip(72, True, pulse)
    u.info = {"kind": "pulse", "anchor": "base", "size": r * 4, "radius": r}
    return dict(radius=r, rings=rings)


def u_docking_clamp(u, rng, P):
    s = _p(P, "size", rng.uniform(0.16, 0.26))
    glow = _glow(rng, P)
    d = s * 0.5
    u.mesh.add(cbox(s * 1.1, d, s * 0.35, s * 0.08), ALLOY, "base", t=(0, 0, s * 0.175))
    u.mesh.add(box(s * 0.9, d * 1.02, s * 0.03), glow, "base", t=(0, 0, s * 0.27))
    u.mesh.add(cbox(s * 0.5, d * 0.8, s * 0.12, s * 0.05), GUN, "base", t=(0, 0, s * 0.41))
    for side, nm in ((-1, "jaw_L"), (1, "jaw_R")):
        hx = side * s * 0.42
        hook = [(0, 0), (s * 0.12, 0), (s * 0.12, s * 0.55), (-s * 0.12, s * 0.78), (-s * 0.2, s * 0.72), (0, s * 0.52)]
        if side < 0:
            hook = [(-x, y) for x, y in hook][::-1]
        V, F = prism([(x, y) for x, y in hook], -d * 0.42, d * 0.42)
        V = V[:, [0, 2, 1]] * [1, -1, 1]
        F = [tuple(reversed(f)) for f in F]
        u.mesh.add((V, F), GUN, nm, t=(hx, 0, s * 0.35))
        u.mesh.add(box(s * 0.025, d * 0.6, s * 0.3), AMBER if glow == CYAN else CYAN, nm, t=(hx - side * s * 0.11, 0, s * 0.35 + s * 0.35))
        u.mesh.add(cyl(s * 0.07, -d * 0.45, d * 0.45, 14), ALLOY, "base", R=z_to((0, 1, 0)), t=(hx, 0, s * 0.35))
        u.bone(nm, (hx, d * 0.5, s * 0.35), (hx, -d * 0.5, s * 0.35), "base", (0, 0, 1))
    u.bone("base", (0, 0, 0), (0, 0, s * 0.3), None, (0, -1, 0))
    open_a = math.radians(_p(P, "open_deg", 35))

    def clamp(ph):
        c = _ease(ph / 0.4) if ph < 0.5 else 1 - _ease((ph - 0.6) / 0.35)
        a = open_a * (1 - c)
        return {"jaw_L": {"rot": ((0, 1, 0), a)}, "jaw_R": {"rot": ((0, 1, 0), -a)}}
    u.clips["clamp_loop"] = Clip(72, True, clamp)
    u.info = {"kind": "clamp", "anchor": "base", "size": s * 1.2}
    return dict(size=s)


def u_solar_panel(u, rng, P):
    w = _p(P, "width", rng.uniform(0.6, 1.0))
    cols = int(_p(P, "cells", rng.choice([3, 4, 5])))
    glow = _glow(rng, P)
    hgt = w * 0.55
    u.mesh.add(lathe([(w * 0.12, 0), (w * 0.12, w * 0.03), (w * 0.035, w * 0.06), (w * 0.03, hgt), (w * 0.05, hgt + w * 0.02)], 20), ALLOY, "mast")
    u.mesh.add(torus(w * 0.1, w * 0.006, 20, 6), glow, "mast", t=(0, 0, w * 0.035))
    u.mesh.add(cyl(w * 0.06, hgt, hgt + w * 0.05, 16), GUN, "yaw")
    u.mesh.add(cbox(w * 0.36, w * 0.06, w * 0.05, w * 0.015), GUN, "yaw", t=(0, 0, hgt + w * 0.07))
    for x in (-w * 0.17, w * 0.17):
        u.mesh.add(cbox(w * 0.03, w * 0.05, w * 0.1, w * 0.01), GUN, "yaw", t=(x, 0, hgt + w * 0.12))
    pz = hgt + w * 0.15
    ph_ = w * 0.6
    u.mesh.add(cyl(w * 0.018, -w * 0.2, w * 0.2, 12), GUN, "tilt", R=z_to((1, 0, 0)), t=(0, 0, pz))
    u.mesh.add(cbox(w, ph_, w * 0.02, w * 0.02), ALLOY, "tilt", t=(0, 0, pz + w * 0.02))
    rows = max(2, int(round(cols * ph_ / w)))
    cw, chh = w / cols, ph_ / rows
    for i in range(cols):
        for j in range(rows):
            u.mesh.add(box(cw * 0.86, chh * 0.86, w * 0.006), DARK, "tilt",
                       t=(-w / 2 + cw * (i + 0.5), -ph_ / 2 + chh * (j + 0.5), pz + w * 0.032))
    for i in range(1, cols):
        u.mesh.add(box(w * 0.004, ph_ * 0.96, w * 0.004), glow, "tilt", t=(-w / 2 + cw * i, 0, pz + w * 0.034))
    u.bone("mast", (0, 0, 0), (0, 0, hgt), None, (0, -1, 0))
    u.bone("yaw", (0, 0, hgt), (0, 0, hgt + w * 0.1), "mast", (0, -1, 0))
    u.bone("tilt", (0, 0, pz), (0, -w * 0.15, pz), "yaw", (0, 0, 1))
    u.clips["track_loop"] = Clip(180, True, lambda ph: {
        "yaw": {"rot": ((0, 1, 0), math.radians(60) * math.sin(TAU * ph))},
        "tilt": {"rot": ((1, 0, 0), math.radians(25 + 20 * math.sin(TAU * ph + 1.0)))}})
    u.info = {"kind": "aim", "anchor": "mast", "yaw": "yaw", "pitch": "tilt", "size": w}
    return dict(width=w, cells=cols)


# ---------------------------------------------------------------- joint pieces for the mechanical rig
def joint_ball(u, rng, P):
    """a ball in a socket collar: the ball sits on the child bone (turns with it about its own middle: always
    looks the same), the collar on the parent"""
    r = _p(P, "radius", 0.05)
    glow = _glow(rng, P)
    u.mesh.add(sphere(r, 24, 12), GUN, "ball")
    u.mesh.add(torus(r * 0.98, r * 0.05, 24, 6), glow, "ball", R=rot((1, 0, 0), math.pi / 2))
    u.mesh.add(tube(r * 1.12, r * 0.88, -r * 0.35, r * 0.05, 24), ALLOY, "collar", t=(0, 0, -r * 0.45))
    u.bone("collar", (0, 0, -r), (0, 0, -r * 0.5), None, (0, -1, 0))
    u.bone("ball", (0, 0, 0), (0, 0, r), "collar", (0, -1, 0))
    u.clips["swing_loop"] = Clip(60, True, lambda ph: {"ball": {"rot": ((1, 0, 0), 0.6 * math.sin(TAU * ph))}})
    u.info = {"kind": "joint", "anchor": "collar", "size": 2 * r}
    return dict(radius=r)


def joint_hinge(u, rng, P):
    """a hinge drum across the bend's axis (local X): the drum on the child, the cheeks on the parent"""
    r = _p(P, "radius", 0.04)
    w = _p(P, "width", r * 2.2)
    glow = _glow(rng, P)
    ax = z_to((1, 0, 0))
    u.mesh.add(cyl(r, -w / 2, w / 2, 24, ch=r * 0.12), GUN, "drum", R=ax)
    for x in (-w / 2 - r * 0.08, w / 2 + r * 0.08):
        u.mesh.add(cyl(r * 0.55, -r * 0.08, r * 0.08, 20), ALLOY, "drum", R=ax, t=(x, 0, 0))
        u.mesh.add(torus(r * 0.4, r * 0.05, 20, 6), glow, "drum", R=ax, t=(x + np.sign(x) * r * 0.09, 0, 0))
    u.mesh.add(torus(r * 1.0, r * 0.045, 24, 6), glow, "drum", R=ax)
    u.bone("cheek", (0, 0, r * 2.0), (0, 0, r * 1.2), None, (0, -1, 0))
    u.bone("drum", (0, 0, 0), (0, 0, -r), "cheek", (0, -1, 0))
    u.clips["bend_loop"] = Clip(60, True, lambda ph: {"drum": {"rot": ((1, 0, 0), 0.8 * (0.5 - 0.5 * math.cos(TAU * ph)))}})
    u.info = {"kind": "joint", "anchor": "cheek", "size": w}
    return dict(radius=r, width=w)


def joint_sleeve(u, rng, P):
    """a telescoping sleeve over a waist / neck: two rings that turn and slide into each other"""
    r = _p(P, "radius", 0.08)
    h = _p(P, "height", r * 0.6)
    glow = _glow(rng, P)
    u.mesh.add(tube(r, r * 0.86, -h / 2, h * 0.1, 32), GUN, "lower")
    u.mesh.add(tube(r * 0.93, r * 0.8, -h * 0.1, h / 2, 32), GUN, "upper")
    u.mesh.add(torus(r * 0.935, r * 0.025, 32, 6), glow, "upper", t=(0, 0, h * 0.15))
    for k in range(6):
        a = TAU * k / 6
        u.mesh.add(box(r * 0.08, r * 0.08, h * 0.5), ALLOY, "lower", R=rot((0, 0, 1), a),
                   t=(r * 1.01 * math.cos(a), r * 1.01 * math.sin(a), -h * 0.2))
    u.bone("lower", (0, 0, -h / 2), (0, 0, 0), None, (0, -1, 0))
    u.bone("upper", (0, 0, 0), (0, 0, h / 2), "lower", (0, -1, 0))
    u.clips["twist_loop"] = Clip(60, True, lambda ph: {"upper": {"rot": ((0, 1, 0), 0.5 * math.sin(TAU * ph))}})
    u.info = {"kind": "joint", "anchor": "lower", "size": 2 * r}
    return dict(radius=r, height=h)


UNITS = {
    "gear_pair": u_gear_pair, "chain_drive": u_chain_drive, "spring": u_spring, "hydraulic": u_hydraulic,
    "strut": u_strut, "gun_barrel": u_gun_barrel, "bolt_carrier": u_bolt_carrier, "revolver_drum": u_revolver_drum,
    "rotary_barrels": u_rotary_barrels, "turret_ring": u_turret_ring, "rotor": u_rotor,
    "hover_thruster": u_hover_thruster, "energy_core": u_energy_core, "docking_clamp": u_docking_clamp,
    "solar_panel": u_solar_panel,
}
JOINTS = {"joint_ball": joint_ball, "joint_hinge": joint_hinge, "joint_sleeve": joint_sleeve}
ALL = {**UNITS, **JOINTS}
# where a unit usually goes on a robot (the UI's hint): on one bone, or spanning two (a piston from the thigh to the shin)
SPAN = {"spring", "hydraulic", "strut"}


def make(cls, seed=1, **params):
    """the unit of class cls from a seed (params override what the seed would choose)"""
    if cls not in ALL:
        raise KeyError(cls)
    rng = random.Random(f"{cls}:{int(seed)}")
    u = Unit(cls, int(seed), {})
    u.params = ALL[cls](u, rng, params) or {}
    u.params = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in u.params.items()}
    names = {b[0] for b in u.bones}
    for i, w in enumerate(u.mesh.W):   # every vertex on a bone the unit has
        if any(b not in names for b in w):
            raise ValueError(f"{cls}: vertex {i} on an unknown bone {w}")
    return u


# ---------------------------------------------------------------- Blender (imported only inside Blender)
def materials():
    import bpy
    out = {}
    for name in MATS:
        m = bpy.data.materials.get(name)
        if m is None:
            m = bpy.data.materials.new(name)
            m.use_nodes = True
            bsdf = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
            col, met, rough, em = MAT_LOOK[name]
            bsdf.inputs["Base Color"].default_value = (*col, 1.0)
            bsdf.inputs["Metallic"].default_value = met
            bsdf.inputs["Roughness"].default_value = rough
            if em:
                bsdf.inputs["Emission Color"].default_value = (*em[0], 1.0)
                bsdf.inputs["Emission Strength"].default_value = em[1]
        out[name] = m
    return out


def to_blender(unit, name=None, prefix="", collection=None):
    """the unit's armature (bones prefixed) and its skinned mesh; returns (armature object, mesh object)"""
    import bpy
    from mathutils import Vector
    name = name or f"{unit.cls}_{unit.seed}"
    coll = collection or bpy.context.scene.collection
    arm_data = bpy.data.armatures.new(name)
    arm = bpy.data.objects.new(name, arm_data)
    coll.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    arm.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = {}
    for bn, h, t, p, z in unit.bones:
        b = arm_data.edit_bones.new(prefix + bn)
        b.head, b.tail = Vector(h), Vector(t)
        b.align_roll(Vector(z))
        eb[bn] = b
    for bn, h, t, p, z in unit.bones:
        if p:
            eb[bn].parent = eb[p]
    bpy.ops.object.mode_set(mode="OBJECT")
    V, F, M, W = unit.mesh.arrays()
    me = bpy.data.meshes.new(name + "_mesh")
    me.from_pydata([tuple(v) for v in V], [], F)
    mats = materials()
    for mn in MATS:
        me.materials.append(mats[mn])
    me.polygons.foreach_set("material_index", M)
    me.update()
    ob = bpy.data.objects.new(name + "_mesh", me)
    coll.objects.link(ob)
    groups = {}
    for i, w in enumerate(W):
        for bn, x in w.items():
            g = groups.get(bn)
            if g is None:
                g = groups[bn] = ob.vertex_groups.new(name=prefix + bn)
            g.add([i], float(x), "REPLACE")
    ob.parent = arm
    mod = ob.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    for p in me.polygons:
        p.use_smooth = False
    return arm, ob


def pose_of(arm, unit, entry, bone, prefix=""):
    """(location, quaternion, scale) for a bone from a clip entry"""
    from mathutils import Matrix, Quaternion, Vector
    if "mat" in entry:
        pb = arm.pose.bones[prefix + bone]
        rest = pb.bone.matrix_local
        parent = pb.parent.bone.matrix_local if pb.parent else Matrix.Identity(4)
        M0 = Matrix([list(r) for r in entry["mat"]])
        # the bone's rest in the unit's space moved by M0 (a delta about the unit's origin keeps the rest's offset)
        want = M0 @ Matrix.Translation(-rest.to_translation()) @ rest
        basis = rest.inverted() @ parent @ (parent.inverted() @ want)
        loc, q, sc = basis.decompose()
        return loc, q, sc
    loc = Vector(entry.get("loc", (0, 0, 0)))
    if "rot" in entry:
        ax, a = entry["rot"]
        q = Quaternion(Vector(ax).normalized(), a)
    else:
        q = Quaternion()
    sc = Vector(entry.get("scale", (1, 1, 1)))
    return loc, q, sc


def key_clips(arm, unit, prefix="", names=None):
    """every clip of the unit keyed on arm (its bones prefixed) as NLA tracks; returns [(clip, frames)]"""
    import bpy
    ad = arm.animation_data or arm.animation_data_create()
    done = []
    for cname, clip in unit.clips.items():
        if names and cname not in names:
            continue
        act = bpy.data.actions.new(cname)
        ad.action = act
        n = clip.frames
        count = n + 1
        last = {}
        for pb in arm.pose.bones:
            pb.rotation_mode = "QUATERNION"
        for i in range(count):   # phase 0..1 over n frames; a loop's last key (phase 1) looks like its first
            pose = clip.fn(i / n)
            for bn, *_ in unit.bones:
                pb = arm.pose.bones[prefix + bn]
                loc, q, sc = pose_of(arm, unit, pose[bn], bn, prefix) if bn in pose else (None, None, None)
                if loc is None:
                    from mathutils import Quaternion, Vector
                    loc, q, sc = Vector(), Quaternion(), Vector((1, 1, 1))
                if bn in last and q.dot(last[bn]) < 0:
                    q.negate()
                last[bn] = q.copy()
                pb.location, pb.rotation_quaternion, pb.scale = loc, q, sc
                for path in ("location", "rotation_quaternion", "scale"):
                    pb.keyframe_insert(path, frame=i + 1)
        act.use_frame_range = True
        act.frame_start, act.frame_end = 1, count
        act.use_fake_user = True
        tr = ad.nla_tracks.new()
        tr.name = cname
        tr.strips.new(cname, 1, act).frame_end = count
        ad.action = None
        done.append((cname, count))
    for pb in arm.pose.bones:
        pb.location, pb.rotation_quaternion, pb.scale = (0, 0, 0), (1, 0, 0, 0), (1, 1, 1)
    return done
