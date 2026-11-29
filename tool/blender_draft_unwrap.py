"""A bare generated mesh (no UV, no material: Pixal3D's shape) -> a draft GLB the pipeline can paint: one Smart-UV
unwrap, smooth shading, one material with a flat base-colour picture and a metallicRoughness picture (tex_transfer.py
then bakes the TRELLIS.2 copy's colour / metal / roughness into exactly these pictures; «Improve» projects the views
into the same unwrap). Simplified to the budget first when it has more faces.

blender -b -P blender_draft_unwrap.py -- <in.glb> <out.glb> [faces=50000] [tex=2048]
"""
import sys

import bpy

argv = sys.argv[sys.argv.index("--") + 1:]
SRC, OUT = argv[0], argv[1]
OPT = dict(a.split("=", 1) for a in argv[2:] if "=" in a)
FACES = int(OPT.get("faces", 50000))
TEX = int(OPT.get("tex", 2048))

bpy.ops.wm.read_factory_settings(use_empty=True)   # an EMPTY scene (the factory cube once got exported)
bpy.ops.import_scene.gltf(filepath=SRC)
objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
for o in bpy.context.scene.objects:
    o.select_set(o in objs)
bpy.context.view_layer.objects.active = objs[0]
if len(objs) > 1:
    bpy.ops.object.join()
ob = bpy.context.view_layer.objects.active
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
n0 = len(ob.data.polygons)
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.mesh.remove_doubles(threshold=1e-6)
bpy.ops.object.mode_set(mode="OBJECT")
if len(ob.data.polygons) > FACES * 1.05:
    m = ob.modifiers.new("dec", "DECIMATE")
    m.ratio = FACES / len(ob.data.polygons)
    bpy.ops.object.modifier_apply(modifier=m.name)
bpy.ops.object.shade_smooth()
while ob.data.uv_layers:
    ob.data.uv_layers.remove(ob.data.uv_layers[0])
ob.data.uv_layers.new(name="UVMap")
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.003)
bpy.ops.object.mode_set(mode="OBJECT")

mat = bpy.data.materials.new("draft")
mat.use_nodes = True
nt = mat.node_tree
bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
col = bpy.data.images.new("base_color", TEX, TEX)
col.generated_color = (0.5, 0.5, 0.5, 1.0)
mr = bpy.data.images.new("metal_rough", TEX // 2, TEX // 2)
mr.generated_color = (0.0, 0.8, 0.0, 1.0)            # glTF: G roughness, B metal
mr.colorspace_settings.name = "Non-Color"
for img in (col, mr):
    img.pack()
tc = nt.nodes.new("ShaderNodeTexImage")
tc.image = col
tm = nt.nodes.new("ShaderNodeTexImage")
tm.image = mr
sep = nt.nodes.new("ShaderNodeSeparateColor")
nt.links.new(tc.outputs["Color"], bsdf.inputs["Base Color"])
nt.links.new(tm.outputs["Color"], sep.inputs["Color"])
nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])
ob.data.materials.clear()
ob.data.materials.append(mat)
bpy.ops.export_scene.gltf(filepath=OUT, export_format="GLB", use_selection=False, export_image_format="AUTO")
print(f"UNWRAP {n0} -> {len(ob.data.polygons)} faces, Smart UV, material with pictures {TEX}")
