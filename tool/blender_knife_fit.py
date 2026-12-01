"""Runs INSIDE Blender (background): a piece cut out of a dressed model with the knife (blender_knife.py) put on our
character — the same four files as every fitted piece (<item>.glb, .mask.json, .src.glb, .fit.json: knife.py writes
the last two), so «Check in motion», the Godot fitting room and the «Finished piece» editor take it as any other.

    blender -b -P blender_knife_fit.py -- job.json

job {"segment": the cut piece (skinned to the dressed model's skeleton, its space; one shell),
     "dressed": the dressed model, rigged (its skeleton and skin measure how thick it is round each bone),
     "character": our rigged character, "kind": bracer | cuirass | helmet | ... (KINDS), "side": L | R (a limb's piece),
     "mirror": true (the other side's copy too), "thick": wall (share of the height), "gap": to the skin (share),
     "rigid": 0..1 (KINDS' own if left out), "budget": triangles with the wall, "under": [fitted pieces it goes over],
     "out", "mask", "report"}

1) over by the skeleton (blender_transfer_armor.py's way): each dressed bone onto ours — moved, turned, stretched
   along the bone by the length ratio, scaled across it by the ratio of thickness round it (the dressed model's
   surface there is the clothes, ours the skin, so the piece lands on our skin); the piece's vertices follow by their
   dressed skin weights. A rigid piece (a helmet) goes as one by its main bone, scaled by that bone's ratio.
2) fewer triangles (to budget, before the wall; the open edges held: they are what the knife made straight),
3) off the skin: what is nearer than gap + wall goes out along the skin's normal, the push spread smoothly over the
   piece (it keeps its shape). Only the skin of the bones the vertex itself moves with counts (an arm beside a
   cuirass is not its skin); the outer walls of the pieces in «under» count as skin too.
4) the wall: an inner copy and a rim (knife_geo.make_wall), darker inside,
5) weights from our skin under it (or from the piece under it: an outer piece follows the one it lies on — the
   hand-made coat pilot's finding), smoothed, then drawn towards the piece's own bones by «rigid»; by an edge near a
   joint (elbow, shoulder, waist, neck) less and less: a hard piece with a soft rim, so the skin by a bending joint
   does not come out through its edge,
6) the mask (body_mask.py) by the kind: a limb's tube and a cuirass press the skin under them in (press_under: nothing
   hidden, no hole can open), a helmet hides the head it covers and gives the nape back along its rim (keep_rim).
Prints KFIT_OK / KFIT_FAIL."""
import json
import math
import re
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector, kdtree
from mathutils.bvhtree import BVHTree
from mathutils.geometry import barycentric_transform

sys.path.insert(0, str(Path(__file__).resolve().parent))
import knife_geo as KG  # noqa: E402

job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))
PARTS = ("Eye_", "EyeSocket", "EyeLid", "Teeth_", "Gum_", "Tongue", "MouthCavity", "Icosphere")
rep = {}

# kind: main bones ({S} = Left/Right), the joints whose rim goes soft, rigidity, the mask's way, layer side
KINDS = {
    "bracer":    dict(bones=["{S}ForeArm"], joints=["{S}ForeArm", "{S}Hand"], rigid=.85, mask="press", press=12),
    "rerebrace": dict(bones=["{S}Arm"], joints=["{S}Arm", "{S}ForeArm"], rigid=.85, mask="press", press=18),
    "elbow":     dict(bones=["{S}ForeArm"], joints=["{S}ForeArm"], rigid=.6, mask="press", press=12),
    "glove":     dict(bones=["{S}Hand"], joints=["{S}Hand"], rigid=0, mask="body"),
    "pauldron":  dict(bones=["{S}Arm", "{S}Shoulder"], joints=["{S}Arm"], rigid=.6, mask="press", press=15),
    "cuisse":    dict(bones=["{S}UpLeg"], joints=["{S}UpLeg", "{S}Leg"], rigid=.8, mask="press", press=25),
    "greave":    dict(bones=["{S}Leg"], joints=["{S}Leg", "{S}Foot"], rigid=.85, mask="press", press=15),
    "poleyn":    dict(bones=["{S}Leg"], joints=["{S}Leg"], rigid=.6, mask="press", press=12),
    "footwear":  dict(bones=["{S}Foot"], joints=["{S}Foot"], rigid=0, mask="body"),
    "cuirass":   dict(bones=["Spine2", "Spine1", "Spine"], joints=["LeftArm", "RightArm", "Neck", "Spine"], rigid=.6,
                      mask="press", press=25),
    "gorget":    dict(bones=["Neck"], joints=["Neck", "Head"], rigid=.5, mask="body"),
    "helmet":    dict(bones=["Head"], joints=["Neck"], rigid=1.0, mask="head", one=True),
    "tunic":     dict(bones=["Spine1"], joints=[], rigid=0, mask="body"),
    "vest":      dict(bones=["Spine1"], joints=[], rigid=0, mask="body"),
    "trousers":  dict(bones=["Hips"], joints=[], rigid=0, mask="body"),
    "skirt":     dict(bones=["Hips"], joints=[], rigid=0, mask="body"),
    "belt":      dict(bones=["Hips"], joints=[], rigid=.3, mask="body"),
    "tassets":   dict(bones=["Hips", "{S}UpLeg"], joints=["{S}UpLeg"], rigid=.3, mask="body"),
    "culet":     dict(bones=["Hips"], joints=["{S}UpLeg", "Spine"], rigid=.6, mask="body"),
}
# job "wall": false - a part that is a closed shell already or carries the body's own bones inside (Tripo's segmented
# kit: the skull in the helmet, the ribs in the breastplate): no inner copy; "push": false - left where it was put (its
# own bones lie on ours: pushed out, it would leave them); "double_sided": true - its faces drawn from both sides (a
# thin plate with no wall seen from inside is not see-through); "mask_way": "hide" in place of the kind's way - every
# body vertex under it hidden (variant A: the kit's own bones replace ours there), "bones" - that and every body vertex
# on the piece's own bones over the stretch it covers ("descend": the bones past them too; a helmet and a boot by
# default: our bigger skull and toes stood out of the knight's), "none" - nothing hidden (variant B)


def fail(msg):
    print("KFIT_FAIL " + msg, flush=True)
    sys.exit(1)


def norm(name):
    n = name.lower()
    for sep in ("mixamorig:", "mixamorig_", "mixamorig."):
        n = n.replace(sep, "")
    return n


def imp(path):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path))
    new = [o for o in bpy.data.objects if o not in before]
    arm = next((o for o in new if o.type == "ARMATURE"), None)
    if arm is not None:
        arm.data.pose_position = "REST"
    for o in [o for o in new if o.type == "MESH" and o.name.startswith("Icosphere")]:
        new.remove(o)
        bpy.data.objects.remove(o, do_unlink=True)
    bpy.context.view_layer.update()
    return arm, [o for o in new if o.type == "MESH"]


bpy.ops.wm.read_factory_settings(use_empty=True)
d_arm, d_all = imp(job["character"])
if d_arm is None:
    fail("the character has no skeleton")
body = [o for o in d_all if o.vertex_groups and not o.name.startswith(PARTS)]
import body_mask as _BMF  # noqa: E402
_BMF.flatten(body)   # (a mask's places: the world's at rest, as the fitting room's GLB holds them)
for o in d_all:
    if o not in body:
        bpy.data.objects.remove(o, do_unlink=True)
s_arm, s_all = imp(job["dressed"])
if s_arm is None:
    fail("the dressed model has no skeleton: rig it first")
dressed = [o for o in s_all if o.vertex_groups]
_a, seg_objs = imp(job["segment"])
if _a is not None:
    bpy.data.objects.remove(_a, do_unlink=True)
seg_objs = [o for o in seg_objs if o.data.polygons]
if not seg_objs:
    fail("the segment has no faces")
seg = seg_objs[0]
if len(seg_objs) > 1:
    bpy.ops.object.select_all(action="DESELECT")
    for o in seg_objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = seg
    bpy.ops.object.join()
for m in list(seg.modifiers):
    seg.modifiers.remove(m)
mw = seg.matrix_world.copy()
seg.parent = None
seg.data.transform(mw)
seg.matrix_world.identity()
_bm = bmesh.new()   # welded by position: a glTF import splits every UV seam (they would count as open edges)
_bm.from_mesh(seg.data)
bmesh.ops.remove_doubles(_bm, verts=_bm.verts[:], dist=1e-6)
_bm.to_mesh(seg.data)
_bm.free()

kind = job.get("kind") or "cuirass"
K = KINDS.get(kind) or dict(bones=["Spine1"], joints=[], rigid=0, mask="body")
side = job.get("side") or "L"
SIDE = {"L": "Left", "R": "Right"}


def bone_named(arm, generic, sd):
    want = norm(generic.replace("{S}", SIDE[sd]))
    return next((b.name for b in arm.data.bones if norm(b.name) == want), None)


H = max((o.matrix_world @ v.co).z for o in body for v in o.data.vertices) - min((o.matrix_world @ v.co).z for o in body for v in o.data.vertices)
Hs = max((o.matrix_world @ v.co).z for o in dressed for v in o.data.vertices) - min((o.matrix_world @ v.co).z for o in dressed for v in o.data.vertices)
GAP = float(job.get("gap", .003)) * H
THICK = float(job.get("thick", .0025)) * H
RIGID = float(job["rigid"]) if job.get("rigid") is not None else K["rigid"]
rep.update(kind=kind, side=side, height=round(H, 4), gap=round(GAP, 5), thick=round(THICK, 5), rigid=RIGID)


# ---------------------------------------------------------------------------------------------- 1. by the skeleton
def frames(arm):
    W = arm.matrix_world
    return {norm(b.name): (W @ b.head_local, W @ b.tail_local, b) for b in arm.data.bones}


fs, fd = frames(s_arm), frames(d_arm)


def skin(o):
    names = {vg.index: norm(vg.name) for vg in o.vertex_groups}
    pts = [o.matrix_world @ v.co for v in o.data.vertices]
    ws = [{names[g.group]: g.weight for g in v.groups if g.weight > 1e-4} for v in o.data.vertices]
    return pts, ws


def resolve(b):
    cur = fs[b][2] if b in fs else None
    while cur is not None:
        if norm(cur.name) in fd:
            return norm(cur.name)
        cur = cur.parent
    return None


def girth(frames_, objs):
    acc = {}
    for o in objs:
        pts, ws = skin(o)
        for p, w in zip(pts, ws):
            if not w:
                continue
            b = max(w, key=w.get)
            if b not in frames_:
                continue
            h, t, _ = frames_[b]
            d = t - h
            u = max(0.0, min(1.0, (p - h).dot(d) / max(d.length_squared, 1e-12)))
            acc.setdefault(b, []).append((p - (h + d * u)).length)
    return {b: sorted(v)[len(v) // 2] for b, v in acc.items() if len(v) >= 20}


gs, gd = girth(fs, dressed), girth(fd, body)
g_all = H / max(Hs, 1e-6)
XF = {}
for b in fs:
    tb = resolve(b)
    if tb is None:
        continue
    hs, ts, _ = fs[b]
    hd, td, _ = fd[tb]
    ds, dd = ts - hs, td - hd
    if ds.length < 1e-7 or dd.length < 1e-7:
        continue
    q = ds.normalized().rotation_difference(dd.normalized())
    along = dd.length / ds.length if tb == b else 1.0
    g = gd.get(tb, 0) / gs[b] if b in gs and gd.get(tb) else g_all
    g = g_all * max(.6, min(1.5, g / g_all))
    XF[b] = (hs, ds.normalized(), along, g, q, hd)
rep["girth"] = {b: round(XF[b][3] / g_all, 3) for b in ("spine1", "spine2", "head", "leftforearm", "leftarm") if b in XF}


def move(p, w):
    acc, tot = Vector(), 0.0
    for b, x in w.items():
        xf = XF.get(b) or XF.get(resolve(b) or "")
        if xf is None:
            continue
        hs, u, along, g, q, hd = xf
        r = p - hs
        a = r.dot(u)
        acc += (hd + q @ (u * (a * along) + (r - u * a) * g)) * x
        tot += x
    return acc / tot if tot > 0 else p


pts, ws = skin(seg)
if K.get("one"):   # a helmet: one solid by its bone, no bending
    main_s = norm(bone_named(s_arm, K["bones"][0], side) or K["bones"][0])
    if main_s not in XF:
        tot = {}
        for w in ws:
            for b, x in w.items():
                tot[b] = tot.get(b, 0) + x
        main_s = max(tot, key=tot.get)
    hs, u, along, g, q, hd = XF[main_s]
    new = [hd + q @ ((p - hs) * g) for p in pts]
    rep["one_bone"] = main_s
else:
    new = [move(p, w) for p, w in zip(pts, ws)]
for v, p in zip(seg.data.vertices, new):
    v.co = p
seg.data.update()
# the dressed weights by our bones' names (only to know which skin a vertex lies on)
dnames = {norm(b.name): b.name for b in d_arm.data.bones}
own_bones = []
for w in ws:
    acc = {}
    for b, x in w.items():
        tb = resolve(b)
        if tb in dnames:
            acc[dnames[tb]] = acc.get(dnames[tb], 0) + x
    own_bones.append(acc)
for o in [s_arm] + dressed:
    bpy.data.objects.remove(o, do_unlink=True)

# ---------------------------------------------------------------------------------------------- 2. fewer triangles
budget = int(job.get("budget") or 0)
tris = sum(len(p.vertices) - 2 for p in seg.data.polygons)
open_e = 0
if budget:
    bm = bmesh.new()
    bm.from_mesh(seg.data)
    open_e = len(KG.boundary_edges(bm))
    bm.free()
    sheet = max(200, int((budget - 2 * open_e) / 2)) if job.get("wall", True) else max(200, budget)
    if tris > sheet:
        vg = seg.vertex_groups.new(name="_knife_edge")   # the open edge held (weight 1: not collapsed)
        bm = bmesh.new()
        bm.from_mesh(seg.data)
        edge_v = [v.index for v in bm.verts if any(len(e.link_faces) == 1 for e in v.link_edges)]
        bm.free()
        vg.add(edge_v, 1.0, "REPLACE")
        mod = seg.modifiers.new("dec", "DECIMATE")
        mod.ratio = sheet / tris
        mod.use_collapse_triangulate = True
        mod.vertex_group = vg.name
        mod.invert_vertex_group = True
        mod.vertex_group_factor = 10.0
        bpy.context.view_layer.objects.active = seg
        bpy.ops.object.select_all(action="DESELECT")
        seg.select_set(True)
        bpy.ops.object.modifier_apply(modifier=mod.name)
        seg.vertex_groups.remove(seg.vertex_groups["_knife_edge"])
        bm = bmesh.new()
        bm.from_mesh(seg.data)
        rep["open_edges"] = [open_e, len(KG.boundary_edges(bm))]   # (before, after: the edge kept)
        bm.free()
# (the decimation dropped vertices: the dressed weights again by the nearest old vertex)
kd0 = kdtree.KDTree(len(new))
for i, p in enumerate(new):
    kd0.insert(p, i)
kd0.balance()
own = [own_bones[kd0.find(v.co)[1]] for v in seg.data.vertices]
rep["tris_sheet"] = sum(len(p.vertices) - 2 for p in seg.data.polygons)
rep["tris_cut"] = tris

# ---------------------------------------------------------------------------------------------- our skin, by bone
owner = []   # face -> (object, vertex ids)
by_bone = {}


def dominant(o, vi):
    v = o.data.vertices[vi]
    best, bw = None, 0
    for g in v.groups:
        if g.weight > bw:
            best, bw = o.vertex_groups[g.group].name, g.weight
    return best


for o in body:
    W = o.matrix_world
    dom = [dominant(o, i) for i in range(len(o.data.vertices))]
    co = [W @ v.co for v in o.data.vertices]
    for p in o.data.polygons:
        vs = list(p.vertices)
        bs = [dom[i] for i in vs]
        b = max(set(bs), key=bs.count)
        for k in range(1, len(vs) - 1):
            tri = (vs[0], vs[k], vs[k + 1])
            e = by_bone.setdefault(b, ([], [], []))
            base = len(e[0])
            e[0].extend(co[i] for i in tri)
            e[1].append((base, base + 1, base + 2))
            e[2].append((o, tri))
BVH = {b: BVHTree.FromPolygons(v, f) for b, (v, f, _) in by_bone.items()}
UNDER = []
for path in job.get("under") or []:   # the pieces under it: their outer side counts as the skin
    if Path(path).exists():
        _ua, um = imp(path)
        for o in um:
            vs = [o.matrix_world @ v.co for v in o.data.vertices]
            UNDER.append((o, BVHTree.FromPolygons(vs, [tuple(p.vertices) for p in o.data.polygons])))
        if _ua is not None:
            bpy.data.objects.remove(_ua, do_unlink=True)
rep["under"] = len(UNDER)


LIMB = ("Arm", "Hand", "UpLeg", "Leg", "Foot", "Toe")
FINGERS = ("Thumb", "Index", "Middle", "Ring", "Pinky", "Toe_", "Eye", "Jaw", "Lid", "Brow", "Lip", "Tongue", "Ear")


def family(name):
    """The bone, its parent and its children — not the fingers (a bracer's wrist) nor the face's own bones, unless the
    piece is a glove (a hand's piece follows the fingers)."""
    b = d_arm.data.bones.get(name)
    if b is None:
        return set()
    out = {b.name} | {c.name for c in b.children}
    if b.parent:
        out.add(b.parent.name)
    if kind not in ("glove",):
        out = {n for n in out if n == b.name or not any(w.lower() in n.split(":")[-1].lower() for w in FINGERS)}
    if not any(w in b.name for w in LIMB):   # a torso bone's piece does not follow the arms or the legs below it
        out = {n for n in out if not any(w in n for w in LIMB)}
    return out


def allowed_of(w):
    out = set()
    for b, x in w.items():
        if x > .1:
            out |= family(b)
    return out or set(BVH)


def nearest_skin(p, allowed):
    best = None
    for b in allowed:
        t = BVH.get(b)
        if t is None:
            continue
        loc, nrm, idx, d = t.find_nearest(p)
        if loc is not None and (best is None or d < best[3]):
            best = (loc, nrm, (b, idx), d)
    for o, t in UNDER:
        loc, nrm, idx, d = t.find_nearest(p)
        if loc is not None and (best is None or d < best[3]):
            best = (loc, nrm, (o, idx), d)
    return best


ALLOWED = [allowed_of(w) for w in own]

# ---------------------------------------------------------------------------------------------- 3. off the skin
me = seg.data
lo = Vector([min(v.co[i] for v in me.vertices) for i in range(3)])
hi = Vector([max(v.co[i] for v in me.vertices) for i in range(3)])
size = (hi - lo).length
need_gap = GAP + THICK


def push_out(radius, rigid):
    """blender_wear_fit.push_out's way: each vertex's need (out along the skin normal to the gap) spread over its
    neighbours within the radius with a smooth falloff, a few rounds."""
    n = len(me.vertices)
    sample = list(range(0, n, max(1, n // 3000)))
    left = 0
    for _ in range(5):
        kd = kdtree.KDTree(len(sample))
        for k, vi in enumerate(sample):
            kd.insert(me.vertices[vi].co, k)
        kd.balance()
        need = {}
        for v in me.vertices:
            hit = nearest_skin(v.co, ALLOWED[v.index])
            if hit is None:
                continue
            loc, nrm, _i, d = hit
            gap = (v.co - loc).dot(nrm)
            if gap < need_gap:
                need[v.index] = nrm * (need_gap - gap)
        left = sum(1 for x in need.values() if x.length > .5 * need_gap)
        if not need:
            break
        kd_need = kdtree.KDTree(len(need))
        for vi in need:
            kd_need.insert(me.vertices[vi].co, vi)
        kd_need.balance()
        at = []
        for vi in sample:
            best = Vector()
            for co, k, d in kd_need.find_range(me.vertices[vi].co, radius):
                w = 1 - (d / radius) ** 2
                if need[k].length * w > best.length:
                    best = need[k] * w
            at.append(best)
        for v in me.vertices:
            acc, tot = Vector(), 0.0
            for co, k, d in kd.find_n(v.co, 4):
                w = 1 / (d + 1e-6 * radius)
                acc += at[k] * w
                tot += w
            mv = acc / tot if tot else Vector()
            o = None if rigid else need.get(v.index)
            if o is not None:
                u = o.normalized()
                mv += u * max(0.0, o.length - mv.dot(u))
            v.co += mv
    return left


rep["close_to_skin"] = push_out(max((.3 if RIGID >= .8 else .12) * size, 1e-6), RIGID >= .95) if job.get("push", True) else 0
me.update()


def push_bumps(radius, rounds=3):
    """The skin's own side: a bump narrower than the piece's triangles (a nipple, a knuckle) goes out between its
    vertices, and no vertex of the piece is near it. From every skin vertex of the piece's bones under the piece, a ray
    along its normal: the piece must be at least gap + wall in front of it; where it is nearer (or behind), the piece's
    vertices round that place move out along the skin's normal by the lack, smoothly."""
    bones = set().union(*ALLOWED) if ALLOWED else set(BVH)
    skin_pts = []
    for b in bones:
        e = by_bone.get(b)
        if not e:
            continue
        for (o, tri) in e[2]:
            for vi in tri:
                skin_pts.append((o, vi))
    skin_pts = list(dict.fromkeys(skin_pts))
    moved = 0
    for _ in range(rounds):
        tree = BVHTree.FromPolygons([v.co for v in me.vertices], [tuple(p.vertices) for p in me.polygons])
        need = []
        for o, vi in skin_pts:
            v = o.data.vertices[vi]
            p = o.matrix_world @ v.co
            n = (o.matrix_world.to_3x3() @ v.normal).normalized()
            if not (lo.x - size * .1 <= p.x <= hi.x + size * .1 and lo.y - size * .1 <= p.y <= hi.y + size * .1
                    and lo.z - size * .1 <= p.z <= hi.z + size * .1):
                continue
            back = 2 * need_gap
            hit = tree.ray_cast(p - n * back, n, back + .06 * size)
            if hit[0] is None:
                continue
            ahead = hit[3] - back   # the piece's distance in front of the skin (< 0: the skin is out through it)
            if ahead < need_gap:
                need.append((hit[0], n * (need_gap - ahead)))
        if not need:
            break
        kd_n = kdtree.KDTree(len(need))
        for i, (q, _m) in enumerate(need):
            kd_n.insert(q, i)
        kd_n.balance()
        for v in me.vertices:
            best = Vector()
            for co, i, d in kd_n.find_range(v.co, radius):
                m = need[i][1] * (1 - (d / radius) ** 2)
                if m.length > best.length:
                    best = m
            if best.length > 0:
                v.co += best
                moved += 1
        me.update()
    return moved


rep["bumps_moved"] = push_bumps(max(.06 * size, 1e-6)) if job.get("push", True) else 0

# ---------------------------------------------------------------------------------------------- mirrored copy
pieces = [(seg, side)]
if job.get("mirror") and "{S}" in "".join(K["bones"]):
    hips = next((b for b in d_arm.data.bones if norm(b.name) == "hips"), None)
    mx = (d_arm.matrix_world @ hips.head_local).x if hips else 0.0
    me2 = me.copy()
    for v in me2.vertices:
        v.co.x = 2 * mx - v.co.x
    bm = bmesh.new()
    bm.from_mesh(me2)
    bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
    bm.to_mesh(me2)
    bm.free()
    o2 = bpy.data.objects.new(seg.name + "_m", me2)
    bpy.context.scene.collection.objects.link(o2)
    other = "R" if side == "L" else "L"
    pieces.append((o2, other))
    swap = lambda n: n.replace("Left", "\0").replace("Right", "Left").replace("\0", "Right")  # noqa: E731
    ALLOWED_M = [{swap(b) for b in a} for a in ALLOWED]
else:
    ALLOWED_M = None

# ---------------------------------------------------------------------------------------------- 4-5. wall, weights
inner = bpy.data.materials.get("knife_inner")


def inner_material(o):
    """A darker copy of the piece's first material for the wall's inside (its texture times 0.45)."""
    if not o.data.materials:
        return None
    m = o.data.materials[0].copy()
    m.name = "knife_inner"
    if m.use_nodes:
        bsdf = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is not None:
            inp = bsdf.inputs["Base Color"]
            if inp.is_linked:
                src = inp.links[0].from_socket
                mix = m.node_tree.nodes.new("ShaderNodeMix")
                mix.data_type = "RGBA"
                mix.blend_type = "MULTIPLY"
                mix.inputs["Factor"].default_value = 1.0
                mix.inputs[7].default_value = (.45, .45, .45, 1)
                m.node_tree.links.new(src, mix.inputs[6])
                m.node_tree.links.new(mix.outputs[2], inp)
            else:
                c = inp.default_value
                inp.default_value = (c[0] * .45, c[1] * .45, c[2] * .45, c[3])
    o.data.materials.append(m)
    return len(o.data.materials) - 1


def bone_seg(name):
    b = d_arm.data.bones.get(name)
    W = d_arm.matrix_world
    return (W @ b.head_local, W @ b.tail_local) if b else None


def outward_by(bones):
    segs = [s for s in (bone_seg(b) for b in bones) if s]

    def out(p):
        best, bd = None, 1e9
        for a, b in segs:
            ab = b - a
            t = max(0.0, min(1.0, (p - a).dot(ab) / max(ab.length_squared, 1e-12)))
            q = a + ab * t
            if (p - q).length < bd:
                best, bd = q, (p - q).length
        return p - best if best is not None else Vector((0, 0, 1))
    return out


def weights(o, sd, allowed, main_bones, joint_pts, rigid, edge_pts):
    """Our skin's weights under each vertex (only its allowed bones), smoothed over the piece, then drawn towards the
    piece's own weights (its main bones, or the piece's mean for a torso piece) by rigid — less by a rim near a joint."""
    me_ = o.data
    n = len(me_.vertices)
    raw = []
    for v in me_.vertices:
        allow = allowed[v.index] if v.index < len(allowed) else set(BVH)
        hit = nearest_skin(v.co, allow)
        acc = {}
        if hit is not None and not isinstance(hit[2][0], bpy.types.Object):
            loc, nrm, (b, idx), d = hit
            bo, tri = by_bone[b][2][idx]
            a_, b_, c_ = (bo.matrix_world @ bo.data.vertices[i].co for i in tri)
            bc = barycentric_transform(loc, a_, b_, c_, Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1)))
            for w, vi in zip(bc, tri):
                for g in bo.data.vertices[vi].groups:
                    nm = bo.vertex_groups[g.group].name
                    if nm in allow or nm in main_bones:   # (a wrist's skin carries the fingers too: not a bracer's)
                        acc[nm] = acc.get(nm, 0.0) + max(0.0, w) * g.weight
        elif hit is not None:   # over a piece under it: its weights (an outer layer follows the layer beneath)
            loc, nrm, (uo, idx), d = hit
            poly = uo.data.polygons[idx]
            for vi in poly.vertices:
                for g in uo.data.vertices[vi].groups:
                    nm = uo.vertex_groups[g.group].name
                    acc[nm] = acc.get(nm, 0.0) + g.weight / len(poly.vertices)
        tot = sum(acc.values())
        raw.append({k: x / tot for k, x in acc.items()} if tot > 1e-6 else {})
    radius = max(.12 * size, 1e-6)   # a piece is stiffer than skin
    sample = list(range(0, n, max(1, n // 3000)))
    kd = kdtree.KDTree(len(sample))
    for k, vi in enumerate(sample):
        kd.insert(me_.vertices[vi].co, k)
    kd.balance()
    sm = []
    for vi in sample:
        acc, tot = {}, 0.0
        for co, k, d in kd.find_range(me_.vertices[vi].co, radius):
            w = 1 - (d / radius) ** 2
            tot += w
            for nm, x in raw[sample[k]].items():
                acc[nm] = acc.get(nm, 0.0) + w * x
        sm.append({nm: x / tot for nm, x in acc.items()} if tot else raw[vi])
    soft = []
    for v in me_.vertices:
        acc, tot = {}, 0.0
        for co, k, d in kd.find_n(v.co, 4):
            w = 1 / (d + 1e-6 * radius)
            tot += w
            for nm, x in sm[k].items():
                acc[nm] = acc.get(nm, 0.0) + w * x
        soft.append({nm: x / tot for nm, x in acc.items()} if tot else {})
    # the piece's own: its main bone alone (a limb's tube, a helmet), or the mean of its skin over the piece (a torso
    # piece moves as one with the spine as a whole)
    mains = [b for b in main_bones if b in d_arm.data.bones]
    if len(mains) == 1:
        stiff = {mains[0]: 1.0}
    else:
        acc = {}
        for w in soft:
            for nm, x in w.items():
                if nm in mains:
                    acc[nm] = acc.get(nm, 0) + x
        tot = sum(acc.values()) or 1.0
        stiff = {nm: x / tot for nm, x in acc.items()} or {mains[0]: 1.0} if mains else {}
    # a rim near a joint (the sheet's open edge, before the wall closed it): soft over `band` from it
    rim = [p for p in edge_pts if joint_pts and min((p - j).length for j in joint_pts) < .09 * H]
    band = min(.05 * H, .25 * size)
    kdr = None
    if rim:
        kdr = kdtree.KDTree(len(rim))
        for i, p in enumerate(rim):
            kdr.insert(p, i)
        kdr.balance()
    groups, soft_n = {}, 0
    own_set = set(mains) | set(stiff)
    for v, w in zip(me_.vertices, soft):
        # as stiff as the share of its skin on the piece's own bones: a cuirass's pauldron follows the arm, the skin over
        # the shoulder blade the shoulder, the chest the spine; a bracer by the elbow eases off by itself
        tot_w = sum(w.values())
        share = (sum(x for nm, x in w.items() if nm in own_set) / tot_w) if tot_w > 1e-6 else 1.0
        tube = rigid >= .8   # (a bracer, a greave, a helmet: a rim that follows the next bone all the way folds like a
        r = rigid * ((.85 + .15 * share) if tube else share)   # crushed can at a bent elbow — it eases off a little only)
        if kdr is not None and r > 0:
            d = kdr.find(v.co)[2]
            f = KG.smoothstep(d / band)
            if f < .99:
                soft_n += 1
            r *= (.85 + .15 * f) if tube else (.15 + .85 * f)
        acc = {nm: x * (1 - r) for nm, x in w.items()}
        for nm, x in stiff.items():
            acc[nm] = acc.get(nm, 0) + r * x
        top = sorted(acc.items(), key=lambda kv: -kv[1])[:4]
        tot = sum(x for _, x in top) or 1.0
        if not top:
            top, tot = list(stiff.items())[:1] or [], 1.0
        for nm, x in top:
            if x / tot < 1e-3:
                continue
            g = groups.get(nm) or o.vertex_groups.new(name=nm)
            groups[nm] = g
            g.add([v.index], x / tot, "REPLACE")
    return sorted(groups), soft_n, len(rim)


out_objs, RIM_PTS = [], []   # (the pieces' open edges before the wall: where the mask's band is measured from)
for o, sd in pieces:
    mains = [bone_named(d_arm, b, sd) for b in K["bones"]]
    mains = [b for b in mains if b]
    joints = []
    for j in K["joints"]:
        nm = bone_named(d_arm, j, sd)
        if nm:
            joints.append(d_arm.matrix_world @ d_arm.data.bones[nm].head_local)
    allowed = ALLOWED if o is seg else ALLOWED_M
    # the wall needs the vertex count after it: allowed sets extended to the new (inner) vertices by their twins
    n0 = len(o.data.vertices)
    bm = bmesh.new()
    bm.from_mesh(o.data)
    edge_pts = [v.co.copy() for v in bm.verts if any(len(e.link_faces) == 1 for e in v.link_edges)]
    RIM_PTS.extend(edge_pts)
    if job.get("wall", True):
        im = inner_material(o)
        wrep = KG.make_wall(bm, THICK, outward_by(mains or [b.name for b in d_arm.data.bones]), inner_mat=im)
    else:
        wrep = {"inner": 0, "rim": 0}
    if job.get("double_sided"):
        for m in o.data.materials:
            if m is not None:
                m.use_backface_culling = False
    bm.to_mesh(o.data)
    bm.free()
    for p in o.data.polygons:
        p.use_smooth = True
    allowed_all = (list(allowed) + list(allowed) if job.get("wall", True) else list(allowed)) if allowed is not None else []
    # (make_wall adds the inner vertices in the outer ones' order, one each)
    allowed_all = allowed_all[:len(o.data.vertices)]
    o.vertex_groups.clear()
    used, soft_n, rim_n = weights(o, sd, allowed_all, mains, joints, RIGID, edge_pts)
    mod = o.modifiers.new("Armature", "ARMATURE")
    mod.object = d_arm
    o.parent = d_arm
    o.matrix_parent_inverse = d_arm.matrix_world.inverted()
    o.name = f"Wear_{job.get('item', kind)}_{sd}"
    rep[o.name] = {"vertices": len(o.data.vertices), "tris": sum(len(p.vertices) - 2 for p in o.data.polygons),
                   "wall": wrep, "bones": [b.split(":")[-1] for b in used][:8], "soft_rim_vertices": soft_n,
                   "rim_near_joint": rim_n, "sheet_vertices": n0}
    out_objs.append(o)

# ---------------------------------------------------------------------------------------------- 6. the mask
def tips_hidden(keys, pieces, share=.03):
    """keys with the small islands of shown skin cut off by the hidden skin and outside the shell hidden too: an ear's
    tip left sticking out of a helmet's ear hole like a spike (the skin seen through a visor's slit is inside the shell:
    it stays, or the slit would show the head's inside)."""
    pv, pf = [], []
    for o in pieces:
        base = len(pv)
        pv += [o.matrix_world @ v.co for v in o.data.vertices]
        pf += [tuple(base + i for i in p.vertices) for p in o.data.polygons]
    pt = BVHTree.FromPolygons(pv, pf)
    hid = {tuple(k) for k in keys if len(k) == 3}
    kk = lambda c: (round(c.x * 1000), round(c.z * 1000), round(-c.y * 1000))  # noqa: E731
    nb, pos = {}, {}
    for o in body:
        ks = [kk(v.co) for v in o.data.vertices]
        for v, k in zip(o.data.vertices, ks):
            pos.setdefault(k, o.matrix_world @ v.co)
        for e in o.data.edges:
            a_, b_ = ks[e.vertices[0]], ks[e.vertices[1]]
            nb.setdefault(a_, set()).add(b_)
            nb.setdefault(b_, set()).add(a_)
    shown = [k for k in nb if k not in hid]
    seen, isl = set(), []
    for k0 in shown:
        if k0 in seen:
            continue
        comp, st = [k0], [k0]
        seen.add(k0)
        while st:
            k = st.pop()
            for j in nb[k]:
                if j not in hid and j not in seen:
                    seen.add(j)
                    comp.append(j)
                    st.append(j)
        isl.append(comp)
    isl.sort(key=len, reverse=True)
    axes = [Vector(d) for d in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))]
    add = []
    for comp in isl[1:]:
        if len(comp) > share * len(shown):
            continue
        p = sum((pos[k] for k in comp), Vector()) / len(comp)
        inside = sum(1 for d in axes if pt.ray_cast(p, d, size * 2)[0] is not None)
        if inside < 5:   # (not closed in by the shell: out in the open)
            add += comp
    rep["mask_tips_hidden"] = len(add)
    return list(keys) + [list(k) for k in add]


def seen_kept(keys, pieces, deg=25, rays=24):
    """keys without the skin seen from outside past the piece (through a visor's slits, an ear's hole): a ray along
    its normal or within `deg` of it gets out without meeting the piece or the body. Hidden, it showed as a hole."""
    pv, pf = [], []
    for o in pieces:
        base = len(pv)
        pv += [o.matrix_world @ v.co for v in o.data.vertices]
        pf += [tuple(base + i for i in p.vertices) for p in o.data.polygons]
    pt = BVHTree.FromPolygons(pv, pf)
    bv, bf = [], []
    for o in body:
        base = len(bv)
        bv += [o.matrix_world @ v.co for v in o.data.vertices]
        bf += [tuple(base + i for i in p.vertices) for p in o.data.polygons]
    bt = BVHTree.FromPolygons(bv, bf)
    hid = {tuple(k) for k in keys if len(k) == 3}
    reach = size * 1.5
    gone = set()
    for o in body:
        W = o.matrix_world
        R = W.to_3x3()
        for v in o.data.vertices:
            c = v.co
            k = (round(c.x * 1000), round(c.z * 1000), round(-c.y * 1000))
            if k not in hid:
                continue
            p, n = W @ c, (R @ v.normal).normalized()
            t1 = n.orthogonal().normalized()
            t2 = n.cross(t1)
            dirs = [n]
            for i in range(rays):
                a = 2 * math.pi * i / rays
                th = math.radians(deg) * (.5 + .5 * (i % 2))
                dirs.append((n * math.cos(th) + (t1 * math.cos(a) + t2 * math.sin(a)) * math.sin(th)).normalized())
            for d in dirs:
                o0 = p + n * 1e-4 * H
                if pt.ray_cast(o0, d, reach)[0] is None and bt.ray_cast(o0 + d * 2e-3 * H, d, reach)[0] is None:
                    gone.add(k)
                    break
    rep["mask_seen_kept"] = len(gone)
    return [k for k in keys if not (len(k) == 3 and tuple(k) in gone)]


def bones_hidden(pieces, descend, margin=.05, least=.04):
    """Variant A by the bone (job "mask_way": "bones"): every body vertex whose main bone is one of the piece's own,
    within the stretch of that bone the piece covers (its vertices' reach along it, `margin` of the bone round it),
    hidden; with `descend` (a helmet, a boot) the bones past a covered bone's tail wholly. Hidden only where the piece
    is over it, our bigger skull stood out over the helmet and our shins before the greaves: the pieces cut from a
    dressed skeleton carry its own bones, ours go there. A bone with under `least` of the piece's vertices is left."""
    Wa = d_arm.matrix_world
    B = {b.name: b for b in d_arm.data.bones}
    span, cnt, tot = {}, {}, 0
    for o in pieces:
        gi = {g.index: g.name for g in o.vertex_groups}
        Wo = o.matrix_world
        for v in o.data.vertices:
            if not v.groups:
                continue
            g = max(v.groups, key=lambda x: x.weight)
            bn = gi.get(g.group)
            if bn not in B or g.weight < .3:
                continue
            tot += 1
            b = B[bn]
            h, t = Wa @ b.head_local, Wa @ b.tail_local
            d = t - h
            u = (Wo @ v.co - h).dot(d) / max(d.length_squared, 1e-12)
            s = span.setdefault(bn, [u, u])
            s[0], s[1] = min(s[0], u), max(s[1], u)
            cnt[bn] = cnt.get(bn, 0) + 1
    span = {b: s for b, s in span.items() if cnt[b] >= least * max(1, tot)}
    whole = set()
    if descend:
        for bn, s in span.items():
            if s[1] >= .9:
                whole |= {c.name for c in B[bn].children_recursive}
    out = set()
    for o in body:
        gi = {g.index: g.name for g in o.vertex_groups}
        Wo = o.matrix_world
        for v in o.data.vertices:
            if not v.groups:
                continue
            g = max(v.groups, key=lambda x: x.weight)
            bn = gi.get(g.group)
            on = bn in whole
            if not on and bn in span:
                b = B[bn]
                h, t = Wa @ b.head_local, Wa @ b.tail_local
                d = t - h
                u = (Wo @ v.co - h).dot(d) / max(d.length_squared, 1e-12)
                on = span[bn][0] - margin <= u <= span[bn][1] + margin
            if on:
                c = v.co
                out.add((round(c.x * 1000), round(c.z * 1000), round(-c.y * 1000)))
    rep["mask_bones"] = {b: [round(s[0], 2), round(s[1], 2)] for b, s in span.items()}
    rep["mask_bones_whole"] = sorted(whole)[:12]
    return out


if job.get("mask"):
    import body_mask as BM
    zs = [(o.matrix_world @ v.co).z for o in body for v in o.data.vertices]
    Hm = max(zs) - min(zs)
    mm = lambda x: x / 1750 * Hm  # noqa: E731
    way = job.get("mask_way") or K["mask"]
    if way == "press":
        keys = BM.press_under(body, out_objs, mm(float(job.get("press_in") or K.get("press", 15))), mm(30),
                              by_bone=kind != "cuirass")
        if kind == "cuirass":   # the middle under the plate hidden too (a goblin's nipples, narrower than the plate's
            # triangles, came out through it in the clips), the band round its edge only pressed in (hidden there, the
            # waist and the shoulder blades opened holes as they bent away from its rim: armour_gen's cuirass)
            core = BM.body_mask(body, out_objs, erode=1)   # (no cone: a nipple's sides face away from the plate)
            # the band from the piece's own edge (its sheet's open edge), not from the skin «not under» it: a nipple's
            # sides are not under the plate, and keep_band gave the nipple itself back
            band = mm(float(job.get("band") or 40))
            kd_r = kdtree.KDTree(max(1, len(RIM_PTS)))
            for i, q in enumerate(RIM_PTS):
                kd_r.insert(q, i)
            kd_r.balance()
            cset = {tuple(k) for k in core if len(k) == 3}
            hset = set()
            for o in body:
                W = o.matrix_world
                for v in o.data.vertices:
                    c = v.co
                    k = (round(c.x * 1000), round(c.z * 1000), round(-c.y * 1000))
                    if k in cset and (not RIM_PTS or kd_r.find(W @ c)[2] > band):
                        hset.add(k)
            rep["mask_core"] = [sum(1 for k in core if len(k) == 3), len(hset)]   # (under it, hidden past the band)
            keys = [list(k) for k in hset] + [k for k in keys if tuple(k[:3]) not in hset]
    elif way == "none":   # variant B: nothing of the body hidden (our own bones stay, the part's were cut out)
        keys = []
    elif way == "hide":   # variant A: all of the body under it hidden (its own bones show instead)
        keys = BM.body_mask(body, out_objs, erode=0)
    elif way == "bones":   # variant A by the bone: ours on the piece's bones over its stretch, and under it
        under = {tuple(k) for k in BM.body_mask(body, out_objs, erode=0) if len(k) == 3}
        keys = [list(k) for k in under | bones_hidden(out_objs, bool(job.get("descend", kind in ("helmet", "footwear"))))]
    elif way == "head":
        keys = seen_kept(BM.body_mask(body, out_objs, cover=30, erode=1), out_objs)
        # only the skin that moves with the head itself: by the jaw, the lips, the neck it moves under the rigid shell
        head_b = next((b.name for b in d_arm.data.bones if norm(b.name) == "head"), None)
        loose = set()
        for o in body:
            gi = {g.index: g.name for g in o.vertex_groups}
            for v in o.data.vertices:
                tot = sum(g.weight for g in v.groups)
                on = sum(g.weight for g in v.groups if gi[g.group] == head_b)
                if tot > 1e-6 and on / tot < .85:
                    c = v.co
                    loose.add((round(c.x * 1000), round(c.z * 1000), round(-c.y * 1000)))
        n0 = len(keys)
        keys = [k for k in keys if not (len(k) == 3 and tuple(k) in loose)]
        rep["mask_loose_kept"] = n0 - len(keys)
        keys = tips_hidden(keys, out_objs)
        head = next((b for b in d_arm.data.bones if norm(b.name) == "head"), None)
        skip = ({head.name} | {c.name for c in head.children_recursive}) if head else set()
        keys = BM.keep_rim(body, keys, mm(float(job.get("head_keep") or 25)), skip_bones=skip)
    else:
        keys = BM.body_mask(body, out_objs, cover=30, erode=1)
    keys = [list(k) for k in keys]
    Path(job["mask"]).write_text(json.dumps(sorted(keys)), encoding="utf-8")
    rep["mask"] = {"way": way, "hidden": sum(1 for k in keys if len(k) == 3), "moved": sum(1 for k in keys if len(k) == 6)}

# ---------------------------------------------------------------------------------------------- export
for o in list(bpy.data.objects):
    if o.type == "MESH" and o not in out_objs:
        bpy.data.objects.remove(o, do_unlink=True)
    elif o.type == "ARMATURE" and o is not d_arm:
        bpy.data.objects.remove(o, do_unlink=True)
for img in bpy.data.images:   # (a generated model's atlas: at most 2048)
    if max(img.size) > 2048:
        k = 2048 / max(img.size)
        img.scale(int(img.size[0] * k), int(img.size[1] * k))
d_arm.data.pose_position = "POSE"
bpy.ops.object.select_all(action="DESELECT")
for o in out_objs + [d_arm]:
    o.select_set(True)
bpy.context.view_layer.objects.active = d_arm
Path(job["out"]).parent.mkdir(parents=True, exist_ok=True)
opaque = all(getattr(m, "blend_method", "OPAQUE") == "OPAQUE" for o in out_objs for m in o.data.materials if m)
if opaque:   # (an RGBA map is kept as PNG by the exporter: Tripo's metal/roughness PNG alone was 9 MB)
    for img in bpy.data.images:
        img.alpha_mode = "NONE"
bpy.ops.export_scene.gltf(filepath=job["out"], export_format="GLB", use_selection=True, export_skins=True,
                          export_animations=False, export_influence_nb=4,   # (a generated model's 2048 atlas as PNG: 12 MB a piece)
                          export_image_format="JPEG" if opaque else "AUTO", export_jpeg_quality=90)
if job.get("report"):
    Path(job["report"]).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
print("KFIT_OK " + json.dumps(rep), flush=True)
