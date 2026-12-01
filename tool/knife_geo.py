"""The knife's geometry, shared by blender_knife.py (the cut) and blender_knife_fit.py (the wall, the fit): pure
mathutils / bmesh, imported inside Blender (the scripts put tool/ on sys.path). The same circle and plane are worked out
in the page (tool/knife_editor.html, knifeGeom), so the preview and the exact cut agree.

A knife is three points on the model (glTF axes: Y up). They give a plane and the circle through them (the
circumscribed circle); the knife cuts only inside that disc and a margin round it (`margin`, a share of the radius),
so a cut round a forearm does not go on through the body beside it. With `normal` given (the page's «square to the
bone»), the plane is turned square to it through the points' middle and the points are put on it first; with `disc`
({c, n, r}: the page's «square to the bone» — the circle centred on the bone's line, out to the farthest point) the
circle is taken as given."""
import math

from mathutils import Vector

G2B = lambda p: Vector((p[0], -p[2], p[1]))   # noqa: E731  glTF (Y up) -> Blender (Z up)
B2G = lambda p: [p[0], p[2], -p[1]]           # noqa: E731


def circle(a, b, c):
    """Centre, normal and radius of the circle through three points (None for points in a line)."""
    ab, ac = b - a, c - a
    n = ab.cross(ac)
    nn = n.length_squared
    if nn < 1e-18:
        return None
    centre = a + (ac.length_squared * n.cross(ab) + ab.length_squared * ac.cross(n)) / (2 * nn)
    return centre, n.normalized(), (a - centre).length


def knife(k):
    """{p: [3 points], normal?, disc?, margin?} (glTF) -> {c, n, r, R} in Blender axes (R: the radius it cuts to), or
    None. disc {c, n, r}: the circle given whole (the page's «square to the bone»: centred on the bone's line)."""
    if k.get("disc"):
        d = k["disc"]
        n = G2B(d["n"])
        if n.length > 1e-9:
            r = float(d["r"])
            return {"c": G2B(d["c"]), "n": n.normalized(), "r": r, "R": r * (1 + float(k.get("margin", .08)))}
    a, b, c = (G2B(p) for p in k["p"])
    if k.get("normal"):
        n = G2B(k["normal"])
        if n.length > 1e-9:
            n.normalize()
            m = (a + b + c) / 3
            a, b, c = (p - n * (p - m).dot(n) for p in (a, b, c))
    got = circle(a, b, c)
    if got is None:
        return None
    centre, n, r = got
    if k.get("normal") and G2B(k["normal"]).dot(n) < 0:
        n = -n
    return {"c": centre, "n": n, "r": r, "R": r * (1 + float(k.get("margin", .08)))}


def in_disc(kf, p, slack=0.0):
    d = (p - kf["c"]).dot(kf["n"])
    return (p - kf["n"] * d - kf["c"]).length <= kf["R"] + slack


# ---------------------------------------------------------------------------------------------- a cut by points
# A flat disc cannot follow a knee, a skirt's hem over a thigh or an armhole under a pauldron: the plane goes through
# the model's other folds there, or misses the line between two plates. A cut by points («a line by points», as the
# mouth's line in the face markup) is points clicked on the surface round the piece, in order (a closed line). Between
# two of them the cut runs along the surface in the plane through both that holds the surface's normal there (square to
# the skin, so it does not slip along it). The spans are joined into one sign field near the line: each point near it
# takes the side of its nearest span's plane; the cut is that field's zero, so it is closed wherever the line is closed
# (a plane per span with its own bisect left gaps at the corners). Only the field's pieces that pass through the
# clicked points are cut: the planes cross other folds near the line too.
def is_path(k):
    return isinstance(k, dict) and k.get("type") == "path"


def _seg_dist(p, a, b):
    ab = b - a
    t = max(0.0, min(1.0, (p - a).dot(ab) / max(ab.length_squared, 1e-18)))
    return (p - a - ab * t).length


def path_cut(bm, pts, layer, mark, edge, eps, layers=True):
    """Cut bm along a closed line of surface points (Blender axes, in order round the piece): the edges where the side
    field changes sign near the line split at the crossing (UVs and weights interpolated by bmesh), the crossings joined
    across each face, the new edges marked (edge[layer] = mark). -> (report, [(point, plane point, plane normal)] of
    the cut's points, for the cleaning's «made by a knife» test)."""
    import bmesh
    from mathutils.bvhtree import BVHTree
    from mathutils.kdtree import KDTree
    bm.normal_update()
    bvh = BVHTree.FromBMesh(bm)
    P, N = [], []
    for p in pts:   # on the surface, with its normal over a few triangles round it
        loc, n, _fi, _d = bvh.find_nearest(p)
        if loc is None or (P and (loc - P[-1]).length < .5 * edge):
            continue
        acc = Vector()
        for _l, n2, _i, _d2 in bvh.find_nearest_range(loc, 2.5 * edge):
            acc += n2
        P.append(loc)
        N.append(acc.normalized() if acc.length > 1e-9 else n)
    if len(P) > 3 and (P[0] - P[-1]).length < .5 * edge:
        P.pop()
        N.pop()
    if len(P) < 3:
        return {"ok": False, "path": True, "why": "points"}, []
    cen = sum(P, Vector()) / len(P)
    spans = []   # (a, b, plane normal, reach)
    for i in range(len(P)):
        a, b = P[i], P[(i + 1) % len(P)]
        u = b - a
        L = u.length
        if L < 1e-9:
            continue
        u = u / L
        nn = N[i] + N[(i + 1) % len(P)]
        if nn.length < 1e-9 or abs(nn.normalized().dot(u)) > .97:
            nn = (a + b) / 2 - cen
        nn = nn - u * nn.dot(u)
        if nn.length < 1e-9:
            continue
        spans.append((a, b, u.cross(nn).normalized(), max(.6 * L, 6 * edge)))
    bm.verts.ensure_lookup_table()
    bm.verts.index_update()
    kd = KDTree(len(bm.verts))
    for v in bm.verts:
        kd.insert(v.co, v.index)
    kd.balance()
    cand = set()
    for a, b, _m, r in spans:
        for _co, i, _d in kd.find_range((a + b) / 2, (a - b).length / 2 + r):
            cand.add(i)
    F, OWN = {}, {}
    for i in cand:
        v = bm.verts[i]
        best, bd = None, 1e18
        for s in spans:
            d = _seg_dist(v.co, s[0], s[1])
            if d < bd:
                best, bd = s, d
        if bd > best[3]:
            continue
        f = (v.co - best[0]).dot(best[2])
        F[v] = f if abs(f) > eps else eps
        OWN[v] = best
    faces = {f for v in F for f in v.link_faces if all(w in F for w in f.verts)}
    cross, seg_faces = {}, []
    for f in faces:
        es = []
        for lp in f.loops:
            e = lp.edge
            v0, v1 = e.verts
            if (F[v0] > 0) != (F[v1] > 0):
                es.append(e)
                if e not in cross:
                    t = F[v0] / (F[v0] - F[v1])
                    cross[e] = (v0, t, v0.co.lerp(v1.co, t))
        if len(es) >= 2:
            seg_faces.append((f, [(es[k], es[k + 1]) for k in range(0, len(es) - 1, 2)]))
    par = {e: e for e in cross}

    def find(x):
        while par[x] is not x:
            par[x] = par[par[x]]
            x = par[x]
        return x
    deg = dict.fromkeys(cross, 0)
    for _f, prs in seg_faces:
        for ea, eb in prs:
            par[find(ea)] = find(eb)
            deg[ea] += 1
            deg[eb] += 1
    comps = {}
    for e in cross:
        comps.setdefault(find(e), []).append(e)
    tol = 3 * edge
    hits = {}
    for r, es in comps.items():
        kc = KDTree(len(es))
        for j, e in enumerate(es):
            kc.insert(cross[e][2], j)
        kc.balance()
        hits[r] = sum(1 for p in P if kc.find(p)[2] <= tol)
    best = max(hits.values(), default=0)
    if not best:
        return {"ok": False, "path": True, "why": "no line", "points": len(P)}, []
    need = (len(P) + 1) // 2
    chosen = [r for r, h in hits.items() if h >= need] or [r for r, h in hits.items() if h == best]
    # and every other closed line in the strip: the layers under the clicked one (a generated model is one shell: the
    # chain mail's hem fused to the breastplate under the armhole, a plate's inside reached through a rust hole); cut
    # on the clicked layer alone, the arm and the thigh stayed on by them. A closed line never leaves a slit, it only
    # parts; even one of a few triangles (the mail's links are threads of that size)
    def length(es):   # the line's length: its segments across the faces
        on = set(es)
        return sum((cross[ea][2] - cross[eb][2]).length for _f, prs in seg_faces for ea, eb in prs if ea in on and eb in on)
    closed_r = {r for r, es in comps.items() if all(deg[e] == 2 for e in es)}
    if layers:
        chosen += [r for r in comps if r not in chosen and r in closed_r]
    newv = {}
    out_pts = []
    for r in chosen:
        for e in comps[r]:
            v0, t, p = cross[e]
            own = OWN.get(v0) or OWN.get(e.other_vert(v0))
            _ne, nv = bmesh.utils.edge_split(e, v0, t)
            nv.co = p
            newv[e] = nv
            out_pts.append((p.copy(), own[0], own[2]))
    marked = 0
    for _f, prs in seg_faces:
        for ea, eb in prs:
            if ea not in newv or eb not in newv:
                continue
            va, vb = newv[ea], newv[eb]
            ff = next((g for g in va.link_faces if vb in g.verts), None)
            if ff is None or any(vb in e.verts for e in va.link_edges):
                continue
            try:
                _nf, nl = bmesh.utils.face_split(ff, va, vb)
            except ValueError:
                continue
            nl.edge[layer] = mark
            marked += 1
    closed = all(deg[e] == 2 for r in chosen for e in comps[r])
    return {"ok": True, "path": True, "points": len(P), "points_on": sum(hits[r] for r in chosen), "closed": closed,
            "edges": marked, "lines": [round(length(comps[r]), 4) for r in chosen]}, out_pts


# ---------------------------------------------------------------------------------------------- open edges, loops
def boundary_edges(bm):
    return [e for e in bm.edges if len(e.link_faces) == 1]


def loops(bm):
    """The open edges' chains, each a list of verts in order (closed when the last meets the first)."""
    edges = boundary_edges(bm)
    by_v = {}
    for e in edges:
        for v in e.verts:
            by_v.setdefault(v, []).append(e)
    seen, out = set(), []
    for e0 in edges:
        if e0 in seen:
            continue
        seen.add(e0)
        chain = [e0.verts[0], e0.verts[1]]
        for end in (1, 0):   # grow from both ends
            while True:
                v = chain[-1] if end else chain[0]
                nxt = [e for e in by_v.get(v, ()) if e not in seen]
                if not nxt:
                    break
                e = nxt[0]
                seen.add(e)
                w = e.other_vert(v)
                if end:
                    chain.append(w)
                else:
                    chain.insert(0, w)
                if w is (chain[0] if end else chain[-1]):
                    break
        closed = len(chain) > 2 and chain[0] is chain[-1]
        if closed:
            chain.pop()
        out.append((chain, closed))
    return out


def perimeter(chain, closed=True):
    s = sum((chain[i + 1].co - chain[i].co).length for i in range(len(chain) - 1))
    return s + ((chain[-1].co - chain[0].co).length if closed and len(chain) > 2 else 0.0)


def mean_edge(bm, edges=None):
    es = edges if edges is not None else bm.edges
    s, k = 0.0, 0
    for e in es:
        s += e.calc_length()
        k += 1
    return s / k if k else 0.0


# ---------------------------------------------------------------------------------------------- the wall
def orient_out(bm, outward):
    """Every face turned to face outward(point) (a vector from the inside to the point): a generated model's sheet
    has faces wound either way here and there. Returns how many were turned."""
    import bmesh
    flip = []
    for f in bm.faces:
        f.normal_update()
        if f.normal.dot(outward(f.calc_center_median())) < 0:
            flip.append(f)
    if flip:
        bmesh.ops.reverse_faces(bm, faces=flip)
        for f in flip:
            f.normal_update()
    return len(flip)


def vertex_out(bm, outward, smooth=2):
    """A smooth outward direction per vertex: its faces' normals (all facing out), averaged over its neighbours."""
    nd = {}
    for v in bm.verts:
        acc = Vector()
        for f in v.link_faces:
            acc += f.normal * f.calc_area()
        if acc.length < 1e-12:
            acc = outward(v.co)
        nd[v] = acc.normalized() if acc.length > 1e-12 else Vector((0, 0, 1))
    for _ in range(smooth):
        new = {}
        for v in bm.verts:
            acc = nd[v] * 2
            for e in v.link_edges:
                acc += nd[e.other_vert(v)]
            new[v] = acc.normalized() if acc.length > 1e-12 else nd[v]
        nd = new
    return nd


def make_wall(bm, thick, outward, inner_mat=None):
    """The sheet (one shell cut out of a generated model) given a thickness: an inner copy `thick` in along each
    vertex's smooth outward direction, faces turned the other way, and a rim of quads joining the two along every open
    edge, so a piece is seen from inside and at its edges (no paper-thin see-through plate). The inner wall's faces
    keep the outer ones' UVs (their colour from the same texels) and get material inner_mat if given; the rim's UVs come
    from its outer edge. Returns {inner, rim} counts."""
    import bmesh
    orient_out(bm, outward)
    nd = vertex_out(bm, outward)
    uv = bm.loops.layers.uv.active
    outer_faces = list(bm.faces)
    open_edges = boundary_edges(bm)
    twin = {}
    dl = bm.verts.layers.deform.active
    for v in list(bm.verts):
        w = bm.verts.new(v.co - nd[v] * thick)
        if dl is not None:   # the skin weights (the inner wall moves as the outer one)
            for k, x in v[dl].items():
                w[dl][k] = x
        twin[v] = w
    n_in = 0
    for f in outer_faces:
        vs = [twin[v] for v in reversed(f.verts)]
        try:
            g = bm.faces.new(vs)
        except ValueError:
            continue
        g.material_index = f.material_index if inner_mat is None else inner_mat   # (copy_from() is not used: in
        g.smooth = f.smooth                                                           #  Blender 5.2 it killed the source)
        if uv is not None:
            for lg, lf in zip(g.loops, reversed(f.loops)):
                lg[uv].uv = lf[uv].uv
        n_in += 1
    n_rim = 0
    for e in open_edges:
        f = e.link_faces[0]
        # the face's own order along the edge (a, b): the rim quad (b, a, a', b') then faces out of the edge
        lp = next(l for l in f.loops if l.edge is e)
        a, b = lp.vert, lp.link_loop_next.vert
        try:
            g = bm.faces.new((b, a, twin[a], twin[b]))
        except ValueError:
            continue
        g.material_index, g.smooth = f.material_index, f.smooth
        if uv is not None:
            ua, ub = lp[uv].uv.copy(), lp.link_loop_next[uv].uv.copy()
            for lg in g.loops:
                lg[uv].uv = ua if lg.vert in (a, twin[a]) else ub
        n_rim += 1
    bm.normal_update()
    return {"inner": n_in, "rim": n_rim}


def smoothstep(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def angle_at(f, v):
    """The angle of face f at its vertex v (radians)."""
    for lp in f.loops:
        if lp.vert is v:
            return lp.calc_angle()
    return math.pi
