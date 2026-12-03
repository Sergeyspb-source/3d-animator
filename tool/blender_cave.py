"""Blender part of the cave build (tool/cave.py writes the job): the marching-cubes meshes -> clipped at the ground
plane by the mouth, cleaned, decimated, cut into chunks, box UVs, the rock surface, rocks / stalactites / stalagmites
scattered by the wall normals, one trimesh collision mesh (`cave_col-colonly`), light-spot markers -> GLB + a
cut-away preview from above (Workbench with back faces culled: the ceiling is seen from its back, the floors show).

    blender -b --factory-startup -P blender_cave.py -- job.json
Coordinates: the job's are Godot's (y up); Blender's z is up: (x, y, z)g -> (x, -z, y)b; the glTF export turns back.
"""
import json
import math
import random
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))
P = job["plan"]
D = np.load(job["npz"])
rnd = random.Random(P["seed"])


def g2b(a):
    a = np.asarray(a, dtype=np.float64)
    return np.stack([a[..., 0], -a[..., 2], a[..., 1]], -1)


def b2g(v):
    return [round(v[0], 4), round(v[2], 4), round(-v[1], 4)]


for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
scene = bpy.context.scene


def mesh_obj(name, verts, faces):
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in verts], [], [tuple(int(i) for i in f) for f in faces])
    me.validate()
    ob = bpy.data.objects.new(name, me)
    scene.collection.objects.link(ob)
    return ob


E = Vector(g2b(D["E"]))
N = Vector(g2b(D["n"])).normalized()
cave = mesh_obj("cave", g2b(D["cave_v"]), D["cave_f"])
frame = mesh_obj("cave_mouth", g2b(D["frame_v"]), D["frame_f"])


def weld_clean(ob, keep_share=0.01):
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)
    bmesh.ops.dissolve_degenerate(bm, edges=bm.edges, dist=1e-5)
    # drop small islands (MC crumbs)
    bm.faces.ensure_lookup_table()
    seen, islands = set(), []
    for f in bm.faces:
        if f.index in seen:
            continue
        stack, isl = [f], []
        seen.add(f.index)
        while stack:
            g = stack.pop()
            isl.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h.index not in seen:
                        seen.add(h.index)
                        stack.append(h)
        islands.append(isl)
    big = max(len(i) for i in islands)
    kill = [f for isl in islands if len(isl) < max(keep_share * big, 30) for f in isl]
    bmesh.ops.delete(bm, geom=kill, context="FACES")
    bm.to_mesh(ob.data)
    bm.free()
    return len(islands)


def clip(ob, radius):
    """cut away what is outside the ground plane (the extension past the mouth), only near the mouth"""
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    near = [f for f in bm.faces if any((v.co - E).length < radius for v in f.verts)]
    geom = list({v for f in near for v in f.verts}) + list({e for f in near for e in f.edges}) + near
    bmesh.ops.bisect_plane(bm, geom=geom, plane_co=E, plane_no=N, clear_outer=True, dist=1e-5)
    bm.to_mesh(ob.data)
    bm.free()


def orient(ob, inside_pt, want_facing_point):
    """flip all faces when a ray from a known point hits a face's back"""
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    tree = BVHTree.FromBMesh(bm)
    votes = 0
    for k in range(40):
        d = Vector((rnd.uniform(-1, 1), rnd.uniform(-1, 1), rnd.uniform(-1, 1))).normalized()
        o = inside_pt if want_facing_point else inside_pt
        hit = tree.ray_cast(o, d)
        if hit[0] is not None:
            votes += 1 if hit[1].dot(d) < 0 else -1
    if votes < 0:
        bmesh.ops.reverse_faces(bm, faces=bm.faces)
        bm.to_mesh(ob.data)
    bm.free()
    return votes


t0 = P["tunnels"][0]
pin = Vector(g2b(np.array(t0["points"][0]) + np.array([0, 0.55 * t0["radius"][0], 0]) +
                 (np.array(t0["points"][1]) - np.array(t0["points"][0])) * 0.5))
r0 = max(t["radius"][0] for t in P["tunnels"])
clip(cave, 6 * r0 + 6)
weld_clean(cave)
v_cave = orient(cave, pin, True)
weld_clean(frame, keep_share=0.05)
fc = Vector(np.mean([tuple(v.co) for v in frame.data.vertices], axis=0))
# the frame: rays from inside its own solid are rare; test from far outside instead
bm = bmesh.new()
bm.from_mesh(frame.data)
tree = BVHTree.FromBMesh(bm)
votes = 0
for k in range(40):
    d = Vector((rnd.uniform(-1, 1), rnd.uniform(-1, 1), rnd.uniform(0.2, 1))).normalized()
    o = fc + d * 40
    hit = tree.ray_cast(o, -d)
    if hit[0] is not None:
        votes += 1 if hit[1].dot(-d) < 0 else -1
if votes < 0:
    bmesh.ops.reverse_faces(bm, faces=bm.faces)
    bm.to_mesh(frame.data)
bm.free()

# ------------------------------------------------------------------ smooth + decimate
for ob, target in ((cave, int(P["tris"])), (frame, max(4000, int(P["tris"]) // 6))):
    m = ob.modifiers.new("smooth", "LAPLACIANSMOOTH")
    m.iterations, m.lambda_factor, m.use_volume_preserve = 2, 0.4, True
    n = sum(len(p.vertices) - 2 for p in ob.data.polygons)
    if n > target:
        d = ob.modifiers.new("dec", "DECIMATE")
        d.ratio = target / n
    bpy.context.view_layer.objects.active = ob
    for md in list(ob.modifiers):
        bpy.ops.object.select_all(action="DESELECT")
        ob.select_set(True)
        bpy.ops.object.modifier_apply(modifier=md.name)
    for poly in ob.data.polygons:
        poly.use_smooth = True

# ------------------------------------------------------------------ material (the chosen surface) + box UVs
md = Path(job["mat_dir"])
mname = job["mat"]
tile = 4.0
try:
    tile = float(json.loads((md / f"{mname}.json").read_text(encoding="utf-8")).get("tile_m", 4.0))
except Exception:  # noqa: BLE001
    pass
mat = bpy.data.materials.new(mname)
mat.use_nodes = True
nt = mat.node_tree
bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")


def tex(kind, colour=True):
    f = md / f"{mname}_{kind}.png"
    if not f.exists():
        return None
    n = nt.nodes.new("ShaderNodeTexImage")
    n.image = bpy.data.images.load(str(f))
    if not colour:
        n.image.colorspace_settings.name = "Non-Color"
    return n


a = tex("albedo")
if a:
    nt.links.new(a.outputs["Color"], bsdf.inputs["Base Color"])
r = tex("roughness", False)
if r:
    nt.links.new(r.outputs["Color"], bsdf.inputs["Roughness"])
nm = tex("normal", False)
if nm:
    nn = nt.nodes.new("ShaderNodeNormalMap")
    nn.inputs["Strength"].default_value = 1.2
    nt.links.new(nm.outputs["Color"], nn.inputs["Color"])
    nt.links.new(nn.outputs["Normal"], bsdf.inputs["Normal"])


def box_uv(ob, scale=1.0 / tile):
    me = ob.data
    uv = me.uv_layers.new(name="UVMap")
    mw = ob.matrix_world
    for poly in me.polygons:
        n = poly.normal
        ax = max(range(3), key=lambda i: abs(n[i]))
        for li in poly.loop_indices:
            co = mw @ me.vertices[me.loops[li].vertex_index].co
            if ax == 0:
                u, v = co.y * (1 if n.x > 0 else -1), co.z
            elif ax == 1:
                u, v = co.x * (-1 if n.y > 0 else 1), co.z
            else:
                u, v = co.x, co.y * (1 if n.z > 0 else -1)
            uv.data[li].uv = (u * scale, v * scale)


for ob in (cave, frame):
    ob.data.materials.append(mat)
    box_uv(ob)

# ------------------------------------------------------------------ scatter
cave_bm = bmesh.new()
cave_bm.from_mesh(cave.data)
cave_bm.faces.ensure_lookup_table()
tree = BVHTree.FromBMesh(cave_bm)


def proto_rock(name, seed, sub=2):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=sub, radius=1.0)
    rr = random.Random(seed)
    for v in bm.verts:
        d = v.co.normalized()
        k = 1 + 0.22 * math.sin(3.1 * d.x + seed) * math.cos(2.3 * d.y - seed) + rr.uniform(-0.07, 0.07)
        v.co = d * k
        v.co.z *= 0.6 if v.co.z < 0 else 0.75
    for v in bm.verts:                    # a flat-ish bottom so it sits
        v.co.z = max(v.co.z, -0.35)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    me.materials.append(mat)
    return me


def proto_spike(name, seed, down=True):
    """a stalactite (hanging, tip at -z) or stalagmite (tip at +z), unit length, base radius 1 at z=0"""
    rr = random.Random(seed)
    bm = bmesh.new()
    sides, rings = 7, 6
    rows = []
    for k in range(rings + 1):
        t = k / rings
        rad = (1 - t) ** 1.4 * (1 + rr.uniform(-0.12, 0.12)) + 0.02
        z = -t if down else t
        off = Vector((rr.uniform(-0.05, 0.05), rr.uniform(-0.05, 0.05), 0)) * t
        rows.append([bm.verts.new(Vector((math.cos(a) * rad, math.sin(a) * rad, z)) + off)
                     for a in [i * math.tau / sides + k * 0.3 for i in range(sides)]])
    top = bm.verts.new(Vector((0, 0, 0.15 if down else -0.15)))
    tip = bm.verts.new(Vector((0, 0, -1.04 if down else 1.04)))
    for k in range(rings):
        for i in range(sides):
            a_, b_ = rows[k][i], rows[k][(i + 1) % sides]
            c_, d_ = rows[k + 1][(i + 1) % sides], rows[k + 1][i]
            bm.faces.new((a_, d_, c_, b_) if down else (a_, b_, c_, d_))
    for i in range(sides):
        a_, b_ = rows[0][i], rows[0][(i + 1) % sides]
        bm.faces.new((a_, b_, top) if down else (b_, a_, top))
        a_, b_ = rows[-1][i], rows[-1][(i + 1) % sides]
        bm.faces.new((b_, a_, tip) if down else (a_, b_, tip))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    me.materials.append(mat)
    return me


rocks_p = [proto_rock(f"rock_{k}", 3 + k * 7) for k in range(4)]
stal_p = [proto_spike(f"stalactite_{k}", 11 + k, True) for k in range(3)]
stag_p = [proto_spike(f"stalagmite_{k}", 21 + k, False) for k in range(2)]
for me in rocks_p + stal_p + stag_p:
    box_uv_ob = bpy.data.objects.new("_tmp", me)
    scene.collection.objects.link(box_uv_ob)
    box_uv(box_uv_ob, 1.0 / tile * 1.0)
    bpy.data.objects.remove(box_uv_ob)

areas = np.array([f.calc_area() for f in cave_bm.faces])
cum = np.cumsum(areas)
total = float(cum[-1])
dens = float(P.get("scatter", 1.0))
placed = {"rock": 0, "stalactite": 0, "stalagmite": 0}
scatter_root = bpy.data.objects.new("scatter", None)
scene.collection.objects.link(scatter_root)
col_extra = []
nrng = np.random.default_rng(P["seed"] + 5)


# the way through stays free: nothing that blocks within 1 m (horizontally) of any tunnel's centre line
LINES = []
for t in P["tunnels"]:
    pts = [Vector(g2b(q)) for q in t["points"]]
    LINES += list(zip(pts, pts[1:]))
for c in P["chambers"]:                 # and a way across every chamber to the tunnel ends in it
    C = Vector(g2b(c["center"]))
    for t in P["tunnels"]:
        for q in (t["points"][0], t["points"][-1]):
            Q = Vector(g2b(q))
            if (Q - C).length < c["radius"] + 3:
                LINES.append((C, Q))


def path_dist(p):
    best = 1e9
    for a, b in LINES:
        ab = Vector((b.x - a.x, b.y - a.y, 0))
        ap = Vector((p.x - a.x, p.y - a.y, 0))
        t = max(0.0, min(1.0, ap.dot(ab) / max(ab.length_squared, 1e-9)))
        best = min(best, (ap - ab * t).length)
    return best


def plane_depth(p):
    return -(p - E).dot(N)            # metres behind the ground plane (inside)


def near_wall(p, reach):
    best = 1e9
    for k in range(8):
        a_ = k * math.tau / 8
        d = Vector((math.cos(a_), math.sin(a_), 0))
        hit = tree.ray_cast(p + Vector((0, 0, 0.6)), d, reach)
        if hit[0] is not None:
            best = min(best, hit[3])
    return best


def put(me, kind, loc, rot_z, scale, collide=False):
    ob = bpy.data.objects.new(f"{kind}_{placed[kind]:03d}", me)
    scene.collection.objects.link(ob)
    ob.parent = scatter_root
    ob.location = loc
    ob.rotation_euler = (0, 0, rot_z)
    ob.scale = scale
    placed[kind] += 1
    if collide:
        col_extra.append(ob)


tries = int(total * 0.9 * dens)
for _ in range(tries):
    fi = int(np.searchsorted(cum, nrng.uniform(0, total)))
    f = cave_bm.faces[min(fi, len(cave_bm.faces) - 1)]
    u_, v_ = nrng.uniform(), nrng.uniform()
    if u_ + v_ > 1:
        u_, v_ = 1 - u_, 1 - v_
    vs = [x.co for x in f.verts[:3]]
    p = vs[0] + (vs[1] - vs[0]) * u_ + (vs[2] - vs[0]) * v_
    nz = f.normal.z
    if plane_depth(p) < 2.5:
        continue
    if nz < -0.8 and nrng.uniform() < 0.35:                         # ceiling: stalactites leave 2.1 m under them
        hit = tree.ray_cast(p - Vector((0, 0, 0.05)), Vector((0, 0, -1)), 30)
        if hit[0] is None:
            continue
        room = hit[3] - 2.1
        if room < 0.25:
            continue
        L = min(room, nrng.uniform(0.3, 1.3) * (1 + 0.5 * nrng.uniform()))
        rad = L * nrng.uniform(0.12, 0.2)
        put(stal_p[placed["stalactite"] % len(stal_p)], "stalactite", p + Vector((0, 0, 0.12)),
            nrng.uniform(0, math.tau), (rad, rad, L))
    elif nz > 0.85:                                                 # floor
        w = near_wall(p, 1.6)
        free = path_dist(p)
        if free < 1.0:
            if nrng.uniform() < 0.04:                                 # pebbles only on the way
                s = nrng.uniform(0.06, 0.13)
                put(rocks_p[placed["rock"] % len(rocks_p)], "rock", p, nrng.uniform(0, math.tau), (s, s, s * 0.7))
            continue
        if w < 0.7 and free > 1.3 and nrng.uniform() < 0.25:
            L = nrng.uniform(0.4, 1.1)
            rad = L * nrng.uniform(0.25, 0.35)
            put(stag_p[placed["stalagmite"] % len(stag_p)], "stalagmite", p - Vector((0, 0, 0.1)),
                nrng.uniform(0, math.tau), (rad, rad, L), collide=True)
        elif w < 0.9 and free > 1.2 and nrng.uniform() < 0.3:        # (bigger the farther from the way)
            s = nrng.uniform(0.25, max(0.3, min(0.7, 0.2 + 0.5 * (free - 1.0))))
            put(rocks_p[placed["rock"] % len(rocks_p)], "rock", p, nrng.uniform(0, math.tau),
                (s * nrng.uniform(0.9, 1.3), s, s * nrng.uniform(0.7, 1.0)), collide=s > 0.45)
        elif nrng.uniform() < 0.06:
            s = nrng.uniform(0.08, 0.2)
            put(rocks_p[placed["rock"] % len(rocks_p)], "rock", p, nrng.uniform(0, math.tau), (s, s, s * 0.8))

# ------------------------------------------------------------------ dressing: glowing moss, mushrooms, bones, a lair
# (plan «dress»: moss / mushrooms / bones 0..2 = none .. dense, colours, lair). Own materials (the Godot scene keeps
# them: no triplanar rock over them), no collision; every glowing clump also gets a mark for a dim light in Godot.
DR = P.get("dress") or {}
dressing = {"moss": 0, "mushrooms": 0, "bones": 0, "glow": [], "lair": None}
drng = np.random.default_rng(P["seed"] + 77)
dress_root = bpy.data.objects.new("dressing", None)
scene.collection.objects.link(dress_root)


def hex_rgb(h, fallback):
    try:
        h = h.lstrip("#")
        return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except Exception:  # noqa: BLE001
        return fallback


def lin(c):
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c)


def flat_mat(name, base, rough=0.85, glow=None, strength=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    b.inputs["Base Color"].default_value = (*lin(base), 1)
    b.inputs["Roughness"].default_value = rough
    if glow is not None:
        b.inputs["Emission Color"].default_value = (*lin(glow), 1)
        b.inputs["Emission Strength"].default_value = strength
    m.diffuse_color = (*lin(glow or base), 1)    # (the top-view preview shows this colour)
    return m


def mesh_from_bm(name, bm, mats, smooth=True):
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for m in mats:
        me.materials.append(m)
    for p in me.polygons:
        p.use_smooth = smooth
    return me


def blob(bm, centre, radius, squash=(1, 1, 1), sub=1, mat=0, jitter=0.1, rr=None):
    out = bmesh.ops.create_icosphere(bm, subdivisions=sub, radius=radius)
    for v in out["verts"]:
        k = 1 + (rr.uniform(-jitter, jitter) if rr else 0)
        v.co = Vector((v.co.x * squash[0] * k, v.co.y * squash[1] * k, v.co.z * squash[2] * k)) + Vector(centre)
    for f in {f for v in out["verts"] for f in v.link_faces}:
        f.material_index = mat


def tube(bm, pts, radius, sides=6, mat=0):
    """a tube through the points (a bone's shaft, a rib), radius per point or one"""
    rings = []
    for i, p in enumerate(pts):
        a = pts[min(i + 1, len(pts) - 1)] - pts[max(i - 1, 0)]
        a.normalize()
        u = a.orthogonal().normalized()
        w = a.cross(u)
        r = radius[i] if isinstance(radius, (list, tuple)) else radius
        rings.append([bm.verts.new(p + (u * math.cos(t) + w * math.sin(t)) * r)
                      for t in [k * math.tau / sides for k in range(sides)]])
    for i in range(len(rings) - 1):
        for k in range(sides):
            f = bm.faces.new((rings[i][k], rings[i][(k + 1) % sides], rings[i + 1][(k + 1) % sides], rings[i + 1][k]))
            f.material_index = mat
    for ring, rev in ((rings[0], True), (rings[-1], False)):
        f = bm.faces.new(ring[::-1] if rev else ring)
        f.material_index = mat


moss_col = hex_rgb(DR.get("moss_color", "#5dffa8"), (0.36, 1.0, 0.66))
mush_col = hex_rgb(DR.get("mush_color", "#76c8ff"), (0.46, 0.78, 1.0))
m_moss = flat_mat("glow_moss", (0.06, 0.16, 0.08), 0.9, moss_col, 2.2)
m_cap = flat_mat("glow_mushroom", tuple(0.35 * c for c in mush_col), 0.5, mush_col, 4.0)
m_stalk = flat_mat("mushroom_stalk", (0.72, 0.70, 0.62), 0.7)
m_bone = flat_mat("bone", (0.78, 0.73, 0.60), 0.75)
m_bed = flat_mat("lair_bedding", (0.20, 0.15, 0.09), 0.95)


def proto_moss(k):
    rr = random.Random(100 + k)
    bm = bmesh.new()
    blob(bm, (0, 0, 0), 1.0, (1.0, 0.85, 0.22), 1, 0, 0.18, rr)
    for _ in range(3):
        blob(bm, (rr.uniform(-0.8, 0.8), rr.uniform(-0.7, 0.7), 0.05), rr.uniform(0.35, 0.6), (1, 1, 0.35), 1, 0, 0.15, rr)
    return mesh_from_bm(f"moss_{k}", bm, [m_moss])


def proto_mushroom(k):
    """unit-high mushroom: stalk (material 0) and a glowing cap (material 1)"""
    rr = random.Random(200 + k)
    bm = bmesh.new()
    lean = Vector((rr.uniform(-0.12, 0.12), rr.uniform(-0.12, 0.12), 0))
    tube(bm, [Vector((0, 0, -0.05)), Vector((0, 0, 0.45)) + lean * 0.5, Vector((0, 0, 0.85)) + lean],
         [0.09, 0.075, 0.065], 6, 0)
    cap_r = (0.22, 0.32, 0.17)[k % 3]
    blob(bm, Vector((0, 0, 0.9)) + lean, cap_r, (1, 1, 0.5), 1, 1, 0.08, rr)
    return mesh_from_bm(f"mushroom_{k}", bm, [m_stalk, m_cap])


def proto_bone(kind, k):
    rr = random.Random(300 + k)
    bm = bmesh.new()
    if kind == "long":                      # a long bone, 1 m along x
        tube(bm, [Vector((-0.42, 0, 0)), Vector((0, 0, 0.01)), Vector((0.42, 0, 0))], [0.05, 0.04, 0.05], 6, 0)
        for x in (-0.47, 0.47):
            blob(bm, (x, 0.03, 0), 0.085, (1, 1.3, 0.9), 1, 0, 0.1, rr)
            blob(bm, (x, -0.04, 0), 0.07, (1, 1, 0.9), 1, 0, 0.1, rr)
    elif kind == "rib":                     # a curved rib
        pts = [Vector((math.sin(t) * 0.5, math.cos(t) * 0.5 - 0.5, 0)) for t in [i * 0.33 for i in range(7)]]
        tube(bm, pts, [0.03, 0.03, 0.028, 0.025, 0.022, 0.02, 0.015], 5, 0)
    else:                                   # an animal's skull, snout along +x
        blob(bm, (0, 0, 0), 0.16, (1.1, 0.9, 0.85), 2, 0, 0.04, rr)
        blob(bm, (0.2, 0, -0.03), 0.1, (1.4, 0.7, 0.6), 1, 0, 0.05, rr)
        blob(bm, (0.12, 0.0, -0.11), 0.07, (2.0, 0.6, 0.35), 1, 0, 0.05, rr)    # the jaw
        for s in (-1, 1):
            tube(bm, [Vector((-0.05, s * 0.12, 0.08)), Vector((-0.15, s * 0.22, 0.2)), Vector((-0.3, s * 0.26, 0.24))],
                 [0.035, 0.028, 0.012], 5, 0)                                    # horns
    return mesh_from_bm(f"bone_{kind}_{k}", bm, [m_bone])


def place(me, kind, loc, normal=Vector((0, 0, 1)), spin=0.0, scale=(1, 1, 1)):
    ob = bpy.data.objects.new(f"{kind}_{dressing.get(kind + '_n', 0):03d}", me)
    dressing[kind + "_n"] = dressing.get(kind + "_n", 0) + 1
    scene.collection.objects.link(ob)
    ob.parent = dress_root
    q = normal.to_track_quat("Z", "Y")
    ob.rotation_mode = "QUATERNION"
    from mathutils import Quaternion
    ob.rotation_quaternion = q @ Quaternion((0, 0, 1), spin)
    ob.location = loc
    ob.scale = scale
    return ob


def floor_below(p, reach=3.0):
    hit = tree.ray_cast(p + Vector((0, 0, 0.3)), Vector((0, 0, -1)), reach)
    return hit if hit[0] is not None and hit[1].z > 0.6 else None


def random_face(pred, tries=400):
    for _ in range(tries):
        fi = int(np.searchsorted(cum, drng.uniform(0, total)))
        f = cave_bm.faces[min(fi, len(cave_bm.faces) - 1)]
        u_, v_ = drng.uniform(), drng.uniform()
        if u_ + v_ > 1:
            u_, v_ = 1 - u_, 1 - v_
        vs = [x.co for x in f.verts[:3]]
        p = vs[0] + (vs[1] - vs[0]) * u_ + (vs[2] - vs[0]) * v_
        if plane_depth(p) > 3.0 and pred(p, f.normal):
            return p, f.normal.copy()
    return None


def glow_mark(p, n, colour, rng_m, kind):
    dressing["glow"].append({"pos": b2g(p + n * 0.35), "n": [round(n.x, 3), round(n.z, 3), round(-n.y, 3)],
                             "color": "#%02x%02x%02x" % tuple(int(c * 255) for c in colour), "range": rng_m, "kind": kind})


def low_wall(p, n):
    if abs(n.z) > 0.55:
        return False
    hit = tree.ray_cast(p + n * 0.2, Vector((0, 0, -1)), 2.0)
    return hit[0] is not None and hit[3] < 1.4


# glowing moss: clusters on the lower walls and in the floor's corners, each clump laid on the surface
moss_p = [proto_moss(k) for k in range(3)]
n_moss = int(round(total * 0.004 * float(DR.get("moss", 0))))
for c in range(n_moss):
    got = random_face(low_wall)
    if not got:
        break
    p0, n0 = got
    for _ in range(int(drng.integers(16, 34))):              # a carpet of clumps, thinning out from the middle
        off = Vector((drng.normal(0, 0.6), drng.normal(0, 0.6), drng.normal(0, 0.35)))
        near = tree.find_nearest(p0 + off + n0 * 0.1)
        if near[0] is None:
            continue
        loc, nrm = near[0], near[1]
        s = drng.uniform(0.1, 0.26) * max(0.45, 1 - off.length / 1.6)
        place(moss_p[dressing["moss"] % 3], "moss", loc + nrm * 0.015, nrm, drng.uniform(0, math.tau),
              (s, s * drng.uniform(0.7, 1.2), s))
        dressing["moss"] += 1
    glow_mark(p0, n0, moss_col, 2.6, "moss")

# glowing mushrooms: clumps on the floor by the walls, off the way through
mush_p = [proto_mushroom(k) for k in range(3)]
n_mush = int(round(total * 0.003 * float(DR.get("mushrooms", 0))))
for c in range(n_mush):
    got = random_face(lambda p, n: n.z > 0.85 and near_wall(p, 1.2) < 0.8 and path_dist(p) > 1.0)
    if not got:
        break
    p0, n0 = got
    for _ in range(int(drng.integers(3, 10))):
        q = p0 + Vector((drng.normal(0, 0.22), drng.normal(0, 0.22), 0))
        fl = floor_below(q)
        if not fl:
            continue
        h = drng.uniform(0.07, 0.28)
        tilt = Vector((drng.normal(0, 0.15), drng.normal(0, 0.15), 1)).normalized()
        place(mush_p[dressing["mushrooms"] % 3], "mushroom", fl[0], tilt, drng.uniform(0, math.tau), (h, h, h))
        dressing["mushrooms"] += 1
    glow_mark(p0, Vector((0, 0, 1)), mush_col, 2.2, "mushrooms")

# bones: a lair in the biggest chamber (bedding, a pile, skulls) and a few bones along the tunnels
bones = float(DR.get("bones", 0))
if bones > 0:
    bone_p = {k: [proto_bone(k, i) for i in range(2)] for k in ("long", "rib", "skull")}
    bm = bmesh.new()
    rr = random.Random(9)
    pts = []
    for i in range(14):
        a = i * math.tau / 14
        r = 1.0 + rr.uniform(-0.18, 0.18)
        pts.append(bm.verts.new((math.cos(a) * r, math.sin(a) * r, 0.0)))
    top = bm.verts.new((0, 0, 0.06))
    for i in range(14):
        bm.faces.new((pts[i], pts[(i + 1) % 14], top))
    bed_me = mesh_from_bm("lair_bedding", bm, [m_bed])

    def bone_at(p, spread):
        q = p + Vector((drng.normal(0, spread), drng.normal(0, spread), 0))
        fl = floor_below(q)
        if not fl:
            return
        kind = ("long", "long", "rib", "rib", "rib", "skull")[int(drng.integers(0, 6))]
        s = drng.uniform(0.35, 0.8) if kind != "skull" else drng.uniform(0.8, 1.3)
        tilt = Vector((drng.normal(0, 0.2), drng.normal(0, 0.2), 1)).normalized()
        place(bone_p[kind][int(drng.integers(0, 2))], "bone", fl[0] + Vector((0, 0, 0.03 * s)), tilt,
              drng.uniform(0, math.tau), (s, s, s))
        dressing["bones"] += 1

    rooms = [(c["radius"], c["center"]) for c in P.get("chambers") or []] +         [(min(h["size"]) / 2, h["center"]) for h in P.get("halls") or []]
    rooms.sort(key=lambda x: -x[0])
    if rooms and DR.get("lair", True):
        C = Vector(g2b(rooms[0][1]))
        R = rooms[0][0]
        spot = None
        for k in range(16):
            a = k * math.tau / 16 + drng.uniform(0, 0.3)
            q = C + Vector((math.cos(a), math.sin(a), 0)) * R * 0.5
            fl = floor_below(q, 4.0)
            if fl and path_dist(fl[0]) > 1.6:
                spot = fl[0]
                break
        if spot is not None:
            place(bed_me, "bedding", spot + Vector((0, 0, 0.01)), Vector((0, 0, 1)), drng.uniform(0, math.tau),
                  (1.3, 1.1, 1.0))
            for _ in range(int(10 + 12 * bones)):
                bone_at(spot, 0.55)
            to_c = (C - spot)
            to_c.z = 0
            to_c = to_c.normalized() if to_c.length > 1e-3 else Vector((1, 0, 0))
            dressing["lair"] = {"pos": b2g(spot), "radius": 1.5, "facing": [round(to_c.x, 3), 0.0, round(-to_c.y, 3)]}
    for _ in range(int(total * 0.004 * bones)):
        got = random_face(lambda p, n: n.z > 0.85 and near_wall(p, 1.2) < 1.0 and path_dist(p) > 0.9)
        if got:
            bone_at(got[0], 0.05)
dressing = {k: v for k, v in dressing.items() if not k.endswith("_n")}
# a light by at most 24 clusters, spread out (farthest first): every cluster glows, not every one lights the rock
if len(dressing["glow"]) > 24:
    g = dressing["glow"]
    keep = [0]
    while len(keep) < 24:
        far = max(range(len(g)), key=lambda i: min(sum((a - b) ** 2 for a, b in zip(g[i]["pos"], g[k]["pos"])) for k in keep))
        keep.append(far)
    for i, x in enumerate(g):
        x["light"] = i in keep
else:
    for x in dressing["glow"]:
        x["light"] = True

# ------------------------------------------------------------------ collision: cave + mouth + big rocks, lighter
bpy.ops.object.select_all(action="DESELECT")
parts = []
# only the cave's copy is made lighter: decimating the joined mesh turned the mouth frame's thin threshold into
# flipped slivers a capsule fell into
cc = cave.copy()
cc.data = cave.data.copy()
scene.collection.objects.link(cc)
n = sum(len(p.vertices) - 2 for p in cc.data.polygons)
target = max(6000, int(P["tris"]) // 3)
if n > target:
    bpy.context.view_layer.objects.active = cc
    d = cc.modifiers.new("dec", "DECIMATE")
    d.ratio = target / n
    bpy.ops.object.modifier_apply(modifier=d.name)
parts.append(cc)
for ob in [frame] + col_extra:
    c = ob.copy()
    c.data = ob.data.copy()
    c.parent = None
    c.matrix_world = ob.matrix_world.copy()
    scene.collection.objects.link(c)
    parts.append(c)
for c in parts:
    c.select_set(True)
bpy.context.view_layer.objects.active = parts[0]
bpy.ops.object.join()
col = bpy.context.view_layer.objects.active
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
col.name = "cave_col-colonly"
col.data.name = "cave_col"
col.data.materials.clear()
col_tris = sum(len(p.vertices) - 2 for p in col.data.polygons)

# ------------------------------------------------------------------ chunks
size = float(P.get("chunk", 16.0))
bm = bmesh.new()
bm.from_mesh(cave.data)
cells = {}
for f in bm.faces:
    c = f.calc_center_median()
    cells.setdefault((math.floor(c.x / size), math.floor(c.y / size), math.floor(c.z / 8.0)), []).append(f.index)   # (and by 8 m of height: floors apart)
bm.free()
chunk_names = []
if len(cells) > 1:
    for (i, j, kz), ids in sorted(cells.items()):
        ob = cave.copy()
        ob.data = cave.data.copy()
        scene.collection.objects.link(ob)
        keep = set(ids)
        b2 = bmesh.new()
        b2.from_mesh(ob.data)
        b2.faces.ensure_lookup_table()
        bmesh.ops.delete(b2, geom=[f for f in b2.faces if f.index not in keep], context="FACES")
        b2.to_mesh(ob.data)
        b2.free()
        ob.name = ob.data.name = f"cave_{i}_{j}_{kz}".replace("-", "m")
        chunk_names.append(ob.name)
    bpy.data.objects.remove(cave, do_unlink=True)
else:
    chunk_names = ["cave"]

# ------------------------------------------------------------------ light spots + the mouth marker
for k, L in enumerate(job["lights"]):
    e = bpy.data.objects.new(f"LIGHT_{k:02d}", None)
    e.location = Vector(g2b(L["pos"]))
    e["range"] = L["range"]
    e["kind"] = L["kind"]
    scene.collection.objects.link(e)
mk = bpy.data.objects.new("ENTRANCE", None)
mk.location = E
mk.rotation_euler = N.to_track_quat("Z", "Y").to_euler()
scene.collection.objects.link(mk)

tris = 0
lo, hi = Vector((1e9,) * 3), Vector((-1e9,) * 3)
for ob in scene.objects:
    if ob.type == "MESH" and not ob.name.startswith("cave_col"):
        me = ob.data
        tris += sum(len(p.vertices) - 2 for p in me.polygons)
        for v in me.vertices:
            w = ob.matrix_world @ v.co
            lo = Vector(map(min, lo, w))
            hi = Vector(map(max, hi, w))

out = Path(job["out"])
bpy.ops.export_scene.gltf(filepath=str(out), export_format="GLB", export_apply=True, export_extras=True,
                          export_yup=True, export_image_format="AUTO")

# ------------------------------------------------------------------ preview: cut-away from above
bpy.data.objects["cave_col-colonly"].hide_render = True
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
scene.collection.objects.link(cam)
scene.camera = cam
ctr = (lo + hi) / 2
ext = max(hi.x - lo.x, hi.y - lo.y)
cam.data.type = "ORTHO"
aspect = 1400 / 1000
cam.data.ortho_scale = max(hi.x - lo.x, (hi.y - lo.y) * aspect) * 1.08   # (straight from above: the whole plan fits)
cam.data.clip_end = (hi.z - lo.z) + 200
cam.location = Vector((ctr.x, ctr.y, hi.z + 50))
cam.rotation_euler = (0, 0, 0)
scene.render.engine = "BLENDER_WORKBENCH"
sh = scene.display.shading
sh.light, sh.color_type, sh.show_backface_culling = "STUDIO", "TEXTURE", True
sh.show_cavity = True
sh.cavity_type = "BOTH"
scene.render.resolution_x, scene.render.resolution_y = 1400, 1000
scene.render.film_transparent = False
scene.world = bpy.data.worlds.new("w")
scene.world.color = (0.08, 0.085, 0.09)
scene.render.filepath = job["preview"]
bpy.ops.render.render(write_still=True)

# a second picture: from the side and above, back faces culled - every floor seen through the rock (x-ray)
side_png = str(Path(job["preview"]).with_name("preview_side.png"))
dvec = Vector((math.cos(math.radians(-60)), math.sin(math.radians(-60)), 0.62)).normalized()
cam.rotation_euler = (-dvec).to_track_quat("-Z", "Z").to_euler()
pts = [Vector((x, y, z)) for x in (lo.x, hi.x) for y in (lo.y, hi.y) for z in (lo.z, hi.z)]
rot = cam.rotation_euler.to_matrix()
loc_pts = [rot.transposed() @ (q - ctr) for q in pts]
wx = max(q.x for q in loc_pts) - min(q.x for q in loc_pts)
wy = max(q.y for q in loc_pts) - min(q.y for q in loc_pts)
cam.data.ortho_scale = max(wx, wy * aspect) * 1.08
cam.location = ctr + dvec * ((hi - lo).length + 50)
cam.data.clip_end = (hi - lo).length * 2 + 200
scene.render.filepath = side_png
bpy.ops.render.render(write_still=True)

Path(job["report"]).write_text(json.dumps({
    "tris": tris, "chunks": len(chunk_names), "chunk_names": chunk_names, "col_tris": col_tris,
    "rocks": placed["rock"], "stalactites": placed["stalactite"], "stalagmites": placed["stalagmite"],
    "aabb": [b2g(lo), b2g(hi)] if False else [[round(lo.x, 3), round(lo.z, 3), round(-hi.y, 3)],
                                               [round(hi.x, 3), round(hi.z, 3), round(-lo.y, 3)]],
    "orient_votes": v_cave, "dressing": dressing}, indent=1), encoding="utf-8")
print("CAVE_DONE", tris, len(chunk_names))
