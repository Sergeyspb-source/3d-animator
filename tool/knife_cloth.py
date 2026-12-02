"""The cloth finish of a coat, a tunic, a vest or a skirt cut with the knife and fitted (blender_knife_fit.py), without
Blender, on the fitted GLB and its mask (pilot «outfit from a dressed model», 2026-12-02,
docs/Solve problems/2026-12-02_outfit-from-model):

1. skirt: below the hips never inside the body (per height and angle round the pelvis the hull of the body's outline,
   convex in each row, never narrower going down; the push read on the outer side, smoothed over 1.5 cm and given to
   the inner wall) - a broad goblin's hips came out through a skirt carried over from a narrower body;
2. skirt weights: mostly the hips', more and more its side's thigh going down, more in front - all on the hips, the
   legs went through it in a stride;
3. collar: off the head's and the jaw's own bones onto the neck, then partly with the head again (its share growing up
   the collar to `collar_share`) - the chin dipping in a jump or a strike went through a collar fixed to the neck;
4. face: the piece's faces in front of the neck above the body's chin (a scarf's top) dropped, and no mask key on the
   face - the mask hid the lips and a hole opened into the mouth;
5. small loose islands dropped (a scrap of a scarf floating before the face);
6. cover mask: the body's skin the piece lies over (out along the skin's normal within `cover_reach` of the height)
   hidden, a band of `cover_keep` kept by the edges (cuffs, collar, hem: no holes as the cloth rides up).

finish(piece, mask, rigged, landmarks, kind) changes piece and mask in place and returns a report."""
import json

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

import glb_edit as GE

SKIRT_KINDS = ("tunic", "vest", "skirt")
COLLAR_KINDS = ("tunic", "vest")
BODY_BONES = {"Hips", "Spine", "Spine1", "Spine2", "Neck", "LeftShoulder", "RightShoulder", "LeftArm", "RightArm", "LeftForeArm",
              "RightForeArm", "LeftHand", "RightHand", "LeftUpLeg", "RightUpLeg", "LeftLeg", "RightLeg"}


def smoothstep(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def _short(n):
    return n.split(":")[-1]


def body_mesh(rigged):
    """the character's skin (its biggest skinned primitive): positions, faces"""
    _, _, prims = GE.load(rigged)
    q = max(prims, key=lambda q: len(q["V"]))
    return q["V"], q["F"]


def _reweight(q, i, w):
    top = sorted(w.items(), key=lambda x: -x[1])[:4]
    s = sum(x[1] for x in top) or 1
    q["J"][i] = [x[0] for x in top] + [0] * (4 - len(top))
    q["W"][i] = [x[1] / s for x in top] + [0] * (4 - len(top))


def skirt(prims, B, L, H, gap=.004, leg_share=.35):
    jt = L["joints"]
    hips = np.array(jt["hips"])
    P, F = GE.joined(prims)
    hemy, top = P[:, 1].min(), hips[1] + .02 * H
    if hemy > hips[1] - .03 * H:
        return {"skirt": False}
    Q = B[(B[:, 1] < top + .02 * H) & (B[:, 1] > hemy - .02 * H)]
    rel = Q - hips
    rq, aq = np.hypot(rel[:, 0], rel[:, 2]), np.arctan2(rel[:, 0], rel[:, 2])
    keep = rq < .35 * H
    Q, rq, aq = Q[keep], rq[keep], aq[keep]
    NR, NT = 40, 72
    ri = np.clip(np.round((top - Q[:, 1]) / (top - hemy) * NR).astype(int), 0, NR)
    ti = ((aq + np.pi) / (2 * np.pi) * NT).astype(int) % NT
    hull = np.zeros((NR + 1, NT))
    np.maximum.at(hull, (ri, ti), rq)
    hull = np.maximum(hull, np.maximum(np.roll(hull, 1, 1), np.roll(hull, -1, 1)))
    for i in range(1, NR + 1):
        hull[i] = np.maximum(hull[i], hull[i - 1])

    def hull_at(y, a):
        x = np.clip((top - y) / (top - hemy) * NR, 0, NR)
        i0 = np.floor(x).astype(int)
        i1 = np.minimum(i0 + 1, NR)
        f = x - i0
        t = (a + np.pi) / (2 * np.pi) * NT
        j0 = np.floor(t).astype(int) % NT
        j1 = (j0 + 1) % NT
        g = t - np.floor(t)
        return (hull[i0, j0] * (1 - g) + hull[i0, j1] * g) * (1 - f) + (hull[i1, j0] * (1 - g) + hull[i1, j1] * g) * f

    relP = P - hips
    rp, ap = np.hypot(relP[:, 0], relP[:, 2]), np.arctan2(relP[:, 0], relP[:, 2])
    fade = smoothstep(top, hips[1] - .03 * H, P[:, 1])
    need = np.maximum(0, hull_at(P[:, 1], ap) + gap * H / .947 - rp) * fade
    vn, wid = GE.welded_normals(P, F)
    radial = np.stack([relP[:, 0], np.zeros(len(P)), relP[:, 2]], 1) / np.maximum(rp, 1e-6)[:, None]
    outer = (vn * radial).sum(1) > .2
    sm = np.zeros(len(P))
    if outer.any():
        Po, no = P[outer], need[outer]
        to = cKDTree(Po)
        r = .015 * H / .947
        for i, lst in enumerate(to.query_ball_point(P, 2 * r)):
            if lst:
                w = np.exp(-(np.linalg.norm(Po[lst] - P[i], axis=1) / r) ** 2)
                sm[i] = max((w * no[lst]).sum() / w.sum(), .7 * no[lst].max())
        _, k = to.query(P[~outer])
        sm[~outer] = sm[outer][k]   # (the inner wall as its nearest outer vertex: else its darker inside came out)
    newP = P + radial * sm[:, None]
    # weights below the hips: the hips', its side's thigh more and more going down, more in front
    o = 0
    rew = 0
    for q in prims:
        n = len(q["V"])
        q["V"] = newP[o:o + n]
        q["moved"] = sm[o:o + n] > 1e-6
        names = [_short(s) for s in q["names"]]
        iH, iL, iR = (names.index(b) if b in names else None for b in ("Hips", "LeftUpLeg", "RightUpLeg"))
        if None not in (iH, iL, iR):
            for i in np.where(q["V"][:, 1] < hips[1])[0]:
                y = q["V"][i, 1]
                t = np.clip((hips[1] - y) / max(1e-6, hips[1] - hemy), 0, 1)
                rx, rz = q["V"][i, 0] - hips[0], q["V"][i, 2] - hips[2]
                ang, r = np.arctan2(rx, rz), max(1e-6, np.hypot(rx, rz))
                kk = leg_share * min(1, 1.6 * t) * (.5 + .5 * np.cos(ang))
                sL = np.clip(.5 + rx / r, 0, 1)
                new = {iH: 1 - kk, iL: kk * sL, iR: kk * (1 - sL)}
                b0 = smoothstep(0, .35, t)
                old = {}
                for k in range(4):
                    if q["W"][i, k] > 0:
                        old[q["J"][i, k]] = old.get(q["J"][i, k], 0) + q["W"][i, k]
                tot = sum(old.values()) or 1
                _reweight(q, i, {j: old.get(j, 0) / tot * (1 - b0) + new.get(j, 0) * b0 for j in set(old) | set(new)})
                rew += 1
        o += n
    return {"skirt": True, "pushed": int((sm > 1e-6).sum()), "push_max_mm": round(float(sm.max() / H * 1750), 1), "reweighted": rew}


def collar(prims, L, H, share=.4, r=.09):
    jt = L["joints"]
    neck, head = np.array(jt["neck"]), np.array(jt["head"])
    moved = joined = 0
    for q in prims:
        names = [_short(s) for s in q["names"]]
        iN, iH = (names.index(b) if b in names else None for b in ("Neck", "Head"))
        if iN is None:
            continue
        V = q["V"]
        s = share * smoothstep(neck[1] - .015 * H, head[1] + .01 * H, V[:, 1]) * (np.hypot(V[:, 0] - neck[0], V[:, 2] - neck[2]) < r * H)
        for i in range(len(V)):
            w = {}
            for k in range(4):
                if q["W"][i, k] <= 0:
                    continue
                j = q["J"][i, k] if names[q["J"][i, k]] in BODY_BONES else iN   # (the head's, the jaw's, the face's: onto the neck)
                moved += j != q["J"][i, k]
                w[j] = w.get(j, 0) + q["W"][i, k]
            if iH is not None and s[i] > .005:
                w = {j: v * (1 - s[i]) for j, v in w.items()}
                w[iH] = w.get(iH, 0) + s[i]
                joined += 1
            _reweight(q, i, w)
    return {"weights_to_neck": int(moved), "collar_with_head": int(joined)}


def face(prims, J, views, B, L, H, mask_keys, near=.025, below=.005):
    chin, neck = L["marks"]["chin"], L["joints"]["neck"]
    head = B[B[:, 1] > chin[1] - .01 * H / .947]
    bt = cKDTree(head) if len(head) else None
    dropped = 0
    for q in prims:
        if bt is None:
            break
        C = q["V"][q["F"]].mean(1)
        d, _ = bt.query(C)
        bad = (C[:, 1] > chin[1] - below * H / .947) & (C[:, 2] > neck[2]) & (d < near * H / .947)
        if bad.any():
            q["F"] = q["F"][~bad]
            dropped += int(bad.sum())
    keep = [k for k in mask_keys if not (len(k) == 3 and k[1] / 1000 > chin[1] - .015 * H / .947 and k[2] / 1000 > neck[2] - .01 * H / .947)]
    return {"face_faces_dropped": dropped, "face_keys_dropped": len(mask_keys) - len(keep)}, keep


def islands(prims, min_faces=60):
    P, F = GE.joined(prims)
    if not len(F):
        return {"island_faces_dropped": 0}
    _, wid = np.unique(np.round(P / 1e-5).astype(np.int64), axis=0, return_inverse=True)
    W = wid.ravel()[F]
    n = W.max() + 1
    rows, cols = np.concatenate([W[:, 0], W[:, 1], W[:, 2]]), np.concatenate([W[:, 1], W[:, 2], W[:, 0]])
    _, lab = connected_components(coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(n, n)), directed=False)
    flab = lab[W[:, 0]]
    small = np.bincount(flab)[flab] < min_faces
    k = 0
    for q in prims:
        s = small[k:k + len(q["F"])]
        k += len(q["F"])
        q["F"] = q["F"][~s]
    return {"island_faces_dropped": int(small.sum())}


def _surface(P, F, step):
    """points over a mesh's faces about every `step` (by area), plus its vertices"""
    A, Bv, C = P[F[:, 0]], P[F[:, 1]], P[F[:, 2]]
    area = np.linalg.norm(np.cross(Bv - A, C - A), axis=1) / 2
    n = int(min(2e6, area.sum() / step ** 2))
    rng = np.random.default_rng(3)
    fi = rng.choice(len(F), n, p=area / area.sum())
    u, v = rng.random(n), rng.random(n)
    flip = u + v > 1
    u[flip], v[flip] = 1 - u[flip], 1 - v[flip]
    return np.vstack([P, A[fi] + (Bv[fi] - A[fi]) * u[:, None] + (C[fi] - A[fi]) * v[:, None]])


def cover(prims, B, BF, L, H, mask_keys, reach=.07, keep=.012):
    chin, neck = L["marks"]["chin"], L["joints"]["neck"]
    vn, _ = GE.welded_normals(B, BF)
    P, F = GE.joined(prims)
    if not len(F):
        return {"covered": 0}, mask_keys
    cloud = _surface(P, F, .0025 * H / .947)
    lo, hi = cloud.min(0) - .02, cloud.max(0) + .02
    cand = np.all((B > lo) & (B < hi), 1) & ~((B[:, 1] > chin[1] - .015 * H / .947) & (B[:, 2] > neck[2] - .01 * H / .947))
    idx = np.where(cand)[0]
    t = np.full(len(B), np.nan)
    t[idx] = GE.first_hit(B[idx] + vn[idx] * .001, vn[idx], cloud, reach * H, tol=.004)
    cov = np.isfinite(t)
    free = B[cand & ~cov] if (cand & ~cov).any() else B[~cov]
    d, _ = cKDTree(free).query(B)
    cov &= d > keep * H
    keys = {tuple(k) for k in mask_keys if len(k) == 3}
    n0 = len(keys)
    for p in np.round(B[cov] * 1000).astype(int):
        keys.add(tuple(int(x) for x in p))
    return {"covered_added": len(keys) - n0}, sorted([list(k) for k in keys]) + [k for k in mask_keys if len(k) != 3]


def finish(piece, mask, rigged, landmarks, kind, log=print) -> dict:
    """the cloth finish of a fitted piece, in place (piece GLB and its mask JSON). kind: the knife's kind."""
    if kind not in SKIRT_KINDS:
        return {"cloth_finish": "not a cloth kind"}
    L = json.loads(open(landmarks, encoding="utf-8").read())
    jt = L["joints"]
    H = jt["head_top"][1] - min(jt["heel_L"][1], jt["heel_R"][1])
    B, BF = body_mesh(rigged)
    J, views, prims = GE.load(piece)
    try:
        keys = json.loads(open(mask, encoding="utf-8").read())
    except (OSError, ValueError):
        keys = []
    rep = {}
    rep.update(skirt(prims, B, L, H))
    if kind in COLLAR_KINDS:
        rep.update(collar(prims, L, H))
    r, keys = face(prims, J, views, B, L, H, keys)
    rep.update(r)
    rep.update(islands(prims))
    # normals again only where the skirt moved (elsewhere the fit's own, hard rims kept)
    P, F = GE.joined(prims)
    vn = None
    if len(F) and any(q.get("moved") is not None and q["moved"].any() for q in prims):
        new, _ = GE.welded_normals(P, F)
        vn, o = [], 0
        for q in prims:
            n = len(q["V"])
            na = q["p"]["attributes"].get("NORMAL")
            old = GE.get(J, views, na, 3) if na is not None else new[o:o + n]
            m = q.get("moved") if q.get("moved") is not None else np.zeros(n, bool)
            vn.append(np.where(m[:, None], new[o:o + n], old))
            o += n
        vn = np.vstack(vn)
    for q in prims:
        GE.set_indices(J, views, q, q["F"])
    GE.save(piece, J, views, prims, vn)
    r, keys = cover(prims, B, BF, L, H, keys)
    rep.update(r)
    open(mask, "w", encoding="utf-8").write(json.dumps(keys))
    log("cloth finish: " + json.dumps(rep))
    return rep
