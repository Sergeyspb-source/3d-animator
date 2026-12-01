"""Runs INSIDE Blender (background): the knife — a piece cut out of a dressed, generated model (Tripo, Hunyuan,
TRELLIS.2, Pixal3D: one shell, the clothes and the body in one surface) by discs, cleaned, and written out for the fit.

    blender -b -P blender_knife.py -- job.json

job {"mode": "prep", "model": dressed (rigged) GLB, "out_dir": folder, "faces": 80000}
    the page's light copy: preview.glb (no skin, at most `faces` triangles, pictures at most 1024) and joints.json
    (the skeleton's joints in glTF axes, for «square to the bone» and the joint warning), info in the PREP_OK line.
job {"mode": "cut", "model", "knives": [{p: [3 points], normal?, margin?} | {type: "path", p: [points round the piece]}],
     "keep": [points], "edits": [{c, r, mode}],
     "clean": {islands, spikes, fans, straighten, smooth, holes}, "wall": thickness (0: none), "out": segment.glb,
     "preview": light copy for the page, "edges": open edges JSON for the page, "report": JSON}
    1) the model as one mesh, welded by position (a glTF import splits every UV seam: the seams would part it),
    2) each knife splits the edges it crosses inside its disc (bmesh bisect_plane on that part only), the new edges on
       the plane are marked and the mesh is split along them: connected parts are the segments; a cut by points
       (type "path": a closed line of points on the surface) runs along the surface between them (knife_geo.path_cut),
    3) the parts under the `keep` points stay; the page's brush strokes («del»: faces whose middle is in the sphere go,
       «keep»: they come back, even from another part, and the cleaning leaves them alone),
    4) cleaning: needles and splinters on the open edge (a triangle with two open edges and a sharp corner or a tiny
       area, the knife's slivers), fans meeting at one vertex («butterflies»), small islands, small holes filled
       (UVs from the vertices' own), the edge by a knife pulled onto its plane, the other open edges smoothed along
       themselves; the brush's «fill» closes the holes it touches, «flat» pulls the open edge in it onto the nearest
       knife's plane (or onto the plane through those edge points),
    5) the segment written with its skin (the dressed skeleton: blender_knife_fit.py carries it over by the bones),
       optionally with a wall (`wall`: an inner copy and a rim, knife_geo.make_wall) for «save as a finished piece».
Prints KNIFE_OK / KNIFE_FAIL lines."""
import json
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
import knife_geo as KG  # noqa: E402

job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))
PARTS = ("Eye_", "EyeSocket", "EyeLid", "Teeth_", "Gum_", "Tongue", "MouthCavity", "Icosphere")


def fail(msg):
    print("KNIFE_FAIL " + msg, flush=True)
    sys.exit(1)


def load(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(path))
    arm = next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)
    if arm is not None:
        arm.data.pose_position = "REST"
    bpy.context.view_layer.update()
    meshes = [o for o in bpy.data.objects if o.type == "MESH" and not o.name.startswith(PARTS)
              and not o.name.split(".")[0].endswith(("-colonly", "-convcolonly", "-col"))]
    if not meshes:
        fail("no mesh in the model")
    # one mesh in world space (several parts of a segmented model, or a model with its clothes apart, joined)
    for o in meshes:
        for m in list(o.modifiers):
            o.modifiers.remove(m)
    if len(meshes) > 1:
        bpy.ops.object.select_all(action="DESELECT")
        for o in meshes:
            o.select_set(True)
        bpy.context.view_layer.objects.active = meshes[0]
        bpy.ops.object.join()
    obj = meshes[0]
    obj.data.transform(obj.matrix_world)
    obj.parent = None
    obj.matrix_world.identity()
    for o in [o for o in bpy.data.objects if o.type == "MESH" and o is not obj]:
        bpy.data.objects.remove(o, do_unlink=True)
    return arm, obj


def height(obj):
    zs = [v.co.z for v in obj.data.vertices]
    return (max(zs) - min(zs)) or 1.0


def export(objs, path, skin):
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    opaque = all(getattr(m, "blend_method", "OPAQUE") == "OPAQUE" for o in objs if o.type == "MESH" for m in o.data.materials if m)
    if opaque:   # (an RGBA map is kept as PNG by the exporter: Tripo's metal/roughness PNG alone was 9 MB)
        for img in bpy.data.images:
            img.alpha_mode = "NONE"
    bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True, export_skins=skin,
                              export_animations=False, export_morph=False, export_influence_nb=4,
                              export_image_format="JPEG" if opaque or not skin else "AUTO", export_jpeg_quality=90,
                              export_apply=not skin)


def light_copy(obj, faces, path, pics=1024):
    """A copy of obj with at most `faces` triangles and pictures at most `pics`, no skin, written to path."""
    me = obj.data.copy()
    cp = bpy.data.objects.new(obj.name + "_light", me)
    bpy.context.scene.collection.objects.link(cp)
    cp.vertex_groups.clear()
    tris = sum(len(p.vertices) - 2 for p in me.polygons)
    if tris > faces:
        mod = cp.modifiers.new("dec", "DECIMATE")
        mod.ratio = faces / tris
        mod.use_collapse_triangulate = True
    for img in bpy.data.images:
        if img.size[0] > pics or img.size[1] > pics:
            k = pics / max(img.size)
            img.scale(max(1, int(img.size[0] * k)), max(1, int(img.size[1] * k)))
    export([cp], path, skin=False)
    bpy.data.objects.remove(cp, do_unlink=True)
    return min(tris, faces)


# ============================================================================================== prep
if job["mode"] == "prep":
    arm, obj = load(job["model"])
    H = height(obj)
    out = Path(job["out_dir"])
    tris = sum(len(p.vertices) - 2 for p in obj.data.polygons)
    joints = []
    if arm is not None:
        W = arm.matrix_world
        for b in arm.data.bones:
            joints.append({"name": b.name, "head": KG.B2G(W @ b.head_local), "tail": KG.B2G(W @ b.tail_local),
                           "parent": b.parent.name if b.parent else None})
    (out / "joints.json").write_text(json.dumps({"joints": joints, "height": H, "tris": tris}), encoding="utf-8")
    shown = light_copy(obj, int(job.get("faces", 80000)), out / "preview.glb")
    print("KNIFE_OK " + json.dumps({"tris": tris, "preview_tris": shown, "height": H, "bones": len(joints),
                                    "rigged": arm is not None}), flush=True)
    sys.exit(0)

# ============================================================================================== cut
arm, obj = load(job["model"])
H = height(obj)
me = obj.data
bm = bmesh.new()
bm.from_mesh(me)
bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-5 * H)   # the UV seams' split vertices joined
cut_l = bm.edges.layers.int.new("knife_cut")
prot_l = bm.faces.layers.int.new("knife_keep")
KNIVES = job.get("knives") or []
knives = [None if KG.is_path(k) else KG.knife(k) for k in KNIVES]   # (a cut by points: no disc)
rep = {"faces_in": len(bm.faces), "knives": []}
EDGE = KG.mean_edge(bm)
EPS = 1e-6 * H


def faces_in_disc(kf):
    """Faces the plane crosses at a point inside the disc."""
    c, n, R = kf["c"], kf["n"], kf["R"]
    reach = 8 * EDGE
    near = [v for v in bm.verts if abs((v.co - c).dot(n)) < reach and KG.in_disc(kf, v.co, reach)]
    cand = {f for v in near for f in v.link_faces}
    out = []
    for f in cand:
        ds = [(v.co - c).dot(n) for v in f.verts]
        if min(ds) > EPS or max(ds) < -EPS:
            continue
        hit = False
        for e in f.edges:
            p0, p1 = e.verts[0].co, e.verts[1].co
            d0, d1 = (p0 - c).dot(n), (p1 - c).dot(n)
            if (d0 > EPS and d1 < -EPS) or (d0 < -EPS and d1 > EPS):
                p = p0.lerp(p1, d0 / (d0 - d1))
            elif abs(d0) <= EPS:
                p = p0
            else:
                continue
            if KG.in_disc(kf, p):
                hit = True
                break
        if hit:
            out.append(f)
    return out


PATH_PTS = []   # the cuts by points: (point, plane point, plane normal) of each of their new vertices
for i, kf in enumerate(knives):
    if KG.is_path(KNIVES[i]):
        r_, pts_ = KG.path_cut(bm, [KG.G2B(p) for p in KNIVES[i].get("p") or []], cut_l, i + 1, EDGE, EPS)
        rep["knives"].append(r_)
        PATH_PTS += pts_
        continue
    if kf is None:
        rep["knives"].append({"ok": False})
        continue
    fs = faces_in_disc(kf)
    if not fs:
        rep["knives"].append({"ok": True, "edges": 0, "r": kf["r"]})
        continue
    es = {e for f in fs for e in f.edges}
    vs = {v for f in fs for v in f.verts}
    res = bmesh.ops.bisect_plane(bm, geom=list(fs) + list(es) + list(vs), dist=EPS, plane_co=kf["c"], plane_no=kf["n"])
    n_cut = 0
    for e in res["geom_cut"]:
        if not isinstance(e, bmesh.types.BMEdge):
            continue
        mid = (e.verts[0].co + e.verts[1].co) / 2
        if abs((mid - kf["c"]).dot(kf["n"])) <= 10 * EPS and KG.in_disc(kf, mid) and len(e.link_faces) >= 1:
            e[cut_l] = i + 1
            n_cut += 1
    rep["knives"].append({"ok": True, "edges": n_cut, "r": kf["r"]})

cut_edges = [e for e in bm.edges if e[cut_l]]
if cut_edges:
    bmesh.ops.split_edges(bm, edges=cut_edges)
bm.faces.ensure_lookup_table()


def parts(faces=None):
    """Connected parts (by shared edges) of the faces given (all): [set of faces], biggest first."""
    pool = set(faces if faces is not None else bm.faces)
    out = []
    while pool:
        f0 = pool.pop()
        comp, stack = {f0}, [f0]
        while stack:
            f = stack.pop()
            for e in f.edges:
                for g in e.link_faces:
                    if g in pool:
                        pool.discard(g)
                        comp.add(g)
                        stack.append(g)
        out.append(comp)
    out.sort(key=len, reverse=True)
    return out


comps = parts()
comp_of = {}
for ci, comp in enumerate(comps):
    for f in comp:
        comp_of[f] = ci
rep["parts"] = len(comps)
bvh = BVHTree.FromBMesh(bm)
seeds = []
for p in job.get("keep") or []:
    loc, nrm, idx, d = bvh.find_nearest(KG.G2B(p))
    if loc is not None:
        seeds.append(bm.faces[idx])
if not seeds:
    fail("no part chosen: click the part to keep")
keep = set()
for f in seeds:
    keep |= comps[comp_of[f]]
rep["kept_parts"] = len({comp_of[f] for f in seeds})


def in_sphere(f, c, r):
    return (f.calc_center_median() - c).length <= r


# the brush: faces taken away / given back, in the order drawn
for ed in job.get("edits") or []:
    if ed.get("mode") not in ("del", "keep"):
        continue
    c, r = KG.G2B(ed["c"]), float(ed["r"])
    hit = [f for v in bm.verts if (v.co - c).length <= r + EDGE for f in v.link_faces]
    for f in set(hit):
        if in_sphere(f, c, r):
            if ed["mode"] == "del":
                keep.discard(f)
                f[prot_l] = 0
            else:
                keep.add(f)
                f[prot_l] = 1
rep["kept_share"] = round(len(keep) / max(1, len(bm.faces)), 4)
bmesh.ops.delete(bm, geom=[f for f in bm.faces if f not in keep], context="FACES")
bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")

clean = {"islands": .02, "spikes": True, "fans": True, "straighten": True, "smooth": 1, "holes": .08}
clean.update(job.get("clean") or {})
removed = {"spikes": 0, "fans": 0, "islands": 0}
bmesh.ops.dissolve_degenerate(bm, edges=bm.edges[:], dist=1e-4 * H)


def drop(faces):
    faces = [f for f in faces if f.is_valid and not f[prot_l]]
    if faces:
        bmesh.ops.delete(bm, geom=faces, context="FACES")
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    return len(faces)


def spikes():
    """Needles and splinters on the open edge: a face with two (or three) open edges whose corner between them is
    sharp, or whose area is tiny next to its neighbours'."""
    areas = sorted(f.calc_area() for f in bm.faces)
    small = .25 * areas[len(areas) // 2] if areas else 0.0
    rm = []
    for f in bm.faces:
        opn = [e for e in f.edges if len(e.link_faces) == 1]
        if len(opn) >= 3 or (len(opn) == len(f.edges) - 1 and len(f.edges) > 3):
            rm.append(f)
        elif len(opn) == 2:
            v = next((v for v in opn[0].verts if v in opn[1].verts), None)
            if v is not None and (KG.angle_at(f, v) < .7 or f.calc_area() < small):
                rm.append(f)
    return drop(rm)


def fans():
    """«Butterflies»: faces meeting another group of faces only at one vertex — the smaller fans go (or the vertex is
    split when both are big)."""
    n = 0
    for v in list(bm.verts):
        if not v.is_valid or len(v.link_faces) < 2:
            continue
        pool, groups = set(v.link_faces), []
        while pool:
            f0 = pool.pop()
            g, st = {f0}, [f0]
            while st:
                f = st.pop()
                for e in f.edges:
                    if v in e.verts:
                        for h in e.link_faces:
                            if h in pool:
                                pool.discard(h)
                                g.add(h)
                                st.append(h)
            groups.append(g)
        if len(groups) < 2:
            continue
        groups.sort(key=len, reverse=True)
        left = 1
        for g in groups[1:]:
            if len(g) <= 4 and not any(f[prot_l] for f in g):
                n += drop(list(g))
            else:
                left += 1
        if left > 1 and v.is_valid:   # two big fans at one vertex: one vertex each (the disjoint fans parted)
            try:
                bmesh.utils.vert_separate(v, [])
            except (ValueError, RuntimeError):
                pass
    return n


if clean.get("spikes"):
    for _ in range(3):
        k = spikes()
        removed["spikes"] += k
        if not k:
            break
if clean.get("fans"):
    removed["fans"] = fans()
if clean.get("islands"):
    ps = parts()
    tot = sum(len(p) for p in ps)
    seed_set = {f for f in seeds if f.is_valid}
    for p in ps[1:]:
        if len(p) < max(3, float(clean["islands"]) * tot) and not any(f[prot_l] for f in p) and not (p & seed_set):
            removed["islands"] += drop(list(p))
rep["removed"] = removed


PATH_KD = None
if PATH_PTS:
    from mathutils.kdtree import KDTree
    PATH_KD = KDTree(len(PATH_PTS))
    for i, (p, _a, _m) in enumerate(PATH_PTS):
        PATH_KD.insert(p, i)
    PATH_KD.balance()


def on_knife(v, band):
    """The knife whose plane the vertex lies near (inside its disc), or None; by a cut by points: its span's plane
    ({c, n, path}) when the vertex lies on that cut's line."""
    best, bd = None, band
    for kf in knives:
        if kf is None:
            continue
        d = abs((v.co - kf["c"]).dot(kf["n"]))
        if d <= bd and KG.in_disc(kf, v.co, band):
            best, bd = kf, d
    if best is None and PATH_KD is not None:
        _co, i, d = PATH_KD.find(v.co)
        if i is not None and d <= band:
            best = {"c": PATH_PTS[i][1], "n": PATH_PTS[i][2], "path": True}
    return best


# holes: open loops not made by a knife, small next to the biggest one -> filled
uv_l = bm.loops.layers.uv.active


def fill_loop(chain):
    es = [e for i in range(len(chain)) for e in chain[i].link_edges
          if e.other_vert(chain[i]) is chain[(i + 1) % len(chain)] and len(e.link_faces) == 1]
    if len(es) < 3:
        return 0
    res = bmesh.ops.triangle_fill(bm, edges=es, use_beauty=True, use_dissolve=False)
    new = [f for f in res.get("geom", []) if isinstance(f, bmesh.types.BMFace)]
    if not new:
        res = bmesh.ops.holes_fill(bm, edges=es, sides=len(es) + 1)
        new = list(res.get("faces", []))
        if new:
            new = list(bmesh.ops.triangulate(bm, faces=new)["faces"])
    new_set = set(new)
    for f in new:
        f[prot_l] = 1
        f.smooth = True
        if uv_l is not None:
            for lp in f.loops:
                us = [l2[uv_l].uv for l2 in lp.vert.link_loops if l2.face not in new_set]
                if us:
                    lp[uv_l].uv = sum(us, Vector((0, 0))) / len(us)
        nb = next((g for e in f.edges for g in e.link_faces if g not in new_set), None)
        if nb is not None:
            f.material_index = nb.material_index
    # (the new faces' normals as their neighbours')
    for f in new:
        f.normal_update()
        nb = next((g for e in f.edges for g in e.link_faces if g is not f and g not in new_set), None)
        if nb is not None and f.normal.dot(nb.normal) < 0:
            f.normal_flip()
    return len(new)


filled = 0
band = .75 * KG.mean_edge(bm, KG.boundary_edges(bm))
if clean.get("holes"):
    ls = KG.loops(bm)
    per = [(KG.perimeter(ch, cl), ch, cl) for ch, cl in ls]
    pmax = max((p for p, _, _ in per), default=0.0)
    for p, ch, cl in per:
        if not cl or p >= float(clean["holes"]) * pmax:
            continue
        if sum(1 for v in ch if on_knife(v, band)) > .5 * len(ch):
            continue   # an opening the knife made
        filled += fill_loop(ch)
for ed in job.get("edits") or []:   # the brush's «fill»: every hole it touches
    if ed.get("mode") != "fill":
        continue
    c, r = KG.G2B(ed["c"]), float(ed["r"])
    for ch, cl in KG.loops(bm):
        if cl and any((v.co - c).length <= r for v in ch):
            filled += fill_loop(ch)
rep["filled"] = filled

# the edge by a knife onto its plane; the other open edges smoothed along themselves
straight = 0
if clean.get("straighten"):
    for e in KG.boundary_edges(bm):
        for v in e.verts:
            kf = on_knife(v, band)
            if kf is not None and not kf.get("path"):   # (a cut by points lies on its line already)
                d = (v.co - kf["c"]).dot(kf["n"])
                if abs(d) > EPS:
                    v.co -= kf["n"] * d
                    straight += 1
for _ in range(int(clean.get("smooth") or 0)):
    for ch, cl in KG.loops(bm):
        if len(ch) < 5:
            continue
        free = [not on_knife(v, band) for v in ch]
        new = []
        for i, v in enumerate(ch):
            if not free[i] or (not cl and i in (0, len(ch) - 1)):
                new.append(None)
                continue
            a, b = ch[i - 1].co, ch[(i + 1) % len(ch)].co
            new.append(v.co.lerp((a + b) / 2, .5))
        for v, p in zip(ch, new):
            if p is not None:
                v.co = p
for ed in job.get("edits") or []:   # the brush's «flat»: the open edge in the sphere onto a plane
    if ed.get("mode") != "flat":
        continue
    c, r = KG.G2B(ed["c"]), float(ed["r"])
    vs = list({v for e in KG.boundary_edges(bm) for v in e.verts if (v.co - c).length <= r})
    if len(vs) < 2:
        continue
    kf = min((k for k in knives if k is not None and abs((c - k["c"]).dot(k["n"])) <= r and KG.in_disc(k, c, r)),
             key=lambda k: abs((c - k["c"]).dot(k["n"])), default=None)
    if kf is not None:
        pc, pn = kf["c"], kf["n"]
    else:   # the plane through those edge points (least squares), with the piece's surface normal as a tie-break
        import numpy as np
        P = np.array([v.co[:] for v in vs])
        m = P.mean(0)
        w, U = np.linalg.eigh(np.cov((P - m).T) + np.eye(3) * 1e-12)
        pc, pn = Vector(m), Vector(U[:, 0])
    for v in vs:
        v.co -= pn * (v.co - pc).dot(pn)
        straight += 1
rep["straightened"] = straight
rep["faces"] = len(bm.faces)
rep["loops"] = [{"verts": len(ch), "closed": cl, "perimeter": round(KG.perimeter(ch, cl), 5),
                 "knife": sum(1 for v in ch if on_knife(v, band)) > .5 * len(ch)} for ch, cl in KG.loops(bm)]

# the open edges for the page (glTF, flat [x0, y0, z0, x1, y1, z1, ...])
if job.get("edges"):
    flat = []
    for e in KG.boundary_edges(bm):
        for v in e.verts:
            flat += [round(x, 6) for x in KG.B2G(v.co)]
    Path(job["edges"]).write_text(json.dumps(flat), encoding="utf-8")

bm.to_mesh(me)
bm.free()
for p in me.polygons:
    p.use_smooth = True
me.update()
if arm is not None:
    obj.parent = arm
    obj.matrix_parent_inverse = arm.matrix_world.inverted()
    mod = obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
export([obj] + ([arm] if arm is not None else []), job["out"], skin=arm is not None)

if job.get("wall_out") and arm is not None:   # «save as a finished piece»: the segment given its thickness here
    bones = [(arm.matrix_world @ b.head_local, arm.matrix_world @ b.tail_local) for b in arm.data.bones]

    def outward(p):
        best, bd = None, 1e9
        for a, b in bones:
            ab = b - a
            t = max(0.0, min(1.0, (p - a).dot(ab) / max(ab.length_squared, 1e-12)))
            q = a + ab * t
            d = (p - q).length
            if d < bd:
                best, bd = q, d
        return (p - best) if best is not None else Vector((0, 0, 1))
    wme = me.copy()
    bm = bmesh.new()
    bm.from_mesh(wme)
    rep["wall"] = KG.make_wall(bm, float(job.get("wall") or .0025) * H, outward)
    bm.to_mesh(wme)
    bm.free()
    for p in wme.polygons:
        p.use_smooth = True
    sheet = obj.data
    obj.data = wme
    export([obj, arm], job["wall_out"], skin=True)
    obj.data = sheet
if job.get("preview"):   # (after the segment: the light copy makes the pictures smaller)
    light_copy(obj, 120000, job["preview"], pics=1024)
if job.get("report"):
    Path(job["report"]).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
print("KNIFE_OK " + json.dumps(rep), flush=True)
