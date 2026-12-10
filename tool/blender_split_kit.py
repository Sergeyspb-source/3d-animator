"""Runs INSIDE Blender (background): split a "kit sheet" model (Tripo and similar: body, helmet, armour, weapons
laid out side by side in one mesh) into separate GLB items.

    blender -b -P blender_split_kit.py -- kit.glb out_dir [min_verts=40] [join=part_03:part_01,part_06:part_02]
                                         [apart=part_00]

Loose pieces are found after welding UV-seam vertices. A piece joins a bigger one, whatever its size, when it belongs to
it: its box lies mostly (80 %) inside the other's (a mug's ale, a shelf's brackets), or it stands on it - its footprint
mostly inside the other's, no gap between them, on top and flat or narrow (a pot's lid, a cork; not a belt hanging
under a cuirass, not a coif standing on a hauberk: lid()); a sliver (few vertices, nearly flat: a strip of board that
came apart) or a piece under min_verts joins the nearest. Everything else is an item of its own, down to
min_verts (a spoon of 119 vertices beside a bowl stays a spoon; min_verts=600 or 150 by hand was needed before, and
each time something else went wrong). join= merges items by hand after that (the page's «Join with...»), named as the
same run names them. apart= undoes the joins above inside these items (the page's «Take apart»: what the rules still
join wrongly): each piece of at least max(min_verts, 100) vertices is an item of its own,
numbered after the others so the rest keep their numbers; kit.json's «apart» says how many each item could give.
Each item is written as out_dir/part_NN.glb with its origin at the bottom centre, plus a labelled
overview render out_dir/overview.png and out_dir/kit.json. Prints lines starting with KIT_.
"""
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
src, out = argv[0], Path(argv[1])
opt = dict(a.split("=", 1) for a in argv[2:] if "=" in a)
min_verts = int(opt.get("min_verts", 40))
joins = [tuple(x.split(":", 1)) for x in opt.get("join", "").split(",") if ":" in x]
apart = {x for x in opt.get("apart", "").split(",") if x}
INSIDE, SLIVER_VERTS = 0.8, 100
out.mkdir(parents=True, exist_ok=True)

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
for o in meshes:
    mw = o.matrix_world.copy()
    o.parent = None
    o.matrix_world = mw
for o in list(bpy.context.scene.objects):
    if o.type != "MESH":
        bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.object.select_all(action="DESELECT")
for o in meshes:
    o.select_set(True)
bpy.context.view_layer.objects.active = meshes[0]
if len(meshes) > 1:
    bpy.ops.object.join()
kit = bpy.context.view_layer.objects.active
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
bm = bmesh.new()
bm.from_mesh(kit.data)
bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
bm.to_mesh(kit.data)
bm.free()
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.mesh.separate(type="LOOSE")
bpy.ops.object.mode_set(mode="OBJECT")
pieces = [o for o in bpy.context.scene.objects if o.type == "MESH"]


def bbox(o):
    ps = [o.matrix_world @ v.co for v in o.data.vertices]
    return (Vector([min(p[i] for p in ps) for i in range(3)]), Vector([max(p[i] for p in ps) for i in range(3)]))


box = {o.name: bbox(o) for o in pieces}
nv = {o.name: len(o.data.vertices) for o in pieces}
klo = Vector([min(box[o.name][0][i] for o in pieces) for i in range(3)])
khi = Vector([max(box[o.name][1][i] for o in pieces) for i in range(3)])
tol = max((khi - klo).length * 0.004, 1e-4)   # (a flat napkin's box has some depth; «touching» is this close)


def ext(n, i):
    lo, hi = box[n]
    return max(hi[i] - lo[i], tol)


def overlap(a, b, axes):
    """The share of a's box (over these axes) inside b's box grown by tol."""
    alo, ahi = box[a]
    blo, bhi = box[b]
    f = 1.0
    for i in axes:
        lo, hi = max(alo[i], blo[i] - tol), min(ahi[i], bhi[i] + tol)
        f *= max(hi - lo, 0) / ext(a, i) if ahi[i] - alo[i] > tol else (1.0 if blo[i] - tol <= alo[i] <= bhi[i] + tol else 0.0)
    return f


def gap(a, b):
    alo, ahi = box[a]
    blo, bhi = box[b]
    return Vector([max(blo[i] - ahi[i], 0, alo[i] - bhi[i]) for i in range(3)]).length


vol = {n: ext(n, 0) * ext(n, 1) * ext(n, 2) for n in box}


def lid(a, b):
    """a stands on b as its own part does - a lid, a cork, a candle: on top of it (not hanging under: a belt under
    the cuirass, the cuisses under the belt were joined into one «cuirass»), and flat or narrow beside it (a coif,
    a helmet standing on the collar is an item of its own)"""
    alo, ahi = box[a]
    if (alo.z + ahi.z) / 2 < box[b][1].z - tol:
        return False
    flat = ext(a, 2) <= 0.75 * max(ext(a, 0), ext(a, 1))
    narrow = ext(a, 0) * ext(a, 1) <= 0.25 * ext(b, 0) * ext(b, 1)
    return flat or narrow
names = sorted(box, key=lambda n: vol[n])   # small first: each looks for a bigger home
host = {}
for k, n in enumerate(names):
    bigger = names[k + 1:]
    if not bigger:
        break
    dims = sorted(box[n][1][i] - box[n][0][i] for i in range(3))
    sliver = nv[n] < min_verts or (nv[n] < SLIVER_VERTS and dims[0] < tol * 1.5)
    held = [(overlap(n, m, (0, 1, 2)), -vol[m], m) for m in bigger]
    held = [h for h in held if h[0] >= INSIDE]
    sits = [(overlap(n, m, (0, 1)), -vol[m], m) for m in bigger if gap(n, m) <= tol and lid(n, m)]
    sits = [h for h in sits if h[0] >= INSIDE]
    if held or sits:
        host[n] = max(held or sits)[2]   # (the most of it inside; the tightest of equals)
    elif sliver:
        host[n] = min(bigger, key=lambda m: gap(n, m))


def root(n):
    while n in host:
        n = host[n]
    return n


obj = {o.name: o for o in pieces}
groups = {}
for n in names:
    groups.setdefault(root(n), []).append(n)
SEP = max(min_verts, SLIVER_VERTS)


def can_part(r, ms):
    """the pieces of an item that could stand apart (apart=part_00): its root and every other big one - a coif that
    sits on the hauberk's collar was joined like a pot's lid"""
    return [r] + [m for m in ms if m != r and nv[m] >= SEP]


def ubox(ms):
    return (Vector([min(box[m][0][i] for m in ms) for i in range(3)]), Vector([max(box[m][1][i] for m in ms) for i in range(3)]))


def place(ms):   # top row first, left to right
    lo, hi = ubox(ms)
    return (round(-hi.z, 1), lo.x)


order = sorted(groups, key=lambda r: place(groups[r]))
final, extra = [], []   # [(name, members, how many more it could be taken apart into)]
for i, r in enumerate(order):
    ms, name = groups[r], f"part_{i:02d}"
    rs = can_part(r, ms)
    if name in apart and len(rs) > 1:   # (its own pieces apart; the small ones with the nearest; numbered after the rest)
        sub = {x: [x] for x in rs}
        for m in ms:
            if m not in sub:
                sub[min(rs, key=lambda x: gap(m, x))].append(m)
        final.append((name, sub[r], 0))
        extra += sorted((sub[x] for x in rs[1:]), key=place)
    else:
        final.append((name, ms, len(rs) - 1))
final += [(f"part_{len(order) + k:02d}", ms, 0) for k, ms in enumerate(extra)]
big, more = [], {}
for name, ms, n_more in final:
    r = max(ms, key=lambda m: vol[m])
    rest = [m for m in ms if m != r]
    if rest:
        bpy.ops.object.select_all(action="DESELECT")
        for m in rest:
            obj[m].select_set(True)
        obj[r].select_set(True)
        bpy.context.view_layer.objects.active = obj[r]
        bpy.ops.object.join()
    o = obj[r]
    o.name = name
    o.data.name = name
    big.append(o)
    more[name] = n_more
items = []
# items joined by hand (join=part_03:part_01): the first goes into the second, the names stay as this run gives them
by = {o.name: o for o in big}
for a_, b_ in joins:
    if a_ in by and b_ in by and a_ != b_:
        bpy.ops.object.select_all(action="DESELECT")
        by[a_].select_set(True)
        by[b_].select_set(True)
        bpy.context.view_layer.objects.active = by[b_]
        bpy.ops.object.join()
        big.remove(by.pop(a_))
        more[b_] = more.get(b_, 0) + more.get(a_, 0)
for o in big:
    lo, hi = bbox(o)
    items.append(dict(name=o.name, verts=len(o.data.vertices), faces=len(o.data.polygons), apart=more.get(o.name, 0),
                      size=[round(x, 3) for x in (hi - lo)], centre=[round(x, 3) for x in (lo + hi) / 2]))

# ---- overview render with numbers
sc = bpy.context.scene
r = sc.render
r.resolution_x, r.resolution_y = 1400, 900
r.engine = "BLENDER_EEVEE"
sc.view_settings.view_transform = "Standard"
w = bpy.data.worlds.new("w")
sc.world = w
w.use_nodes = True
next(n for n in w.node_tree.nodes if n.type == "BACKGROUND").inputs["Color"].default_value = (0.86, 0.86, 0.88, 1)
sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
sun.data.energy = 3
sun.rotation_euler = (math.radians(50), 0, math.radians(35))
sc.collection.objects.link(sun)
allp = [bbox(o) for o in big]
lo = Vector([min(b[0][i] for b in allp) for i in range(3)])
hi = Vector([max(b[1][i] for b in allp) for i in range(3)])
c = (lo + hi) / 2
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
cam.data.type = "ORTHO"
cam.data.ortho_scale = max(hi.x - lo.x, (hi.z - lo.z) * 14 / 9) * 1.1
sc.collection.objects.link(cam)
sc.camera = cam
cam.location = c + Vector((0, -3, 0))
cam.rotation_euler = (c - cam.location).to_track_quat("-Z", "Y").to_euler()
labels = []
for o, it in zip(big, items):
    t = bpy.data.curves.new(o.name + "_t", "FONT")
    t.body = o.name[-2:]
    t.size = max(hi.z - lo.z, (hi.x - lo.x) * 0.3) * 0.05   # (a low, wide kit - mugs and bread - had specks)
    to = bpy.data.objects.new(o.name + "_t", t)
    blo, bhi = bbox(o)
    to.location = Vector(((blo.x + bhi.x) / 2, lo.y - 0.05, bhi.z + 0.005))
    to.rotation_euler = (math.radians(90), 0, 0)
    m = bpy.data.materials.new("red")
    m.diffuse_color = (0.9, 0.05, 0.05, 1)
    m.use_nodes = True
    m.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.9, 0.05, 0.05, 1)
    m.node_tree.nodes["Principled BSDF"].inputs["Emission Color"].default_value = (0.9, 0.05, 0.05, 1)
    t.materials.append(m)
    sc.collection.objects.link(to)
    labels.append(to)
r.filepath = str(out / "overview.png")
bpy.ops.render.render(write_still=True)
for to in labels:
    bpy.data.objects.remove(to, do_unlink=True)

# ---- export every item with its origin at the bottom centre
for o, it in zip(big, items):
    blo, bhi = bbox(o)
    shift = Vector(((blo.x + bhi.x) / 2, (blo.y + bhi.y) / 2, blo.z))
    for v in o.data.vertices:
        v.co = v.co - shift
    o.location = (0, 0, 0)
    bpy.ops.object.select_all(action="DESELECT")
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
    p = out / f"{o.name}.glb"
    bpy.ops.export_scene.gltf(filepath=str(p), export_format="GLB", use_selection=True)
    it["glb"] = str(p)
    for v in o.data.vertices:
        v.co = v.co + shift
(out / "kit.json").write_text(json.dumps(dict(source=src, items=items), indent=2), encoding="utf-8")
for it in items:
    print("KIT_ITEM", it["name"], "verts", it["verts"], "size", it["size"], "centre", it["centre"])
print("KIT_OK", len(items), out)
