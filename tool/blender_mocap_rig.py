"""Runs INSIDE Blender (background): mocap points (MediaPipe body + hands, freemocap_link.prepare) -> a skeleton with
Mixamo names and one clip, saved as FBX (the input of blender_retarget_fbx.py, like a Mixamo file).

    blender -b -P blender_mocap_rig.py -- points.npz out.fbx [name=clip] [glb=out.glb]

The points come upright (+Z), the actor facing -Y, metres. The skeleton's rest is a T-pose of the actor's own sizes
(medians over the clip). Every frame each bone is turned so it points at its next joint, its roll taken from a reference
across it (the hinge of an elbow or a knee when it is bent, the foot's or the body's front when it is straight, the
hand's knuckles for the forearm and the hand, the shoulder line for the chest); the rest is made by the same rules from
T-pose points, so the rolls mean the same at rest and in the clip. Only the hips move; every bone keeps its length.
The spine has no points of its own: its turn (hips line -> shoulder line) is shared by Spine, Spine1, Spine2.
Prints MOCAP_INFO {json}.
"""
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector

argv = sys.argv[sys.argv.index("--") + 1:]
src, dst = Path(argv[0]), Path(argv[1])
opt = dict(a.split("=", 1) for a in argv[2:] if "=" in a)
NAME = opt.get("name", dst.stem)
P = "mixamorig:"
D = np.load(src)
FPS = float(D["fps"][0]) if "fps" in D else 30.0
body = D["body"]
hands = {s: (D["hand_" + s] if "hand_" + s in D else None) for s in "LR"}
F = body.shape[0]
BODY = ["nose", "eye_in_L", "eye_L", "eye_out_L", "eye_in_R", "eye_R", "eye_out_R", "ear_L", "ear_R", "mouth_L",
        "mouth_R", "shoulder_L", "shoulder_R", "elbow_L", "elbow_R", "wrist_L", "wrist_R", "pinky_L", "pinky_R",
        "index_L", "index_R", "thumb_L", "thumb_R", "hip_L", "hip_R", "knee_L", "knee_R", "ankle_L", "ankle_R",
        "heel_L", "heel_R", "toe_L", "toe_R"]
BI = {n: i for i, n in enumerate(BODY)}
HAND = ["wrist", "thumb_cmc", "thumb_mcp", "thumb_ip", "thumb_tip", "index_mcp", "index_pip", "index_dip", "index_tip",
        "middle_mcp", "middle_pip", "middle_dip", "middle_tip", "ring_mcp", "ring_pip", "ring_dip", "ring_tip",
        "pinky_mcp", "pinky_pip", "pinky_dip", "pinky_tip"]
HI = {n: i for i, n in enumerate(HAND)}
FINGERS = [("Thumb", "thumb", ["cmc", "mcp", "ip", "tip"]), ("Index", "index", ["mcp", "pip", "dip", "tip"]),
           ("Middle", "middle", ["mcp", "pip", "dip", "tip"]), ("Ring", "ring", ["mcp", "pip", "dip", "tip"]),
           ("Pinky", "pinky", ["mcp", "pip", "dip", "tip"])]
SIDE = {"L": "Left", "R": "Right"}
UPZ = Vector((0, 0, 1))
BALL_AT, BALL_UP = .72, .3   # the ball joint: along the sole heel -> toe, raised this share of the ankle's height
HEAD_AT = .7                 # the head joint between the neck's base and the ears' middle
NOSE_DOWN = math.radians(float(opt.get("nose_down", "12")))   # the nose under the ears' line with the head upright


def V(a):
    return Vector((float(a[0]), float(a[1]), float(a[2])))


def unit(v, alt=None):
    return v.normalized() if v.length > 1e-9 else (alt if alt is not None else Vector((1, 0, 0)))


def perp(v, d):   # v without its part along d
    return v - d * v.dot(d)


def frame(d, x):
    """rotation (columns x, d, x cross d) from a bone direction and a roll reference across it"""
    d = unit(d)
    x = perp(x, d)
    x = unit(x, d.orthogonal().normalized())
    return Matrix((x, d, x.cross(d))).transposed()


def bend_w(a, b, lo=12.0, hi=30.0):   # 0 when the joint between directions a and b is straight, 1 when bent > hi deg
    ang = math.degrees(a.angle(b)) if a.length > 1e-9 and b.length > 1e-9 else 0.0
    return min(1.0, max(0.0, (ang - lo) / (hi - lo)))


# ---------------------------------------------------------------- joints and references from one frame's points
def joints(b, h):
    """b: {marker: Vector} body points, h: {side: {marker: Vector} | None}. Returns ({bone: (head, tail)},
    {bone: roll reference}) - bones by Mixamo names without the prefix"""
    J, X = {}, {}
    mid = lambda a, c: (b[a] + b[c]) / 2
    hips = mid("hip_L", "hip_R")
    neck0 = mid("shoulder_L", "shoulder_R")
    ears = mid("ear_L", "ear_R")
    trunk = unit(neck0 - hips, UPZ)
    lat_h = b["hip_L"] - b["hip_R"]
    lat_s = b["shoulder_L"] - b["shoulder_R"]
    front_t = unit(perp(lat_h + lat_s, trunk).cross(trunk), Vector((0, -1, 0)))   # (left x up = the front)
    # the spine: a straight line; its twist shared out
    pts = [hips.lerp(neck0, t) for t in (0.0, .1, .4, .7, 1.0)]
    for k, nm in enumerate(["Hips", "Spine", "Spine1", "Spine2"]):
        J[nm] = (pts[k], pts[k + 1])
        t = (0.0, .25, .6, 1.0)[k]
        X[nm] = perp(lat_h, trunk).lerp(perp(lat_s, trunk), t)
    # the neck and the head: the head's up from the ears' line and the nose
    hj = neck0.lerp(ears, HEAD_AT)
    J["Neck"] = (neck0, hj)
    X["Neck"] = lat_s
    lat_e = unit(b["ear_L"] - b["ear_R"])
    fw_h = unit(perp(b["nose"] - ears, lat_e), front_t)
    fw_h = Quaternion(lat_e, -NOSE_DOWN) @ fw_h   # (lifted: the nose is lower than the ears' line)
    up_h = unit(fw_h.cross(lat_e), trunk)
    hl = max(.12, 2.2 * (ears - hj).length)
    J["Head"] = (hj, hj + up_h * hl)
    J["HeadTop_End"] = (hj + up_h * hl, hj + up_h * hl * 1.3)
    X["Head"] = lat_e
    X["HeadTop_End"] = lat_e
    for s in "LR":
        S = SIDE[s]
        sh, el, wr = b["shoulder_" + s], b["elbow_" + s], b["wrist_" + s]
        J[S + "Shoulder"] = (neck0, sh)
        X[S + "Shoulder"] = trunk
        ua, fa = el - sh, wr - el
        fb = (ua.normalized() if ua.length > 1e-9 else ua).cross(front_t)   # straight arm: its hinge from the body's front
        hinge = ua.cross(fa)
        if hinge.dot(fb) < 0:
            hinge = -hinge
        w = bend_w(ua, fa)
        J[S + "Arm"] = (sh, el)
        X[S + "Arm"] = unit(perp(fb, unit(ua)), Vector((0, 0, 1))).lerp(unit(perp(hinge, unit(ua)), Vector((0, 0, 1))), w)
        hp = h.get(s) if h else None
        if hp is not None:   # the hand's points moved onto the body's wrist
            off = wr - hp["wrist"]
            hp = {k: v + off for k, v in hp.items()}
            knuck = hp["index_mcp"] - hp["pinky_mcp"]
            hand_end = hp["middle_mcp"]
        else:   # a hand the hands' tracker never saw: the body's three hand points are too rough to aim it (a bow in
            # the hand moved them: the archers' wrists came out bent 50-90 deg) - the hand goes on along the forearm,
            # turned with it, so the character's hand keeps its own rest relation to its forearm
            knuck = b["index_" + s] - b["pinky_" + s]
            hand_end = wr + unit(fa, Vector((1, 0, 0))) * max(.05, ((b["index_" + s] + b["pinky_" + s]) / 2 - wr).length)
        J[S + "ForeArm"] = (el, wr)
        X[S + "ForeArm"] = knuck
        J[S + "Hand"] = (wr, hand_end)
        X[S + "Hand"] = knuck
        dh = unit(hand_end - wr)
        palm = unit(dh.cross(unit(knuck)))
        if hp is not None:
            for Fn, fn, parts in FINGERS:
                chain = [hp[f"{fn}_{p}"] for p in parts]
                chain.append(chain[-1] + (chain[-1] - chain[-2]) * .6)
                for k in range(4):
                    J[f"{S}Hand{Fn}{k + 1}"] = (chain[k], chain[k + 1])
                    X[f"{S}Hand{Fn}{k + 1}"] = palm if Fn == "Thumb" else knuck
        # the leg: the knee's hinge when bent, else from the foot's front
        hip, kn, an = b["hip_" + s], b["knee_" + s], b["ankle_" + s]
        he, to = b["heel_" + s], b["toe_" + s]
        th, sn = kn - hip, an - kn
        sole = unit(to - he, front_t)
        fb = sole.cross(unit(th, -UPZ))
        hinge = th.cross(sn)
        if hinge.dot(fb) < 0:
            hinge = -hinge
        w = bend_w(th, sn)
        ref = unit(perp(fb, unit(th)), Vector((1, 0, 0))).lerp(unit(perp(hinge, unit(th)), Vector((1, 0, 0))), w)
        J[S + "UpLeg"] = (hip, kn)
        X[S + "UpLeg"] = ref
        J[S + "Leg"] = (kn, an)
        X[S + "Leg"] = ref
        on = he + sole * (an - he).dot(sole)   # the ankle's foot on the sole line
        ball = he.lerp(to, BALL_AT) + (an - on) * BALL_UP
        tip = to + (an - on) * BALL_UP * .5
        J[S + "Foot"] = (an, ball)
        lat_f = unit(sole.cross(unit(an - on, UPZ)), Vector((1, 0, 0)))
        X[S + "Foot"] = lat_f
        J[S + "ToeBase"] = (ball, tip)
        X[S + "ToeBase"] = lat_f
        J[S + "Toe_End"] = (tip, tip + (tip - ball) * .5)
        X[S + "Toe_End"] = lat_f
    return J, X


# ---------------------------------------------------------------- the actor's sizes and a T-pose of them
def pts_of(i):
    b = {n: V(body[i, k]) for n, k in BI.items()}
    h = {s: ({n: V(hands[s][i, k]) for n, k in HI.items()} if hands[s] is not None else None) for s in "LR"}
    return b, h


def med(fn):
    return float(np.median([fn(*pts_of(i)) for i in range(0, F, max(1, F // 200))]))


dist = lambda a, c: (lambda b, h: (b[a] - b[c]).length)
L = {"hip_w": med(dist("hip_L", "hip_R")), "sh_w": med(dist("shoulder_L", "shoulder_R")),
     "trunk": med(lambda b, h: ((b["shoulder_L"] + b["shoulder_R"]) / 2 - (b["hip_L"] + b["hip_R"]) / 2).length),
     "ear_w": med(dist("ear_L", "ear_R")),
     "nose": med(lambda b, h: (b["nose"] - (b["ear_L"] + b["ear_R"]) / 2).length),
     "neck": med(lambda b, h: ((b["ear_L"] + b["ear_R"]) / 2 - (b["shoulder_L"] + b["shoulder_R"]) / 2).length)}
for s in "LR":
    L["ua_" + s] = med(dist("shoulder_" + s, "elbow_" + s))
    L["fa_" + s] = med(dist("elbow_" + s, "wrist_" + s))
    L["th_" + s] = med(dist("hip_" + s, "knee_" + s))
    L["sn_" + s] = med(dist("knee_" + s, "ankle_" + s))
    L["ft_" + s] = med(dist("heel_" + s, "toe_" + s))
    L["ah_" + s] = med(lambda b, h, s=s: ((b["ankle_" + s] - b["heel_" + s]) -
                                          unit(b["toe_" + s] - b["heel_" + s]) * (b["ankle_" + s] - b["heel_" + s]).dot(unit(b["toe_" + s] - b["heel_" + s]))).length)
    if hands[s] is not None:
        for fn, parts in [("thumb", ["wrist", "thumb_cmc", "thumb_mcp", "thumb_ip", "thumb_tip"])] + [
                (f, ["wrist", f"{f}_mcp", f"{f}_pip", f"{f}_dip", f"{f}_tip"]) for f in ("index", "middle", "ring", "pinky")]:
            for k in range(4):
                a, c = parts[k], parts[k + 1]
                L[f"{fn}{k}_{s}"] = med(lambda b, h, s=s, a=a, c=c: (h[s][a] - h[s][c]).length)
leg = max(L["th_L"] + L["sn_L"], L["th_R"] + L["sn_R"])
ah = (L["ah_L"] + L["ah_R"]) / 2
HIP_Z = leg + ah


def tpose():
    """T-pose points of the actor: facing -Y, left = +X, palms down, thumbs forward"""
    b, h = {}, {"L": None, "R": None}
    for s, sx in (("L", 1.0), ("R", -1.0)):
        hip = Vector((sx * L["hip_w"] / 2, 0, HIP_Z))
        b["hip_" + s] = hip
        b["knee_" + s] = hip - Vector((0, 0, L["th_" + s]))
        b["ankle_" + s] = b["knee_" + s] - Vector((0, 0, L["sn_" + s]))
        b["heel_" + s] = b["ankle_" + s] + Vector((0, .22 * L["ft_" + s], -L["ah_" + s]))
        b["toe_" + s] = b["heel_" + s] + Vector((0, -L["ft_" + s], 0))
        sh = Vector((sx * L["sh_w"] / 2, 0, HIP_Z + L["trunk"]))
        b["shoulder_" + s] = sh
        b["elbow_" + s] = sh + Vector((sx * L["ua_" + s], 0, 0))
        wr = b["elbow_" + s] + Vector((sx * L["fa_" + s], 0, 0))
        b["wrist_" + s] = wr
        b["index_" + s] = wr + Vector((sx * .085, -.02, 0))
        b["pinky_" + s] = wr + Vector((sx * .075, .025, 0))
        b["thumb_" + s] = wr + Vector((sx * .04, -.05, 0))
        b["ear_" + s] = Vector((sx * L["ear_w"] / 2, 0, HIP_Z + L["trunk"] + L["neck"]))
        if hands[s] is not None:
            hp = {"wrist": wr}
            base = {"index": (-.022, .0), "middle": (-.004, .0), "ring": (.012, .0), "pinky": (.028, .0)}
            for f, (dy, _) in base.items():
                p = wr + Vector((sx * L[f"{f}0_{s}"] * math.cos(math.asin(min(.9, abs(dy) / max(L[f"{f}0_{s}"], 1e-3)))), dy, 0))
                hp[f"{f}_mcp"] = p
                for k, part in enumerate(["pip", "dip", "tip"]):
                    p = p + Vector((sx * L[f"{f}{k + 1}_{s}"], 0, 0))
                    hp[f"{f}_{part}"] = p
            tdir = Vector((sx * .7, -.7, -.15)).normalized()
            p = wr + Vector((sx * .02, -.015, -.01))
            p = wr + (p - wr).normalized() * L[f"thumb0_{s}"]
            hp["thumb_cmc"] = p
            for k, part in enumerate(["mcp", "ip", "tip"]):
                p = p + tdir * L[f"thumb{k + 1}_{s}"]
                hp[f"thumb_{part}"] = p
            h[s] = hp
    top = HIP_Z + L["trunk"] + L["neck"]
    b["nose"] = Vector((0, -L["nose"] * math.cos(NOSE_DOWN), top - L["nose"] * math.sin(NOSE_DOWN)))
    return b, h


# ---------------------------------------------------------------- the skeleton
TREE = [("Hips", None), ("Spine", "Hips"), ("Spine1", "Spine"), ("Spine2", "Spine1"), ("Neck", "Spine2"),
        ("Head", "Neck"), ("HeadTop_End", "Head")]
for s in "LR":
    S = SIDE[s]
    TREE += [(S + "Shoulder", "Spine2"), (S + "Arm", S + "Shoulder"), (S + "ForeArm", S + "Arm"),
             (S + "Hand", S + "ForeArm")]
    if hands[s] is not None:
        for Fn, _, _ in FINGERS:
            TREE += [(f"{S}Hand{Fn}1", S + "Hand")] + [(f"{S}Hand{Fn}{k}", f"{S}Hand{Fn}{k - 1}") for k in (2, 3, 4)]
    TREE += [(S + "UpLeg", "Hips"), (S + "Leg", S + "UpLeg"), (S + "Foot", S + "Leg"), (S + "ToeBase", S + "Foot"),
             (S + "Toe_End", S + "ToeBase")]

bpy.ops.wm.read_factory_settings(use_empty=True)
scn = bpy.context.scene
scn.render.fps = int(round(FPS))
scn.render.fps_base = scn.render.fps / FPS if abs(scn.render.fps - FPS) > 1e-3 else 1.0
J0, X0 = joints(*tpose())
ad = bpy.data.armatures.new("Armature")
arm = bpy.data.objects.new("Armature", ad)
scn.collection.objects.link(arm)
bpy.context.view_layer.objects.active = arm
bpy.ops.object.mode_set(mode="EDIT")
for nm, par in TREE:
    eb = ad.edit_bones.new(P + nm)
    hd, tl = J0[nm]
    eb.head, eb.tail = hd, tl
    R = frame(tl - hd, X0[nm])
    eb.align_roll(R.col[2])   # the bone's Z: x cross d (its X is then the reference)
    if par:
        eb.parent = ad.edit_bones[P + par]
        eb.use_connect = False
bpy.ops.object.mode_set(mode="OBJECT")
REST = {nm: arm.data.bones[P + nm].matrix_local.to_3x3() for nm, _ in TREE}
REST_HEAD = arm.data.bones[P + "Hips"].head_local.copy()
roll_err = max(math.degrees(REST[nm].col[0].angle(frame(J0[nm][1] - J0[nm][0], X0[nm]).col[0])) for nm, _ in TREE)
for pb in arm.pose.bones:
    pb.rotation_mode = "QUATERNION"

act = bpy.data.actions.new(NAME)
arm.animation_data_create().action = act
prev = {}
for i in range(F):
    J, X = joints(*pts_of(i))
    Wr = {}
    for nm, par in TREE:
        hd, tl = J[nm]
        Wr[nm] = frame(tl - hd, X[nm])
        if par:
            basis = REST[nm].transposed() @ REST[par] @ Wr[par].transposed() @ Wr[nm]
        else:
            basis = REST[nm].transposed() @ Wr[nm]
        q = basis.to_quaternion()
        if nm in prev and prev[nm].dot(q) < 0:   # (the short way from the last frame: no flips in the keys)
            q.negate()
        prev[nm] = q
        pb = arm.pose.bones[P + nm]
        pb.rotation_quaternion = q
        pb.keyframe_insert("rotation_quaternion", frame=i + 1)
    pb = arm.pose.bones[P + "Hips"]
    pb.location = REST["Hips"].transposed() @ (J["Hips"][0] - REST_HEAD)
    pb.keyframe_insert("location", frame=i + 1)
act.use_frame_range = True
act.frame_start, act.frame_end = 1, F
scn.frame_start, scn.frame_end = 1, F
for fc in (act.fcurves if hasattr(act, "fcurves") else []):
    for kp in fc.keyframe_points:
        kp.interpolation = "LINEAR"

bpy.ops.object.select_all(action="DESELECT")
arm.select_set(True)
bpy.context.view_layer.objects.active = arm
dst.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.export_scene.fbx(filepath=str(dst), use_selection=True, object_types={"ARMATURE"}, add_leaf_bones=False,
                         bake_anim=True, bake_anim_use_all_actions=False, bake_anim_use_nla_strips=False,
                         bake_anim_force_startend_keying=True, bake_anim_simplify_factor=0.0,
                         primary_bone_axis="Y", secondary_bone_axis="X", armature_nodetype="NULL")
if opt.get("glb"):
    bpy.ops.export_scene.gltf(filepath=opt["glb"], export_format="GLB", use_selection=True, export_animation_mode="ACTIONS")
info = {"bones": len(TREE), "frames": F, "fps": FPS, "rest_roll_err_deg": round(roll_err, 3), "hands": [s for s in "LR" if hands[s] is not None],
        "sizes": {k: round(v, 3) for k, v in L.items() if "_" not in k or k.split("_")[0] in ("ua", "fa", "th", "sn", "ft", "ah", "hip", "sh", "ear")},
        "height": round(HIP_Z + L["trunk"] + L["neck"] + .1, 3)}
print("MOCAP_INFO " + json.dumps(info))
print("MOCAP_FBX", dst)
