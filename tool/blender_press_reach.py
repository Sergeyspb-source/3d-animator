# Gives every press point of a mask its reach (the 7th number): the cloth follows a point near an armhole closely
# (near_mm), elsewhere at the old PRESS_REACH (far_mm). The region is a distance to the shoulder bones, not a height.
#   blender -b -P tool/blender_press_reach.py -- job.json
# job.json: {"character": "...glb", "piece": "...glb", "mask": "...mask.json", "out": "...mask7.json",
#            "near_mm": 20, "far_mm": 40, "arm_mm": 150}
import bpy, json, sys
from pathlib import Path
from mathutils import Vector

PARTS = ("Eye_", "EyeSocket", "Teeth_", "Gum_", "Tongue", "MouthCavity", "Icosphere")
job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8-sig"))

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=job["character"])
arm = next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)
if arm is None:
    raise SystemExit("no armature in the character")
arm.data.pose_position = "REST"
bpy.context.view_layer.update()
body = [o for o in bpy.data.objects if o.type == "MESH" and o.vertex_groups and not o.name.startswith(PARTS)]
before = set(bpy.data.objects)
bpy.ops.import_scene.gltf(filepath=job["piece"])
piece = next(o for o in bpy.data.objects if o not in before and o.type == "MESH" and not o.name.startswith("Icosphere"))
for o in bpy.data.objects:
    if o.type == "MESH" and o.name.startswith("Icosphere"):
        bpy.data.objects.remove(o, do_unlink=True)

zs = [(o.matrix_world @ v.co).z for o in body for v in o.data.vertices]
H = max(zs) - min(zs)
arm_reach = float(job.get("arm_mm", 150)) / 1750.0 * H
near = float(job.get("near_mm", 20)) / 1000.0
far = float(job.get("far_mm", 40)) / 1000.0

# the mask's keys are the body vertices' places (glTF axes, thousandths); their world places for the distance
where = {}
for o in body:
    W = o.matrix_world
    for v in o.data.vertices:
        k = (round(v.co.x * 1000), round(v.co.z * 1000), round(-v.co.y * 1000))
        where.setdefault(k, W @ v.co)

bones = []
for b in arm.data.bones:
    n = b.name.lower()
    if "shoulder" in n or "clavicle" in n:
        bones.append((arm.matrix_world @ b.head_local, arm.matrix_world @ b.tail_local))
if not bones:
    raise SystemExit("no shoulder bones")


def seg_dist(p, a, b):
    ab = b - a
    d = ab.length_squared
    t = 0.0 if d <= 1e-12 else max(0.0, min(1.0, (p - a).dot(ab) / d))
    return (p - (a + ab * t)).length


def find(k):
    for dx in (0, -1, 1):
        for dy in (0, -1, 1):
            for dz in (0, -1, 1):
                q = (k[0] + dx, k[1] + dy, k[2] + dz)
                if q in where:
                    return where[q]
    return None


mask = json.loads(Path(job["mask"]).read_text(encoding="utf-8-sig"))
out = []
n_near = n_far = 0
for p in mask:
    if len(p) == 6:
        pos = find((int(p[0]), int(p[1]), int(p[2])))
        r = near
        if pos is not None and all(seg_dist(pos, a, b) > arm_reach for a, b in bones):
            r = far
        if r == near:
            n_near += 1
        else:
            n_far += 1
        out.append(p[:6] + [round(r * 1000)])
    else:
        out.append(p)
Path(job["out"]).write_text(json.dumps(out), encoding="utf-8")
print("PRESS_REACH near", n_near, "far", n_far, "arm_mm", job.get("arm_mm", 150), "->", job["out"], flush=True)
