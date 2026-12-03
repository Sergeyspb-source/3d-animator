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
                 ("skirt", 1.3), ("chunk", 16.0), ("scatter", 1.0), ("tris", 0), ("ground", "mesh"), ("cell", 2.5),
                 ("masonry", "dungeon_block"), ("wood", "dungeon_wood")):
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
    # floors of an underground town: carved halls, spiral ramps and shafts between the levels
    p["halls"] = [{"center": list(map(float, h["center"])), "size": [max(3.0, float(x)) for x in (h.get("size") or [12, 8])][:2],
                   "height": max(2.6, float(h.get("height", 5))), "yaw": float(h.get("yaw", 0)),
                   "shape": "round" if h.get("shape") == "round" else "box", "columns": max(0.0, float(h.get("columns", 4))),
                   "col_r": float(h.get("col_r", 0.45)),
                   "furnish": {"portals": False, "fronts": 0.0, "houses": 0, "gallery": False, "chasm": False, "chasm_depth": 4.0,
                               **(h.get("furnish") or {})}} for h in p.get("halls") or []]
    for h in p["halls"]:
        if h["shape"] == "round":
            h["size"] = [h["size"][0], h["size"][0]]
    p["ramps"] = [{"center": list(map(float, r["center"])), "bottom": float(r["bottom"]), "radius": max(1.0, float(r.get("radius", 1.6))),
                   "R": float(r.get("R", 0) or 0), "angle": float(r.get("angle", 0)), "dir": -1 if r.get("dir", 1) < 0 else 1}
                  for r in p.get("ramps") or [] if float(r["center"][1]) - float(r["bottom"]) > 0.5]
    p["shafts"] = [{"x": float(h["x"]), "z": float(h["z"]), "top": float(h["top"]), "bottom": float(h["bottom"]),
                    "radius": max(0.6, float(h.get("radius", 1.2)))} for h in p.get("shafts") or [] if float(h["top"]) > float(h["bottom"])]
    lv = p.get("levels") or []
    p["levels"] = sorted([{"name": str(x.get("name", "")), "y": float(x["y"])} for x in lv], key=lambda x: -x["y"]) or \
        [{"name": "0", "y": float((p.get("entrance") or {}).get("point", [0, 0, 0])[1])}]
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
        for h in p["halls"]:
            h["center"] = list(o + (np.array(h["center"]) - o) * s)
            h["size"] = [x * s for x in h["size"]]
            h["height"] *= s
        for r in p["ramps"]:
            r["center"] = list(o + (np.array(r["center"]) - o) * s)
            r["bottom"] = o[1] + (r["bottom"] - o[1]) * s
            r["radius"] *= s
        for h in p["shafts"]:
            h["x"], h["z"] = o[0] + (h["x"] - o[0]) * s, o[2] + (h["z"] - o[2]) * s
            h["top"], h["bottom"] = o[1] + (h["top"] - o[1]) * s, o[1] + (h["bottom"] - o[1]) * s
        for x in p["levels"]:
            x["y"] = o[1] + (x["y"] - o[1]) * s
        p["size"] = 1.0                   # (scaled once: a plan read back from its sidecar is not scaled again)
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
def _hash(ix, iy, iz, seed):
    h = (ix * 374761393 + iy * 668265263 + iz * 1274126177 + seed * 2147483647) & 0xFFFFFFFF
    h = ((h ^ (h >> 13)) * 1103515245) & 0xFFFFFFFF
    return ((h ^ (h >> 16)) & 0xFFFF).astype(np.float32) / 32767.5 - 1.0


def wnoise(P, seed, cells=((7.0, 0.55), (3.2, 0.3), (1.4, 0.15), (0.6, 0.07))):
    """fBm value noise at world points (N, 3), about -1..1: the same value at the same place whatever grid or piece
    asks for it (a big plan is meshed in pieces that must meet)"""
    out = np.zeros(len(P), np.float32)
    for k, (cell, w) in enumerate(cells):
        X = P / cell
        i = np.floor(X).astype(np.int64)
        f = (X - i).astype(np.float32)
        u = f * f * (3 - 2 * f)
        acc = np.zeros(len(P), np.float32)
        for dx in (0, 1):
            for dy in (0, 1):
                for dz in (0, 1):
                    wgt = (u[:, 0] if dx else 1 - u[:, 0]) * (u[:, 1] if dy else 1 - u[:, 1]) * (u[:, 2] if dz else 1 - u[:, 2])
                    acc += wgt * _hash(i[:, 0] + dx, i[:, 1] + dy, i[:, 2] + dz, seed + 101 * k)
        out += w * acc
    return out / sum(w for _, w in cells) * 2.0


def _smin(a, b, k):
    h = np.clip(0.5 + 0.5 * (b - a) / k, 0, 1)
    return b + (a - b) * h - k * h * (1 - h)


def _seg(P, a, b):
    ab = b - a
    t = np.clip(((P - a) @ ab) / max(ab @ ab, 1e-9), 0, 1)
    d = np.linalg.norm(P - (a + t[..., None] * ab), axis=-1)
    return d, t


def ramp_points(r):
    """a spiral ramp as a tunnel: floor points every 30° from the top (r["center"] = [x, top floor, z]) down to
    r["bottom"]; the helix radius is grown until the turn above leaves rock over the passage (pitch >= its height +
    0.9 m) at a 22° floor. Returns (points, radius per point, helix radius)."""
    cx, top, cz = map(float, r["center"])
    bottom = float(r["bottom"])
    pr = float(r.get("radius", 1.6))
    pitch_need = 1.55 * pr + 0.9
    R = max(float(r.get("R", 0) or 0), pr + 1.3, pitch_need / (math.tau * math.tan(math.radians(22))))
    pitch = math.tau * R * math.tan(math.radians(22))
    drop = max(top - bottom, 0.5)
    th_max = math.tau * drop / pitch
    n = max(3, int(math.ceil(th_max / math.radians(30))) + 1)
    a0 = math.radians(float(r.get("angle", 0)))
    sgn = -1.0 if r.get("dir", 1) < 0 else 1.0
    pts = []
    for i in range(n):
        th = th_max * i / (n - 1)
        a = a0 + sgn * th
        pts.append([cx + R * math.cos(a), top - drop * i / (n - 1), cz + R * math.sin(a)])
    return pts, [pr] * n, R


def routes(p):
    """every passage a body walks: the tunnels and the ramps unrolled into tunnels"""
    out = [{"points": t["points"], "radius": t["radius"]} for t in p["tunnels"]]
    for r in p.get("ramps") or []:
        pts, rad, _ = ramp_points(r)
        out.append({"points": pts, "radius": rad, "ramp": True})
    return out


def _hall_frame(h):
    a = math.radians(float(h.get("yaw", 0)))
    return np.array(h["center"], float), math.cos(a), math.sin(a)


def hall_columns(h, p):
    """column centres of a carved hall (world x, z): a colonnade along the long walls (box) or a ring (round), none
    within reach of a passage's axis (a way in stays open)"""
    sp = float(h.get("columns", 0) or 0)
    if sp <= 0:
        return []
    C, ca, sa = _hall_frame(h)
    out = []
    if h.get("shape") == "round":
        R = float(h["size"][0]) / 2
        rr = R * 0.72
        n = max(4, int(math.tau * rr / sp))
        loc = [(rr * math.cos(k * math.tau / n), rr * math.sin(k * math.tau / n)) for k in range(n)]
    else:
        w, d = float(h["size"][0]), float(h["size"][1])
        long_x = w >= d
        L, S = (w, d) if long_x else (d, w)
        off = S / 2 - min(2.5, S / 4)
        n = max(1, int((L - 2 * min(2.5, S / 4)) / sp) + 1)
        xs = [(-(n - 1) / 2 + k) * sp for k in range(n)]
        loc = [((x, sgn * off) if long_x else (sgn * off, x)) for x in xs for sgn in (-1, 1)]
    es = hall_entries(h, p)
    ways = [(np.array([a_["pos"][0], a_["pos"][2]]), np.array([b_["pos"][0], b_["pos"][2]]), max(a_["r"], b_["r"]))
            for i, a_ in enumerate(es) for b_ in es[i + 1:]]
    for lx, lz in loc:
        wx, wz = C[0] + lx * ca - lz * sa, C[2] + lx * sa + lz * ca
        # (none in front of a way in, none on the straight way between two: a street ending at the wall met a column)
        ok = all(math.hypot(wx - e["pos"][0], wz - e["pos"][2]) > e["r"] + 2.2 for e in es)
        for a2, b2, r2 in ways:
            if ok and _seg(np.array([[wx, wz]]), a2, b2)[0][0] < r2 + 0.9:
                ok = False
        for t in routes(p):
            for q0, q1, r0 in zip(t["points"], t["points"][1:], t["radius"]):
                a2, b2 = np.array([q0[0], q0[2]]), np.array([q1[0], q1[2]])
                if abs(q0[1] - C[1]) > 3 and abs(q1[1] - C[1]) > 3:
                    continue
                dd, _ = _seg(np.array([[wx, wz]]), a2, b2)
                if dd[0] < r0 + 1.0:
                    ok = False
        if ok:
            out.append((wx, wz))
    return out


# ------------------------------------------------------------------ furnishing the carved halls
def hall_local(h, x, z):
    C, ca, sa = _hall_frame(h)
    dx, dz = np.asarray(x) - C[0], np.asarray(z) - C[2]
    return dx * ca + dz * sa, -dx * sa + dz * ca


def hall_world(h, lx, lz):
    C, ca, sa = _hall_frame(h)
    return C[0] + lx * ca - lz * sa, C[2] + lx * sa + lz * ca


def _in_hall(h, x, z, y=None, grow=0.0):
    lx, lz = hall_local(h, x, z)
    if h["shape"] == "round":
        ok = np.hypot(lx, lz) < h["size"][0] / 2 + grow
    else:
        ok = (np.abs(lx) < h["size"][0] / 2 + grow) & (np.abs(lz) < h["size"][1] / 2 + grow)
    if y is not None:
        ok = ok & (np.abs(np.asarray(y) - h["center"][1]) < 1.6)
    return ok


def hall_entries(h, p):
    """where passages come into the hall: the crossing of each route with its wall, the passage's radius there and
    the wall's inward normal (world x, z)"""
    out = []
    for t in routes(p):
        pts = [np.array(q, float) for q in t["points"]]
        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            ia, ib = bool(_in_hall(h, a[0], a[2], a[1])), bool(_in_hall(h, b[0], b[2], b[1]))
            if ia == ib:
                continue
            lo_, hi_ = (a, b) if not ia else (b, a)              # lo_ outside, hi_ inside
            for _ in range(24):
                m = (lo_ + hi_) / 2
                if _in_hall(h, m[0], m[2], m[1]):
                    hi_ = m
                else:
                    lo_ = m
            q = (lo_ + hi_) / 2
            lx, lz = hall_local(h, q[0], q[2])
            if h["shape"] == "round":
                nl = -np.array([lx, lz]) / max(np.hypot(lx, lz), 1e-6)
            elif abs(lx) / (h["size"][0] / 2) > abs(lz) / (h["size"][1] / 2):
                nl = np.array([-np.sign(lx), 0.0])
            else:
                nl = np.array([0.0, -np.sign(lz)])
            C, ca, sa = _hall_frame(h)
            nw = np.array([nl[0] * ca - nl[1] * sa, nl[0] * sa + nl[1] * ca])
            r = float(t["radius"][min(i + (0 if ia else 1), len(t["radius"]) - 1)])
            out.append({"pos": [float(q[0]), float(h["center"][1]), float(q[2])], "r": r, "n": [float(nw[0]), float(nw[1])],
                        "local": [float(lx), float(lz)]})
    # (two crossings closer than a passage's width are one way in)
    uniq = []
    for e in out:
        if all(math.hypot(e["pos"][0] - u["pos"][0], e["pos"][2] - u["pos"][2]) > max(e["r"], u["r"]) * 1.5 for u in uniq):
            uniq.append(e)
    return uniq


def chasm_of(h, p, entries=None):
    """a chasm across the hall between its two farthest ways in, a stone bridge over it along the line between them:
    (A, B, mid, u, v, pit width, bridge width, depth) or None"""
    if not h["furnish"].get("chasm"):
        return None
    es = entries if entries is not None else hall_entries(h, p)
    if len(es) < 2:
        return None
    A, B = max(((a, b) for i, a in enumerate(es) for b in es[i + 1:]),
               key=lambda ab: math.hypot(ab[0]["pos"][0] - ab[1]["pos"][0], ab[0]["pos"][2] - ab[1]["pos"][2]))
    a, b = np.array([A["pos"][0], A["pos"][2]]), np.array([B["pos"][0], B["pos"][2]])
    L = float(np.linalg.norm(b - a))
    if L < 8:
        return None
    u = (b - a) / L
    v = np.array([-u[1], u[0]])
    return {"A": a, "B": b, "mid": (a + b) / 2, "u": u, "v": v, "pw": float(min(max(L * 0.3, 2.5), 6.0)), "bw": 2.4,
            "depth": float(h["furnish"].get("chasm_depth", 4.0)), "floor": float(h["center"][1])}


def free_lines(p):
    """the ways across every hall (entry to entry; over a chasm, each side to the bridge's end and the bridge itself):
    kept free of rocks and stalagmites like the passages' own axes"""
    out = []
    for h in p.get("halls") or []:
        es = hall_entries(h, p)
        ch = chasm_of(h, p, es)
        y = float(h["center"][1])
        if ch is None:
            out += [[e["pos"], f["pos"]] for i, e in enumerate(es) for f in es[i + 1:]]
            continue
        ends = [ch["mid"] - ch["u"] * (ch["pw"] / 2 + 0.6), ch["mid"] + ch["u"] * (ch["pw"] / 2 + 0.6)]
        ends3 = [[float(q[0]), y, float(q[1])] for q in ends]
        out.append(ends3)
        for e in es:
            side = (np.array([e["pos"][0], e["pos"][2]]) - ch["mid"]) @ ch["u"]
            out.append([e["pos"], ends3[1 if side > 0 else 0]])
    return out


def furnish_layout(p):
    """what stands in the carved halls, in Godot axes: stone portals with an open wooden door where passages come in,
    house fronts along the walls (a door, lit windows), houses standing free in big halls, a gallery with stairs in
    tall halls, railings along a chasm's bridge. Everything kept off the ways between the entries, the columns and
    the chasm."""
    rng = np.random.default_rng(int(p["seed"]) + 404)
    items, houses = [], []
    for hi, h in enumerate(p.get("halls") or []):
        F = h.get("furnish") or {}
        if not any([F.get("portals"), F.get("fronts"), F.get("houses"), F.get("gallery"), F.get("chasm")]):
            continue
        es = hall_entries(h, p)
        ch = chasm_of(h, p, es)
        cols = hall_columns(h, p)
        C, ca, sa = _hall_frame(h)
        fy = float(h["center"][1])
        H = float(h["height"])
        lines = [(np.array([a["pos"][0], a["pos"][2]]), np.array([b["pos"][0], b["pos"][2]])) for i, a in enumerate(es) for b in es[i + 1:]]

        def clear_of_ways(x, z, need):
            for a2, b2 in lines:
                d, _ = _seg(np.array([[x, z]]), a2, b2)
                if d[0] < need:
                    return False
            for e in es:
                if math.hypot(x - e["pos"][0], z - e["pos"][2]) < need + e["r"]:
                    return False
            if ch is not None:
                w = np.array([x, z]) - ch["mid"]
                if abs(w @ ch["u"]) < ch["pw"] / 2 + need * 0.6:
                    return False
            return True

        if F.get("portals"):
            for e in es:
                items.append({"kind": "portal", "pos": e["pos"], "n": e["n"], "r": e["r"], "door": bool(rng.uniform() < 0.7)})
        # the walls: (start, end) in local coordinates, the inward normal; a round hall's wall as 12 chords
        walls = []
        if h["shape"] == "round":
            R = h["size"][0] / 2
            k = 12
            for i in range(k):
                a0, a1 = i * math.tau / k, (i + 1) * math.tau / k
                walls.append(((R * math.cos(a0), R * math.sin(a0)), (R * math.cos(a1), R * math.sin(a1))))
        else:
            w2, d2 = h["size"][0] / 2, h["size"][1] / 2
            walls = [((-w2, -d2), (w2, -d2)), ((w2, d2), (-w2, d2)), ((w2, -d2), (w2, d2)), ((-w2, d2), (-w2, -d2))]
        gallery_wall = None
        if F.get("gallery") and h["shape"] != "round" and H >= 7.0:
            long_ = sorted(range(4), key=lambda i: -math.dist(*walls[i]))[:2]
            def busy(i):
                (x0, z0), (x1, z1) = walls[i]
                return sum(1 for e in es if abs((e["local"][0] - x0) * (z1 - z0) - (e["local"][1] - z0) * (x1 - x0)) / max(math.dist(*walls[i]), 1e-6) < 1.0)
            gallery_wall = min(long_, key=busy)
        for wi, ((x0, z0), (x1, z1)) in enumerate(walls):
            L = math.hypot(x1 - x0, z1 - z0)
            tl = np.array([x1 - x0, z1 - z0]) / L
            nl = np.array([-tl[1], tl[0]])
            mid_l = np.array([(x0 + x1) / 2, (z0 + z1) / 2])
            if nl @ (-mid_l) < 0:
                nl = -nl                                         # (inward)
            tw = np.array([tl[0] * ca - tl[1] * sa, tl[0] * sa + tl[1] * ca])
            nw = np.array([nl[0] * ca - nl[1] * sa, nl[0] * sa + nl[1] * ca])
            taken = []
            if wi == gallery_wall:
                # a gallery 3.6 m up along this wall, stairs down at the end with no way in under them
                rise = 3.6
                run = rise / math.tan(math.radians(34))
                for end in (1, -1):
                    s_lo, s_hi = (L / 2 - 1.0 - run, L / 2 - 1.0) if end > 0 else (-L / 2 + 1.0, -L / 2 + 1.0 + run)
                    ok = True
                    for e in es:
                        sl = (np.array(e["local"]) - mid_l) @ tl
                        dn = (np.array(e["local"]) - mid_l) @ nl
                        if dn < 3.0 and s_lo - e["r"] - 1.0 < sl < s_hi + e["r"] + 1.0:
                            ok = False
                    if ok:
                        break
                if ok and L > run + 8:
                    d_lo, d_hi = (-L / 2 + 1.0, s_lo) if end > 0 else (s_hi, L / 2 - 1.0)
                    def wpt(sl, dn, y):
                        lx, lz = mid_l + tl * sl + nl * dn
                        x, z = hall_world(h, lx, lz)
                        return [float(x), float(y), float(z)]
                    items.append({"kind": "gallery", "a": wpt(d_lo, 1.1, fy + rise), "b": wpt(d_hi, 1.1, fy + rise),
                                  "t": [float(tw[0]), float(tw[1])], "n": [float(nw[0]), float(nw[1])], "depth": 2.2})
                    top, bot = (s_lo, s_hi) if end > 0 else (s_hi, s_lo)
                    items.append({"kind": "stairs", "top": wpt(top, 0.9, fy + rise), "bottom": wpt(bot, 0.9, fy),
                                  "n": [float(nw[0]), float(nw[1])], "width": 1.6})
                    taken.append((min(d_lo, d_hi) - 0.5, max(d_lo, d_hi) + 0.5))
                    taken.append((min(s_lo, s_hi) - 0.5, max(s_lo, s_hi) + 0.5))
            dens = float(F.get("fronts") or 0)
            if dens > 0:
                for sl in np.arange(-L / 2 + 2.2, L / 2 - 2.0, 4.6):
                    if any(a_ <= sl <= b_ for a_, b_ in taken) or rng.uniform() > 0.5 * dens:
                        continue
                    lx, lz = mid_l + tl * sl
                    x, z = hall_world(h, lx, lz)
                    if not all(math.hypot(x - e["pos"][0], z - e["pos"][2]) > e["r"] + 2.4 for e in es):
                        continue
                    if ch is not None and abs((np.array([x, z]) - ch["mid"]) @ ch["u"]) < ch["pw"] / 2 + 1.8:
                        continue
                    fh = min(H - 0.6, 3.9)
                    items.append({"kind": "front", "pos": [float(x), fy, float(z)], "t": [float(tw[0]), float(tw[1])],
                                  "n": [float(nw[0]), float(nw[1])], "w": 3.4, "h": fh, "windows": int(rng.integers(1, 3)),
                                  "lit": bool(rng.uniform() < 0.6)})
                    door = np.array([x, z]) + nw * 0.4
                    houses.append({"door": [round(float(door[0]), 3), fy, round(float(door[1]), 3)], "facing": [round(float(nw[0]), 3), 0.0, round(float(nw[1]), 3)], "kind": "front"})
        for k in range(int(F.get("houses") or 0)):
            ext = (min(h["size"]) / 2) if h["shape"] != "round" else h["size"][0] / 2 * 0.7
            if ext < 7:
                break
            for attempt in range(80):
                lx, lz = rng.uniform(-h["size"][0] / 2 + 3.5, h["size"][0] / 2 - 3.5), rng.uniform(-h["size"][1] / 2 + 3.5, h["size"][1] / 2 - 3.5)
                if h["shape"] == "round" and math.hypot(lx, lz) > h["size"][0] / 2 - 4:
                    continue
                x, z = hall_world(h, lx, lz)
                if not clear_of_ways(x, z, 3.4):
                    continue
                if any(math.hypot(x - cx, z - cz) < 3.6 for cx, cz in cols):
                    continue
                if any(it["kind"] == "house" and math.hypot(x - it["pos"][0], z - it["pos"][2]) < 6.5 for it in items):
                    continue
                to_c = np.array([C[0] - x, C[2] - z])
                to_c = to_c / max(np.linalg.norm(to_c), 1e-6) if np.linalg.norm(to_c) > 0.5 else np.array([0.0, 1.0])
                yaw = math.degrees(math.atan2(to_c[0], to_c[1]))
                items.append({"kind": "house", "pos": [float(x), fy, float(z)], "yaw": round(yaw, 1), "w": 3.6, "d": 4.4,
                              "h": min(H - 1.2, 3.4), "lit": bool(rng.uniform() < 0.7)})
                door = np.array([x, z]) + to_c * 2.6
                houses.append({"door": [round(float(door[0]), 3), fy, round(float(door[1]), 3)], "facing": [round(float(to_c[0]), 3), 0.0, round(float(to_c[1]), 3)], "kind": "house"})
                break
        if ch is not None:
            a = ch["mid"] - ch["u"] * (ch["pw"] / 2 + 0.6)
            b = ch["mid"] + ch["u"] * (ch["pw"] / 2 + 0.6)
            items.append({"kind": "bridge", "a": [float(a[0]), fy, float(a[1])], "b": [float(b[0]), fy, float(b[1])],
                          "v": [float(ch["v"][0]), float(ch["v"][1])], "bw": ch["bw"]})
    return items, houses



def primitives(p):
    """everything the void is made of, each with its box (lo, hi) for picking the pieces it touches:
    capsule segments, chamber blobs, carved halls (+ their columns), shafts; the piece past the mouth included"""
    prims = []
    for t in routes(p):
        pts, rs = t["points"], t["radius"]
        for i in range(len(pts) - 1):
            a, b = np.array(pts[i]), np.array(pts[i + 1])
            A, B = a + UP * 0.55 * rs[i], b + UP * 0.55 * rs[i + 1]
            r = max(rs[i], rs[i + 1]) * 1.4 + 0.6
            prims.append(("seg", (A, B, rs[i], rs[i + 1], a[1], b[1]), np.minimum(A, B) - r, np.maximum(A, B) + r))
    E, out, n, fh, r = _entrance(p)
    ext = E + out * (3.0 * r + 1.0)
    A, B = E + UP * 0.55 * r, ext + UP * 0.55 * r
    prims.append(("seg", (A, B, r * 1.05, r * 1.15, E[1], ext[1]), np.minimum(A, B) - 2.5 * r, np.maximum(A, B) + 2.5 * r))
    rng = np.random.default_rng(p["seed"] + 11)
    for c in p["chambers"]:
        C = np.array(c["center"])
        R, H = c["radius"], c["height"]
        parts = [(C + UP * 0.4 * H, np.array([R, 0.62 * H, R]), C[1])]
        for k in range(3):        # lumps: a chamber is never one smooth egg
            a_ = rng.uniform(0, math.tau)
            off = np.array([math.cos(a_), 0, math.sin(a_)]) * R * rng.uniform(0.45, 0.7)
            sz = R * rng.uniform(0.4, 0.6)
            parts.append((C + off + UP * 0.4 * H, np.array([sz, 0.5 * H * rng.uniform(0.8, 1.05), sz * rng.uniform(0.8, 1.2)]),
                          C[1] + rng.uniform(-0.15, 0.1)))
        for cc, sz, fl in parts:
            prims.append(("blob", (cc, sz, fl), cc - sz * 1.4 - 1, cc + sz * 1.4 + 1))
    for h in p.get("halls") or []:
        C, ca, sa = _hall_frame(h)
        ext_ = float(max(h["size"])) * 0.75 + 2
        hh = float(h["height"])
        prims.append(("hall", h, C - np.array([ext_, 1.5, ext_]), C + np.array([ext_, hh + 1.5, ext_])))
    for sh in p.get("shafts") or []:
        x, z = float(sh["x"]), float(sh["z"])
        rr = float(sh.get("radius", 1.2))
        prims.append(("shaft", sh, np.array([x - rr - 1, float(sh["bottom"]) - 1, z - rr - 1]),
                      np.array([x + rr + 1, float(sh["top"]) + 2.5, z + rr + 1])))
    for h in p.get("halls") or []:
        ch = chasm_of(h, p)
        if ch is not None:
            C = np.array(h["center"], float)
            ext_ = float(max(h["size"])) * 0.75 + 2
            prims.append(("chasm", (h, ch), C - np.array([ext_, ch["depth"] + 1.5, ext_]), C + np.array([ext_, 1.5, ext_])))
        cols = hall_columns(h, p)
        if cols:
            C = np.array(h["center"], float)
            ext_ = float(max(h["size"])) * 0.75 + 2
            prims.append(("cols", (h, cols), C - np.array([ext_, 1.0, ext_]), C + np.array([ext_, float(h["height"]) + 1, ext_])))
    return prims


def eval_void(p, P, prims):
    """the void's signed distance at world points P (N, 3), negative inside: tunnels and chambers smoothly joined,
    floors flat, walls roughened by world noise and rock beds; halls with straight walls and a flat ceiling; columns
    left standing; shafts cut down through the floors"""
    P = P.astype(np.float32)
    lo, hi = P.min(0), P.max(0)
    use = [q for q in prims if np.all(q[2] <= hi) and np.all(q[3] >= lo)]
    void = np.full(len(P), 1e3, np.float32)
    if not use:
        return void
    Y = P[:, 1]
    rough = float(p["roughness"])
    nz = wnoise(P, int(p["seed"]))
    nf = wnoise(P, int(p["seed"]) + 5, cells=((2.0, 0.6), (0.7, 0.4)))
    ledges = np.abs(np.sin((Y + 0.6 * nz) * (math.tau / 0.9))) * 2 - 1
    for kind, d, *_ in use:
        if kind in ("cols", "chasm"):
            continue
        if kind == "seg":
            a, b, ra, rb, fa, fb = d
            dist, t = _seg(P, a.astype(np.float32), b.astype(np.float32))
            r = ra + (rb - ra) * t
            cap = dist - r * (1 + 0.3 * rough * nz) - 0.22 * rough * nf - 0.12 * rough * ledges
            flo = (fa + (fb - fa) * t) + 0.06 * rough * nf - Y
            void = _smin(void, np.maximum(cap, flo), 1.2)
        elif kind == "blob":
            c, sz, fl = d
            q = (P - c) / sz
            e = (np.linalg.norm(q, axis=-1) - 1) * sz.min()
            e = e - sz.min() * 0.22 * rough * nz - 0.22 * rough * nf - 0.12 * rough * ledges
            void = _smin(void, np.maximum(e, fl + 0.06 * rough * nf - Y), 1.8)
        elif kind == "hall":
            h = d
            C, ca, sa = _hall_frame(h)
            dx, dz = P[:, 0] - C[0], P[:, 2] - C[2]
            lx, lz = dx * ca + dz * sa, -dx * sa + dz * ca
            H = float(h["height"])
            qy = np.abs(Y - (C[1] + H / 2 - 0.25)) - (H / 2 + 0.25)
            if h.get("shape") == "round":
                qx = np.hypot(lx, lz) - float(h["size"][0]) / 2
                q = np.stack([qx, qy], 1)
            else:
                q = np.stack([np.abs(lx) - float(h["size"][0]) / 2, qy, np.abs(lz) - float(h["size"][1]) / 2], 1)
            rr = 0.5
            q = q + rr
            e = np.linalg.norm(np.maximum(q, 0), axis=1) + np.minimum(q.max(1), 0) - rr
            e = e - 0.05 * rough * nf - 0.03 * rough * ledges          # carved: straight, only worn a little
            void = _smin(void, np.maximum(e, C[1] + 0.03 * rough * nf - Y), 0.5)
        elif kind == "shaft":
            sh = d
            e = np.hypot(P[:, 0] - float(sh["x"]), P[:, 2] - float(sh["z"])) - float(sh.get("radius", 1.2)) - 0.1 * rough * nf
            e = np.maximum.reduce([e, float(sh["bottom"]) - Y, Y - (float(sh["top"]) + 0.6)])
            void = np.minimum(void, e)
    for kind, d, *_ in use:                 # a chasm across a hall: the pit dug, a stone bridge's deck left over it
        if kind != "chasm":
            continue
        h, ch = d
        fy = ch["floor"]
        w = P[:, [0, 2]] - ch["mid"]
        uu, vv = w @ ch["u"], w @ ch["v"]
        lx, lz = hall_local(h, P[:, 0], P[:, 2])
        if h["shape"] == "round":
            inner = np.hypot(lx, lz) - (h["size"][0] / 2 - 0.4)
        else:
            inner = np.maximum(np.abs(lx) - (h["size"][0] / 2 - 0.4), np.abs(lz) - (h["size"][1] / 2 - 0.4))
        pit = np.maximum.reduce([np.abs(uu) - ch["pw"] / 2 * (1 + 0.15 * nz), inner, (fy - ch["depth"]) - Y, Y - (fy + 0.3)])
        void = _smin(void, pit - 0.08 * rough * nf, 0.3)
        deck = np.maximum.reduce([np.abs(uu) - (ch["pw"] / 2 + 0.7), np.abs(vv) - ch["bw"] / 2, Y - fy, (fy - 0.9) - Y])
        void = np.maximum(void, -deck)
    for kind, d, *_ in use:
        if kind != "cols":
            continue
        h, cols = d
        C = np.array(h["center"], float)
        rc = float(h.get("col_r", 0.45))
        inside = (Y > C[1] - 0.5) & (Y < C[1] + float(h["height"]) + 0.5)
        for cx, cz in cols:
            dcol = np.hypot(P[:, 0] - cx, P[:, 2] - cz) - rc * (1 + 0.25 * np.clip((C[1] + 0.6 - Y) / 0.6, 0, 1))
            void = np.where(inside, np.maximum(void, -dcol), void)
    return void


def bounds(p, prims):
    lo = np.min([q[2] for q in prims], axis=0)
    hi = np.max([q[3] for q in prims], axis=0)
    return lo, hi


def mesh_tiles(p, prims, log=None, tile=112):
    """the void's surface, meshed in pieces of `tile` voxels across (x, z) on one world lattice; neighbouring pieces
    share their border layer, so their edge vertices coincide (welded later). Pieces that touch no primitive or hold
    no void are skipped."""
    from skimage import measure
    vox = float(p["detail"])
    lo, hi = bounds(p, prims)
    lo = np.floor(lo / vox) * vox
    shape = [int(math.ceil(x)) + 1 for x in (hi - lo) / vox]
    if shape[0] * shape[1] * shape[2] > 900e6:
        raise ValueError(_t("web.cave_too_big", vox))
    V, F, nv = [], [], 0
    tiles = [(i, k) for i in range(0, shape[0] - 1, tile) for k in range(0, shape[2] - 1, tile)]
    done = 0
    for i0, k0 in tiles:
        i1, k1 = min(i0 + tile, shape[0] - 1), min(k0 + tile, shape[2] - 1)
        t_lo = lo + np.array([i0, 0, k0]) * vox
        t_hi = lo + np.array([i1, shape[1] - 1, k1]) * vox
        near = [q for q in prims if np.all(q[2] <= t_hi) and np.all(q[3] >= t_lo)]
        if not near:
            continue
        g = [t_lo[0] + np.arange(i1 - i0 + 1) * vox, lo[1] + np.arange(shape[1]) * vox, t_lo[2] + np.arange(k1 - k0 + 1) * vox]
        P = np.stack(np.meshgrid(*g, indexing="ij"), -1).reshape(-1, 3)
        vals = eval_void(p, P, near).reshape(len(g[0]), len(g[1]), len(g[2]))
        done += 1
        if vals.min() >= 0 or vals.max() <= 0:
            continue
        v, f, *_ = measure.marching_cubes(vals, 0.0, spacing=(vox, vox, vox), gradient_direction="ascent")
        V.append((v + t_lo).astype(np.float32))
        F.append(f.astype(np.int64) + nv)
        nv += len(v)
        if log and len(tiles) > 4:
            log(_t("web.cave_log_tile", done, len(tiles)))
    if not V:
        raise ValueError(_t("web.cave_no_tunnel"))
    return np.vstack(V), np.vstack(F).astype(np.int32), shape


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


def outline(void_at, vox, p):
    """the opening: the void's zero line on the ground plane, as a closed loop of 3D points (counter-clockwise seen from
    outside, along n)"""
    from skimage import measure
    E, out, n, fh, r = _entrance(p)
    u, w = _plane_axes(n, fh)
    R = 6.0 * r + 6.0
    st = vox * 0.5
    a = np.arange(-R, R + st, st)
    U, W = np.meshgrid(a, a, indexing="ij")
    pts = E + U[..., None] * u + W[..., None] * w
    vals = void_at(pts)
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
    nz = wnoise(P.reshape(-1, 3), int(p["seed"]) + 31, cells=((2.5, 0.5), (1.0, 0.35), (0.4, 0.15))).reshape(shape)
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
    if p.get("ground") != "heightmap":
        # on a mesh ground the skirt's outer half dips under it (lying flush, rock and ground fought for one level:
        # a dark flickering halo); the inner half still covers the ragged hole
        sink_ = sink_ + 0.14 * np.clip((d_in / Rp - 0.55) / 0.45, 0, 1)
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
    for h in p.get("halls") or []:
        C = np.array(h["center"])
        out.append({"pos": [round(float(x), 3) for x in C + UP * h["height"] * 0.75], "kind": "hall",
                    "range": round(max(h["size"]) * 0.8, 2)})
    for t in routes(p):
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


def fields(p, work, log=None):
    """numpy part: cave + frame meshes, the outline, light spots -> work/<name>_mesh.npz + a dict for the sidecar"""
    t0 = time.time()
    prims = primitives(p)
    cv, cf, shape = mesh_tiles(p, prims, log)

    def void_at(P):
        flat = P.reshape(-1, 3)
        out = np.empty(len(flat), np.float32)
        for i in range(0, len(flat), 2_000_000):
            out[i:i + 2_000_000] = eval_void(p, flat[i:i + 2_000_000], prims)
        return out.reshape(P.shape[:-1])

    vox = float(p["detail"])
    loop, uv, plane, perim = outline(void_at, vox, p)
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
            "grid": list(shape), "field_s": round(time.time() - t0, 1),
            "raw_tris": {"cave": int(len(cf)), "frame": int(len(ff))}}
    return info


# ------------------------------------------------------------------ the whole build
def floor_slopes(p):
    worst = 0.0
    for t in routes(p):
        for a, b in zip(t["points"], t["points"][1:]):
            a, b = np.array(a), np.array(b)
            h = math.hypot(*(b - a)[[0, 2]])
            worst = max(worst, math.degrees(math.atan2(abs(b[1] - a[1]), max(h, 1e-6))))
    return round(worst, 1)


def walk_way(p):
    """the way from the mouth to the deepest place (the farthest one among the deepest): passages joined where their
    points meet, halls and chambers crossed between the points that open into them. Floor points, Godot axes."""
    import heapq
    from scipy.spatial import cKDTree
    pts, edges = [], []
    for t in routes(p):
        base = len(pts)
        pts += [list(map(float, q)) for q in t["points"]]
        edges += [(base + i, base + i + 1) for i in range(len(t["points"]) - 1)]
    P = np.array(pts)
    for i, j in cKDTree(P).query_pairs(0.8):
        edges.append((i, j))
    rooms = []
    for c in p["chambers"]:
        C = np.array(c["center"])
        rooms.append(np.where((np.hypot(P[:, 0] - C[0], P[:, 2] - C[2]) < c["radius"] + 1.5) & (np.abs(P[:, 1] - C[1]) < 1.6))[0])
    extra_edges = []
    for h in p.get("halls") or []:
        C, ca, sa = _hall_frame(h)
        dx, dz = P[:, 0] - C[0], P[:, 2] - C[2]
        lx, lz = dx * ca + dz * sa, -dx * sa + dz * ca
        if h["shape"] == "round":
            inside = np.hypot(lx, lz) < h["size"][0] / 2 + 1.5
        else:
            inside = (np.abs(lx) < h["size"][0] / 2 + 1.5) & (np.abs(lz) < h["size"][1] / 2 + 1.5)
        ids = np.where(inside & (np.abs(P[:, 1] - C[1]) < 1.6))[0]
        ch = chasm_of(h, p)
        if ch is None:
            rooms.append(ids)
            continue
        # a chasm: each side's points among themselves and to their end of the bridge, the two ends joined
        ends = []
        for sgn in (-1, 1):
            q = ch["mid"] + ch["u"] * sgn * (ch["pw"] / 2 + 0.6)
            pts.append([float(q[0]), float(C[1]), float(q[1])])
            ends.append(len(pts) - 1)
        P = np.array(pts)
        side = {-1: [], 1: []}
        for k in ids:
            uu = (P[k, [0, 2]] - ch["mid"]) @ ch["u"]
            if abs(uu) > ch["pw"] / 2 + 0.3:
                side[1 if uu > 0 else -1].append(k)
        for sgn, e in zip((-1, 1), ends):
            rooms.append(np.array(side[sgn] + [e]))
        extra_edges.append((ends[0], ends[1]))
    edges += extra_edges
    for ids in rooms:
        edges += [(a, b) for k, a in enumerate(ids) for b in ids[k + 1:]]
    adj = {}
    for a, b in edges:
        w = float(np.linalg.norm(P[a] - P[b]))
        adj.setdefault(a, []).append((b, w))
        adj.setdefault(b, []).append((a, w))
    E = np.array(p["entrance"]["point"])
    s0 = int(np.argmin(np.linalg.norm(P - E, axis=1)))
    dist, prev, heap = {s0: 0.0}, {}, [(0.0, s0)]
    while heap:
        d, a = heapq.heappop(heap)
        if d > dist.get(a, 1e18):
            continue
        for b, w in adj.get(a, []):
            if d + w < dist.get(b, 1e18):
                dist[b], prev[b] = d + w, a
                heapq.heappush(heap, (d + w, b))
    lowest = min(P[k][1] for k in dist)
    goal = max((k for k in dist if P[k][1] < lowest + 0.5), key=lambda k: dist[k])
    way = [goal]
    while way[-1] in prev:
        way.append(prev[way[-1]])
    way = way[::-1]
    out = [P[way[0]]]
    for k in way[1:]:                       # (drop points closer than 0.8 m: the walker steps on to the next)
        if np.linalg.norm(P[k] - out[-1]) > 0.8:
            out.append(P[k])
    return [[round(float(x), 3) for x in q] for q in out], round(float(dist[goal]), 1)


def probe_boxes(p):
    """boxes (centre, size, horizontal direction) the Godot scene darkens with interior reflection probes: every
    passage segment, chamber, hall and shaft (the scene keeps them under the ground plane)"""
    out = []
    # (few and big: Godot's reflection atlas holds 64 probes; a town of short boxes passed that and Forward+ stopped)
    for t in routes(p):
        pts, rs = [np.array(q) for q in t["points"]], t["radius"]
        if t.get("ramp"):                     # a spiral ramp: one box round the whole helix
            lo_, hi_ = np.min(pts, 0), np.max(pts, 0)
            r = max(rs) + 0.6
            out.append({"center": [round(float(x), 3) for x in (lo_ + hi_) / 2 + UP * r * 0.6],
                        "size": [round(float(hi_[0] - lo_[0]) + 2 * r, 2), round(float(hi_[1] - lo_[1]) + 2.5 * r, 2),
                                 round(float(hi_[2] - lo_[2]) + 2 * r, 2)], "dir": [0, 0, 1]})
            continue
        i = 0
        while i < len(pts) - 1:               # spans of up to ~14 m, each one box along its chord
            j, L = i + 1, float(np.linalg.norm(pts[i + 1] - pts[i]))
            while j < len(pts) - 1 and L + np.linalg.norm(pts[j + 1] - pts[j]) < 14.0:
                L += float(np.linalg.norm(pts[j + 1] - pts[j]))
                j += 1
            a, b = pts[i], pts[j]
            chord = b - a
            hd = np.array([chord[0], 0.0, chord[2]])
            hd = hd / np.linalg.norm(hd) if np.linalg.norm(hd) > 1e-3 else np.array([0, 0, 1.0])
            side = np.array([-hd[2], 0, hd[0]])
            dev = max(abs(float((q - a) @ side)) for q in pts[i:j + 1])
            r = max(rs[i:j + 1])
            hor = float(np.hypot(chord[0], chord[2]))
            out.append({"center": [round(float(x), 3) for x in (a + b) / 2 + UP * r * 0.5],
                        "size": [round(r * 2.4 + 2 * dev, 2), round(abs(float(chord[1])) + r * 2.4, 2), round(hor + r * 1.2, 2)],
                        "dir": [round(float(hd[0]), 3), 0.0, round(float(hd[2]), 3)]})
            i = j
    for c in p["chambers"]:
        C = np.array(c["center"])
        out.append({"center": [round(float(x), 3) for x in C + UP * c["height"] * 0.45],
                    "size": [round(c["radius"] * 2.6, 2), round(c["height"] * 1.4, 2), round(c["radius"] * 2.6, 2)], "dir": [0, 0, 1]})
    for h in p.get("halls") or []:
        C = np.array(h["center"])
        a = math.radians(h["yaw"])
        out.append({"center": [round(float(x), 3) for x in C + UP * h["height"] * 0.5],
                    "size": [round(h["size"][0] + 1.2, 2), round(h["height"] + 1.2, 2), round(h["size"][1] + 1.2, 2)],
                    "dir": [round(-math.sin(a), 4), 0.0, round(math.cos(a), 4)]})
    for sh in p.get("shafts") or []:
        out.append({"center": [sh["x"], (sh["top"] + sh["bottom"]) / 2, sh["z"]],
                    "size": [sh["radius"] * 2.4, sh["top"] - sh["bottom"] + 1.0, sh["radius"] * 2.4], "dir": [0, 0, 1]})
    return out


CITY = {"kind": "slope", "levels": 3, "spacing": 10.0, "halls": 3, "hall_size": 16.0, "street": 1.8, "columns": 4.0,
        "twist": 0.3, "seed": 1, "slope": 45.0, "furnish": True}


def random_city(o=None):
    """An underground town made by chance: «levels» floors «spacing» metres apart, on each «halls» carved halls
    (box or round, a colonnade) joined by streets (a spanning tree and one more), a spiral ramp from each floor to the
    next, a shaft where a hall stands over a hall below, and the way in on the top floor (from a hillside, or a
    stair down from flat ground for a sinkhole)."""
    o = {**CITY, **(o or {})}
    rng = np.random.default_rng(int(o["seed"]))
    n_lv = int(min(max(o["levels"], 1), 6))
    sp = float(min(max(o["spacing"], 7.0), 20.0))
    hs = float(min(max(o["hall_size"], 6.0), 40.0))
    sw = float(min(max(o["street"], 1.2), 3.0))
    hall_h = min(max(4.0, hs * 0.45), sp - 2.8)
    ys = [-k * sp for k in range(n_lv)]
    sink = o["kind"] == "sinkhole"
    area = hs * (1.6 + 0.9 * math.sqrt(max(1, int(o["halls"]))))
    halls, tunnels, ramps, shafts = [], [], [], []
    per = []
    for li, y in enumerate(ys):
        mine = []
        for k in range(int(min(max(o["halls"], 1), 8))):
            for attempt in range(60):
                c = np.array([rng.uniform(-area, area), y, rng.uniform(-area * 2, -6)])
                round_ = rng.uniform() < 0.3
                w = hs * rng.uniform(0.75, 1.25)
                d = w if round_ else hs * rng.uniform(0.55, 0.9)
                if all(np.hypot(*(c - m["center"])[[0, 2]]) > (max(w, d) + max(m["size"])) * 0.6 + 4 for m in mine):
                    h = {"center": [round(float(x), 2) for x in c], "size": [round(w, 1), round(d, 1)], "height": round(hall_h, 1),
                         "yaw": float(rng.choice([0, 0, 90, 30, -30])) if not round_ else 0.0,
                         "shape": "round" if round_ else "box", "columns": float(o["columns"])}
                    mine.append({**h, "center": np.array(h["center"])})
                    halls.append(h)
                    break
        per.append(mine)

    def wall_point(m, toward):
        """where a street from hall m toward a point meets its wall (0.3 m inside)"""
        d = np.array([toward[0] - m["center"][0], toward[2] - m["center"][2]])
        d = d / max(np.linalg.norm(d), 1e-6)
        if m["shape"] == "round":
            k = m["size"][0] / 2 - 0.3
        else:
            a_ = math.radians(m.get("yaw", 0))
            dl = np.array([d[0] * math.cos(a_) + d[1] * math.sin(a_), -d[0] * math.sin(a_) + d[1] * math.cos(a_)])
            k = min((m["size"][0] / 2 - 0.3) / max(abs(dl[0]), 1e-6), (m["size"][1] / 2 - 0.3) / max(abs(dl[1]), 1e-6))
        return np.array([m["center"][0] + d[0] * k, m["center"][1], m["center"][2] + d[1] * k])

    def street(a, b, y):
        """a street between two floor points: two legs with a bend, gently wandering"""
        a, b = np.array([a[0], y, a[2]]), np.array([b[0], y, b[2]])
        mid = (a + b) / 2 + np.array([rng.normal(0, 1), 0, rng.normal(0, 1)]) * float(o["twist"]) * np.linalg.norm(b - a) * 0.25
        pts = [a, mid, b]
        r = sw * rng.uniform(0.9, 1.1)
        tunnels.append({"points": [[round(float(v), 2) for v in q] for q in pts], "radius": [round(r, 2)] * 3})

    for li, mine in enumerate(per):
        if len(mine) < 2:
            continue
        C = [m["center"] for m in mine]
        # spanning tree by distance, then one more link
        inside, todo = {0}, set(range(1, len(C)))
        pairs = []
        while todo:
            i, j = min(((i, j) for i in inside for j in todo), key=lambda ij: np.linalg.norm(C[ij[0]] - C[ij[1]]))
            pairs.append((i, j))
            inside.add(j)
            todo.discard(j)
        extra = [(i, j) for i in range(len(C)) for j in range(i + 1, len(C)) if (i, j) not in pairs and (j, i) not in pairs]
        if extra:
            pairs.append(extra[int(rng.integers(0, len(extra)))])
        for i, j in pairs:
            street(wall_point(mine[i], C[j]), wall_point(mine[j], C[i]), ys[li])
    # ramps from each floor to the next: beside a hall above, down to the nearest hall below
    for li in range(n_lv - 1):
        if not per[li] or not per[li + 1]:
            continue
        up = per[li][int(rng.integers(0, len(per[li])))]
        for attempt in range(30):
            a = rng.uniform(0, math.tau)
            R = max(sw + 1.3, (1.55 * sw + 0.9) / (math.tau * math.tan(math.radians(22)))) + 0.5
            dist_ = max(up["size"]) / 2 + R + sw + 2.5
            c = up["center"] + np.array([math.cos(a), 0, math.sin(a)]) * dist_
            if all(np.hypot(*(c - m["center"])[[0, 2]]) > max(m["size"]) / 2 + R + sw + 1.5 for lvl in per for m in lvl):
                break
        ramp = {"center": [round(float(c[0]), 2), ys[li], round(float(c[2]), 2)], "bottom": ys[li + 1], "radius": round(sw, 2),
                "R": round(R, 2), "angle": round(math.degrees(a) + 180, 1), "dir": 1}
        rp, _, _ = ramp_points(ramp)
        ramps.append(ramp)
        street(wall_point(up, rp[0]), rp[0], ys[li])
        down = min(per[li + 1], key=lambda m: np.hypot(*(m["center"] - np.array(rp[-1]))[[0, 2]]))
        street(rp[-1], wall_point(down, rp[-1]), ys[li + 1])
        # a shaft where a hall on this floor stands over one below (a ladder or a lift for the game)
        for m in per[li]:
            for q in per[li + 1]:
                if np.hypot(*(m["center"] - q["center"])[[0, 2]]) < min(min(m["size"]), min(q["size"])) / 2 - 2:
                    shafts.append({"x": round(float(m["center"][0]), 2), "z": round(float(m["center"][2]), 2),
                                   "top": ys[li], "bottom": ys[li + 1], "radius": 1.2})
                    break
    # the way in, on the top floor: from the hall nearest the front out to the mouth
    front = max(per[0], key=lambda m: m["center"][2])
    fc = front["center"]
    if sink:
        depth = hall_h + 3.0
        L = depth / math.tan(math.radians(22))
        E = np.array([fc[0], depth, fc[2] + max(front["size"]) / 2 + L + 3])
        wp = wall_point(front, E)
        tunnels.insert(0, {"points": [[round(float(v), 2) for v in q] for q in (E, E + np.array([0, -depth, -L]), wp)],
                           "radius": [round(sw * 1.05, 2)] * 3})
    else:
        E = np.array([fc[0], 0.0, fc[2] + max(front["size"]) / 2 + 8])
        tunnels.insert(0, {"points": [[round(float(v), 2) for v in q] for q in (E, wall_point(front, E))],
                           "radius": [round(sw * 1.1, 2)] * 2})
    for t in tunnels:
        for q in t["points"]:
            q[1] = round(float(q[1]), 2)
    if o.get("furnish", True):
        deepest = [h for h in halls if abs(h["center"][1] - ys[-1]) < 0.1]
        chasm_hall = max(deepest, key=lambda h: max(h["size"])) if deepest and n_lv > 0 else None
        for h in halls:
            big = min(h["size"]) >= 14
            h["furnish"] = {"portals": True, "fronts": 1.0, "houses": int(rng.integers(1, 3)) if big else 0,
                            "gallery": h["height"] >= 7.0, "chasm": h is chasm_hall and max(h["size"]) >= 14,
                            "chasm_depth": 6.0}
    return {"name": f"town_{'sink' if sink else 'slope'}_{int(o['seed'])}", "seed": int(o["seed"]), "roughness": 0.5,
            "size": 1.0, "material": "home_rock", "scatter": 0.8, "skirt": 1.3, "detail": 0.3,
            "levels": [{"name": str(k), "y": y} for k, y in enumerate(ys)],
            "tunnels": tunnels, "chambers": [], "halls": halls, "ramps": ramps, "shafts": shafts,
            "entrance": {"point": [round(float(x), 2) for x in E], "slope": 0.0 if sink else float(o["slope"]), "facing": None}}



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
    log(_t("web.cave_log_field", len(p["tunnels"]) + len(p.get("ramps") or []), len(p["chambers"]) + len(p.get("halls") or []), p["detail"]))
    info = fields(p, work, log)
    log(_t("web.cave_log_mesh", info["field_s"], info["raw_tris"]["cave"], info["raw_tris"]["frame"], info["perimeter"]))
    if not p.get("tris"):                 # (auto: a cave keeps its marching-cubes mesh, a town is thinned to half)
        raw = info["raw_tris"]["cave"]
        p = {**p, "tris": int(min(max(raw * 0.5, 60000), 500000)) if raw > 120000 else max(raw, 60000)}
    furn, homes = furnish_layout(p)
    mroot = export / "materials"
    job_mats = {k: str(mroot / p[k]) for k in ("masonry", "wood") if (mroot / p[k] / f"{p[k]}_albedo.png").exists()}
    job = {"furnish": furn, "furn_mats": job_mats, "free_lines": free_lines(p), "npz": str(work / f"{p['name']}_mesh.npz"), "out": str(out / f"{p['name']}.glb"), "mat_dir": str(mat),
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
    fc = {k: sum(1 for it in furn if it["kind"] == k) for k in ("portal", "front", "house", "gallery", "bridge")}
    if any(fc.values()):
        log(_t("web.cave_log_furnish", fc["portal"], fc["front"], fc["house"], fc["gallery"], fc["bridge"]))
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
            "way": walk_way(p)[0], "probes": probe_boxes(p), "houses": homes,
            "bridges": [{"a": it["a"], "b": it["b"]} for it in furn if it["kind"] == "bridge"],
            "furnish": {k: sum(1 for it in furn if it["kind"] == k) for k in ("portal", "front", "house", "gallery", "stairs", "bridge")},
            "shafts": [{"top": [s_["x"], s_["top"], s_["z"]], "bottom": [s_["x"], s_["bottom"], s_["z"]], "radius": s_["radius"]}
                       for s_ in p.get("shafts") or []],
            "ramps": [{"points": ramp_points(r)[0]} for r in p.get("ramps") or []],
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
