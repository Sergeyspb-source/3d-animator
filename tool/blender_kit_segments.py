"""Runs INSIDE Blender (background): an assembled kit (blender_kit_assemble.py: every part in the body's space, Tripo
Smart Segment's part names: Helmet, Gorget, Breastplate, Pauldron_L, Forearm_L, Wrist_Cuff_L, Gauntlet_L, Tasset_L,
Hip_Back_L, Thigh_L, Knee_L, Greave_L, Boot_L, ...) cut into the knife's segments, one GLB per item:
the item's parts joined, skinned to the body's skeleton (each vertex to the bone of the nearest body vertex among the
item's own bones), ready for blender_knife_fit.py with the body itself as the «dressed» model (one skeleton: the move is
none). Also the variant A / B numbers for the helmet, a boot and a gauntlet.

    blender -b -P blender_kit_segments.py -- body.glb assembled.glb out_dir [items.json]
"""
import json
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

a = sys.argv[sys.argv.index("--") + 1:]
BODY, KIT, OUT = a[0], a[1], Path(a[2])
OUT.mkdir(parents=True, exist_ok=True)
SPINE = ["Hips", "Spine", "Spine1", "Spine2", "Neck", "LeftShoulder", "RightShoulder"]
ITEMS = {"helmet_skelet": ("helmet", "", ["Helmet", "Helmet_Visor"], ["Head", "Neck"]),
         "gorget_skelet": ("gorget", "", ["Gorget"], ["Neck", "Head", "Spine2", "LeftShoulder", "RightShoulder"]),
         "cuirass_skelet": ("cuirass", "", ["Breastplate", "Backplate"], SPINE),
         "tunic_skelet": ("tunic", "", ["Underarmor"], SPINE + ["LeftArm", "RightArm"]),
         "belt_skelet": ("belt", "", ["Waist_Belt"], ["Hips", "Spine", "LeftUpLeg", "RightUpLeg"])}
for s, S in (("l", "Left"), ("r", "Right")):
    ITEMS.update({f"pauldron_skelet_{s}": ("pauldron", s.upper(), [f"Pauldron_{s.upper()}"], [f"{S}Shoulder", f"{S}Arm", "Spine2"]),
                  f"rerebrace_skelet_{s}": ("rerebrace", s.upper(), [f"Upper_Arm_{s.upper()}"], [f"{S}Arm"]),
                  f"elbow_skelet_{s}": ("elbow", s.upper(), [f"Elbow_{s.upper()}"], [f"{S}Arm", f"{S}ForeArm"]),
                  f"bracer_skelet_{s}": ("bracer", s.upper(), [f"Forearm_{s.upper()}", f"Wrist_Cuff_{s.upper()}"], [f"{S}ForeArm", f"{S}Hand"]),
                  f"glove_skelet_{s}": ("glove", s.upper(), [f"Gauntlet_{s.upper()}"], [f"{S}Hand", f"{S}Hand*"]),
                  f"tassets_skelet_{s}": ("tassets", s.upper(), [f"Tasset_{s.upper()}"], ["Hips", f"{S}UpLeg"]),
                  f"culet_skelet_{s}": ("culet", s.upper(), [f"Hip_Back_{s.upper()}"], ["Hips", f"{S}UpLeg", "Spine"]),
                  f"cuisse_skelet_{s}": ("cuisse", s.upper(), [f"Thigh_{s.upper()}"], [f"{S}UpLeg"]),
                  f"poleyn_skelet_{s}": ("poleyn", s.upper(), [f"Knee_{s.upper()}"], [f"{S}UpLeg", f"{S}Leg"]),
                  f"greave_skelet_{s}": ("greave", s.upper(), [f"Greave_{s.upper()}"], [f"{S}Leg", f"{S}Foot"]),
                  f"footwear_skelet_{s}": ("footwear", s.upper(), [f"Boot_{s.upper()}"], [f"{S}Foot", f"{S}ToeBase", f"{S}Leg"])})
if len(a) > 3:
    want = set(json.loads(Path(a[3]).read_text(encoding="utf-8")))
    ITEMS = {k: v for k, v in ITEMS.items() if k in want}

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=BODY)
arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
arm.data.pose_position = "REST"
bpy.context.view_layer.update()
B = next(o for o in bpy.data.objects if o.type == "MESH" and o.vertex_groups)
gname = {g.index: g.name for g in B.vertex_groups}
short = lambda n: n.split(":")[-1]  # noqa: E731
bw = [B.matrix_world @ v.co for v in B.data.vertices]
dom = []
for v in B.data.vertices:
    best, w = None, 0
    for g in v.groups:
        if g.weight > w:
            best, w = gname[g.group], g.weight
    dom.append(best)
H = max(p.z for p in bw) - min(p.z for p in bw)
full = {short(b.name): b.name for b in arm.data.bones}
for o in [o for o in bpy.data.objects if o.type == "MESH" and o is not B]:
    bpy.data.objects.remove(o, do_unlink=True)
before = set(bpy.data.objects)
bpy.ops.import_scene.gltf(filepath=KIT)
kit = {o.name.split(".")[0]: o for o in bpy.data.objects if o not in before and o.type == "MESH"}


def bones_of(spec):
    out = set()
    for w in spec:
        out |= ({full[k] for k in full if k.startswith(w[:-1])} if w.endswith("*") else ({full[w]} if w in full else set()))
    return out


def region(spec):
    bs = bones_of(spec)
    return [i for i, d in enumerate(dom) if d in bs]


def part_bvh(objs):
    vs, fs = [], []
    for o in objs:
        base = len(vs)
        vs += [o.matrix_world @ v.co for v in o.data.vertices]
        fs += [tuple(base + i for i in p.vertices) for p in o.data.polygons]
    return BVHTree.FromPolygons(vs, fs)


# variant A / B numbers: how much of our bone surface of the region shows past the part (a ray along its normal gets
# out), and how far our bones are from the part's own (median, share of the height)
ab = {}
for nm, spec in (("Helmet", ["Head"]), ("Boot_L", ["LeftFoot", "LeftToeBase"]), ("Gauntlet_L", ["LeftHand", "LeftHand*"])):
    if nm not in kit:
        continue
    objs = [kit[nm]] + ([kit["Helmet_Visor"]] if nm == "Helmet" and "Helmet_Visor" in kit else [])
    t = part_bvh(objs)
    idx = region(spec)
    out = 0
    dist = []
    R3 = B.matrix_world.to_3x3()
    for i in idx:
        p = bw[i]
        n = (R3 @ B.data.vertices[i].normal).normalized()
        if t.ray_cast(p + n * 1e-4, n, .1 * H)[0] is None:
            out += 1
        dist.append(t.find_nearest(p)[3])
    ab[nm] = {"region_vertices": len(idx), "shows_past_the_part": round(out / max(1, len(idx)), 3),
              "median_gap_share": round(float(np.median(dist)) / H, 4), "p90_gap_share": round(float(np.percentile(dist, 90)) / H, 4)}
(OUT / "ab.json").write_text(json.dumps(ab, indent=1), encoding="utf-8")

done = []
for item, (kind, side, names, spec) in ITEMS.items():
    objs = [kit[n] for n in names if n in kit]
    if not objs:
        continue
    bs = bones_of(spec)
    idx = [i for i, d in enumerate(dom) if d in bs]
    kd = KDTree(len(idx))
    for k, i in enumerate(idx):
        kd.insert(bw[i], k)
    kd.balance()
    # one mesh for the item
    for o in bpy.data.objects:
        o.select_set(False)
    copies = []
    for o in objs:
        c = o.copy()
        c.data = o.data.copy()
        bpy.context.scene.collection.objects.link(c)
        copies.append(c)
    for c in copies:
        c.select_set(True)
    bpy.context.view_layer.objects.active = copies[0]
    if len(copies) > 1:
        bpy.ops.object.join()
    seg = copies[0]
    seg.data.transform(seg.matrix_world)
    seg.matrix_world.identity()
    seg.vertex_groups.clear()
    groups = {}
    for v in seg.data.vertices:
        co, k, d = kd.find(v.co)
        bn = dom[idx[k]]
        g = groups.get(bn) or seg.vertex_groups.new(name=bn)
        groups[bn] = g
        g.add([v.index], 1.0, "REPLACE")
    seg.parent = arm
    seg.matrix_parent_inverse = arm.matrix_world.inverted()
    mod = seg.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    seg.name = item
    bpy.ops.object.select_all(action="DESELECT")
    seg.select_set(True)
    arm.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.export_scene.gltf(filepath=str(OUT / f"{item}.glb"), export_format="GLB", use_selection=True, export_skins=True,
                              export_animations=False, export_image_format="JPEG", export_jpeg_quality=88)
    bpy.data.objects.remove(seg, do_unlink=True)
    done.append({"item": item, "kind": kind, "side": side, "parts": names, "tris": sum(len(p.vertices) - 2 for o in objs for p in o.data.polygons),
                 "bones": sorted(short(b) for b in groups)})
(OUT / "items.json").write_text(json.dumps(done, indent=1), encoding="utf-8")
print("SEGMENTS_OK " + json.dumps({"items": len(done), "ab": ab}))
