"""Runs INSIDE Blender (background): a character's clip models get its body as it is now.

    blender -b -P blender_body_swap.py -- job.json

job.json: {"body": the rigged model (its meshes as they are now: eyes put in, magic eyes), "targets": [GLB, ...] - the
models with clips made from the same skeleton (<stem>_anim.glb, <stem>_fbx.glb: what the fitting room plays)}.

Each target: imported, its meshes dropped, the body's meshes put on its armature (the same bone names: their Armature
modifier pointed at it, parented to it), exported again with its clips, morphs and extras. The clips' names are checked
against the file before: a target whose clips came out otherwise is left as it was. Nothing is moved: the body and the
target stand on the same skeleton in the same frame (both made from the rigged model).
Prints SWAP_OK {target: "<n> meshes, <k> clips" | "kept: why"}.
"""
import json
import struct
import sys
from pathlib import Path

import bpy


def doc_of(glb: Path) -> dict:
    with open(glb, "rb") as f:
        f.read(12)
        n, _t = struct.unpack("<II", f.read(8))
        return json.loads(f.read(n))


def anim_names(glb: Path) -> list:
    return sorted(a.get("name", "") for a in doc_of(glb).get("animations", []))


def key_rate(glb: Path) -> int:
    """the clips' own frame rate: their longest sampler's keys over its time (30 for Mixamo / hanim clips) - the scene
    takes it before the import, so the keys land on whole frames and go out as they came (Blender's default 24 resampled
    a 30 fps walk: 30 keys -> 25, a turn off by up to 0.8 in a quaternion's part at the old keys)"""
    doc = doc_of(glb)
    best = (0, 0.0)
    for an in doc.get("animations", []):
        for sm in an["samplers"]:
            a = doc["accessors"][sm["input"]]
            if a["count"] > best[0] and a.get("max"):
                best = (a["count"], float(a["max"][0]) - float(a.get("min", [0])[0]))
    if best[0] < 3 or best[1] <= 0:
        return 30
    return max(1, int(round((best[0] - 1) / best[1])))


job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))
report = {}
for tgt in job["targets"]:
    tgt = Path(tgt)
    before = anim_names(tgt)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    fps = key_rate(tgt)
    bpy.context.scene.render.fps, bpy.context.scene.render.fps_base = fps, 1.0
    bpy.ops.import_scene.gltf(filepath=str(tgt))
    scene = bpy.context.scene
    arm = next((o for o in scene.objects if o.type == "ARMATURE"), None)
    if arm is None:
        report[str(tgt)] = "kept: no skeleton"
        continue
    old = [o for o in scene.objects if o.type == "MESH"]
    bones = {b.name for b in arm.data.bones}
    for o in old:   # (gone before the body comes: its meshes keep their names - MagicEye_L, not MagicEye_L.001)
        bpy.data.objects.remove(o, do_unlink=True)
    for coll in (bpy.data.meshes, bpy.data.materials, bpy.data.images):
        for x in [x for x in coll if x.users == 0]:
            coll.remove(x)
    old = []
    keep = set(scene.objects)
    bpy.ops.import_scene.gltf(filepath=job["body"])
    new = [o for o in scene.objects if o not in keep]
    arm2 = next((o for o in new if o.type == "ARMATURE"), None)
    if arm2 is None or {b.name for b in arm2.data.bones} != bones:
        report[str(tgt)] = "kept: another skeleton"
        continue
    body = [o for o in new if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers)]
    for o in old:
        bpy.data.objects.remove(o, do_unlink=True)
    for o in body:
        mw = o.matrix_world.copy()
        for m in o.modifiers:
            if m.type == "ARMATURE":
                m.object = arm
        o.parent = arm
        o.matrix_world = mw
    for o in new:
        if o not in body:
            bpy.data.objects.remove(o, do_unlink=True)
    for a in list(bpy.data.actions):   # (the body's own import made none; any made are not the clips)
        if a.users == 0:
            bpy.data.actions.remove(a)
    bpy.ops.object.select_all(action="DESELECT")
    for o in scene.objects:
        o.select_set(o.type in ("ARMATURE", "MESH"))
    bpy.context.view_layer.objects.active = arm
    tmp = tgt.with_name(tgt.stem + ".swap.glb")
    bpy.ops.export_scene.gltf(filepath=str(tmp), export_format="GLB", use_selection=True, export_skins=True,
                              export_animations=True, export_morph=True, export_extras=True, export_force_sampling=False)
    after = anim_names(tmp)
    if after != before:
        tmp.unlink(missing_ok=True)
        report[str(tgt)] = f"kept: clips {len(after)} != {len(before)}"
        continue
    tmp.replace(tgt)
    report[str(tgt)] = f"{len(body)} meshes, {len(after)} clips, {fps} fps"
print("SWAP_OK " + json.dumps(report), flush=True)
