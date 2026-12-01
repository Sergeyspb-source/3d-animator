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
