# A cloth piece's body mask with its rim kept and pressed in (the hem/armhole fix), for the fitting room.
#   blender -b -P tool/blender_cloth_mask.py -- job.json
# job.json:
#   {"character": "...glb", "piece": "...glb", "out": "...mask.json",
#    "rim_mm": 40, "press_mm": 12, "fade_mm": 30, "erode": 0}
# rim_mm: the band of skin kept at the piece's open edge (the hem, an armhole); press_mm: how far it goes in;
# fade_mm: how far the shown skin beside the piece fades into the press.
import bpy, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from body_mask import body_mask, keep_rim, press_under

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
if piece.parent is None or piece.parent.type != "ARMATURE":
    raise SystemExit("the piece has no armature")
piece.parent.data.pose_position = "REST"
bpy.context.view_layer.update()

zs = [(o.matrix_world @ v.co).z for o in body for v in o.data.vertices]
H = max(zs) - min(zs)
if H <= 0:
    raise SystemExit("bad body height")
rim = float(job.get("rim_mm", 40)) / 1750.0 * H
press = float(job.get("press_mm", 12)) / 1750.0 * H
fade = float(job.get("fade_mm", 30)) / 1750.0 * H
erode = int(job.get("erode", 0))

keys = {tuple(x) for x in body_mask(body, [piece], erode=erode)}
print("MASK base", len(keys), flush=True)
if rim > 0:
    keys = {tuple(x) for x in keep_rim(body, [list(k) for k in keys], rim)}
    print("KEEP_RIM", len(keys), flush=True)
if press > 0:
    moves = {tuple(m) for m in press_under(body, [piece], press, fade)}
    keys |= moves
    print("PRESS", len(moves), "total", len(keys), flush=True)
Path(job["out"]).write_text(json.dumps([list(k) for k in sorted(keys)]), encoding="utf-8")
print("WROTE", job["out"], "keys", len(keys), flush=True)
