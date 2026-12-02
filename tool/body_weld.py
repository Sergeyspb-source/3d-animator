"""The skin under a rigid piece welded to its plate, its weights (2026-12-02, the user: «merge the armour with the skin so
it need not be pressed in, and stretch the cloth, the skin in the bends where the armour joins it»; «where the stretch is
greatest take the skin from under the armour by as much as it stretches - not joined right at the armour's edge, a reserve
of skin for that»).

Under the piece's plate (its rigid faces only - not a strap lying on the shirt) the skin is in three parts, by how far
along the skin it lies from the plate's edge (d) and how far it may have to come out from under it there (the reserve R):
  - the band, d < R: its weights going over from its own to the plate's as it goes in (s = d / R) - it stretches out from
    under the edge as the arm, the neck, the waist move away from the plate;
  - the seam, the band's inner row: the plate's own weights - it moves as the plate does, always under it;
  - past the seam (d > R), the deep part: the plate's weights as well.
R by place: where the skin moves as the plate does (the chest: its weights are the plate's) the least, where it moves
apart (by the arm's root, the neck, the waist) the most - R = r_min + (r_max - r_min) * how far apart their weights are.
The skin stays pressed in under the piece as body_mask.press_under leaves it (the bake: tool/blender_armour_gen.py) and
nothing is hidden. Measured on the hero goblin and the archer with a rigid plate (work/cuirass_round, 35 mm window, skin
out / holes): pressed only 750/0 and 79/0, welded and not pressed 641/3 and 130/0, the deep part hidden 419/82 and
55/19 (seen under a lifted edge: hidden, it is a hole - and on its own weights its corners at the hole's edge pulled
the drawn triangles out from under the plate: 318 holes), welded and pressed with nothing hidden 419/0 and 55/0.

Returns (deep keys [[x, y, z]...], weld {"bones": [names], "verts": [[x, y, z, i0, w0, i1, w1, i2, w2, i3, w3], ...]}) -
the keys as body_mask's (glTF thousandths of the mesh's own place at rest), every key under the plate in the weld. The game
puts the weights on the body's vertices with those keys (tool/godot/sf3d_equip.gd, <piece>.weld.json beside the mask).
"""
import heapq
from mathutils import Vector
from mathutils.kdtree import KDTree

import body_mask as BM


def _key(c):
    return (round(c.x * 1000), round(c.z * 1000), round(-c.y * 1000))


def _weights(o, v, names):
    out = {}
    for g in v.groups:
        if g.weight > 1e-4:
            nm = names[g.group]
            out[nm] = out.get(nm, 0.0) + g.weight
    t = sum(out.values()) or 1.0
    return {b: w / t for b, w in out.items()}


def _top4(w):
    top = sorted(w.items(), key=lambda x: -x[1])[:4]
    t = sum(x[1] for x in top) or 1.0
    return [(b, x / t) for b, x in top]


def weld(body, plate, r_min, r_max, reach=.06, deg=30):
    """body: the body's meshes (vertex groups by bone names, at rest); plate: the piece's rigid faces as their own object(s)
    with the piece's vertex groups. r_min, r_max: the reserve's least and most, in the scene's units."""
    pts, H = BM._under(body, plate, r_max, reach, deg)
    under = {k for k, _p, _n, u in pts if u}
    if not under:
        return [], {"bones": [], "verts": []}
    # the graph of the body's keys (a place split in two vertices - a seam of the unwrap - is one key)
    pos, own, nb = {}, {}, {}
    for o in body:
        W = o.matrix_world
        names = [g.name for g in o.vertex_groups]
        ks = [_key(v.co) for v in o.data.vertices]
        for v, k in zip(o.data.vertices, ks):
            if k not in pos:
                pos[k] = W @ v.co
                own[k] = _weights(o, v, names)
        for e in o.data.edges:
            a, b = ks[e.vertices[0]], ks[e.vertices[1]]
            if a != b:
                nb.setdefault(a, set()).add(b)
                nb.setdefault(b, set()).add(a)
    # how far in from the plate's edge along the skin (from the skin under it next to skin not under it)
    dist = {}
    heap = []
    for k in under:
        for j in nb.get(k, ()):
            if j not in under:
                d0 = .5 * (pos[k] - pos[j]).length
                if d0 < dist.get(k, 1e9):
                    dist[k] = d0
                    heapq.heappush(heap, (d0, k))
    while heap:
        d, k = heapq.heappop(heap)
        if d > dist.get(k, 1e9):
            continue
        for j in nb.get(k, ()):
            if j in under:
                nd = d + (pos[k] - pos[j]).length
                if nd < dist.get(j, 1e9):
                    dist[j] = nd
                    heapq.heappush(heap, (nd, j))
    # the plate's weights over each place: its nearest vertex's
    pv, pw = [], []
    for o in plate:
        names = [g.name for g in o.vertex_groups]
        for v in o.data.vertices:
            pv.append(o.matrix_world @ v.co)
            pw.append(_weights(o, v, names))
    kd = KDTree(len(pv))
    for i, q in enumerate(pv):
        kd.insert(q, i)
    kd.balance()
    plw = {k: pw[kd.find(pos[k])[1]] for k in under if k in dist}
    # the reserve by place, smoothed over the skin (a seam's row that jumped in and out made a ragged hole's edge)
    R = {}
    for k, w in plw.items():
        o_ = own[k]
        apart = 1.0 - sum(min(o_.get(b, 0.0), x) for b, x in w.items())
        R[k] = r_min + (r_max - r_min) * min(1.0, 1.5 * apart)
    for _ in range(6):
        R = {k: (r + sum(R[j] for j in nb.get(k, ()) if j in R)) / (1 + sum(1 for j in nb.get(k, ()) if j in R)) for k, r in R.items()}
    hidden = {k for k in R if dist[k] > R[k]}
    bones, bi = [], {}

    def idx(b):
        if b not in bi:
            bi[b] = len(bones)
            bones.append(b)
        return bi[b]

    verts = []
    for k in R:
        seam = k in hidden or any(j in hidden for j in nb.get(k, ()))
        s = 1.0 if seam else max(0.0, min(1.0, dist[k] / R[k]))
        w = {}
        for b, x in own[k].items():
            w[b] = w.get(b, 0.0) + x * (1 - s)
        for b, x in plw[k].items():
            w[b] = w.get(b, 0.0) + x * s
        e = list(k)
        top = _top4(w)
        while len(top) < 4:
            top.append((top[0][0], 0.0))
        for b, x in top:
            e += [idx(b), round(x, 4)]
        verts.append(e)
    print("BODY_WELD under", len(under), "deep", len(hidden), "band and seam", len(verts) - len(hidden),
          "reserve mm (of 1750)", round(min(R.values()) / H * 1750, 1), "-", round(max(R.values()) / H * 1750, 1), flush=True)
    return [list(k) for k in sorted(hidden)], {"bones": bones, "verts": verts}
