"""Organic caves from a plan: tunnels and chambers carved as a signed distance field, meshed, given a rock frame at
the mouth and an outline the game's own tool cuts its ground by.

    build(plan, out_dir, cfg, log)  -> export/cave/<name>/: <name>.glb, <name>.cave.json (sidecar), <name>.tscn, shots

The plan (Godot axes: x east, y up, z south; metres; a point's y is the FLOOR there):
    {"name": "slope_cave", "seed": 1, "roughness": 0.5, "size": 1.0, "detail": 0.25, "material": "home_rock",
     "tunnels":  [{"points": [[x, y, z], ...], "radius": [r, ...]}],          # one radius per point (or one number)
     "chambers": [{"center": [x, y, z], "radius": 5, "height": 4}],           # floor centre, half width, height
     "entrance": {"point": [x, y, z], "slope": 50, "facing": null}}           # floor point of the mouth; slope of the
                                                                              # ground there (0 flat .. 80 cliff); facing
                                                                              # = yaw (deg, 0 = +z) the mouth looks to,
                                                                              # null = along the tunnel out of it
How a cave meets the game's ground (a mesh, not a heightmap): the ground near the mouth is taken as a plane (through
the mouth's floor point, tilted by «slope» towards «facing»). The cave is clipped by that plane, so its open end lies
on the ground; the opening's outline (a closed 3D loop on the plane) goes into the sidecar, and the game removes its
ground (and collision) triangles that touch the outline's inside. A rock frame lies on the plane round the opening:
its inner lip overlaps the cave's edge, its skirt reaches «skirt» metres out over the ragged hole left by whole
ground triangles, half of it buried.
"""
import json
import math
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from i18n import t as _t  # noqa: E402

ROOT = Path(__file__).resolve().parent
NOFLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
UP = np.array([0.0, 1.0, 0.0])
NL = chr(10)

SAMPLES = {
    # a horizontal tunnel into a hillside, a bend, a chamber with a side pocket
    "slope": {"name": "slope_cave", "seed": 3, "roughness": 0.55, "size": 1.0, "detail": 0.25, "material": "home_rock",
              "tunnels": [{"points": [[0, 0, 0], [0, 0, -7], [3, -0.4, -13], [4, -0.8, -19]],
                           "radius": [1.9, 1.7, 1.6, 1.8]},
                          {"points": [[4, -0.8, -19], [-3, -0.6, -24]], "radius": [1.4, 1.2]}],
              "chambers": [{"center": [5, -0.9, -23], "radius": 5.5, "height": 5.0},
                           {"center": [-4, -0.6, -25], "radius": 2.8, "height": 3.0}],
              "entrance": {"point": [0, 0, 0], "slope": 45, "facing": None}},
    # forest floor: a ramp down from flat ground into a hall under it
    "sinkhole": {"name": "forest_sinkhole", "seed": 7, "roughness": 0.5, "size": 1.0, "detail": 0.25,
                 "material": "home_rock",
                 "tunnels": [{"points": [[0, 0, 0], [0, -3.2, -6], [1, -5.6, -11], [2, -6.0, -15]],
                              "radius": [1.9, 1.8, 1.7, 1.8]}],
                 "chambers": [{"center": [3, -6.2, -19], "radius": 5.0, "height": 4.5}],
                 "entrance": {"point": [0, 0, 0], "slope": 0, "facing": None}},
}


# ------------------------------------------------------------------ a random plan
RANDOM = {"kind": "slope", "length": 40.0, "chambers": 2, "branches": 1, "twist": 0.5, "depth": 2.0, "width": 1.7,
          "chamber_size": 5.0, "seed": 1, "slope": 45.0}


def _seg_gap(a, b, c, d, n=12):
    """the smallest distance between segments ab and cd (sampled; plans are small)"""
    t = np.linspace(0, 1, n)[:, None]
    P = a + (b - a) * t
    Q = c + (d - c) * t
    return float(np.min(np.linalg.norm(P[:, None] - Q[None], axis=-1)))


def random_plan(o=None):
    """A plan made by chance from a few settings (RANDOM's keys): a main passage that wanders from the mouth into the
    rock (or down from flat ground for a sinkhole), side passages, chambers on the way and at the ends. Floors never
    steeper than 28°, passages kept apart (no accidental joins), the mouth's first metres straight. Same settings and
    seed = the same plan."""
    o = {**RANDOM, **(o or {})}
    rng = np.random.default_rng(int(o["seed"]))
    sink = o["kind"] == "sinkhole"
    W = float(min(max(o["width"], 0.9), 3.2))
    L = float(min(max(o["length"], 10), 160))
    twist = float(min(max(o["twist"], 0), 1))
    depth = float(max(o["depth"], 0))
    if sink:
        depth = max(depth, 3.0)
    max_grade = math.tan(math.radians(28))
    segs = []                               # (a, b, ra, rb) placed so far, to keep new passages apart

    def free(a, b, ra, rb, skip):
        for k, (c, d, rc, rd) in enumerate(segs):
            if k in skip:
                continue
            if _seg_gap(a, b, c, d) < max(ra, rb) + max(rc, rd) + 1.2:
                return False
        return True

    def walk(start, heading, length, y_drop, r0, first_straight, skip_first, steep_first=False):
        """points of one passage: steps of 3.5-5.5 m, the heading wandering by «twist», the floor going down y_drop
        in all (steeper at first for a sinkhole), turned away from what is already there"""
        pts, rad = [np.array(start, float)], [r0]
        own = []
        h = heading
        done = 0.0
        drop_left = y_drop
        k = 0
        while done < length - 1.0:
            step = float(min(rng.uniform(3.5, 5.5), length - done))
            placed = False
            for attempt in range(14):
                turn = 0.0 if k < first_straight else rng.normal(0, 0.55 * twist) + (attempt // 2) * 0.35 * (1 if attempt % 2 else -1)
                hh = h + turn
                if abs(math.atan2(math.sin(hh - heading), math.cos(hh - heading))) > math.radians(110):
                    continue
                share = step / max(length - done, 1e-6)
                dy = drop_left * share
                if steep_first and k < 3:
                    dy = min(drop_left, step * max_grade * 0.95)
                dy = min(dy * rng.uniform(0.6, 1.4), step * max_grade, drop_left) if not (steep_first and k < 3) else dy
                q = pts[-1] + np.array([math.sin(hh) * step, -dy, -math.cos(hh) * step])
                r = W * (1 + rng.uniform(-0.22, 0.25)) if k + 1 >= first_straight else r0
                skip = set(own[-3:])                   # (its own last steps touch it)
                if skip_first is not None and k < 2:
                    skip |= set(skip_first)
                if free(pts[-1], q, rad[-1], r, skip):
                    own.append(len(segs))
                    segs.append((pts[-1].copy(), q, rad[-1], r))
                    pts.append(q)
                    rad.append(r)
                    h = hh
                    done += step
                    drop_left -= dy
                    placed = True
                    break
            if not placed:
                break
            k += 1
        return pts, rad

    E = np.zeros(3)
    main, mr = walk(E, 0.0, L, depth, W, 2, None, steep_first=sink)
    tunnels = [{"points": main, "radius": mr}]
    chambers = []
    n_ch = int(o["chambers"])
    CS = float(min(max(o["chamber_size"], 2.5), 12))

    def chamber_at(q, base_r):
        r = CS * rng.uniform(0.75, 1.2)
        h = min(max(2.6, r * rng.uniform(0.7, 1.0)), 9.0)
        C = np.array(q, float)
        for c in chambers:
            if np.linalg.norm(np.array(c["center"])[[0, 2]] - C[[0, 2]]) < c["radius"] + r + 2.0:
                return False
        if np.linalg.norm(C[[0, 2]] - E[[0, 2]]) < r + 6.0:      # never right at the mouth
            return False
        chambers.append({"center": C, "radius": r, "height": h})
        return True

    if n_ch > 0 and len(main) > 1:
        chamber_at(main[-1], mr[-1])
    # side passages from the main one's middle points, some ending in a chamber
    for b in range(int(o["branches"])):
        if len(main) < 4:
            break
        for attempt in range(8):
            i = int(rng.integers(2, len(main) - 1))
            fwd = main[i + 1] - main[i - 1]
            base = math.atan2(fwd[0], -fwd[2])
            hb = base + (1 if rng.uniform() < 0.5 else -1) * rng.uniform(math.radians(55), math.radians(110))
            seg_ids = [k for k, (c, d, *_r) in enumerate(segs) if np.allclose(c, main[i]) or np.allclose(d, main[i])]
            n_before = len(segs)
            pts, rr = walk(main[i], hb, rng.uniform(8, 22), rng.uniform(-0.5, 2.0) if not sink else rng.uniform(0, 3.0),
                           mr[i] * 0.85, 0, seg_ids)
            if len(pts) >= 2:
                tunnels.append({"points": pts, "radius": rr})
                if len(chambers) < n_ch and rng.uniform() < 0.6:
                    chamber_at(pts[-1], rr[-1])
                break
            del segs[n_before:]
    # chambers still to place: on the main passage's points (the passage runs through them)
    tries = 0
    while len(chambers) < n_ch and tries < 30 and len(main) > 3:
        tries += 1
        chamber_at(main[int(rng.integers(2, len(main) - 1))], W)
    rnd = lambda v: [round(float(x), 2) for x in v]  # noqa: E731
    plan = {"name": f"cave_{'sink' if sink else 'slope'}_{int(o['seed'])}", "seed": int(o["seed"]), "roughness": 0.55,
            "size": 1.0, "material": "home_rock", "scatter": 1.0, "skirt": 1.3,
            "tunnels": [{"points": [rnd(q) for q in t["points"]], "radius": [round(float(r), 2) for r in t["radius"]]}
                        for t in tunnels],
            "chambers": [{"center": rnd(c["center"]), "radius": round(c["radius"], 2), "height": round(c["height"], 2)}
                         for c in chambers],
            "entrance": {"point": [0.0, 0.0, 0.0], "slope": 0.0 if sink else float(o.get("slope", 45)), "facing": None}}
    # a coarser grid for a big cave (the field stays within memory and time)
    pts = np.array([q for t in plan["tunnels"] for q in t["points"]] + [c["center"] for c in plan["chambers"]])
    span = (pts.max(0) - pts.min(0)) + 2 * (CS + W + 3)
    vol = float(np.prod(span))
    plan["detail"] = 0.25 if vol / 0.25 ** 3 < 25e6 else (0.3 if vol / 0.3 ** 3 < 35e6 else 0.4)
    return plan


# ------------------------------------------------------------------ plan
def normalize(plan):
    """A plan with defaults filled in and radii per point; raises ValueError with a readable reason."""
    p = json.loads(json.dumps(plan))
    p.setdefault("name", "cave")
    p["name"] = "".join(c if c.isalnum() or c in "_-" else "_" for c in str(p["name"]))[:48] or "cave"
    for k, v in (("seed", 1), ("roughness", 0.5), ("size", 1.0), ("detail", 0.25), ("material", "home_rock"),
                 ("skirt", 1.3), ("chunk", 16.0), ("scatter", 1.0), ("tris", 60000), ("ground", "mesh"), ("cell", 2.5)):
        p.setdefault(k, v)
    p["detail"] = float(min(max(p["detail"], 0.15), 0.6))
    # dressing: glowing moss / mushrooms / bones, 0 (none) .. 2 (dense), their glow colours, a lair in the biggest chamber
    p["dress"] = {"moss": 0.0, "mushrooms": 0.0, "bones": 0.0, "moss_color": "#5dffa8", "mush_color": "#76c8ff",
                  "lair": True, **(p.get("dress") or {})}
    tunnels = []
    for t in p.get("tunnels") or []:
        pts = [list(map(float, q)) for q in t.get("points") or []]
        if len(pts) < 2:
            continue
        r = t.get("radius", 1.6)
        r = [float(r)] * len(pts) if not isinstance(r, list) else [float(x) for x in r] + [float(r[-1])] * (len(pts) - len(r))
        tunnels.append({"points": pts, "radius": [max(0.8, x) for x in r[:len(pts)]]})
    p["tunnels"] = tunnels
    p["chambers"] = [{"center": list(map(float, c["center"])), "radius": max(1.5, float(c.get("radius", 4))),
                      "height": max(2.2, float(c.get("height", 3.5)))} for c in p.get("chambers") or []]
    if not tunnels:
        raise ValueError(_t("web.cave_no_tunnel"))
    e = p.get("entrance") or {}
    if not e.get("point"):
        e["point"] = tunnels[0]["points"][0]
    e["point"] = list(map(float, e["point"]))
    e["slope"] = float(min(max(e.get("slope", 45), 0), 80))
    p["entrance"] = e
    s = float(p["size"])
    if s != 1.0:                         # «size» scales the whole plan about the mouth
        o = np.array(e["point"])
        for t in tunnels:
            t["points"] = [list(o + (np.array(q) - o) * s) for q in t["points"]]
            t["radius"] = [x * s for x in t["radius"]]
        for c in p["chambers"]:
            c["center"] = list(o + (np.array(c["center"]) - o) * s)
            c["radius"] *= s
            c["height"] *= s
    return p


def _entrance(p):
    """(mouth floor point E, unit outward direction along the tunnel, plane normal n, facing unit vector)"""
    E = np.array(p["entrance"]["point"])
    best = None
    for t in p["tunnels"]:
        for i in (0, -1):
            q = np.array(t["points"][i])
            nxt = np.array(t["points"][1 if i == 0 else -2])
            d = np.linalg.norm(q - E)
            if best is None or d < best[0]:
                best = (d, q, nxt, t["radius"][i])
    _, q, nxt, r = best
    out = q - nxt
    out /= max(np.linalg.norm(out), 1e-6)
    f = p["entrance"].get("facing")
    if f is None:
        fh = np.array([out[0], 0.0, out[2]])
        fh = fh / np.linalg.norm(fh) if np.linalg.norm(fh) > 1e-3 else np.array([0, 0, 1.0])
    else:
        a = math.radians(float(f))
        fh = np.array([math.sin(a), 0.0, math.cos(a)])
    s = math.radians(p["entrance"]["slope"])
    n = UP * math.cos(s) + fh * math.sin(s)
    return E, out, n / np.linalg.norm(n), fh, r


# ------------------------------------------------------------------ field
def _noise(shape, vox, seed, cells=((7.0, 0.55), (3.2, 0.3), (1.4, 0.15), (0.6, 0.07))):
    """fBm value noise on the grid, about -1..1: random lattices of a few cell sizes, cubic-upsampled"""
    from scipy import ndimage
    rng = np.random.default_rng(seed)
    out = np.zeros(shape, np.float32)
    for cell, w in cells:
        k = max(cell / vox, 1.0)
        small = tuple(int(math.ceil(n / k)) + 3 for n in shape)
        lat = rng.uniform(-1, 1, small).astype(np.float32)
        up = ndimage.zoom(lat, k, order=3, mode="nearest", prefilter=False)
        out += w * up[:shape[0], :shape[1], :shape[2]]
    return out / sum(w for _, w in ((c, w) for c, w in cells)) * 1.6


def _smin(a, b, k):
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0, 1)
    return b + (a - b) * h - k * h * (1 - h)


def _seg(P, a, b):
    ab = b - a
    t = np.clip(((P - a) @ ab) / max(ab @ ab, 1e-9), 0, 1)
    d = np.linalg.norm(P - (a + t[..., None] * ab), axis=-1)
    return d, t


def primitives(p):
    """capsule segments (a, b, ra, rb, floor_a, floor_b) and blobs (centre, semi-axes, floor) of the plan, incl. the
    piece added past the mouth so the void pierces the ground plane"""
    segs, blobs = [], []
    for t in p["tunnels"]:
        pts, rs = t["points"], t["radius"]
        for i in range(len(pts) - 1):
            a, b = np.array(pts[i]), np.array(pts[i + 1])
            segs.append((a + UP * 0.55 * rs[i], b + UP * 0.55 * rs[i + 1], rs[i], rs[i + 1], a[1], b[1]))
    E, out, n, fh, r = _entrance(p)
    ext = E + out * (3.0 * r + 1.0)
    segs.append((E + UP * 0.55 * r, ext + UP * 0.55 * r, r * 1.05, r * 1.15, E[1], ext[1]))
    rng = np.random.default_rng(p["seed"] + 11)
    for c in p["chambers"]:
        C = np.array(c["center"])
        R, H = c["radius"], c["height"]
        blobs.append((C + UP * 0.4 * H, np.array([R, 0.62 * H, R]), C[1]))
        for k in range(3):        # lumps: a chamber is never one smooth egg
            a = rng.uniform(0, math.tau)
            off = np.array([math.cos(a), 0, math.sin(a)]) * R * rng.uniform(0.45, 0.7)
            s = R * rng.uniform(0.4, 0.6)
            blobs.append((C + off + UP * 0.4 * H, np.array([s, 0.5 * H * rng.uniform(0.8, 1.05), s * rng.uniform(0.8, 1.2)]),
                          C[1] + rng.uniform(-0.15, 0.1)))
    return segs, blobs


def field(p):
    """the void's signed distance on a grid (negative inside the cave): (values, origin, voxel)"""
    vox = p["detail"]
    segs, blobs = primitives(p)
    lo = np.min([np.minimum(a, b) - max(ra, rb) for a, b, ra, rb, *_ in segs] +
                [c - s for c, s, _ in blobs], axis=0) - 2.0
    hi = np.max([np.maximum(a, b) + max(ra, rb) for a, b, ra, rb, *_ in segs] +
                [c + s for c, s, _ in blobs], axis=0) + 2.0
    shape = tuple(int(math.ceil(x)) + 1 for x in (hi - lo) / vox)
    if np.prod(shape) > 60e6:
        raise ValueError(_t("web.cave_too_big", vox))
    g = [lo[i] + np.arange(shape[i], dtype=np.float32) * vox for i in range(3)]
    P = np.stack(np.meshgrid(*g, indexing="ij"), -1).astype(np.float32)
    Y = P[..., 1]
    rough = float(p["roughness"])
    nz = _noise(shape, vox, p["seed"])
    nf = _noise(shape, vox, p["seed"] + 5, cells=((2.0, 0.6), (0.7, 0.4)))
    # ledges: rock beds a few decimetres thick, bent by the noise (a cave wall breaks along its layers)
    ledges = np.abs(np.sin((Y + 0.6 * nz) * (math.tau / 0.9))) * 2 - 1
    void = np.full(shape, 1e3, np.float32)
    k = 1.2
    for a, b, ra, rb, fa, fb in segs:
        d, t = _seg(P, a.astype(np.float32), b.astype(np.float32))
        r = ra + (rb - ra) * t
        cap = d - r * (1 + 0.3 * rough * nz) - 0.22 * rough * nf - 0.12 * rough * ledges
        flo = (fa + (fb - fa) * t) + 0.06 * rough * nf - Y            # < 0 above the floor
        void = _smin(void, np.maximum(cap, flo), k)
    for c, s, fl in blobs:
        q = (P - c) / s
        e = (np.linalg.norm(q, axis=-1) - 1) * s.min()
        e = e - s.min() * 0.22 * rough * nz - 0.22 * rough * nf - 0.12 * rough * ledges
        void = _smin(void, np.maximum(e, fl + 0.06 * rough * nf - Y), 1.8)
    return void, lo, vox


def _mesh(vals, lo, vox, level=0.0):
    from skimage import measure
    v, f, *_ = measure.marching_cubes(vals, level, spacing=(vox, vox, vox), gradient_direction="ascent")
    return (v + lo).astype(np.float32), f.astype(np.int32)


# ------------------------------------------------------------------ the mouth: outline + frame
def _plane_axes(n, fh):
    u = np.cross(UP if abs(n[1]) < 0.99 else np.array([1.0, 0, 0]), n)
    if abs(n[1]) > 0.99:           # flat ground: u across the facing direction, w along it
        u = np.cross(fh, n)
    u /= np.linalg.norm(u)
    w = np.cross(n, u)
    return u, w


def outline(void, lo, vox, p):
    """the opening: the void's zero line on the ground plane, as a closed loop of 3D points (counter-clockwise seen from
    outside, along n)"""
    from scipy import ndimage
    from skimage import measure
    E, out, n, fh, r = _entrance(p)
    u, w = _plane_axes(n, fh)
    R = 6.0 * r + 6.0
    st = vox * 0.5
    a = np.arange(-R, R + st, st)
    U, W = np.meshgrid(a, a, indexing="ij")
    pts = E + U[..., None] * u + W[..., None] * w
    idx = ((pts - lo) / vox).reshape(-1, 3).T
    vals = ndimage.map_coordinates(void, idx, order=1, mode="nearest").reshape(U.shape)
    cs = measure.find_contours(vals, 0.0)
    if not cs:
        raise ValueError(_t("web.cave_no_opening"))
    # the loop round the deepest void point near the mouth
    inside = np.unravel_index(np.argmin(np.where(np.hypot(U, W) < 3 * r, vals, 1e3)), vals.shape)
    cu, cw = a[inside[0]], a[inside[1]]
    from matplotlib.path import Path as MPath
    best = None
    for c in cs:
        if len(c) < 8:
            continue
        uv = np.stack([np.interp(c[:, 0], np.arange(len(a)), a), np.interp(c[:, 1], np.arange(len(a)), a)], 1)
        if MPath(uv).contains_point((cu, cw)):
            area = abs(np.sum(uv[:, 0] * np.roll(uv[:, 1], -1) - np.roll(uv[:, 0], -1) * uv[:, 1])) / 2
            if best is None or area < best[0]:
                best = (area, uv)
    if best is None:
        raise ValueError(_t("web.cave_open_loop"))
    uv = best[1]
    if np.sum(uv[:, 0] * np.roll(uv[:, 1], -1) - np.roll(uv[:, 0], -1) * uv[:, 1]) < 0:
        uv = uv[::-1]
    # even spacing about 0.25 m
    seg = np.linalg.norm(np.diff(np.vstack([uv, uv[:1]]), axis=0), axis=1)
    L = np.concatenate([[0], np.cumsum(seg)])
    m = max(16, int(L[-1] / 0.25))
    tt = np.linspace(0, L[-1], m, endpoint=False)
    loop = np.vstack([uv, uv[:1]])
    uv = np.stack([np.interp(tt, L, loop[:, 0]), np.interp(tt, L, loop[:, 1])], 1)
    pts3 = E + uv[:, :1] * u + uv[:, 1:] * w
    return pts3, uv, (E, n, u, w), float(L[-1])


def cover(p):
    """how far (in the ground's top view) the frame must reach past the opening: the skirt; on a heightmap ground at
    least one cell and a bit (its hole is cut by whole cells, the edge ragged by up to a cell)"""
    s = float(p["skirt"])
    return max(s, 1.15 * float(p["cell"])) if p.get("ground") == "heightmap" else s


def frame_field(void_fn, loop, plane, p):
    """the rock frame round the opening: a flat ring lying on the plane (skirt out over the ground hole, half buried)
    plus boulders on it; kept out of the void except a thin lip that overlaps the cave's edge"""
    E, n, u, w = plane
    vox = min(p["detail"], 0.2)
    skirt = cover(p)
    # an in-plane step along the slope is shorter seen from above (by cos slope): per point of the loop the skirt is
    # stretched so its top view still reaches «skirt» out all round
    cen0 = loop.mean(0)
    od = loop - cen0
    od -= np.outer(od @ n, n)
    od /= np.maximum(np.linalg.norm(od, axis=1, keepdims=True), 1e-6)
    a_, b_ = od @ u, od @ w
    stretch = np.minimum(1.0 / np.sqrt(a_ ** 2 + (b_ * float(n[1])) ** 2 + 1e-9), 2.2)
    rng = np.random.default_rng(p["seed"] + 23)
    lo = loop.min(0) - skirt * float(stretch.max()) - 2.0
    hi = loop.max(0) + skirt * float(stretch.max()) + 2.0
    shape = tuple(int(math.ceil(x)) + 1 for x in (hi - lo) / vox)
    g = [lo[i] + np.arange(shape[i], dtype=np.float32) * vox for i in range(3)]
    P = np.stack(np.meshgrid(*g, indexing="ij"), -1).astype(np.float32)
    rough = float(p["roughness"])
    nz = _noise(shape, vox, p["seed"] + 31, cells=((2.5, 0.5), (1.0, 0.35), (0.4, 0.15)))
    # distance to the loop, split into the part along the plane and across it
    dn = (P - E) @ n.astype(np.float32)
    flat = P - dn[..., None] * n.astype(np.float32)
    from scipy.spatial import cKDTree
    dense = np.vstack([loop[i] + (loop[(i + 1) % len(loop)] - loop[i]) * s for i in range(len(loop))
                       for s in (0, 0.5)])
    d_in, near = cKDTree(dense).query(flat.reshape(-1, 3))
    d_in = d_in.reshape(shape).astype(np.float32)
    # the way in: round the mouth's floor point the frame is only a thin threshold slab (nothing to stumble on)
    _, _, _, _, r_m = _entrance(p)
    dE = np.linalg.norm(loop - E, axis=1)
    walk = np.clip((dE - 0.9 * r_m) / (0.6 * r_m), 0, 1)
    walk = walk * walk * (3 - 2 * walk)
    if p.get("ground") == "heightmap" and n[1] < 0.94:
        # cells are cut round the whole opening: the rim stays up beside the way in, sunk only over its own width
        side_ = np.abs((loop - E) @ (np.cross(UP, np.array(_entrance(p)[3])) / max(np.linalg.norm(np.cross(UP, np.array(_entrance(p)[3]))), 1e-6)))
        wl = np.clip((side_ - 0.8 * r_m) / (0.4 * r_m), 0, 1)
        walk = np.maximum(walk, wl * wl * (3 - 2 * wl))
    wz = walk[np.asarray(near) // 2].reshape(shape).astype(np.float32)
    fh = np.array(_entrance(p)[3])
    fhh = fh.astype(np.float32)
    lat = np.cross(UP, fh).astype(np.float32)
    lat /= max(np.linalg.norm(lat), 1e-6)
    halfw = 0.9 * r_m + 0.4                                 # the porch: the floor's half width and a bit
    if p.get("ground") == "heightmap":                      # ...and over the cells cut beside the way in
        low = loop[loop[:, 1] < E[1] + 1.0]
        if len(low):
            halfw = max(halfw, float(np.abs((low - E) @ lat).max()) + skirt)
    base_rp = skirt * stretch[np.asarray(near) // 2].reshape(shape).astype(np.float32) + 0.25
    # ragged outer edge; on a heightmap never shorter than the cover (whole cells are cut up to it)
    Rp = base_rp * ((1 + 0.15 * (nz * 0.5 + 0.5)) if p.get("ground") == "heightmap" else (1 + 0.22 * nz))
    Rn = 0.1 + (0.22 + 0.2 * rough) * wz
    # (the threshold keeps its top low but reaches 0.3 m down: a 20 cm slab meshed into slivers a capsule fell into)
    sink_ = 0.15 * (1 - wz)
    Rn = Rn + sink_
    ring = (np.sqrt((d_in / Rp) ** 2 + ((dn + sink_) / Rn) ** 2) - 1) * Rn - (0.03 + 0.1 * wz) * nz
    # boulders along the loop, pushed out a little; bigger over the top of a slope opening; none on the way in
    perim = np.sum(np.linalg.norm(np.diff(np.vstack([loop, loop[:1]]), axis=0), axis=1))
    nb = max(5, int(perim / 2.0))
    top = loop[:, 1].max()
    cen = loop.mean(0)
    for k in range(nb):
        i = int((k + rng.uniform(-0.3, 0.3)) * len(loop) / nb) % len(loop)
        if walk[i] < 0.7:
            continue
        q = loop[i]
        outward = q - cen
        outward -= (outward @ n) * n
        outward /= max(np.linalg.norm(outward), 1e-6)
        hi_part = (q[1] - loop[:, 1].min()) / max(top - loop[:, 1].min(), 1e-3)
        s = rng.uniform(0.35, 0.7) * (1 + 0.5 * hi_part * min(1, abs(n[2]) + abs(n[0])))
        c = q + outward * (s * 0.8 + 0.2) + n * rng.uniform(-0.25, 0.1) * s
        ax = np.array([s * rng.uniform(1.0, 1.6), s * rng.uniform(0.6, 0.95), s * rng.uniform(0.8, 1.3)], np.float32)
        qq = (P - c.astype(np.float32)) / ax
        e = (np.linalg.norm(qq, axis=-1) - 1) * ax.min() - 0.14 * nz
        if n[1] < 0.94 and abs((c - E) @ lat) < halfw and c[1] < E[1] + 1.0:
            continue                                        # (not on the porch)
        ring = _smin(ring, e, 0.25)
    if n[1] < 0.94:
        # a slope: the ring lying along the steep ground made the way in a steep step (a capsule stood at it). Here
        # the frame is a rock porch instead: flush with the cave's floor at the mouth, then down and out at 22°,
        # buried below; its sides rounded
        ring = ring + (1 - wz) * 0.3
        o = (P - E) @ fhh
        l_ = np.abs((P - E) @ lat)
        top_y = E[1] - np.maximum(o, 0) * math.tan(math.radians(22)) + 0.02 * nz
        porch = np.maximum.reduce([P[..., 1] - top_y, (top_y - 1.2) - P[..., 1], l_ - halfw * (1 + 0.1 * nz),
                                   -o - 0.5, o - (skirt + 0.6)])
        ring = _smin(ring, porch, 0.3)
    lip = 0.12 + 0.08 * (nz * 0.5 + 0.5)                   # how far the frame reaches over the cave's own edge
    vv = void_fn(P)
    fr = np.maximum(ring, -(vv + lip))
    return fr, lo, vox


# ------------------------------------------------------------------ light spots
def light_spots(p):
    out = []
    for c in p["chambers"]:
        C = np.array(c["center"])
        out.append({"pos": [round(float(x), 3) for x in C + UP * c["height"] * 0.55], "kind": "chamber",
                    "range": round(c["radius"] * 1.6, 2)})
    for t in p["tunnels"]:
        pts = [np.array(q) for q in t["points"]]
        L, acc = 0.0, 6.0
        for i in range(len(pts) - 1):
            seg = np.linalg.norm(pts[i + 1] - pts[i])
            while acc < L + seg:
                s = (acc - L) / seg
                q = pts[i] + (pts[i + 1] - pts[i]) * s
                r = t["radius"][i] + (t["radius"][i + 1] - t["radius"][i]) * s
                out.append({"pos": [round(float(x), 3) for x in q + UP * r * 1.1], "kind": "tunnel",
                            "range": round(r * 3.5, 2)})
                acc += 11.0
            L += seg
    return out


def fields(p, work):
    """numpy part: cave + frame meshes, the outline, light spots -> work/<name>_mesh.npz + a dict for the sidecar"""
    from scipy import ndimage
    t0 = time.time()
    void, lo, vox = field(p)
    cv, cf = _mesh(void, lo, vox)

    def void_at(P):
        idx = ((P.reshape(-1, 3) - lo) / vox).T
        return ndimage.map_coordinates(void, idx, order=1, mode="nearest", cval=1e3).reshape(P.shape[:-1])

    loop, uv, plane, perim = outline(void, lo, vox, p)
    fr, flo, fvox = frame_field(void_at, loop, plane, p)
    fv, ff = _mesh(fr, flo, fvox)
    E, n, u, w = plane
    np.savez_compressed(work / f"{p['name']}_mesh.npz", cave_v=cv, cave_f=cf, frame_v=fv, frame_f=ff,
                        loop=loop.astype(np.float32), E=E, n=n)
    E_, out, n_, fh, r = _entrance(p)
    info = {"plane": {"point": [round(float(x), 4) for x in E], "normal": [round(float(x), 5) for x in n],
                      "u": [round(float(x), 5) for x in u], "w": [round(float(x), 5) for x in w]},
            "outline": [[round(float(x), 4) for x in q] for q in loop],
            "outline_2d": [[round(float(x), 4) for x in q] for q in uv],
            "perimeter": round(perim, 2), "facing": [round(float(x), 4) for x in fh],
            "inward": [round(float(-x), 4) for x in out],
            "grid": list(void.shape), "field_s": round(time.time() - t0, 1),
            "raw_tris": {"cave": int(len(cf)), "frame": int(len(ff))}}
    return info


# ------------------------------------------------------------------ the whole build
def floor_slopes(p):
    worst = 0.0
    for t in p["tunnels"]:
        for a, b in zip(t["points"], t["points"][1:]):
            a, b = np.array(a), np.array(b)
            h = math.hypot(*(b - a)[[0, 2]])
            worst = max(worst, math.degrees(math.atan2(abs(b[1] - a[1]), max(h, 1e-6))))
    return round(worst, 1)


def blender_cmd(cfg, args):
    import os
    script = [*["-b", "--factory-startup", "-P", str(ROOT / "blender_cave.py"), "--"], *args]
    if os.environ.get("SF3D_BLENDER_QUEUE") == "1":
        return [sys.executable, str(ROOT / "blender_queue.py"), "--", *script]
    return [cfg.get("blender_exe") or r"D:\Blender 5.2\blender.exe", *script]


def godot_cmd(cfg, args):
    import os
    exe = cfg.get("godot_exe") or r"D:/Godot_v4.7.2-stable_win64.exe/Godot_v4.7.2-stable_win64_console.exe"
    if os.environ.get("SF3D_GODOT_QUEUE") == "1":
        q = r"D:\My projects\game-project-godot\tools\run_queued.ps1"
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", q, "-Lane", "godot", "-Exe", exe, *args]
    return [exe, *args]


def build(plan, cfg, log=print, shots=True):
    """the whole cave: numpy field -> Blender (clip, decimate, chunks, UV, rock, scatter, collision, GLB) -> sidecar
    -> Godot scene + shots on a sample ground. Returns the sidecar dict."""
    p = normalize(plan)
    export = Path(cfg["export_dir"])
    out = export / "cave" / p["name"]
    work = Path(cfg["work_dir"]) / "cave" / p["name"]
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    mat = export / "materials" / p["material"]
    if not (mat / f"{p['material']}_albedo.png").exists():
        raise ValueError(_t("web.cave_no_material", p["material"]))
    log(_t("web.cave_log_field", len(p["tunnels"]), len(p["chambers"]), p["detail"]))
    info = fields(p, work)
    log(_t("web.cave_log_mesh", info["field_s"], info["raw_tris"]["cave"], info["raw_tris"]["frame"], info["perimeter"]))
    job = {"npz": str(work / f"{p['name']}_mesh.npz"), "out": str(out / f"{p['name']}.glb"), "mat_dir": str(mat),
           "mat": p["material"], "plan": p, "lights": light_spots(p), "preview": str(out / "preview.png"),
           "report": str(work / "blender_report.json")}
    (work / "job.json").write_text(json.dumps(job, indent=1), encoding="utf-8")
    log(_t("web.cave_log_blender"))
    r = subprocess.run(blender_cmd(cfg, [str(work / "job.json")]), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=1800, creationflags=NOFLAGS)
    rep = work / "blender_report.json"
    if not rep.exists() or not Path(job["out"]).exists():
        raise RuntimeError(_t("web.cave_blender_failed") + NL + (r.stdout + r.stderr)[-1500:])
    br = json.loads(rep.read_text(encoding="utf-8"))
    log(_t("web.cave_log_glb", br["tris"], br["chunks"], br["col_tris"], br["rocks"], br["stalactites"], br["stalagmites"]))
    d = br.get("dressing") or {}
    if d.get("moss") or d.get("mushrooms") or d.get("bones"):
        log(_t("web.cave_log_dress", d.get("moss", 0), d.get("mushrooms", 0), d.get("bones", 0), len(d.get("glow") or []),
               _t("web.cave_lair_yes") if d.get("lair") else _t("web.cave_lair_no")))
    side = {"format": "sf3d_cave/1", "name": p["name"], "glb": f"{p['name']}.glb", "plan": p,
            "entrance": {"kind": "sinkhole" if p["entrance"]["slope"] < 20 else "slope", **info["plane"],
                         "outline": br.get("outline") or info["outline"], "outline_2d": info["outline_2d"],
                         "perimeter": info["perimeter"], "facing": info["facing"], "inward": info["inward"],
                         "skirt": cover(p), "cut_depth": round(2.5 + cover(p), 2),
                         "cut_rule": "remove every ground (and collision) triangle whose projection along the plane "
                                     "normal overlaps the outline polygon and that lies within cut_depth of the plane; "
                                     "the frame covers the ragged edge up to «skirt» metres out"},
            "ground": p["ground"], "heightmap": heightmap_block(p, info), "dressing": br.get("dressing"),
            "lights": job["lights"], "aabb": br["aabb"], "chunks": br["chunk_names"], "tris": br["tris"],
            "col_tris": br["col_tris"], "max_floor_slope_deg": floor_slopes(p),
            "material": p["material"], "made": time.strftime("%Y-%m-%d %H:%M")}
    (out / f"{p['name']}.cave.json").write_text(json.dumps(side, indent=1, ensure_ascii=False), encoding="utf-8")
    mdst = out / "material"
    mdst.mkdir(exist_ok=True)
    for f in mat.glob(f"{p['material']}*"):
        if f.suffix in (".png", ".tres") and not f.name.endswith("_preview.png"):
            shutil.copy2(f, mdst / f.name)
    shutil.copy2(ROOT / "godot" / "cave_ground_cut.gd", out / "cave_ground_cut.gd")
    side["shots"] = []
    if shots:
        log(_t("web.cave_log_godot"))
        side["shots"], side["walk"] = godot_check(cfg, out, work, p["name"], log)
        (out / f"{p['name']}.cave.json").write_text(json.dumps(side, indent=1, ensure_ascii=False), encoding="utf-8")
    return side


# ------------------------------------------------------------------ Godot: scene, sample ground, shots, walk test
def _ground_heights(side, X, Z):
    """our sample ground's height (not the game's): slope - the ground plane by the mouth, a plateau over the cave, a
    meadow below (smooth clamps); sinkhole - flat forest floor. Gentle noise, none within 3 m of the mouth (the real
    ground there is near the plane)."""
    from scipy import ndimage
    e = side["entrance"]
    E, n = np.array(e["point"]), np.array(e["normal"])
    fh = np.array(e["facing"])
    hi = np.array(side["aabb"][1])
    rng = np.random.default_rng(5)
    k = max(2, int(round(6.0 / max(X[1, 0] - X[0, 0], 0.1))))
    nn = ndimage.zoom(rng.uniform(-1, 1, (X.shape[0] // k + 3, X.shape[1] // k + 3)), k, order=3)[:X.shape[0], :X.shape[1]]
    calm = np.clip((np.hypot(X - E[0], Z - E[2]) - 3.0) / 6.0, 0, 1)

    def smax(a, b, k):
        return (a + b + np.sqrt((a - b) ** 2 + k * k)) / 2

    def smin(a, b, k):
        return (a + b - np.sqrt((a - b) ** 2 + k * k)) / 2

    if n[1] > 0.94:
        return E[1] + nn * 0.35 * calm
    into = -((X - E[0]) * fh[0] + (Z - E[2]) * fh[2])
    plane_y = E[1] + into * math.tan(math.acos(min(1.0, float(n[1]))))
    return smin(smax(plane_y, E[1] - 0.3, 0.3), hi[1] + 3.5, 3.0) + nn * 0.4 * calm


def _grid(side, st):
    lo, hi = np.array(side["aabb"][0]), np.array(side["aabb"][1])
    cx, cz = (lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2
    R = max(hi[0] - lo[0], hi[2] - lo[2]) / 2 + 24
    xs = np.arange(cx - R, cx + R + st, st)
    zs = np.arange(cz - R, cz + R + st, st)
    return np.meshgrid(xs, zs, indexing="ij")


def _write_obj(path, X, Y, Z, keep=None):
    nx, nz = X.shape
    with open(path, "w", encoding="utf-8") as f:
        for i in range(nx):
            for j in range(nz):
                f.write(f"v {X[i, j]:.3f} {Y[i, j]:.3f} {Z[i, j]:.3f}" + NL)
        for i in range(nx - 1):
            for j in range(nz - 1):
                if keep is not None and not keep[i, j]:
                    continue
                a_, b_, c_, d_ = i * nz + j + 1, (i + 1) * nz + j + 1, (i + 1) * nz + j + 2, i * nz + j + 2
                f.write(f"f {a_} {d_} {c_}" + NL + f"f {a_} {c_} {b_}" + NL)
    return path


def sample_ground(side, path):
    """a mesh ground of our own round the mouth, ~0.6 m triangles, written as OBJ (y up); cut later in Godot by
    CaveGroundCut like the game's mesh ground"""
    X, Z = _grid(side, 0.6)
    return _write_obj(path, X, _ground_heights(side, X, Z), Z)


def sample_heightmap_ground(side, path):
    """a heightmap ground of our own (one height per grid point, the game's wilds step), treated as the game would
    treat it with the sidecar's «heightmap» block: heights inside «pad» levelled onto the ground plane and blended
    over «edge» outside it, then every grid CELL that overlaps «hole» removed (the ragged hole the frame must cover)"""
    from matplotlib.path import Path as MPath
    hm = side["heightmap"]
    st = float(hm["cell"])
    X, Z = _grid(side, st)
    Y = _ground_heights(side, X, Z)
    pts = np.stack([X.ravel(), Z.ravel()], 1)
    pad = MPath(np.array(hm["pad"]))
    inside = pad.contains_points(pts).reshape(X.shape)
    from scipy import ndimage
    dist = ndimage.distance_transform_edt(~inside) * st
    w = np.clip(1 - dist / float(hm["edge"]), 0, 1)
    w = w * w * (3 - 2 * w)
    E, n = np.array(hm["plane"]["point"]), np.array(hm["plane"]["normal"])
    plane_y = E[1] - (n[0] * (X - E[0]) + n[2] * (Z - E[2])) / n[1]
    Y = Y * (1 - w) + (plane_y - float(hm.get("pad_drop", 0.0))) * w
    hole = MPath(np.array(hm["hole"]))
    cells = np.zeros((X.shape[0] - 1, X.shape[1] - 1), bool)
    t = np.linspace(0, 1, 6)
    U, V = np.meshgrid(t, t, indexing="ij")
    for i in range(cells.shape[0]):
        x0 = X[i, 0]
        if x0 + st < min(q[0] for q in hm["hole"]) or x0 > max(q[0] for q in hm["hole"]):
            continue
        for j in range(cells.shape[1]):
            z0 = Z[0, j]
            sp = np.stack([(x0 + U * st).ravel(), (z0 + V * st).ravel()], 1)
            if hole.contains_points(sp).any():
                cells[i, j] = True
    hv = np.array(hm["hole"])
    for q in hv:                                  # a thin part of the hole between the sample points
        i, j = int((q[0] - X[0, 0]) // st), int((q[1] - Z[0, 0]) // st)
        if 0 <= i < cells.shape[0] and 0 <= j < cells.shape[1]:
            cells[i, j] = True
    _write_obj(path, X, Y, Z, keep=~cells)
    return int(cells.sum())


def heightmap_block(p, info):
    """what a HEIGHTMAP ground (the game's wilds: one height per 2.5 m cell, ADR-0003) needs, in the form of
    home_wilds.json's cut.polygon / cut.yards[].polygon ([[x, z], ...] metres in the cave's own axes: move them by
    the cave's placement first):
      hole  - the opening seen from above, with the ground height at each point («hole_y»): cells overlapping it go;
      pad   - the frame's reach seen from above: heights inside are set «pad_drop» under the ground plane, blended back
              over «edge» metres outside (like a yard's levelled pad), so the frame lies on the ground and covers the
              ragged hole (it reaches «cover» metres past the opening, more than one cell);
      ok    - false on a cliff steeper than 60° (a heightmap cannot hold it: set such a mouth into a mesh rock face)."""
    E = np.array(info["plane"]["point"])
    n = np.array(info["plane"]["normal"])
    u, w = np.array(info["plane"]["u"]), np.array(info["plane"]["w"])
    loop = np.array(info["outline"])
    c = cover(p)
    cen = loop.mean(0)
    od = loop - cen
    od -= np.outer(od @ n, n)
    od /= np.maximum(np.linalg.norm(od, axis=1, keepdims=True), 1e-6)
    stretch = np.minimum(1.0 / np.sqrt((od @ u) ** 2 + ((od @ w) * float(n[1])) ** 2 + 1e-9), 2.2)
    pad3 = loop + od * (stretch * c * 0.92)[:, None]

    def thin(pts, step=0.75):
        out = [pts[0]]
        for q in pts[1:]:
            if np.linalg.norm(q - out[-1]) >= step:
                out.append(q)
        return np.array(out)
    hole = thin(loop)
    pad = thin(pad3, 1.0)
    r2 = lambda a: [[round(float(q[0]), 3), round(float(q[2]), 3)] for q in a]  # noqa: E731
    return {"cell": float(p["cell"]), "edge": float(p["cell"]), "cover": round(c, 2), "pad_drop": 0.15,
            "ok": bool(p["entrance"]["slope"] <= 60),
            "hole": r2(hole), "hole_y": [round(float(q[1]), 3) for q in hole],
            "pad": r2(pad), "plane": {"point": info["plane"]["point"], "normal": info["plane"]["normal"]},
            "format": "like home_wilds.json cut.polygon / cut.yards[].polygon: [[x, z], ...] metres (the cave's own "
                      "axes); hole_y = the ground height at each hole point; plane height y = point.y - (n.x (x - "
                      "point.x) + n.z (z - point.z)) / n.y; the pad goes pad_drop metres under the plane (the frame "
                      "then shows as a rock rim, not a flat plate fighting with the ground)"}


def godot_check(cfg, out, work, name, log):
    side = json.loads((out / f"{name}.cave.json").read_text(encoding="utf-8"))
    proj = work / "godot"
    cave_dir = proj / "caves" / name
    if cave_dir.exists():
        shutil.rmtree(cave_dir)
    cave_dir.mkdir(parents=True)
    (proj / "project.godot").write_text('config_version=5\n\n[application]\nconfig/name="sf3d_cave_check"\n\n'
                                        '[rendering]\nlights_and_shadows/directional_shadow/size=8192\n',
                                        encoding="utf-8")
    for f in out.iterdir():
        if f.is_file() and f.suffix in (".glb", ".json"):
            shutil.copy2(f, cave_dir / f.name)
    shutil.copytree(out / "material", cave_dir / "material")
    if side.get("ground") == "heightmap":
        cut_cells = sample_heightmap_ground(side, cave_dir / "sample_ground.obj")
        log(_t("web.cave_log_hm_cells", cut_cells, side["heightmap"]["cell"], side["heightmap"]["cover"]))
    else:
        sample_ground(side, cave_dir / "sample_ground.obj")
    for s in ("cave_build.gd", "cave_ground_cut.gd", "cave_check.gd", "cave_walker.gd"):
        shutil.copy2(ROOT / "godot" / s, proj / s)
    shots = out / "shots"
    shots.mkdir(exist_ok=True)
    gd = godot_cmd(cfg, ["--headless", "--path", str(proj), "--import"])
    subprocess.run(gd, capture_output=True, timeout=900, creationflags=NOFLAGS)
    r = subprocess.run(godot_cmd(cfg, ["--headless", "--path", str(proj), "--script", "res://cave_build.gd", "++",
                                       name]), capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=900, creationflags=NOFLAGS)
    if not (cave_dir / f"{name}.tscn").exists():
        raise RuntimeError(_t("web.cave_godot_failed") + NL + (r.stdout + r.stderr)[-1500:])
    shutil.copy2(cave_dir / f"{name}.tscn", out / f"{name}.tscn")
    if (out / "meshes").exists():
        shutil.rmtree(out / "meshes")
    shutil.copytree(cave_dir / "meshes", out / "meshes", ignore=shutil.ignore_patterns("*.import", "*.uid"))
    r = subprocess.run(godot_cmd(cfg, ["--path", str(proj), "--script",
                                       "res://cave_check.gd", "++", name, str(shots)]),
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
                       creationflags=NOFLAGS)
    walk = next((json.loads(x[5:]) for x in r.stdout.splitlines() if x.startswith("WALK ")), None)
    if walk:
        log(_t("web.cave_log_walk_ok" if walk.get("inside") and not walk.get("fell") else "web.cave_log_walk_bad",
               round(walk.get("dist", 0), 1), walk.get("ground_cut", 0)))
    got = sorted(str(x) for x in shots.glob("*.png"))
    if not got:
        log(_t("web.cave_log_noshots") + NL + (r.stdout + r.stderr)[-800:])
    return got, walk


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("plan", help="plan JSON or a sample name: " + ", ".join(SAMPLES))
    ap.add_argument("--export", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--materials", help="materials folder (default <export>/materials)")
    ap.add_argument("--no-shots", action="store_true")
    a = ap.parse_args()
    plan = SAMPLES[a.plan] if a.plan in SAMPLES else json.loads(Path(a.plan).read_text(encoding="utf-8"))
    sys.path.insert(0, str(ROOT))
    import sf3d_tool as T
    cfg = dict(T.load_config(), export_dir=a.export, work_dir=a.work)
    if a.materials and not (Path(a.export) / "materials").exists():
        shutil.copytree(a.materials, Path(a.export) / "materials")
    build(plan, cfg, shots=not a.no_shots)
