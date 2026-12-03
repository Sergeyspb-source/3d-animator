"""Runs INSIDE Blender (background): mechanism units (tool/mech_units.py) put on a robot's skeleton («В модель») -
each unit's bones under the robot's bone, its mesh skinned to them, and its motion in EVERY clip the robot has.

    blender -b -P blender_mech_attach.py -- job.json

job.json: {"src": the robot with its clips (<stem>_mech_anim.glb / _mech_clips.glb, or a rest model), "out": GLB,
"units": [{"cls", "seed", "params", "bone": the robot's bone, "bone2": the far bone (spring / hydraulic / strut: from
bone to bone2), "at": 0..1 along the bone (head -> tail), "at2": the same on bone2, "offset": [x, y, z] glTF metres,
"size": metres (the unit's own size scaled to it), "align": "world" (the unit stands as the world: rotors up, fronts
forward) | "bone" (its up along the bone), "turn": degrees about its up, "tilt": degrees about its left}]}

Motion: a looping unit (a rotor, gears, a core) runs whole cycles over each clip's length (the clip still loops
clean); a span unit (a piston from the thigh to the shin) has its two ends aim at each other (Damped Track) and is
baked into every clip frame by frame - the rod slides in and out as the knee bends. Unit bones are named
mech<k>_<bone>, materials mech_* (tool/godot/sf3d_mech.gd pulses the glowing ones). Prints MECH_ATTACH_OK {report}.
"""
import json
import math
import struct
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mech_units as MU  # noqa: E402

job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))
G2B = lambda p: Vector((p[0], -p[2], p[1]))   # noqa: E731


def key_rate(glb):
    with open(glb, "rb") as f:
        f.read(12)
        n, _ = struct.unpack("<II", f.read(8))
        doc = json.loads(f.read(n))
    best = (0, 0.0)
    for an in doc.get("animations", []):
        for sm in an["samplers"]:
            a = doc["accessors"][sm["input"]]
            if a["count"] > best[0] and a.get("max"):
                best = (a["count"], float(a["max"][0]) - float(a.get("min", [0])[0]))
    return 30 if best[0] < 3 or best[1] <= 0 else max(1, int(round((best[0] - 1) / best[1])))


bpy.ops.wm.read_factory_settings(use_empty=True)
fps = key_rate(job["src"])
scene = bpy.context.scene
scene.render.fps, scene.render.fps_base = fps, 1.0
bpy.ops.import_scene.gltf(filepath=job["src"])
arm = next(o for o in scene.objects if o.type == "ARMATURE")
actions = [a for a in bpy.data.actions]
ad = arm.animation_data or arm.animation_data_create()
for t in list(ad.nla_tracks):
    ad.nla_tracks.remove(t)
ad.action = None
for pb in arm.pose.bones:
    pb.location, pb.rotation_quaternion, pb.scale = (0, 0, 0), (1, 0, 0, 0), (1, 1, 1)
arm.data.pose_position = "REST"
bpy.context.view_layer.update()
am = arm.matrix_world
ami = am.inverted()


def bone_point(name, at):
    b = arm.data.bones[name]
    return am @ (b.head_local.lerp(b.tail_local, float(at)))


report = {"units": []}
placed = []   # (k, unit, prefix, M (unit -> armature space), roles {unit bone: robot parent bone}, span)
for k, spec in enumerate(job["units"]):
    u = MU.make(spec["cls"], spec.get("seed", 1), **(spec.get("params") or {}))
    pre = f"mech{k}_"
    if spec["bone"] not in arm.data.bones:
        raise SystemExit(f"MECH_ATTACH_ERROR no bone {spec['bone']}")
    p0 = bone_point(spec["bone"], spec.get("at", 0.5)) + G2B(spec.get("offset", (0, 0, 0)))
    span = spec["cls"] in MU.SPAN and spec.get("bone2")
    if span:
        p1 = bone_point(spec["bone2"], spec.get("at2", 0.5)) + G2B(spec.get("offset2", spec.get("offset", (0, 0, 0))))
        L = (p1 - p0).length
        s = L / float(u.info["length"])
        z = (p1 - p0).normalized()
    else:
        s = float(spec.get("size", u.info.get("size", 0.2))) / float(u.info.get("size", 0.2))
        if spec.get("align") == "bone":
            b = arm.data.bones[spec["bone"]]
            z = (am.to_3x3() @ (b.tail_local - b.head_local)).normalized()
        else:
            z = Vector((0, 0, 1))
    # the unit's front (-Y) kept toward the robot's front as far as its up allows, then turned / tilted
    fwd = Vector((0, -1, 0))
    if abs(z.dot(fwd)) > 0.95:
        fwd = Vector((0, 0, 1)) if z.dot(Vector((0, 0, 1))) < 0.9 else Vector((1, 0, 0))
    y = -(fwd - z * fwd.dot(z)).normalized()
    x = y.cross(z).normalized()
    R = Matrix((x, y, z)).transposed()
    R = R @ Matrix.Rotation(math.radians(float(spec.get("turn", 0))), 3, "Z") @ Matrix.Rotation(math.radians(float(spec.get("tilt", 0))), 3, "X")
    M = Matrix.Translation(ami @ p0) @ (ami.to_3x3() @ R).to_4x4() @ Matrix.Diagonal((s, s, s, 1))
    roles = {}
    for bn, h, t, par, zax in u.bones:
        if par is None:
            roles[bn] = spec["bone"]
    if span:
        roles[u.info["end"]] = spec["bone2"]
    placed.append((k, u, pre, M, roles, bool(span), spec))

# ---------------------------------------------------------------- the units' bones into the robot's armature
bpy.ops.object.select_all(action="DESELECT")
bpy.context.view_layer.objects.active = arm
arm.select_set(True)
bpy.ops.object.mode_set(mode="EDIT")
eb = arm.data.edit_bones
for k, u, pre, M, roles, span, spec in placed:
    for bn, h, t, par, zax in u.bones:
        b = eb.new(pre + bn)
        b.head, b.tail = M @ Vector(h), M @ Vector(t)
        b.align_roll(M.to_3x3() @ Vector(zax))
    for bn, h, t, par, zax in u.bones:
        b = eb[pre + bn]
        if bn in roles:
            b.parent = eb[roles[bn]]
        elif par:
            b.parent = eb[pre + par]
bpy.ops.object.mode_set(mode="OBJECT")

# ---------------------------------------------------------------- the units' meshes, skinned to them
mats = MU.materials()
for k, u, pre, M, roles, span, spec in placed:
    V, F, Mi, W = u.mesh.arrays()
    Vh = np.c_[V, np.ones(len(V))] @ np.array(M).T
    me = bpy.data.meshes.new(f"{pre}{u.cls}")
    me.from_pydata([tuple(v[:3]) for v in Vh], [], F)
    for mn in MU.MATS:
        me.materials.append(mats[mn])
    me.polygons.foreach_set("material_index", Mi)
    me.update()
    ob = bpy.data.objects.new(f"Mech_{u.cls}_{k}", me)
    scene.collection.objects.link(ob)
    ob.parent = arm
    groups = {}
    for i, w in enumerate(W):
        for bn, x in w.items():
            g = groups.get(bn) or ob.vertex_groups.new(name=pre + bn)
            groups[bn] = g
            g.add([i], float(x), "REPLACE")
    mod = ob.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    for p in me.polygons:
        p.use_smooth = False

# ---------------------------------------------------------------- the units' own motion per phase (a standalone copy)
helper = {}
for k, u, pre, M, roles, span, spec in placed:
    if span or not u.clips:
        continue
    harm, hob = MU.to_blender(u, f"_tmp{k}", prefix="t_")
    clip = u.clips[next(iter(u.clips))]

    def basis_at(ph, u=u, harm=harm, clip=clip):
        pose = clip.fn(ph)
        out = {}
        for bn, *_ in u.bones:
            if bn in pose:
                out[bn] = MU.pose_of(harm, u, pose[bn], bn, "t_")
        return out
    helper[k] = (basis_at, clip.frames / MU.FPS, clip.loop)
    hob_data = hob.data
    bpy.data.objects.remove(hob, do_unlink=True)
    bpy.data.meshes.remove(hob_data)
    # (the helper armature stays until the keys are made: pose_of reads its rest)

# ---------------------------------------------------------------- span units: aim at each other, baked per frame
for k, u, pre, M, roles, span, spec in placed:
    if not span:
        continue
    a_, e_ = u.info["anchor"], u.info["end"]
    pa, pe = arm.pose.bones[pre + a_], arm.pose.bones[pre + e_]
    c1 = pa.constraints.new("DAMPED_TRACK")
    c1.target, c1.subtarget, c1.track_axis = arm, pre + e_, "TRACK_Y"
    c2 = pe.constraints.new("DAMPED_TRACK")
    c2.target, c2.subtarget, c2.track_axis = arm, pre + a_, "TRACK_Y"

arm.data.pose_position = "POSE"
for pb in arm.pose.bones:
    pb.rotation_mode = "QUATERNION"
done = []
for act in actions:
    ad.action = act
    if hasattr(ad, "action_slot") and getattr(act, "slots", None) and len(act.slots):
        ad.action_slot = act.slots[0]
    f0, f1 = (int(round(x)) for x in act.frame_range)
    T = max((f1 - f0) / fps, 1e-3)
    for k, u, pre, M, roles, span, spec in placed:
        if span:
            continue
        fn, P, loop = helper.get(k, (None, 1, True))
        if fn is None:
            continue
        cycles = max(1, round(T / P))
        last = {}
        for f in range(f0, f1 + 1):
            ph = ((f - f0) / max(f1 - f0, 1)) * cycles
            B = fn(ph % 1.0 if ph < cycles else 1.0) if loop else fn(min(1.0, (f - f0) / fps / P))
            for bn, (loc, q, sc) in B.items():
                pb = arm.pose.bones[pre + bn]
                if bn in last and q.dot(last[bn]) < 0:
                    q.negate()
                last[bn] = q.copy()
                pb.location, pb.rotation_quaternion, pb.scale = loc, q, sc
                for path in ("location", "rotation_quaternion", "scale"):
                    pb.keyframe_insert(path, frame=f)
    spans = [x for x in placed if x[5]]
    if spans:
        for f in range(f0, f1 + 1):
            scene.frame_set(f)
            bpy.context.view_layer.update()
            for k, u, pre, M, roles, span, spec in spans:
                for bn in (u.info["anchor"], u.info["end"]):
                    pb = arm.pose.bones[pre + bn]
                    loc_m = arm.convert_space(pose_bone=pb, matrix=pb.matrix, from_space="POSE", to_space="LOCAL")
                    loc, q, sc = loc_m.decompose()
                    pb.rotation_quaternion = q
                    pb.keyframe_insert("rotation_quaternion", frame=f)
    done.append(act.name)
for k, u, pre, M, roles, span, spec in placed:
    if span:
        for bn in (u.info["anchor"], u.info["end"]):
            pb = arm.pose.bones[pre + bn]
            for c in list(pb.constraints):
                pb.constraints.remove(c)
for o in [o for o in scene.objects if o.name.startswith("_tmp")]:
    bpy.data.objects.remove(o, do_unlink=True)
ad.action = actions[0] if actions else None
for k, u, pre, M, roles, span, spec in placed:
    report["units"].append({"cls": u.cls, "seed": u.seed, "bone": spec["bone"], "bone2": spec.get("bone2"),
                            "bones": [pre + b[0] for b in u.bones], "span": span, "params": u.params})
report["clips"] = done
bpy.ops.object.select_all(action="DESELECT")
for o in scene.objects:
    o.select_set(o.type in ("ARMATURE", "MESH"))
bpy.context.view_layer.objects.active = arm
out = Path(job["out"])
out.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.export_scene.gltf(filepath=str(out), export_format="GLB", use_selection=True, export_skins=True,
                          export_animations=True, export_animation_mode="ACTIONS", export_extras=True,
                          export_force_sampling=True)
Path(str(out) + ".json").write_text(json.dumps(report, indent=1), encoding="utf-8")
print("MECH_ATTACH_OK " + json.dumps({"units": len(placed), "clips": len(done)}), flush=True)
