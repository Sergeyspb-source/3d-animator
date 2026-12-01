"""Finger skin by phalanx, in a rigged GLB itself (numpy, no Blender: the shape keys, the face, the pictures stay
byte for byte; only the skinned primitives' JOINTS_0 / WEIGHTS_0 are rewritten).

Blender's heat weights, smoothed over the whole body, spread each finger bone's skin over its neighbours: a bent
finger curves like a hose instead of folding at its joints. Here every phalanx's skin goes almost wholly to its own
bone, with a narrow band at each joint where it passes to the next one: the band is a smoothstep across the plane
through the joint that halves the angle between the two bones, `band` finger radii wide at the middle and end joints
and `band_mcp` at the knuckle. Which finger a vertex belongs to is soft (inverse sixth power of its distance to each
finger's bones), so the webs between fingers stretch instead of tearing. The thumb's root (its metacarpal, the
thenar) keeps the heat weights: only its middle and end joints are made crisp, and the four fingers' tips lose any
thumb weight the smoothing spread onto them. Weights of other bones (the forearm at the wrist) are kept as they were;
only the hand's and the fingers' share of each vertex is laid out again. Works on any skeleton the tools know (the
markup's own or the auto-rigger's) by the bone names `landmarks.bone_names` gives.

    D:\\conda\\envs\\sf3d\\python.exe finger_weights.py apply <rigged.glb> [<out.glb>] [--band 0.6] [--band-mcp 1.2]
    D:\\conda\\envs\\sf3d\\python.exe finger_weights.py profile <rigged.glb> [--side L]
    D:\\conda\\envs\\sf3d\\python.exe finger_weights.py bend <rigged.glb> [--side L]
    D:\\conda\\envs\\sf3d\\python.exe finger_weights.py depth <rigged.glb> [--side L]

profile: how each finger's skin passes from bone to bone along the finger (the width of each joint's band, in mm and
in shares of the phalanx); bend: a fist made by linear skinning (as Godot bends the skin) and how much the outer side
of each joint loses (its distance to the joint); depth: where each joint sits between the back and the palm side of
the finger (0 = on the back's skin, 1 = on the palm's).
"""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import glb_fix as G  # noqa: E402
import landmarks as LM  # noqa: E402

FINGERS = ("thumb", "index", "middle", "ring", "pinky")
BAND, BAND_MCP = 0.6, 1.2          # joint band half widths, in finger radii
FIST = {"thumb": (0, 35, 50), "other": (85, 100, 70)}   # degrees per joint for the bend check (a tight fist)


def unit(v):
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.maximum(n, 1e-12)


def smoothstep(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3 - 2 * x)


# ------------------------------------------------------------------ the GLB's skin
_NC = {**G._NC, "MAT4": 16}


def _view(js, bin_, ai):
    """glb_fix._view with matrices too: (the accessor's data, its byte positions)"""
    a = js["accessors"][ai]
    bv = js["bufferViews"][a["bufferView"]]
    dt = np.dtype(G._CT[a["componentType"]])
    n = _NC[a["type"]]
    start = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    stride = bv.get("byteStride") or dt.itemsize * n
    idx = start + np.arange(a["count"])[:, None] * stride + np.arange(n)[None, :] * dt.itemsize
    flat = np.frombuffer(bytes(bin_), dtype=np.uint8)
    data = flat[idx[..., None] + np.arange(dt.itemsize)].copy().view(dt).reshape(a["count"], n)
    return data, idx


def _norm_div(acc):
    return {5121: 255.0, 5123: 65535.0}.get(acc["componentType"], 1.0) if acc.get("normalized") or acc[
        "componentType"] in (5121, 5123) else 1.0


def skin_prims(js, bin_):
    """Each skinned primitive: {node, prim, pos (n, 3) rest positions in the model's space, jn (n, 4) node ids,
    w (n, 4), acc_j, acc_w, joints (the skin's joint list), tris (m, 3) or None}."""
    worlds = LM._rest_worlds(js)
    out = []
    for ni, nd in enumerate(js.get("nodes", [])):
        if "mesh" not in nd or "skin" not in nd:
            continue
        sk = js["skins"][nd["skin"]]
        joints = list(sk["joints"])
        if "inverseBindMatrices" in sk:
            ibm = _view(js, bin_, sk["inverseBindMatrices"])[0].reshape(-1, 4, 4).transpose(0, 2, 1).astype(float)
        else:
            ibm = np.repeat(np.eye(4)[None], len(joints), 0)
        M = np.stack([worlds[j] @ ibm[k] for k, j in enumerate(joints)])
        for pi, pr in enumerate(js["meshes"][nd["mesh"]]["primitives"]):
            a = pr["attributes"]
            if "JOINTS_0" not in a or "WEIGHTS_0" not in a:
                continue
            if "JOINTS_1" in a:
                raise RuntimeError("more than 4 bones per vertex are not supported")
            P = _view(js, bin_, a["POSITION"])[0].astype(float)
            J = _view(js, bin_, a["JOINTS_0"])[0].astype(int)
            W = _view(js, bin_, a["WEIGHTS_0"])[0].astype(float) / _norm_div(js["accessors"][a["WEIGHTS_0"]])
            top = J[np.arange(len(J)), W.argmax(1)]
            Mv = M[top]
            pos = np.einsum("nij,nj->ni", Mv[:, :3, :3], P) + Mv[:, :3, 3]
            tris = _view(js, bin_, pr["indices"])[0].reshape(-1, 3).astype(int) if "indices" in pr else None
            out.append({"node": ni, "prim": pi, "pos": pos, "jn": np.array(joints)[J], "w": W,
                        "acc_j": a["JOINTS_0"], "acc_w": a["WEIGHTS_0"], "joints": joints, "M": M, "tris": tris})
    return out


def _put(js, bin_, ai, data):
    """an accessor's data written back in place (the same count and type)"""
    a = js["accessors"][ai]
    _, idx = _view(js, bin_, ai)
    dt = np.dtype(G._CT[a["componentType"]])
    raw = np.ascontiguousarray(data.astype(dt)).view(np.uint8).reshape(idx.shape[0], idx.shape[1], dt.itemsize)
    pos = idx[..., None] + np.arange(dt.itemsize)
    buf = np.frombuffer(bin_, dtype=np.uint8)   # (bin_ is a bytearray: this view writes into it)
    buf[pos.reshape(-1)] = raw.reshape(-1)


# ------------------------------------------------------------------ the hands
def hand_chains(glb, js=None, joints=None):
    """{side: {"hand": node, "H": wrist, "frame": [across, along, palm] columns, "hl": hand length, "fingers":
    {finger: {"nodes": [b1, b2, b3] (+ a 4th bone if the rig has one), "K": [K1, K2, K3, K4] joints and tip}}}}
    joints: the markup's joints (their fingertips: the rig has no bone there); default: a landmark rig's own markup"""
    glb = Path(glb)
    js = js or LM._glb_json(glb)
    names = LM.bone_names(LM.rig_naming(glb, js))
    by_name = {nd.get("name"): i for i, nd in enumerate(js.get("nodes", []))}
    P = {k: np.array(v, float) for k, v in LM.rig_joints(glb).items()}
    if joints is None and LM.is_landmark_rig(glb):
        joints = LM._read_meta(glb).get("joints")
    marked = {k: np.array(v, float) for k, v in (joints or {}).items()}   # (used only while it still fits the bones)
    import hand_pose as HP
    out = {}
    for s in "LR":
        h = by_name.get(names.get(f"hand_{s}"))
        if h is None or f"hand_{s}" not in P:
            continue
        fingers = {}
        for f in FINGERS:
            nodes = [by_name.get(names.get(f"{f}{k}_{s}")) for k in (1, 2, 3)]
            if any(n is None for n in nodes) or any(f"{f}{k}_{s}" not in P for k in (1, 2, 3)):
                continue
            K = [P[f"{f}{k}_{s}"] for k in (1, 2, 3)]
            tip = P.get(f"{f}4_{s}")
            m3 = marked.get(f"{f}3_{s}")
            if m3 is not None and f"{f}4_{s}" in marked and np.linalg.norm(m3 - K[2]) < .05 * np.linalg.norm(
                    K[0] - P[f"hand_{s}"]):
                tip = marked[f"{f}4_{s}"]
            if tip is None:
                tip = K[2] + (K[2] - K[1]) * .8
            n4 = by_name.get(names.get(f"{f}4_{s}"))
            fingers[f] = {"nodes": nodes + ([n4] if n4 is not None else []), "K": K + [tip]}
        if "index" not in fingers or not ({"pinky", "ring"} & set(fingers)):
            continue
        H = P[f"hand_{s}"]
        Pk = fingers.get("pinky", fingers.get("ring"))["K"][0]
        T = fingers["thumb"]["K"][0] if "thumb" in fingers else H
        F, hl = HP.hand_frame(H, fingers["index"]["K"][0], Pk, T)
        out[s] = {"hand": h, "H": H, "frame": F, "hl": hl, "fingers": fingers}
    return out


def back_axis(hand, f, k=0):
    """the direction from a finger's palm side to its back (its nail): the hand's back for the four fingers; for the
    thumb the opposite of the way it closes (toward the palm and across it to the little finger, as the markup editor
    bends it), square to the thumb's bone k"""
    F = hand["frame"]
    across, palm = F[:, 0], F[:, 2]
    K = hand["fingers"][f]["K"]
    d = unit(K[min(k + 1, 3)] - K[min(k, 2)])
    b = -palm if f != "thumb" else -(palm * .6 - across * .8)
    b = b - d * np.dot(b, d)
    return unit(b)


def _seg_dist(p, a, b):
    ab = b - a
    t = np.clip(((p - a) @ ab) / max(float(ab @ ab), 1e-18), 0, 1)
    return np.linalg.norm(p - (a + t[:, None] * ab), axis=1), t


def _chain_dist(p, K, pre=0.0):
    """distance of points to a finger's bones (K1..K4); pre: the first bone also reaches that share of its length
    back toward the wrist (the knuckle's band)"""
    a0 = K[0] - (K[1] - K[0]) * pre
    return np.min([_seg_dist(p, a, b)[0] for a, b in [(a0, K[1]), (K[1], K[2]), (K[2], K[3])]], axis=0)


def _along(p, K):
    """position along the finger: 0 at the knuckle, 1, 2 at the middle and end joints, 3 at the tip (by projection
    on the nearest bone; before the knuckle negative, in shares of the first bone)"""
    best, s = None, None
    for k, (a, b) in enumerate([(K[0], K[1]), (K[1], K[2]), (K[2], K[3])]):
        ab = b - a
        t = ((p - a) @ ab) / max(float(ab @ ab), 1e-18)
        tc = np.clip(t, 0, 1) if k else np.minimum(t, 1)
        d = np.linalg.norm(p - (a + tc[:, None] * ab), axis=1)
        if best is None:
            best, s = d, k + tc
        else:
            m = d < best
            best, s = np.where(m, d, best), np.where(m, k + tc, s)
    return s, best


def _step(p, K, k, d_prev, b):
    """0 -> 1 across joint k's plane (k = 0 the knuckle, 1, 2), b its half width"""
    d_next = unit(K[k + 1] - K[k])
    n = unit(d_prev + d_next)
    return smoothstep(((p - K[k]) @ n + b) / (2 * b))


def finger_radius(hand, f, pos, own):
    """the finger's thickness: the median distance to its bones of the vertices mostly on them (heat), between its
    knuckle and its tip"""
    K = hand["fingers"][f]["K"]
    s, d = _along(pos, K)
    m = (own > .8) & (s > .5) & (s < 2.6)
    flen = sum(np.linalg.norm(K[i + 1] - K[i]) for i in range(3))
    if m.sum() > 20:
        r = float(np.median(d[m]))
        return min(max(r, flen * .05), flen * .25)
    return flen * .12


# ------------------------------------------------------------------ the weights by phalanx
def reweight(glb, out=None, band=BAND, band_mcp=BAND_MCP, sides="LR", joints=None):
    """The fingers' skin laid out by phalanx (see the module's notes). Writes `out` (default: in place). Returns a
    report {side: {finger: {"radius_mm", "vertices"}}, "vertices": changed}; {} when the rig has no finger bones."""
    glb = Path(glb)
    js, bin_ = G._read(glb)
    chains = hand_chains(glb, js, joints)
    if not chains:
        return {}
    prims = skin_prims(js, bin_)
    report, changed = {}, 0
    for s, hand in chains.items():
        if s not in sides:
            continue
        fingers = hand["fingers"]
        group = {hand["hand"]} | {n for f in fingers.values() for n in f["nodes"]}
        for pr in prims:
            if group - set(pr["joints"]):
                raise RuntimeError("the hand's bones are not all in the skin")
        allpos = np.concatenate([p["pos"] for p in prims])
        allw = {n: np.concatenate([(p["w"] * (p["jn"] == n)).sum(1) for p in prims]) for n in group}
        tot_all = sum(allw.values())
        radius = {}
        for f, fd in fingers.items():
            own = sum(allw[n] for n in fd["nodes"]) / np.maximum(tot_all, 1e-9)
            radius[f] = finger_radius(hand, f, allpos, own)
        rep = {f: {"radius_mm": round(radius[f] * 1000, 2), "vertices": 0} for f in fingers}
        for pr in prims:
            pos, jn, w = pr["pos"], pr["jn"], pr["w"]
            ing = np.isin(jn, list(group))
            tot = (w * ing).sum(1)
            sel = tot > 1e-4
            if not sel.any():
                continue
            p, jn_s, w_s, tot_s = pos[sel], jn[sel], w[sel], tot[sel]
            share = {n: (w_s * (jn_s == n)).sum(1) / tot_s for n in group}
            # who: soft membership among the fingers (inverse sixth power of the distance to their bones)
            dist = {f: np.maximum(_chain_dist(p, fd["K"], .6 if f != "thumb" else 0), 1e-6) for f, fd in
                    fingers.items()}
            inv = {f: (radius[f] / dist[f]) ** 6 for f in fingers}
            z = sum(inv.values())
            mem = {f: inv[f] / z for f in fingers}
            new = {n: np.zeros(len(p)) for n in group}
            phi = np.zeros(len(p))         # how much of the vertex the four fingers' moving parts take
            parts = {}
            for f, fd in fingers.items():
                K, nodes = fd["K"], fd["nodes"]
                r = radius[f]
                d0 = unit(K[0] - hand["H"])
                if f == "thumb":
                    continue
                t1 = _step(p, K, 0, d0, band_mcp * r)
                t2 = _step(p, K, 1, unit(K[1] - K[0]), band * r)
                t3 = _step(p, K, 2, unit(K[2] - K[1]), band * r)
                parts[f] = (t1, t2, t3)
                phi += mem[f] * t1
            if "thumb" in fingers:
                fd = fingers["thumb"]
                K, r = fd["K"], radius["thumb"]
                tau = sum(share[n] for n in fd["nodes"])        # the heat's thumb share (its root, the thenar)
                t2 = _step(p, K, 1, unit(K[1] - K[0]), band * r)
                t3 = _step(p, K, 2, unit(K[2] - K[1]), band * r)
                reach = smoothstep(((p - K[1]) @ unit(K[2] - K[1]) + 2 * band * r) / (2 * band * r))
                tau = np.maximum(tau, mem["thumb"] * reach) * (1 - phi)
                new[fd["nodes"][0]] += tau * (1 - t2)
                new[fd["nodes"][1]] += tau * t2 * (1 - t3)
                new[fd["nodes"][2]] += tau * t2 * t3
            else:
                tau = np.zeros(len(p))
            four = [f for f in parts]
            z4 = sum(mem[f] for f in four)
            rest = 1 - tau
            for f in four:
                m4 = mem[f] / np.maximum(z4, 1e-12)
                t1, t2, t3 = parts[f]
                nodes = fingers[f]["nodes"]
                new[hand["hand"]] += rest * m4 * (1 - t1)
                new[nodes[0]] += rest * m4 * t1 * (1 - t2)
                new[nodes[1]] += rest * m4 * t1 * t2 * (1 - t3)
                new[nodes[2]] += rest * m4 * t1 * t2 * t3
            for f in fingers:
                rep[f]["vertices"] += int(((mem[f] > .5) & (sum(new[n] for n in fingers[f]["nodes"]) > .05)).sum())
            # the vertex's other bones as they were; the hand's group share laid out anew; the 4 largest kept
            cand_n = np.concatenate([np.where(ing[sel], -1, jn_s), np.tile(np.array(sorted(group)), (len(p), 1))], 1)
            cand_w = np.concatenate([np.where(ing[sel], 0.0, w_s),
                                     np.stack([new[n] * tot_s for n in sorted(group)], 1)], 1)
            order = np.argsort(-cand_w, axis=1)[:, :4]
            rows = np.arange(len(p))[:, None]
            top_n, top_w = cand_n[rows, order], cand_w[rows, order]
            top_w = top_w / np.maximum(top_w.sum(1, keepdims=True), 1e-12)
            jn_new, w_new = jn.copy(), w.copy()
            jn_new[sel] = np.where(top_w > 0, top_n, top_n[:, :1])
            w_new[sel] = top_w
            changed += int((np.abs(w_new - w).sum(1) > 1e-3).sum())
            pr["jn"], pr["w"] = jn_new, w_new   # (the other hand's pass starts from these)
            _write_skin(js, bin_, pr, jn_new, w_new)
        report[s] = rep
    G._write(Path(out) if out else glb, js, bin_)
    report["vertices"] = changed
    return report


def _write_skin(js, bin_, pr, jn, w):
    j_of = {n: k for k, n in enumerate(pr["joints"])}
    J = np.vectorize(lambda n: j_of.get(int(n), 0))(jn)
    acc = js["accessors"][pr["acc_w"]]
    div = _norm_div(acc)
    if div > 1:   # quantised weights: rounded so each vertex still sums to exactly one
        q = np.floor(w * div + .5)
        q[np.arange(len(q)), q.argmax(1)] += div - q.sum(1)
        w = q
    _put(js, bin_, pr["acc_j"], J)
    _put(js, bin_, pr["acc_w"], w)


# ------------------------------------------------------------------ checks
def profile(glb, side="L", step=0.1):
    """{finger: {"joints": [{"joint", "band_mm", "band_share"}...], "own_mid": [share of each phalanx's middle on
    its own bone]}} - the band: where the next bone's share goes from 10 % to 90 %"""
    js, bin_ = G._read(Path(glb))
    hand = hand_chains(glb, js)[side]
    prims = skin_prims(js, bin_)
    pos = np.concatenate([p["pos"] for p in prims])
    fingers = hand["fingers"]
    nodes_all = {hand["hand"]} | {n for f in fingers.values() for n in f["nodes"]}
    W = {n: np.concatenate([(p["w"] * (p["jn"] == n)).sum(1) for p in prims]) for n in nodes_all}
    tot = sum(W.values())
    out = {}
    for f, fd in fingers.items():
        K, nodes = fd["K"], fd["nodes"]
        s, d = _along(pos, K)
        others = [_chain_dist(pos, g["K"]) for g2, g in fingers.items() if g2 != f]
        r = finger_radius(hand, f, pos, sum(W[n] for n in nodes) / np.maximum(tot, 1e-9))
        mine = (d < 1.8 * r) & (d < np.min(others, axis=0) * .8) & (tot > .5)
        lens = [float(np.linalg.norm(K[i + 1] - K[i])) for i in range(3)]
        chain = [hand["hand"]] + nodes[:3]
        # the share beyond each joint: the bones from it on
        beyond = [sum(W[n] for n in chain[k:]) / np.maximum(tot, 1e-9) for k in range(1, 4)]
        joints = []
        for k in range(3):
            if f == "thumb" and k == 0:
                continue
            lo, hi = k - 1.0, k + 1.0
            xs = np.arange(lo, hi + 1e-9, step / 2)
            ys = []
            for x in xs:
                m = mine & (np.abs(s - x) < step / 2)
                ys.append(float(np.mean(beyond[k][m])) if m.sum() >= 3 else np.nan)
            ys = np.array(ys)
            ok = ~np.isnan(ys)
            if ok.sum() < 4:
                continue
            xs, ys = xs[ok], np.maximum.accumulate(ys[ok])
            a = xs[np.argmax(ys >= .1)] if (ys >= .1).any() else xs[0]
            b = xs[np.argmax(ys >= .9)] if (ys >= .9).any() else xs[-1]
            # s units to mm: before the joint the parent bone's length, after it the child's
            seg = lambda x: (x - k) * (lens[k] if x >= k else (lens[k - 1] if k else lens[0]))  # noqa: E731
            mm = (seg(b) - seg(a)) * 1000
            joints.append({"joint": ["mcp", "pip", "dip"][k], "band_mm": round(mm, 2),
                           "band_share": round(mm / 1000 / lens[k if k < 3 else 2], 2), "from": round(float(a), 2),
                           "to": round(float(b), 2)})
        own = []
        for k in range(3):
            m = mine & (np.abs(s - (k + .5)) < .15)
            own.append(round(float(np.mean(W[chain[k + 1]][m] / np.maximum(tot[m], 1e-9))), 3) if m.sum() else None)
        out[f] = {"radius_mm": round(r * 1000, 2), "joints": joints, "own_mid": own, "vertices": int(mine.sum())}
    return out


def _axis_angle(axis, deg):
    a = unit(np.asarray(axis, float))
    t = np.radians(deg)
    x, y, z = a
    c, s_, C = np.cos(t), np.sin(t), 1 - np.cos(t)
    return np.array([[c + x * x * C, x * y * C - z * s_, x * z * C + y * s_],
                     [y * x * C + z * s_, c + y * y * C, y * z * C - x * s_],
                     [z * x * C - y * s_, z * y * C + x * s_, c + z * z * C]])


def fist_worlds(hand, js, deg=None):
    """{node: 4x4 skinning matrix (posed world @ rest world^-1)} of a fist: each finger bone turned toward the palm
    (the thumb across it) about its own joint, the angles of FIST"""
    worlds = LM._rest_worlds(js)
    parent = {c: i for i, nd in enumerate(js["nodes"]) for c in nd.get("children", [])}
    deg = deg or FIST
    turn = {}
    for f, fd in hand["fingers"].items():
        for k in range(3):
            K = fd["K"]
            d = unit(K[k + 1] - K[k])
            b = back_axis(hand, f, k)
            axis = np.cross(d, -b)   # turning d about d x v by a positive angle moves it toward v (the palm side)
            turn[fd["nodes"][k]] = _axis_angle(axis, deg["thumb" if f == "thumb" else "other"][k])
    posed = {}

    def rot(m):
        r = m[:3, :3]
        return r / np.cbrt(np.linalg.det(r))

    def pw(i):
        if i in posed:
            return posed[i]
        if i in parent:
            par = pw(parent[i])
            m = par @ np.linalg.inv(worlds[parent[i]]) @ worlds[i]
            D = rot(par) @ rot(worlds[parent[i]]).T          # how the parent has turned: the turn's axis goes along
        else:
            m, D = worlds[i].copy(), np.eye(3)
        if i in turn:   # a turn about the joint itself, its axis as the posed parent carries it
            m = m.copy()
            m[:3, :3] = (D @ turn[i] @ D.T) @ m[:3, :3]
        posed[i] = m
        return m
    return {i: pw(i) @ np.linalg.inv(worlds[i]) for i in range(len(js["nodes"]))}


def fist_pose(glb, deg=None, sides="LR", fingers=FINGERS):
    """{key: [x, y, z, w]}: a fist in the markup's fistPose form (each bone's turn from its rest in its own glTF axes),
    every finger bone turned toward the palm (the thumb across it) by FIST's angles - for posed copies of any rig"""
    js = LM._glb_json(Path(glb))
    worlds = LM._rest_worlds(js)
    deg = deg or FIST
    out = {}
    for s, hand in hand_chains(glb, js).items():
        if s not in sides:
            continue
        for f, fd in hand["fingers"].items():
            if f not in fingers:
                continue
            for k in range(3):
                K = fd["K"]
                d = unit(K[k + 1] - K[k])
                axis = np.cross(d, -back_axis(hand, f, k))
                r = worlds[fd["nodes"][k]][:3, :3]
                r = r / np.cbrt(np.linalg.det(r))
                a = unit(r.T @ unit(axis))
                t = np.radians(deg["thumb" if f == "thumb" else "other"][k]) / 2
                out[f"{f}{k + 1}_{s}"] = [float(a[0] * np.sin(t)), float(a[1] * np.sin(t)), float(a[2] * np.sin(t)),
                                         float(np.cos(t))]
    return out


def bend(glb, side="L", deg=None):
    """The fist by linear skinning (Godot's way); per finger and joint the outer side's distance to the joint, posed
    over rest (1 = kept, below 1 = the outer side sinks in), its worst and its median; and the share of the
    finger's skin that moves rigidly with one bone."""
    js, bin_ = G._read(Path(glb))
    hand = hand_chains(glb, js)[side]
    prims = skin_prims(js, bin_)
    S = fist_worlds(hand, js, deg)
    pos = np.concatenate([p["pos"] for p in prims])
    jn = np.concatenate([p["jn"] for p in prims])
    w = np.concatenate([p["w"] for p in prims])
    Ms = np.stack([S[int(n)] for n in range(len(js["nodes"]))])
    posed = np.zeros_like(pos)
    for c in range(4):
        M = Ms[jn[:, c]]
        posed += w[:, c:c + 1] * (np.einsum("nij,nj->ni", M[:, :3, :3], pos) + M[:, :3, 3])
    out = {}
    for f, fd in hand["fingers"].items():
        K = fd["K"]
        s, d = _along(pos, K)
        others = [_chain_dist(pos, g["K"]) for g2, g in hand["fingers"].items() if g2 != f]
        r = finger_radius(hand, f, pos, np.ones(len(pos)))
        mine = (d < 1.8 * r) & (d < np.min(others, axis=0) * .8)
        res = {}
        for k in (0, 1, 2) if f != "thumb" else (1, 2):
            pivot = S[fd["nodes"][k]] @ np.append(K[k], 1)
            b = back_axis(hand, f, k)
            near = mine & (np.abs(s - k) < .35) & (((pos - K[k]) @ b) > 0)
            if near.sum() < 3:
                continue
            r0 = np.linalg.norm(pos[near] - K[k], axis=1)
            r1 = np.linalg.norm(posed[near] - pivot[:3], axis=1)
            q = r1 / np.maximum(r0, 1e-9)
            res[["mcp", "pip", "dip"][k]] = {"worst": round(float(q.min()), 3), "median": round(float(np.median(q)), 3),
                                              "outer_mm": round(float(np.median(r0)) * 1000, 2),
                                              "lost_mm": round(float(np.median(r0 - r1)) * 1000, 2)}
        out[f] = res
    return out, posed


def _ray_tris(o, d, A, B, C):
    """distances along the ray o + t d to the triangles it crosses (t > 0), sorted"""
    e1, e2 = B - A, C - A
    pv = np.cross(d, e2)
    det = (e1 * pv).sum(1)
    ok = np.abs(det) > 1e-14
    inv = np.where(ok, 1 / np.where(ok, det, 1), 0)
    tv = o - A
    u = (tv * pv).sum(1) * inv
    qv = np.cross(tv, e1)
    v = (d * qv).sum(1) * inv
    t = (e2 * qv).sum(1) * inv
    hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-9)
    return np.sort(t[hit])


def hand_tris(prims, centre, radius):
    """the triangles (A, B, C arrays) within radius of a point"""
    out = []
    for p in prims:
        if p["tris"] is None:
            continue
        T = p["pos"][p["tris"]]
        near = (np.linalg.norm(T - centre, axis=2) < radius).any(1)
        out.append(T[near])
    T = np.concatenate(out) if out else np.zeros((0, 3, 3))
    return T[:, 0], T[:, 1], T[:, 2]


def depth(glb, side="L"):
    """{joint: share from the back's skin to the palm's (0 back, 1 palm), thickness mm} for every finger joint"""
    js, bin_ = G._read(Path(glb))
    hand = hand_chains(glb, js)[side]
    prims = skin_prims(js, bin_)
    A, B, C = hand_tris(prims, hand["H"], hand["hl"] * 3)
    out = {}
    for f, fd in hand["fingers"].items():
        for k in range(3):
            P = fd["K"][k]
            b = back_axis(hand, f, k)
            up, down = _ray_tris(P, b, A, B, C), _ray_tris(P, -b, A, B, C)
            if not len(up) or not len(down):
                out[f"{f}{k + 1}"] = None
                continue
            out[f"{f}{k + 1}"] = {"from_back": round(float(up[0] / (up[0] + down[0])), 2),
                                  "thick_mm": round(float(up[0] + down[0]) * 1000, 2),
                                  "inside": bool(len(up) % 2 == 1)}
    return out


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["apply", "profile", "bend", "depth"])
    ap.add_argument("glb")
    ap.add_argument("out", nargs="?")
    ap.add_argument("--band", type=float, default=BAND)
    ap.add_argument("--band-mcp", type=float, default=BAND_MCP)
    ap.add_argument("--side", default="L")
    a = ap.parse_args()
    if a.cmd == "apply":
        print(json.dumps(reweight(a.glb, a.out, a.band, a.band_mcp), ensure_ascii=False))
    elif a.cmd == "profile":
        print(json.dumps(profile(a.glb, a.side), ensure_ascii=False, indent=1))
    elif a.cmd == "bend":
        print(json.dumps(bend(a.glb, a.side)[0], ensure_ascii=False, indent=1))
    else:
        print(json.dumps(depth(a.glb, a.side), ensure_ascii=False, indent=1))
