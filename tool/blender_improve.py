"""Blender side of the «Improve» step (model_improve.py): one Blender run for the steps that need it.

blender -b --factory-startup -P blender_improve.py -- <in.glb> <out> [bake=<dense.ply>] [sym=pos|neg] [uv=<npz>]
                                                     [size=2048] [cage=0.004] [ray=0.012]
  bake  (D) the dense mesh's relief baked into a tangent-space normal map of the model's own unwrap (Cycles on the CPU,
        selected -> active; cage / ray in parts of the model's size), hooked into its material
  uv    (F) a clear unwrap: each face's piece (uv=<npz>: the pieces' face centres and labels, model_improve.uv_parts)
        cut between the pieces and where the surface folds back (a hem: over 155 degrees), unwrapped (angle based; uvmethod=MINIMUM_STRETCH for SLIM) - squeezed or folded runs (a skirt over the legs) cut off
        into pieces of their own and unwrapped again -, scales evened, each piece turned upright (the model's up
        along the picture's up; a sole: its toes up), packed without turning; the textures baked across
  sym   (C) the mirror plane x = x0 found from the mesh (each vertex's mirror image against its nearest vertex,
        golden-section), the model moved so it is x = 0, then Symmetrize keeping the +X half (pos: the model's own left)
        or the -X half (neg); the mirrored half takes the kept half's UVs, so its texture (and normal map) too
  -> <out> GLB (its pictures as they were, the baked normal map added)
blender ... -- <in.glb> <prefix> render=back,left,right,top [w=864] [h=1152]
                                  render=head_front,head_left,... frame=<x,y,z (glTF),side> [shape=1: also <prefix>_<view>_shape.png, grey]
  (E) the model in EEVEE under Blender's courtyard light, orthographic, framed by its own bounds like the app's
  previews -> <prefix>_<view>.png
Prints IMPROVE_OK {json} at the end."""
import json
import math
import os
import sys
import time

import bpy
from mathutils import Vector
from mathutils.kdtree import KDTree

argv = sys.argv[sys.argv.index("--") + 1:]
src, out = argv[:2]
opt = dict(a.split("=", 1) for a in argv[2:] if "=" in a)
T = {}
t0 = time.time()
bpy.ops.wm.read_factory_settings(use_empty=True)   # (the factory scene's cube, camera and light out of the export)
sc = bpy.context.scene
bpy.ops.import_scene.gltf(filepath=src)
for o in sc.objects:   # Godot's collision proxies (<name>-colonly / -convcolonly): not the model
    if o.type == "MESH" and "colonly" in o.name.lower():
        o.hide_render = True
meshes = [o for o in sc.objects if o.type == "MESH" and not o.hide_render]
info = {}


def bounds(objs):
    dg = bpy.context.evaluated_depsgraph_get()
    pts = []
    for o in objs:
        ev = o.evaluated_get(dg)
        pts += [ev.matrix_world @ v.co for v in ev.to_mesh().vertices]
        ev.to_mesh_clear()
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return lo, hi


if "render" in opt:
    W, H = int(opt.get("w", 864)), int(opt.get("h", 1152))
    sc.render.resolution_x, sc.render.resolution_y = W, H
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.type = "ORTHO"
    world = bpy.data.worlds.new("hdri")
    world.use_nodes = True
    nt = world.node_tree
    bg = next(n for n in nt.nodes if n.type == "BACKGROUND")
    env = nt.nodes.new("ShaderNodeTexEnvironment")
    env.image = bpy.data.images.load(os.path.join(os.path.dirname(bpy.app.binary_path), "%d.%d" % bpy.app.version[:2],
                                                  "datafiles", "studiolights", "world", "courtyard.exr"))
    nt.links.new(env.outputs["Color"], bg.inputs["Color"])
    flat = nt.nodes.new("ShaderNodeBackground")
    flat.inputs["Color"].default_value = (0.16, 0.16, 0.16, 1)
    lp = nt.nodes.new("ShaderNodeLightPath")
    mix = nt.nodes.new("ShaderNodeMixShader")
    wo = next(n for n in nt.nodes if n.type == "OUTPUT_WORLD")
    nt.links.new(lp.outputs["Is Camera Ray"], mix.inputs[0])
    nt.links.new(bg.outputs[0], mix.inputs[1])
    nt.links.new(flat.outputs[0], mix.inputs[2])
    nt.links.new(mix.outputs[0], wo.inputs["Surface"])
    sc.world = world
    engines = [i.identifier for i in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
    sc.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in engines else "BLENDER_EEVEE"
    sc.view_settings.view_transform = "Standard"
    try:
        sc.eevee.taa_render_samples = 32
    except AttributeError:
        pass
    lo, hi = bounds(meshes)
    c = (lo + hi) / 2
    side_scale = max(hi.z - lo.z, max(hi.x - lo.x, hi.y - lo.y) * H / W) * 1.08
    # (from above: the head and the shoulders framed - 45 % of the height across, the arms cut - so the crown is big)
    big = max(W, H)
    top_scale = max(0.45 * (hi.z - lo.z) * big / W, (hi.y - lo.y) * big / H) * 1.08
    done = []
    for view in opt["render"].split(","):
        if view == "top":   # (looking down; the picture's up is the model's back, its right the model's left)
            cam.location = c + Vector((0.0, 0.0, 10.0))
            cam.rotation_euler = (0.0, 0.0, 0.0)
            cam.data.ortho_scale = top_scale
        elif view == "free":   # (a close-up framed by the user: its axes and middle in glTF, the side)
            from mathutils import Matrix
            f = [float(x) for x in opt["free"].split(",")]
            gl = lambda a: Vector((a[0], -a[2], a[1]))   # noqa: E731  (glTF -> Blender)
            dd, rr, uu, cc = gl(f[0:3]), gl(f[3:6]), gl(f[6:9]), gl(f[9:12])
            cam.location = cc + dd * 10
            cam.rotation_euler = Matrix((rr, uu, dd)).transposed().to_euler()
            cam.data.ortho_scale = f[12]
        elif view.startswith("head_"):   # (the head close up: the frame Python gives - its middle (glTF), the side)
            fx, fy, fz, fs = (float(x) for x in opt["frame"].split(","))
            ch = Vector((fx, -fz, fy))
            yaw = {"head_front": 0, "head_back": 180, "head_left": 90, "head_right": -90}[view]
            r = math.radians(yaw)
            cam.location = ch + Vector((math.sin(r), -math.cos(r), 0.0)) * 10
            cam.rotation_euler = (math.radians(90), 0, r)
            cam.data.ortho_scale = fs
        else:
            yaw = {"front": 0, "back": 180, "left": 90, "right": -90}[view]
            r = math.radians(yaw)
            cam.location = c + Vector((math.sin(r), -math.cos(r), 0.0)) * 10
            cam.rotation_euler = (math.radians(90), 0, r)
            cam.data.ortho_scale = side_scale
        cam.data.clip_end = 100
        sc.render.filepath = f"{out}_{view}.png"
        bpy.ops.render.render(write_still=True)
        if "shape" in opt:   # (the same view, the shape alone: plain grey - where the surface really has a feature)
            if "shape_mat" not in bpy.data.materials:
                gm = bpy.data.materials.new("shape_mat")
                gm.use_nodes = True
                gb = next(n for n in gm.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
                gb.inputs["Base Color"].default_value = (0.55, 0.55, 0.55, 1)
                gb.inputs["Roughness"].default_value = 0.7
            bpy.context.view_layer.material_override = bpy.data.materials["shape_mat"]
            sc.render.filepath = f"{out}_{view}_shape.png"
            bpy.ops.render.render(write_still=True)
            bpy.context.view_layer.material_override = None
        done.append(view)
    print("IMPROVE_OK" + json.dumps({"rendered": done, "seconds": round(time.time() - t0, 1)}))
    raise SystemExit(0)

ob = meshes[0]
if len(meshes) > 1:
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.object.join()
me = ob.data

if "bake" in opt:   # ---- D
    t = time.time()
    before = set(sc.objects)
    bpy.ops.wm.ply_import(filepath=opt["bake"])
    hi_ob = next(o for o in sc.objects if o not in before)
    size = int(opt.get("size", 2048))
    img = bpy.data.images.new("relief_normal", size, size, alpha=False, float_buffer=False)
    img.colorspace_settings.name = "Non-Color"
    for slot in ob.material_slots:
        nt = slot.material.node_tree
        n = nt.nodes.new("ShaderNodeTexImage")
        n.image = img
        n.name = "bake_target"
        nt.nodes.active = n
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"   # (the GPU stays with the generators)
    sc.cycles.samples = 1
    bb = [ob.matrix_world @ Vector(c) for c in ob.bound_box]
    diag = max((a - b).length for a in bb for b in bb)
    bk = sc.render.bake
    bk.use_selected_to_active = True
    bk.cage_extrusion = float(opt.get("cage", 0.004)) * diag
    bk.max_ray_distance = float(opt.get("ray", 0.012)) * diag
    bk.normal_space = "TANGENT"
    bk.margin = 8
    bk.margin_type = "EXTEND"
    bpy.ops.object.select_all(action="DESELECT")
    hi_ob.select_set(True)
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.object.bake(type="NORMAL")
    for slot in ob.material_slots:
        nt = slot.material.node_tree
        nt.nodes.remove(nt.nodes["bake_target"])
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = img
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nm.space = "TANGENT"
        nt.links.new(tex.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    img.pack()
    bpy.data.objects.remove(hi_ob)
    info["bake"] = {"seconds": round(time.time() - t, 1), "size": size}

if "sym" in opt:   # ---- C
    t = time.time()
    mw = ob.matrix_world
    P = [mw @ v.co for v in me.vertices]
    xs = [p.x for p in P]
    size = max(max(p.z for p in P) - min(p.z for p in P), max(xs) - min(xs))
    sample = P[::max(1, len(P) // 6000)]
    kd = KDTree(len(P))
    for i, p in enumerate(P):
        kd.insert(p, i)
    kd.balance()

    def score(x0):
        return sum(kd.find(Vector((2 * x0 - p.x, p.y, p.z)))[2] for p in sample) / len(sample)

    c = (max(xs) + min(xs)) / 2
    a_, b_ = c - 0.03 * size, c + 0.03 * size
    g = 0.6180339887
    x1, x2 = b_ - g * (b_ - a_), a_ + g * (b_ - a_)
    f1, f2 = score(x1), score(x2)
    for _ in range(30):
        if f1 < f2:
            b_, x2, f2 = x2, x1, f1
            x1 = b_ - g * (b_ - a_); f1 = score(x1)
        else:
            a_, x1, f1 = x1, x2, f2
            x2 = a_ + g * (b_ - a_); f2 = score(x2)
    x0 = (a_ + b_) / 2
    err = score(x0)
    shift = mw.inverted().to_3x3() @ Vector((-x0, 0, 0))
    for v in me.vertices:
        v.co += shift
    bpy.ops.object.select_all(action="DESELECT")
    bpy.context.view_layer.objects.active = ob
    ob.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.mesh.symmetrize(direction="POSITIVE_X" if opt["sym"] == "pos" else "NEGATIVE_X", threshold=0.0005 * size)
    bpy.ops.object.mode_set(mode="OBJECT")
    info["sym"] = {"x0": round(x0, 5), "mirror_err": round(err / size, 5), "kept": opt["sym"],
                   "seconds": round(time.time() - t, 1)}

if "uv" in opt:   # ---- F: a clear unwrap by the body's parts
    import bmesh
    import numpy as np
    t = time.time()
    z = np.load(opt["uv"])
    cen, labs = z["centres"], z["labels"]
    kd = KDTree(len(cen))   # (the pieces were found on the glTF mesh: y up -> Blender's z up)
    for i, c in enumerate(cen):
        kd.insert(Vector((float(c[0]), -float(c[2]), float(c[1]))), i)
    kd.balance()
    mw = ob.matrix_world
    flab = [int(labs[kd.find(mw @ p.center)[1]]) for p in me.polygons]
    old = me.uv_layers.active
    old.name = "UVold"
    new = me.uv_layers.new(name="UVnew")
    bb = [mw @ Vector(c) for c in ob.bound_box]
    diag = max((a - b).length for a in bb for b in bb)
    bm = bmesh.new()
    bm.from_mesh(me)
    li = bm.faces.layers.int.new("uvpart")
    bm.faces.ensure_lookup_table()
    for f, lb in zip(bm.faces, flab):
        f[li] = lb
    # (one surface where the old unwrap had split its vertices; the cuts: between the pieces and the open edges)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5 * diag)
    # (a cut where the surface folds back on itself - a hem, a cloth's edge, the outer and the inner layer meeting:
    # each layer then lies flat on its own instead of the fold being squeezed)
    refine = opt.get("uvrefine", "1") != "0"   # (0: the plain cut by the pieces, nothing cut off after)
    fold = math.radians(float(opt.get("uvfold", 155))) if refine else 10.0
    nfold = 0
    for e in bm.edges:
        fs = e.link_faces
        cut = len(fs) != 2 or fs[0][li] != fs[1][li]
        if not cut and fs[0].normal.length > 0 and fs[1].normal.length > 0 and e.calc_face_angle(0.0) > fold:
            cut = True
            nfold += 1
        e.seam = cut
    bm.to_mesh(me)
    bm.free()
    me.uv_layers.active = me.uv_layers["UVnew"]
    me.uv_layers["UVnew"].active_render = True

    def unwrap():   # (least stretch - SLIM -, no face turned over; angle based when asked)
        m_ = opt.get("uvmethod", "ANGLE_BASED")
        if m_ == "MINIMUM_STRETCH":
            bpy.ops.uv.unwrap(method=m_, margin=0.0, no_flip=True, iterations=int(opt.get("uviters", 20)))
        else:
            bpy.ops.uv.unwrap(method=m_, margin=0.0)
    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    sc.tool_settings.use_uv_select_sync = True
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    unwrap()
    bpy.ops.object.mode_set(mode="OBJECT")
    # a piece unwrapped with something hanging on it (a skirt over the legs, a strand of hair) comes out squeezed or
    # folded there: those faces (their unwrap area under a fifth of the whole model's, the pieces' scales evened; or turned over; runs of 50 faces or more) are cut off into
    # their own pieces and everything unwrapped again - up to three times
    refined = 0
    for it in range(5 if refine else 0):
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.average_islands_scale()   # (each piece's area as its surface's: one density to judge by)
        bpy.ops.object.mode_set(mode="OBJECT")
        bm = bmesh.new()
        bm.from_mesh(me)
        uvl = bm.loops.layers.uv["UVnew"]
        li = bm.faces.layers.int.get("uvpart")
        bm.faces.ensure_lookup_table()
        seen = set()
        bad_all = []
        dens = []
        for f in bm.faces:
            uv = [lp[uvl].uv for lp in f.loops]
            a_uv = sum((uv[k].x - uv[0].x) * (uv[k + 1].y - uv[0].y) - (uv[k + 1].x - uv[0].x) * (uv[k].y - uv[0].y)
                       for k in range(1, len(uv) - 1))
            dens.append(abs(a_uv) / 2 / max(f.calc_area(), 1e-12))
        gmed = float(np.median(dens))
        for f0 in bm.faces:
            if f0.index in seen:
                continue
            isl, stack = [], [f0]
            seen.add(f0.index)
            while stack:
                f = stack.pop()
                isl.append(f)
                for e in f.edges:
                    if not e.seam:
                        for g in e.link_faces:
                            if g.index not in seen:
                                seen.add(g.index)
                                stack.append(g)
            if len(isl) < 40:
                continue
            r, sg = [], []
            for f in isl:
                uv = [lp[uvl].uv for lp in f.loops]
                a_uv = 0.0
                for k in range(1, len(uv) - 1):
                    a_uv += (uv[k].x - uv[0].x) * (uv[k + 1].y - uv[0].y) - (uv[k + 1].x - uv[0].x) * (uv[k].y - uv[0].y)
                a3 = f.calc_area()
                r.append(abs(a_uv) / 2 / max(a3, 1e-12))
                sg.append(1 if a_uv >= 0 else -1)
            r = np.asarray(r)
            sg = np.asarray(sg)
            major = 1 if (sg > 0).sum() >= (sg < 0).sum() else -1
            bad = [f for f, ri, si in zip(isl, r, sg) if ri < float(opt.get("uvsqueeze", 0.2)) * gmed or si != major]
            if len(bad) >= 20:
                bad_all.append(set(b.index for b in bad))
        if not bad_all:
            bm.free()
            break
        before_ref = refined
        nxt = max(f[li] for f in bm.faces) + 1
        for bset in bad_all:   # (each connected run of such faces: a piece of its own)
            left = set(bset)
            while left:
                s0 = left.pop()
                grp, stack = [s0], [s0]
                while stack:
                    f = bm.faces[stack.pop()]
                    for e in f.edges:
                        for g in e.link_faces:
                            if g.index in left:
                                left.discard(g.index)
                                grp.append(g.index)
                                stack.append(g.index)
                if len(grp) < 50:   # (a few squeezed faces: left where they are)
                    continue
                for gi in grp:
                    bm.faces[gi][li] = nxt
                nxt += 1
                refined += 1
        if refined == before_ref:
            bm.free()
            break
        for e in bm.edges:
            fs = e.link_faces
            e.seam = e.seam or len(fs) != 2 or fs[0][li] != fs[1][li]
        bm.to_mesh(me)
        bm.free()
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        unwrap()
        bpy.ops.object.mode_set(mode="OBJECT")
    # (a piece the least-stretch unwrap collapsed - faces of no area left - unwrapped again angle based)
    bm = bmesh.new()
    bm.from_mesh(me)
    uvl = bm.loops.layers.uv["UVnew"]
    bm.faces.ensure_lookup_table()
    zero = set()
    for f in bm.faces:
        uv = [lp[uvl].uv for lp in f.loops]
        a_uv = sum((uv[k].x - uv[0].x) * (uv[k + 1].y - uv[0].y) - (uv[k + 1].x - uv[0].x) * (uv[k].y - uv[0].y)
                   for k in range(1, len(uv) - 1))
        if abs(a_uv) < 1e-12 and f.calc_area() > 0:
            zero.add(f.index)
    redo = set()
    for z0 in (zero if refine else ()):
        if z0 in redo:
            continue
        stack = [z0]
        redo.add(z0)
        while stack:
            f = bm.faces[stack.pop()]
            for e in f.edges:
                if not e.seam:
                    for g in e.link_faces:
                        if g.index not in redo:
                            redo.add(g.index)
                            stack.append(g.index)
    bm.free()
    if redo:
        for pl in me.polygons:
            pl.select = pl.index in redo
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.uv.unwrap(method="ANGLE_BASED", margin=0.0)
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.average_islands_scale()
    bpy.ops.object.mode_set(mode="OBJECT")
    # each piece upright, as a person reads it: the model's up along the picture's up (a sole, with no up in it: its
    # toes up); packed then without turning them
    bm = bmesh.new()
    bm.from_mesh(me)
    uvl = bm.loops.layers.uv["UVnew"]
    bm.faces.ensure_lookup_table()
    seen = set()
    turned = 0
    for f0 in bm.faces:
        if f0.index in seen:
            continue
        isl, stack = [], [f0]
        seen.add(f0.index)
        while stack:
            f = stack.pop()
            isl.append(f)
            for e in f.edges:
                if e.seam:
                    continue
                for g in e.link_faces:
                    if g.index not in seen:
                        seen.add(g.index)
                        stack.append(g)
        U, Pw = [], []
        for f in isl:
            for lp in f.loops:
                U.append(tuple(lp[uvl].uv))
                Pw.append(tuple(mw @ lp.vert.co))
        U = np.asarray(U, float)
        Pw = np.asarray(Pw, float)
        if len(U) < 6:
            continue
        A = np.c_[U - U.mean(0), np.ones(len(U))]
        ext = float(np.ptp(Pw, 0).max()) or 1.0
        best = None
        for ax, sg in ((2, 1.0), (1, -1.0)):   # (Blender's z: up; -y: the model's front, a sole's toes)
            g = np.linalg.lstsq(A, sg * Pw[:, ax], rcond=None)[0][:2]
            span = float(np.linalg.norm(g) * np.ptp(U, 0).max()) / ext
            if best is None and span > 0.25 or ax == 1 and best is None:
                best = g
        ang = math.atan2(best[1], best[0])
        rot = math.pi / 2 - ang
        if abs(rot) < 1e-3:
            continue
        c_, s_ = math.cos(rot), math.sin(rot)
        m0 = U.mean(0)
        for f in isl:
            for lp in f.loops:
                u, v = lp[uvl].uv
                du, dv = u - m0[0], v - m0[1]
                lp[uvl].uv = (m0[0] + c_ * du - s_ * dv, m0[1] + s_ * du + c_ * dv)
        turned += 1
    bm.to_mesh(me)
    bm.free()
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.pack_islands(rotate=False, margin=float(opt.get("uvmargin", 0.004)))
    bpy.ops.object.mode_set(mode="OBJECT")
    # the textures baked across: each image the materials read (colour, metal/roughness: their colour as light; the
    # normal map: Cycles' tangent-space normal of the material as it shades - read on the old unwrap, written for the
    # new one's tangents), the same size as before
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = 4
    bk = sc.render.bake
    bk.use_selected_to_active = False
    bk.margin = 16
    bk.margin_type = "EXTEND"
    bk.normal_space = "TANGENT"
    mats = [s.material for s in ob.material_slots if s.material and s.material.use_nodes]
    jobs = {}   # image name -> (kind, [(material, node)])
    for m in mats:
        nt = m.node_tree
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        for n in [n for n in nt.nodes if n.type == "TEX_IMAGE" and n.image]:
            uvn = nt.nodes.new("ShaderNodeUVMap")   # (every picture read through the old unwrap while baking)
            uvn.uv_map = "UVold"
            uvn.name = "uv_old_tmp"
            nt.links.new(uvn.outputs["UV"], n.inputs["Vector"])
            kind = "color"
            for l in n.outputs["Color"].links:
                if l.to_node.type == "NORMAL_MAP":
                    kind = "normal"
            jobs.setdefault(n.image.name, [kind, []])[1].append((m, n))
        for n in nt.nodes:
            if n.type == "NORMAL_MAP":
                n.uv_map = "UVold"
    done = {}
    for name, (kind, users) in jobs.items():
        src_img = users[0][1].image
        w, h_ = src_img.size
        img = bpy.data.images.new(name + "_uv", w, h_, alpha=False, float_buffer=False)
        img.colorspace_settings.name = src_img.colorspace_settings.name
        saved = []
        for m in mats:   # (each material: the target picture active)
            nt = m.node_tree
            tgt = nt.nodes.new("ShaderNodeTexImage")
            tgt.image = img
            tgt.name = "uv_bake_target"
            nt.nodes.active = tgt
            if kind == "color":   # (that picture alone, as light)
                outn = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
                prev = [(l.from_socket, l.to_socket) for l in outn.inputs["Surface"].links]
                em = nt.nodes.new("ShaderNodeEmission")
                em.name = "uv_bake_emit"
                node = next((nn for mm, nn in users if mm == m), None)
                if node is not None:
                    nt.links.new(node.outputs["Color"], em.inputs["Color"])
                nt.links.new(em.outputs["Emission"], outn.inputs["Surface"])
                saved.append((m, outn, prev))
        bpy.ops.object.bake(type="EMIT" if kind == "color" else "NORMAL")
        for m, outn, prev in saved:
            nt = m.node_tree
            nt.nodes.remove(nt.nodes["uv_bake_emit"])
            for a, b in prev:
                nt.links.new(a, b)
        for m in mats:
            nt = m.node_tree
            nt.nodes.remove(nt.nodes["uv_bake_target"])
        img.pack()
        done[name] = img
    for m in mats:   # (the baked pictures in place of the old ones, read through the new unwrap)
        nt = m.node_tree
        for n in list(nt.nodes):
            if n.name.startswith("uv_old_tmp"):
                nt.nodes.remove(n)
        for n in nt.nodes:
            if n.type == "TEX_IMAGE" and n.image and n.image.name in done:
                n.image = done[n.image.name]
            if n.type == "NORMAL_MAP":
                n.uv_map = ""
    me.uv_layers.remove(me.uv_layers["UVold"])
    me.uv_layers["UVnew"].name = "UVMap"
    islands = len(set(flab))
    info["uv"] = {"pieces_labelled": islands, "fold_cuts": nfold, "cut_off": refined, "redone_faces": len(redo), "upright": turned, "images": list(done), "seconds": round(time.time() - t, 1)}

t = time.time()
bpy.ops.export_scene.gltf(filepath=out, export_format="GLB", export_image_format="AUTO", export_yup=True)
info["export_s"] = round(time.time() - t, 1)
info["faces"] = len(me.polygons)
info["seconds"] = round(time.time() - t0, 1)
print("IMPROVE_OK" + json.dumps(info))
