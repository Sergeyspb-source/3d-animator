"""Runs INSIDE Blender (background): mechanism units (tool/mech_units.py) made into GLBs with their own skeleton and
clips, and their preview pictures.

    blender -b -P blender_mech_units.py -- job.json

job.json: {"units": [{"cls": "rotor", "seed": 3, "params": {...}, "out": "<dir>/rotor_3.glb"}, ...],
           "render": {"dir": <png folder>, "phases": [0, 0.25, 0.5], "size": 480} (optional)}
Each GLB: an armature «<cls>_<seed>» + its skinned mesh, every clip an animation (loops end in _loop), the unit's
description in <glb>.json (class, seed, params, bones, clips, info). Renders: <dir>/<cls>_<seed>_<k>.png at the clip's
phases (the first clip), Eevee, one camera from the front-left above. Prints MECH_UNIT <out> per unit, MECH_UNITS_OK.
"""
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mech_units as MU  # noqa: E402

job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))
render = job.get("render") or {}


def clean():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def setup_render(size):
    sc = bpy.context.scene
    for eng in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        try:
            sc.render.engine = eng
            break
        except TypeError:
            continue
    sc.render.resolution_x = sc.render.resolution_y = int(size)
    sc.render.film_transparent = False
    w = bpy.data.worlds.new("w")
    w.use_nodes = True
    bg = next(n for n in w.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs[0].default_value = (0.16, 0.17, 0.19, 1)
    bg.inputs[1].default_value = 0.6
    sc.world = w
    sc.view_settings.view_transform = "AgX" if "AgX" in [i.identifier for i in type(sc.view_settings).bl_rna.properties["view_transform"].enum_items] else "Filmic"
    for name, rotd, energy in (("key", (50, 0, -35), 4.0), ("fill", (60, 0, 140), 1.5), ("rim", (20, 0, 200), 2.5)):
        ld = bpy.data.lights.new(name, "SUN")
        ld.energy = energy
        lo = bpy.data.objects.new(name, ld)
        lo.rotation_euler = [math.radians(a) for a in rotd]
        sc.collection.objects.link(lo)


def frame_camera(objs):
    sc = bpy.context.scene
    bpy.context.view_layer.update()
    pts = []
    for o in objs:
        if o.type == "MESH":
            pts += [o.matrix_world @ Vector(c) for c in o.bound_box]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    c, r = (lo + hi) / 2, max((hi - lo).length / 2, 1e-3)
    cd = bpy.data.cameras.new("cam")
    cd.lens = 50
    cam = bpy.data.objects.new("cam", cd)
    sc.collection.objects.link(cam)
    d = Vector((-0.55, -1.0, 0.55)).normalized()
    dist = r / math.sin(math.radians(19)) * 1.05
    cam.location = c + d * dist
    cam.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
    cd.clip_end = dist * 4
    sc.camera = cam
    return cam


made = []
for spec in job["units"]:
    clean()
    unit = MU.make(spec["cls"], spec.get("seed", 1), **(spec.get("params") or {}))
    arm, ob = MU.to_blender(unit, f"{unit.cls}_{unit.seed}")
    clips = MU.key_clips(arm, unit)
    arm["sf3d_mech"] = json.dumps({"unit": unit.cls, "seed": unit.seed, "params": unit.params, "info": unit.info})
    out = Path(spec["out"])
    out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    arm.select_set(True)
    ob.select_set(True)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.export_scene.gltf(filepath=str(out), export_format="GLB", use_selection=True, export_animation_mode="NLA_TRACKS",
                              export_force_sampling=True, export_extras=True, export_yup=True)
    desc = unit.describe()
    desc["glb"] = out.name
    Path(str(out) + ".json").write_text(json.dumps(desc, indent=1), encoding="utf-8")
    if render.get("dir"):
        setup_render(render.get("size", 480))
        frame_camera([ob])
        first = next(iter(unit.clips))
        ad = arm.animation_data
        tr = next(t for t in ad.nla_tracks if t.name == first)
        act = tr.strips[0].action
        for t in ad.nla_tracks:
            t.mute = True
        ad.action = act
        if hasattr(ad, "action_slot") and act.slots and ad.action_slot is None:
            ad.action_slot = act.slots[0]
        n = unit.clips[first].frames
        pdir = Path(render["dir"])
        pdir.mkdir(parents=True, exist_ok=True)
        for k, ph in enumerate(render.get("phases", [0.0, 0.33, 0.66])):
            bpy.context.scene.frame_set(1 + int(round(ph * n)))
            bpy.context.scene.render.filepath = str(pdir / f"{unit.cls}_{unit.seed}_{k}.png")
            bpy.ops.render.render(write_still=True)
    made.append(str(out))
    print("MECH_UNIT", out, json.dumps({"clips": clips, "faces": desc["faces"]}), flush=True)
print("MECH_UNITS_OK", len(made))
