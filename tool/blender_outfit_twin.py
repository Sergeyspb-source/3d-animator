"""Runs INSIDE Blender (background): a dressed model put onto its bare twin (the same generated character without
the clothes) and skinned to the twin's skeleton, for the knife (knife.prepare with a twin): no UniRig on the
dressed model, and the knife's fit then carries a piece by the twin's skeleton onto any character with no squeeze
by the girth of the clothes (pilot «outfit from a dressed model», docs/Solve problems/2026-12-02_outfit-from-model).

    blender -b -P blender_outfit_twin.py -- job.json
job {"dressed": GLB, "twin": the twin's rigged GLB, "landmarks": its <stem>_landmarks.json, "out": GLB, "report": JSON}

1) by the head (the face is the same: the generator's identity): scale and shift only, a trimmed ICP of the twin's
   skin above the mouth onto the dressed model (5° turns of a head nodding are not a turn of the body);
2) the pose: two generations stand a little differently (the pilot's legs 3-5 cm forward, arms 1.5 cm lower): each
   limb joint's offset read off cross-section middles of the dressed model and of the twin near it (a slice where the
   clothes are wider than 2.2x the limb is left out: a coat's skirt is no limb), a smooth translation field by bones
   (nearest segments, Gaussian 3 % of the height) takes the dressed model into the twin's body frame;
3) skinned: every vertex to the dominant bone of the nearest twin skin vertex, cloth hanging below the hips farther
   than 2 % of the height from the skin to the hips (a coat's skirt: by the thighs it tore at the hips on other
   bodies), weights smoothed over the mesh (hard 1.0 to the nearest bone tore a boot's cuff).
Prints TWIN_OK / TWIN_FAIL."""
import json
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.kdtree import KDTree

job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))
rep = {}


def fail(msg):
    print("TWIN_FAIL " + msg)
    sys.exit(0)


def imp(p):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(p))
    return [o for o in bpy.data.objects if o not in before]


def g2b(a):   # glTF (x, y up, z) -> Blender (x, -z, y)
    a = np.asarray(a, float)
    return np.stack([a[..., 0], -a[..., 2], a[..., 1]], -1)


def b2g(a):
    a = np.asarray(a, float)
    return np.stack([a[..., 0], a[..., 2], -a[..., 1]], -1)


bpy.ops.wm.read_factory_settings(use_empty=True)
tw = imp(job["twin"])
arm = next((o for o in tw if o.type == "ARMATURE"), None)
if arm is None:
    fail("the twin has no skeleton")
arm.data.pose_position = "REST"
bpy.context.view_layer.update()
body = max((o for o in tw if o.type == "MESH" and o.vertex_groups), key=lambda o: len(o.data.vertices), default=None)
if body is None:
    fail("the twin has no skinned body")
gname = {g.index: g.name for g in body.vertex_groups}
B = b2g(np.array([tuple(body.matrix_world @ v.co) for v in body.data.vertices]))
dom = [gname[max(v.groups, key=lambda g: g.weight).group] if v.groups else None for v in body.data.vertices]
for o in tw:
    if o.type == "MESH":
        bpy.data.objects.remove(o, do_unlink=True)

dr = [o for o in imp(job["dressed"]) if o.type == "MESH"]
if not dr:
    fail("the dressed model has no mesh")
for o in bpy.data.objects:
    o.select_set(False)
for o in dr:
    o.select_set(True)
bpy.context.view_layer.objects.active = dr[0]
if len(dr) > 1:
    bpy.ops.object.join()
D = dr[0]
D.parent = None
D.data.transform(D.matrix_world)
D.matrix_world.identity()
for o in [o for o in bpy.data.objects if o.type == "ARMATURE" and o is not arm]:
    bpy.data.objects.remove(o, do_unlink=True)
D.vertex_groups.clear()
for m in list(D.modifiers):
    D.modifiers.remove(m)
S = b2g(np.array([tuple(v.co) for v in D.data.vertices]))

L = json.loads(Path(job["landmarks"]).read_text(encoding="utf-8"))
J = {k: np.array(v, float) for k, v in L["joints"].items()}
chin = L["marks"]["chin"][1]
top = J["head_top"][1]
H = top - min(J["heel_L"][1], J["heel_R"][1])


def kd(P):
    t = KDTree(len(P))
    for i, p in enumerate(P):
        t.insert(Vector(p), i)
    t.balance()
    return t


# 1) by the head: scale and shift
yb = chin + .35 * (top - chin)
Bh = B[B[:, 1] > yb]
s, t = 1.0, np.array([0, B[:, 1].max() - S[:, 1].max(), 0])
t[0] = np.median(Bh[:, 0]) - np.median(S[S[:, 1] > S[:, 1].max() - (top - yb), 0])
d = np.zeros(len(Bh))
for it in range(50):
    Sx = s * S + t
    idx = np.where(Sx[:, 1] > yb - .015 * H)[0]
    tree = kd(Sx[idx])
    hits = [tree.find(Vector(p)) for p in Bh]
    j = np.array([h[1] for h in hits])
    d = np.array([h[2] for h in hits])
    keep = d < np.quantile(d, .8)
    A, Bt = S[idx[j[keep]]], Bh[keep]
    ma, mb = A.mean(0), Bt.mean(0)
    s = float(((A - ma) * (Bt - mb)).sum() / ((A - ma) ** 2).sum())
    t = mb - s * ma
rep["head_error_pc"] = round(float(d[d < np.quantile(d, .8)].mean() / H * 100), 3)
rep["scale"] = round(s, 4)
S = s * S + t

# 2) the pose: joint offsets from cross-section middles, a translation field by bones
SEGS = [("hips", "spine"), ("spine", "spine1"), ("spine1", "spine2"), ("spine2", "neck"), ("neck", "head"), ("head", "head_top")]
for sd in "LR":
    SEGS += [("spine2", f"shoulder_{sd}"), (f"shoulder_{sd}", f"arm_{sd}"), (f"arm_{sd}", f"forearm_{sd}"), (f"forearm_{sd}", f"hand_{sd}"),
             (f"hand_{sd}", f"hand_end_{sd}"), ("hips", f"upleg_{sd}"), (f"upleg_{sd}", f"leg_{sd}"), (f"leg_{sd}", f"foot_{sd}"),
             (f"foot_{sd}", f"toe_{sd}"), (f"toe_{sd}", f"toe_end_{sd}"), (f"foot_{sd}", f"heel_{sd}")]
SEGS = [g for g in SEGS if all(k in J for k in g)]


def slice_mid(P, along, at, side_axis, sign, band, lim):
    m = (np.abs(P[:, along] - at) < band) & (P[:, side_axis] * sign > .02 * H) & (np.abs(P[:, side_axis]) < lim)
    if m.sum() < 20:
        return None, None
    Q = P[m]
    lo, hi = Q.min(0), Q.max(0)
    return (lo + hi) / 2, hi - lo


OFF = {k: np.zeros(3) for k in J}
band = .006 * H / .947
for sd, sg in (("L", 1), ("R", -1)):
    # legs: across x and z at the knee and the ankle (y slices)
    for jn in (f"leg_{sd}", f"foot_{sd}"):
        if jn not in J:
            continue
        ys = [J[jn][1] + dy * H for dy in (-.03, -.015, 0, .015, .03)] if jn.startswith("leg") else [J[jn][1] + dy * H for dy in (.03, .06, .09)]
        diffs = []
        for y in ys:
            cb, wb = slice_mid(B, 1, y, 0, sg, band, .27 * H)
            cs, ws = slice_mid(S, 1, y, 0, sg, band, .27 * H)
            if cb is None or cs is None or max(ws[0] / max(wb[0], 1e-6), ws[2] / max(wb[2], 1e-6)) > 2.2:
                continue
            diffs.append(cs - cb)
        if diffs:
            dm = np.median(diffs, 0)
            OFF[jn] = np.array([dm[0], 0, dm[2]])
    # arms: across y and z at the elbow and the wrist (x slices)
    for jn in (f"forearm_{sd}", f"arm_{sd}"):   # (not the hand: a mitten's fist moved its middle by 2 cm - the hand goes as the forearm)
        if jn not in J:
            continue
        xs = [J[jn][0] + sg * dx * H for dx in (-.02, 0, .02)]
        diffs = []
        for x in xs:
            mb = (np.abs(B[:, 0] - x) < band) & (B[:, 1] > J["spine1"][1])
            ms = (np.abs(S[:, 0] - x) < band) & (S[:, 1] > J["spine1"][1])
            if mb.sum() < 20 or ms.sum() < 20:
                continue
            cb = (B[mb].min(0) + B[mb].max(0)) / 2
            cs = (S[ms].min(0) + S[ms].max(0)) / 2
            wb, ws = B[mb].max(0) - B[mb].min(0), S[ms].max(0) - S[ms].min(0)
            if max(ws[1] / max(wb[1], 1e-6), ws[2] / max(wb[2], 1e-6)) > 2.2:
                continue
            diffs.append(cs - cb)
        if diffs:
            dm = np.median(diffs, 0)
            OFF[jn] = np.array([0, dm[1], dm[2]])
    # the ends follow their joint, the roots half of the next one
    if f"hand_{sd}" in J:
        OFF[f"hand_{sd}"] = OFF[f"forearm_{sd}"].copy()
    for a, b in ((f"toe_{sd}", f"foot_{sd}"), (f"toe_end_{sd}", f"foot_{sd}"), (f"heel_{sd}", f"foot_{sd}"), (f"hand_end_{sd}", f"hand_{sd}")):
        if a in J:
            OFF[a] = OFF[b].copy()
    if f"upleg_{sd}" in J:
        OFF[f"upleg_{sd}"] = .5 * OFF[f"leg_{sd}"] * np.array([0, 0, 1])
    if f"shoulder_{sd}" in J:
        OFF[f"shoulder_{sd}"] = .35 * OFF[f"arm_{sd}"]
legs = [OFF[k] for k in ("upleg_L", "upleg_R") if k in OFF]
OFF["hips"] = np.mean(legs, 0) if legs else np.zeros(3)
for k, f in (("spine", .66), ("spine1", .4), ("spine2", .2)):
    if k in OFF:
        OFF[k] = OFF["hips"] * f
cap = .07 * H
for k in OFF:
    n = np.linalg.norm(OFF[k])
    if n > cap:
        OFF[k] *= cap / n
rep["offsets_pc"] = {k: [round(float(x / H * 100), 2) for x in v] for k, v in OFF.items() if np.linalg.norm(v) > 1e-4}


def seg_dist(P, a, b):
    ab = b - a
    tt = np.clip(((P - a) @ ab) / max(1e-12, ab @ ab), 0, 1)
    return np.linalg.norm(P - (a + tt[:, None] * ab), axis=1), tt


def field(P, frame):
    Jf = {k: J[k] + (OFF[k] if frame == "sample" else 0) for k in J}
    Ds, Os = [], []
    for a, b in SEGS:
        dd, tt = seg_dist(P, Jf[a], Jf[b])
        Ds.append(dd)
        Os.append(OFF[a][None] * (1 - tt[:, None]) + OFF[b][None] * tt[:, None])
    Ds, Os = np.array(Ds), np.array(Os)
    w = np.exp(-((Ds - Ds.min(0)) / (.03 * H)) ** 2)
    w /= w.sum(0)
    return (w[:, :, None] * Os).sum(0)


Q = S - field(S, "sample")
S = S - field(Q, "base")
Sb = g2b(S)
for i, v in enumerate(D.data.vertices):
    v.co = Vector(Sb[i])
D.data.update()

# 3) skinned to the twin's skeleton
tree = kd(B)
hz = J["hips"][1]
groups = {}
hips_name = next((n for n in set(dom) if n and n.split(":")[-1] == "Hips"), None)
hung = 0
for i, v in enumerate(D.data.vertices):
    p = S[i]
    co, k, dist = tree.find(Vector(p))
    bn = dom[k]
    if hips_name and p[1] < hz and dist > .02 * H and (bn or "").split(":")[-1] in ("LeftUpLeg", "RightUpLeg", "LeftLeg", "RightLeg"):
        bn = hips_name
        hung += 1
    if bn is None:
        continue
    g = groups.get(bn) or D.vertex_groups.new(name=bn)
    groups[bn] = g
    g.add([i], 1.0, "REPLACE")
rep["skirt_to_hips"] = hung
bpy.ops.object.select_all(action="DESELECT")
D.select_set(True)
bpy.context.view_layer.objects.active = D
bpy.ops.object.mode_set(mode="WEIGHT_PAINT")
bpy.ops.object.vertex_group_smooth(group_select_mode="ALL", factor=.5, repeat=12)
bpy.ops.object.vertex_group_normalize_all(lock_active=False)
bpy.ops.object.mode_set(mode="OBJECT")
D.parent = arm
D.matrix_parent_inverse = arm.matrix_world.inverted()
mod = D.modifiers.new("Armature", "ARMATURE")
mod.object = arm
D.name = "dressed"
bpy.ops.object.select_all(action="DESELECT")
D.select_set(True)
arm.select_set(True)
bpy.context.view_layer.objects.active = arm
Path(job["out"]).parent.mkdir(parents=True, exist_ok=True)
bpy.ops.export_scene.gltf(filepath=str(job["out"]), export_format="GLB", use_selection=True, export_skins=True,
                          export_animations=False, export_image_format="JPEG", export_jpeg_quality=90)
if job.get("report"):
    Path(job["report"]).write_text(json.dumps(rep, indent=1), encoding="utf-8")
print("TWIN_OK " + json.dumps(rep))
