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
    cells.setdefault((math.floor(c.x / size), math.floor(c.y / size)), []).append(f.index)
bm.free()
chunk_names = []
if len(cells) > 1:
    for (i, j), ids in sorted(cells.items()):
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
        ob.name = ob.data.name = f"cave_{i}_{j}".replace("-", "m")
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

Path(job["report"]).write_text(json.dumps({
    "tris": tris, "chunks": len(chunk_names), "chunk_names": chunk_names, "col_tris": col_tris,
    "rocks": placed["rock"], "stalactites": placed["stalactite"], "stalagmites": placed["stalagmite"],
    "aabb": [b2g(lo), b2g(hi)] if False else [[round(lo.x, 3), round(lo.z, 3), round(-hi.y, 3)],
                                               [round(hi.x, 3), round(hi.z, 3), round(-lo.y, 3)]],
    "orient_votes": v_cave}, indent=1), encoding="utf-8")
print("CAVE_DONE", tris, len(chunk_names))
