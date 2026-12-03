"""Runs INSIDE Blender (background): a skinned hard-surface model made a MECHANICAL rig - every plate on one bone,
the joints cut on the model's grooves and given a ball / hinge / sleeve from tool/mech_units.py, or kept whole with a
narrow flexible band (tool/mech_cut.py decides; it runs in the sf3d env as a subprocess: scipy's max flow).

    blender -b -P blender_mech_rig.py -- job.json

job.json: {"src": the rigged GLB (a landmark rig, a creature template, UniRig, a drone / turret template),
"out": <name>_mech.glb, "python": the sf3d env's python.exe, "work": a folder for the cut's files,
"plan": {"kind", "joints": {bone: {"mode": auto|split|band|none, "piece": auto|ball|hinge|sleeve|none,
"knife": {"p": [3 points] | "type": "path", "p": [...]}}}, "ranges": {bone: {deg, axis, ratio}}, "taper": 1,
"band": 0.35}, "pieces": true, "caps": true, "preview": png path prefix (parts coloured, front + side), "seed": 1}.
Knife points and ranges' axes are in glTF axes (Y up), as the knife page and blender_mech_measure.py write them.

The skeleton is kept bone for bone (so every clip made for it plays on the mechanical model: blender_body_swap.py puts
this body into the clip GLBs). The mesh: its triangles parted along the split joints' lines (each side's vertices
pulled in a little: a machined end), each part on its bone at weight 1, band rings blended; a mesh «MechJoints» with the
caps (dark, recessed) and the joint pieces, each piece's parts on the two bones it joins. Prints MECH_RIG_OK {report}.
"""
import json
import subprocess
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mech_units as MU  # noqa: E402

job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))
work = Path(job["work"])
work.mkdir(parents=True, exist_ok=True)
G2B = lambda p: [p[0], -p[2], p[1]]   # noqa: E731
B2G = lambda p: [p[0], p[2], -p[1]]   # noqa: E731

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=job["src"])
scene = bpy.context.scene
arm = next((o for o in scene.objects if o.type == "ARMATURE"), None)
if arm is None:
    raise SystemExit("MECH_RIG_ERROR no skeleton")
meshes = [o for o in scene.objects if o.type == "MESH" and any(m.type == "ARMATURE" and m.object == arm for m in o.modifiers)]
if not meshes:
    raise SystemExit("MECH_RIG_ERROR no skinned mesh")
for o in scene.objects:   # the rest pose
    if o.type == "ARMATURE":
        o.data.pose_position = "REST"
bpy.context.view_layer.update()

# ---------------------------------------------------------------- one mesh, triangles
bpy.ops.object.select_all(action="DESELECT")
for o in meshes:
    o.select_set(True)
bpy.context.view_layer.objects.active = meshes[0]
if len(meshes) > 1:
    bpy.ops.object.join()
body = bpy.context.view_layer.objects.active
for o in meshes:   # (joined away)
    pass
me = body.data
if me.shape_keys:
    body.shape_key_clear()
bm = bmesh.new()
bm.from_mesh(me)
bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
bm.to_mesh(me)
bm.free()
me.update()
mw = body.matrix_world.copy()
names = [b.name for b in arm.data.bones]
bidx = {n: i for i, n in enumerate(names)}
V = np.array([tuple(mw @ v.co) for v in me.vertices], float)
F = np.array([tuple(p.vertices) for p in me.polygons], np.int64)
W = np.zeros((len(V), len(names)), np.float32)
gname = {g.index: g.name for g in body.vertex_groups}
for v in me.vertices:
    for g in v.groups:
        n = gname.get(g.group)
        if n in bidx:
            W[v.index, bidx[n]] += g.weight
am = arm.matrix_world
heads = np.array([tuple(am @ b.head_local) for b in arm.data.bones])
tails = np.array([tuple(am @ b.tail_local) for b in arm.data.bones])
parents = np.array([bidx[b.parent.name] if b.parent else -1 for b in arm.data.bones])

plan = dict(job.get("plan") or {})
plan.setdefault("height", float(np.ptp(V[:, 2])))
for k, o in (plan.get("joints") or {}).items():   # knife points: glTF -> Blender
    kn = o.get("knife")
    if kn and kn.get("p"):
        kn["p"] = [G2B(p) for p in kn["p"]]
for k, o in (plan.get("ranges") or {}).items():
    if o.get("axis"):
        o["axis"] = G2B(o["axis"])
inp, outp, plan_p = work / "mech_in.npz", work / "mech_out.npz", work / "mech_plan.json"
np.savez_compressed(inp, V=V, F=F, W=W, heads=heads, tails=tails, parents=parents, names=np.array(names))
plan_p.write_text(json.dumps(plan), encoding="utf-8")
r = subprocess.run([job["python"], str(Path(__file__).resolve().parent / "mech_cut.py"), str(inp), str(plan_p), str(outp)],
                   capture_output=True, text=True, encoding="utf-8", errors="replace")
print(r.stdout[-2000:], r.stderr[-3000:], flush=True)
if r.returncode != 0 or not outp.exists():
    raise SystemExit("MECH_RIG_ERROR the cut failed")
cut = np.load(outp)
rep = json.loads(Path(str(outp) + ".json").read_text(encoding="utf-8"))
label, group, weld = cut["label"], cut["group"], cut["weld"]
disp = {(int(a), int(b)): Vector(v) for (a, b), v in zip(cut["disp_keys"].tolist(), cut["disp"].tolist())}
band = {}
for v, a, b, w, g in zip(cut["band_v"].tolist(), cut["band_a"].tolist(), cut["band_b"].tolist(), cut["band_w"].tolist(),
                         cut["band_g"].tolist()):
    band.setdefault((v, g), []).append((a, b, w))

# ---------------------------------------------------------------- part the mesh along the split lines
bm = bmesh.new()
bm.from_mesh(me)
bm.faces.ensure_lookup_table()
bm.verts.ensure_lookup_table()
orig = bm.verts.layers.int.new("orig")
for v in bm.verts:
    v[orig] = v.index
fgroup = {f: int(group[f.index]) for f in bm.faces}
flabel = {f: int(label[f.index]) for f in bm.faces}
cut_edges = [e for e in bm.edges if len(e.link_faces) == 2 and fgroup[e.link_faces[0]] != fgroup[e.link_faces[1]]]
# (a vertex shared across groups only at a corner, or across a UV seam's copy: separated below)
bmesh.ops.split_edges(bm, edges=cut_edges)
for v in list(bm.verts):
    gs = {}
    for f in v.link_faces:
        gs.setdefault(fgroup[f], []).append(f)
    if len(gs) > 1:
        keep = max(gs, key=lambda k: len(gs[k]))
        for k, fs in gs.items():
            if k == keep:
                continue
            nv = bm.verts.new(v.co)
            nv[orig] = v[orig]
            for f in fs:
                # rebuild the face with the new vertex in v's place (bmesh has no in-place vertex swap)
                verts = [nv if x == v else x for x in f.verts]
                mat, smooth = f.material_index, f.smooth
                uvs = [[l[lay].uv.copy() for lay in bm.loops.layers.uv.values()] for l in f.loops]
                g, lb = fgroup[f], flabel[f]
                bm.faces.remove(f)
                nf = bm.faces.new(verts)
                nf.material_index, nf.smooth = mat, smooth
                for l, uv in zip(nf.loops, uvs):
                    for lay, x in zip(bm.loops.layers.uv.values(), uv):
                        l[lay].uv = x
                fgroup[nf], flabel[nf] = g, lb
moved = 0
vgroup, vlabels = {}, {}
for v in bm.verts:
    if not v.link_faces:
        continue
    g = fgroup[v.link_faces[0]]
    vgroup[v.index] = g
    labs = {}
    for f in v.link_faces:
        labs[flabel[f]] = labs.get(flabel[f], 0) + 1
    vlabels[v.index] = labs
    d = disp.get((int(weld[v[orig]]), g))
    if d is not None:
        v.co = v.co + (mw.inverted().to_3x3() @ d)
        moved += 1
vorig = {v.index: int(weld[v[orig]]) for v in bm.verts}
bm.to_mesh(me)
bm.free()
me.update()

# ---------------------------------------------------------------- weights: one bone per part, bands blended
body.vertex_groups.clear()
vg = {}


def group_of(i):
    n = names[i]
    if n not in vg:
        vg[n] = body.vertex_groups.new(name=n)
    return vg[n]


for v in me.vertices:
    w_ = band.get((vorig.get(v.index, -1), vgroup.get(v.index, -1)))
    if w_:
        a, b, w = w_[0]
        if w > 1e-3:
            group_of(b).add([v.index], float(w), "REPLACE")
        if w < 1 - 1e-3:
            group_of(a).add([v.index], float(1 - w), "REPLACE")
        continue
    labs = vlabels.get(v.index)
    if not labs:
        continue
    group_of(max(labs, key=labs.get)).add([v.index], 1.0, "REPLACE")

# ---------------------------------------------------------------- caps and joint pieces
jV, jF, jM, jW = [], [], [], []


def add_piece(V_, F_, M_, W_):
    base = sum(len(x) for x in jV)
    jV.append(np.asarray(V_, float))
    jF.extend([tuple(base + i for i in f) for f in F_])
    jM.extend(M_)
    jW.extend(W_)


caps = 0
pieces = []
seed = int(job.get("seed", 1))
for k, (bone, ent) in enumerate(sorted(rep["joints"].items())):
    if ent["mode"] != "split":
        continue
    c = Vector(ent["centre"])
    a = Vector(ent["axis_bone"]).normalized()
    parent = ent["parent"]
    if job.get("caps", True):
        for cp in ent.get("caps", []):
            P = np.array(cp["points"])
            cen = P.mean(0)
            r = float(np.median(np.linalg.norm(P - cen, axis=1)))
            inward = -a * cp["sign"]   # into this side's part
            tip = cen + np.array(inward) * 0.18 * r
            n = len(P)
            V_ = np.vstack([P, tip])
            F_ = [(i, (i + 1) % n, n) for i in range(n)]
            nrm = np.cross(P[1] - P[0], tip - P[0])
            if np.dot(nrm, -np.array(inward)) < 0:   # facing out of the part, toward the gap
                F_ = [(b_, a_, c_) for a_, b_, c_ in F_]
            add_piece(V_, F_, [MU.GUN] * len(F_), [{cp["bone"]: 1.0}] * len(V_))   # (metal inside, not a black hole)
            caps += 1
    pc = ent.get("piece", "none")
    if not job.get("pieces", True) or pc == "none":
        continue
    r = float(ent["radius"])
    if pc == "ball":
        u = MU.make("joint_ball", seed + k, radius=0.62 * r)
        z = a
        x = Vector(ent["axis"]).normalized()
        roles = {"ball": bone, "collar": parent}
    elif pc == "hinge":
        u = MU.make("joint_hinge", seed + k, radius=0.5 * r, width=1.35 * r)
        z = -a   # the cheeks toward the parent
        x = Vector(ent["axis"]).normalized()
        roles = {"drum": bone, "cheek": parent}
    else:
        u = MU.make("joint_sleeve", seed + k, radius=0.88 * r, height=0.55 * r)
        z = a
        x = Vector(ent["axis"]).normalized()
        roles = {"upper": bone, "lower": parent}
    x = (x - z * x.dot(z))
    if x.length < 1e-6:
        x = z.orthogonal()
    x.normalize()
    y = z.cross(x)
    R = np.array([[x[0], y[0], z[0]], [x[1], y[1], z[1]], [x[2], y[2], z[2]]])
    V_, F_, M_, W_ = u.mesh.arrays()
    V_ = V_ @ R.T + np.array(c)
    add_piece(V_, F_, M_, [{roles[b]: 1.0 for b in w} for w in W_])
    pieces.append({"bone": bone, "piece": pc, "radius": round(r, 4)})

if jV:
    Vj = np.concatenate(jV)
    mj = bpy.data.meshes.new("MechJoints")
    mj.from_pydata([tuple(v) for v in Vj], [], jF)
    mats = MU.materials()
    for mn in MU.MATS:
        mj.materials.append(mats[mn])
    mj.polygons.foreach_set("material_index", jM)
    mj.update()
    jo = bpy.data.objects.new("MechJoints", mj)
    scene.collection.objects.link(jo)
    gs = {}
    for i, w in enumerate(jW):
        for bn, x in w.items():
            if bn not in gs:
                gs[bn] = jo.vertex_groups.new(name=bn)
            gs[bn].add([i], float(x), "REPLACE")
    jo.parent = arm
    jo.matrix_parent_inverse = arm.matrix_world.inverted()
    mod = jo.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    for p in mj.polygons:
        p.use_smooth = False

# ---------------------------------------------------------------- preview: parts coloured, front and side
if job.get("preview"):
    import colorsys
    sc = scene
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.display.shading.light = "STUDIO"
    sc.display.shading.color_type = "VERTEX"
    sc.render.resolution_x, sc.render.resolution_y = 900, 1000
    attr = me.color_attributes.new("parts", "BYTE_COLOR", "CORNER")
    pal = {}
    for p in me.polygons:
        lb = None
        vs = list(p.vertices)
        best = {}
        for vi in vs:
            for g in me.vertices[vi].groups:
                best[g.group] = best.get(g.group, 0) + g.weight
        lb = max(best, key=best.get) if best else 0
        if lb not in pal:
            h = (lb * 0.618034) % 1.0
            pal[lb] = colorsys.hsv_to_rgb(h, 0.55, 0.95) + (1.0,)
        for li in p.loop_indices:
            attr.data[li].color = pal[lb]
    me.color_attributes.active_color = attr
    if jV:
        ja = mj.color_attributes.new("parts", "BYTE_COLOR", "CORNER")
        for p in mj.polygons:
            col = (0.1, 0.1, 0.12, 1) if jM[p.index] == MU.DARK else ((0.2, 0.9, 1, 1) if jM[p.index] in (MU.CYAN, MU.AMBER) else (0.35, 0.35, 0.4, 1))
            for li in p.loop_indices:
                ja.data[li].color = col
        mj.color_attributes.active_color = ja
    pts = [mw @ v.co for v in me.vertices]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    cen, size = (lo + hi) / 2, max(hi - lo)
    cd = bpy.data.cameras.new("cam")
    cd.type = "ORTHO"
    cd.ortho_scale = size * 1.1
    cam = bpy.data.objects.new("cam", cd)
    sc.collection.objects.link(cam)
    sc.camera = cam
    for view, d in (("front", Vector((0, -1, 0))), ("side", Vector((1, 0, 0))), ("q", Vector((-0.6, -1, 0.35)).normalized())):
        cam.location = cen + d * size * 3   # (d: from the model to the camera; the front is -Y)
        cam.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
        cd.clip_end = size * 10
        sc.render.filepath = f"{job['preview']}_{view}.png"
        bpy.ops.render.render(write_still=True)
    me.color_attributes.remove(me.color_attributes["parts"])
    if jV:
        mj.color_attributes.remove(mj.color_attributes["parts"])

# ---------------------------------------------------------------- out
summary = {"splits": rep["splits"], "bands": rep["bands"], "caps": caps, "pieces": len(pieces), "moved": moved,
           "faces": len(me.polygons), "merged": rep.get("merged", {})}
arm["sf3d_mech"] = json.dumps({"kind": plan.get("kind", ""), **summary})
bpy.ops.object.select_all(action="DESELECT")
for o in scene.objects:
    o.select_set(o.type in ("ARMATURE", "MESH"))
bpy.context.view_layer.objects.active = arm
out = Path(job["out"])
out.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.export_scene.gltf(filepath=str(out), export_format="GLB", use_selection=True, export_skins=True,
                          export_animations=False, export_extras=True)
full = {"summary": summary, "joints": {k: {kk: vv for kk, vv in v.items() if kk not in ("caps",)} for k, v in rep["joints"].items()},
        "pieces": pieces}
Path(str(out) + ".json").write_text(json.dumps(full, indent=1), encoding="utf-8")
print("MECH_RIG_OK " + json.dumps(summary), flush=True)
