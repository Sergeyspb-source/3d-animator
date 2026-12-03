"""Runs INSIDE Blender (background): a creature's painted eyes cut out of its skin and eyeballs of its own put behind.

    blender -b -P blender_creature_eyes.py -- job.json

job.json: {"src": the rigged creature (its eyes not cut yet), "out": GLB, "eyes": {"L": [[x, y, z] x4], "R": ...} - each
eye's outline as marked in the skeleton viewer (glTF: inner corner, top, outer corner, bottom), "look": the eyeball's
picture (eye_tex.py: sclera, iris, pupil_color, iris_size, pupil, slit, veins, fibres) and "glow" (0..1: the eye shines
by itself), "size" (the ball's radius against the opening, default 1), "depth" (how far behind, in the opening's widths,
default 0), "level" (the gaze kept level, default true), "forward" (0..1: the gaze turned from the skin's way toward the creature's forward), "head_bone" (the bone when no skin near the eye says), "preview": png (optional)}.

Unlike a character's eye (blender_eye_insert.py: the face looks along -Y, the cut is seen from the front) a creature's
eye looks wherever its outline faces - forward on a wolf, out to the side on a horse: each eye has its own frame, the
outline's plane and its normal away from the head. In it: the four marks become a smooth closed curve (Catmull-Rom),
the skin's edges crossing it are split at the crossing and the faces inside it (near its plane: not the head's far
side) go - the opening's edge is the curve. The ball (UV mapped with its pole along the gaze, eye_tex.py's picture)
sits with its front just behind the eyelids' middle, radius 0.42 of the opening's width (a character's proportion)
times "size"; a dark cup behind it from the opening's edge (what shows round the ball in the corners is a shadowed
socket, not the inside of the head). Both are weighted 100 % to the bone that leads the skin round the eye.
"kind": "magic" (+ "magic": {...}) puts glowing spheres instead (a skeleton's, a ghost's, a demon's eyes): see MAGIC below.
A magic job may give "eyes": {"S": [N points round one opening]} instead of L / R: a helmet's visor slit for both eyes
(a long horizontal outline, or a T): one cut, one dark cup along it, two spheres behind it (see SLIT below).
Prints EYES_OK {report}.
"""
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eye_tex as ET  # noqa: E402

job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=job["src"])
scene = bpy.context.scene
arm = next(o for o in scene.objects if o.type == "ARMATURE")
for o in list(scene.objects):   # the importer's bone shapes; eyes from before (a copy made with them)
    if o.type == "MESH" and (not any(m.type == "ARMATURE" for m in o.modifiers) or o.name.startswith(("Eye_", "EyeSocket_", "EyeLid_", "MagicEye_", "MagicHalo_"))):
        bpy.data.objects.remove(o, do_unlink=True)
meshes = [o for o in scene.objects if o.type == "MESH"]
arm.data.pose_position = "REST"
bpy.context.view_layer.update()
bl = lambda p: Vector((p[0], -p[2], p[1]))  # noqa: E731  glTF -> Blender
LOOK = job.get("look") or {}
report = {"eyes": {}}
# MAGIC: glowing spheres in the sockets instead of eyeballs (job "kind": "magic", "magic": these keys, all optional).
# An empty socket (a skull's: the ray through the outline's middle goes deep or through) is not cut - the sphere hangs
# in it at "depth" (its front that many opening widths behind the rim), never through the socket's walls or back (rays
# from its centre: the radius shrinks to fit); a painted eye is cut as a creature's and the sphere sits in its cup.
# Core: an emissive sphere (glTF emissive + KHR_materials_emissive_strength = "strength", a whiter middle, a dark slit
# or round pupil or none); halo: two thin see-through emissive shells (the game's shader, godot/sf3d_magic_eyes.gd,
# makes them a soft glow fading to the edge and pulses everything). The settings ride in the core's glTF extras
# ("sf3d_magic") and, as Godot's importer drops a skinned node's extras, in the core material's name too
# (magic_eye_core__c<rrggbb>_p<pulse%>_s<speed%>_f<flicker%>_h<halo%>_l<0|1>_e<energy%>_r<range%>, see magic_tag): colour,
# strength (the emission's own), pulse (speed Hz, amount), flicker, the light (on, energy, range in the eyes' spans -
# models come in metres and in centimetres).
MAGIC_DEF = {"color": [0.35, 0.75, 1.0], "strength": 6.0, "halo": 0.6, "pupil": "none", "pupil_size": 0.5, "depth": 0.3,
             "cut": "auto", "pulse_speed": 0.6, "pulse": 0.25, "flicker": 0.1, "light": False, "light_energy": 0.6,
             "light_range": 1.5}   # (the light's reach in the eyes' spans: the distance between them)
MAGIC = {**MAGIC_DEF, **(job.get("magic") or {})} if job.get("kind") == "magic" else None


def catmull(pts, n=12):
    out = []
    k = len(pts)
    for i in range(k):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[(i + 1) % k], pts[(i + 2) % k]
        for s in range(n):
            t = s / n
            out.append(0.5 * ((2 * p1) + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t + (-p0 + 3 * p1 - 3 * p2 + p3) * t ** 3))
    return out


def inside(poly, x, y):
    c = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]; xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi:
            c = not c
        j = i
    return c


def frame(pts, tris, span, slit=False):
    """the eye's frame: centre, ex (across the eye), ey (up it), n (its gaze, away from the head). The gaze is the
    skin's own way round the eye (its triangles' normals within 0.8 of the outline's span, by area, each turned
    outward), not the four points' plane: one point dragged off swung that one sideways and the ball went to a
    shoulder; level at rest (the werewolf's outline, under a heavy brow, faced 43 deg down)"""
    c0 = sum(pts, Vector()) / len(pts)
    # (a slit's N points: across = the model's own across (Blender X, glTF X), up = up - not its corners)
    u, w = (Vector((1, 0, 0)), Vector((0, 0, 1))) if slit else (pts[2] - pts[0], pts[1] - pts[3])
    mid = sum((sum(tr, Vector()) / 3 for tr in tris), Vector()) / max(len(tris), 1)   # the head round the eye
    # (the triangles' own winding is outward; the way out checked against the head bone: by the skin round a small
    # outline alone, its centre next to the eye, the right eye of the user's nurgl looked in toward the nose)
    hb = arm.data.bones.get(job.get("head_bone") or "") or next((x for x in arm.data.bones if x.name.lower().endswith("head")), None)
    out0 = c0 - (arm.matrix_world @ hb.head_local) if hb is not None else c0 - mid
    n = Vector()
    for a, b, c in tris:
        if ((a + b + c) / 3 - c0).length > 0.8 * span:
            continue
        n += (b - a).cross(c - a)
    n = n.normalized() if n.length > 0 else (out0.normalized() if out0.length > 0 else Vector((0, -1, 0)))
    if n.dot(out0) < 0:
        n = -n
    fw = float(job.get("forward", 0.0))   # toward the creature's forward (Blender -Y): the pupils not out to the sides
    if fw > 0:
        n = (n * (1 - fw) + Vector((0, -fw, 0))).normalized()
    flat = Vector((n.x, n.y, 0.0))
    if job.get("level", True) and flat.length > 0.2:
        n = flat.normalized()
    ex = u - n * u.dot(n)
    if ex.length < 1e-12:
        ex = Vector((0, 0, 1)).cross(n)
    ex.normalize()
    ey = n.cross(ex)
    if ey.dot(w) < 0:   # (the ball's picture upright: ex turned so that ey = n x ex points up the eye)
        ex = -ex
        ey = n.cross(ex)
    return c0, ex, ey, n


def eye_material():
    img_arr = ET.eye_texture(LOOK, int(job.get("seed", 1)), 1024, 512)
    h, w, _ = img_arr.shape
    img = bpy.data.images.new("creature_eye", w, h, alpha=False)
    img.pixels.foreach_set(np.concatenate([img_arr[::-1], np.ones((h, w, 1))], axis=2).astype(np.float32).ravel())
    img.pack()
    m = bpy.data.materials.new("creature_eye"); m.use_nodes = True
    b = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    t = m.node_tree.nodes.new("ShaderNodeTexImage"); t.image = img
    m.node_tree.links.new(t.outputs["Color"], b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = 0.12
    for k in ("Specular IOR Level", "Specular"):
        if k in b.inputs:
            b.inputs[k].default_value = 0.35
            break
    glow = float(LOOK.get("glow", 0.0))
    if glow > 0:   # it shines by itself: the picture as its light (glTF emissive + its strength)
        key = "Emission Color" if "Emission Color" in b.inputs else "Emission"
        m.node_tree.links.new(t.outputs["Color"], b.inputs[key])
        if "Emission Strength" in b.inputs:
            b.inputs["Emission Strength"].default_value = 3.0 * glow
    return m


def ball_mesh(name, r, bulge=True, seg=48):
    """a UV sphere, its pole along -Y (eye_tex.py's picture: row = the angle from the gaze), the cornea bulging"""
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=seg, v_segments=seg // 2, radius=r)
    bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(math.radians(90), 3, "X"))
    uv = bm.loops.layers.uv.verify()
    for f in bm.faces:
        for l in f.loops:
            v = l.vert.co.normalized()
            th = math.acos(max(-1, min(1, -v.y)))
            ph = math.atan2(v.z, v.x) % (2 * math.pi)
            l[uv].uv = (ph / (2 * math.pi), 1 - th / math.pi)
    for v in bm.verts if bulge else ():
        th = math.acos(max(-1, min(1, -v.co.normalized().y)))
        if th < math.radians(38):
            v.co += Vector((0, -1, 0)) * r * 0.08 * math.cos(th / math.radians(38) * math.pi / 2) ** 2
    for f in bm.faces:
        us = [l[uv].uv.x for l in f.loops]
        if max(us) - min(us) > 0.5:
            for l in f.loops:
                if l[uv].uv.x < 0.5:
                    l[uv].uv.x += 1.0
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me); bm.free()
    for p in me.polygons:
        p.use_smooth = True
    return me


def lead_bone(o, idx):
    """the bone the eye goes with: of the head and the bones below it (not the jaw), the one leading these vertices'
    skin (their weights summed), else the head itself. Never a bone outside the head: the test nurgl's skin round its
    eyes was weighted more to the shoulders than to the head, and an eye on a shoulder bone left the face when moved"""
    head = arm.data.bones.get(job.get("head_bone") or "") or next((b for b in arm.data.bones if b.name.lower().endswith("head")), None)
    if head is None:
        return None
    ok = {head.name} | {b.name for b in head.children_recursive if "jaw" not in b.name.lower()}
    tot = {}
    for i in idx:
        for g in o.data.vertices[i].groups:
            nm = o.vertex_groups[g.group].name
            if nm in ok:
                tot[nm] = tot.get(nm, 0.0) + g.weight
    return max(tot, key=tot.get) if tot else head.name


def attach(o, bone):
    """o weighted whole to a bone - or to a blend of bones ({name: weight}: a magic eye moves as the skin round its
    opening does)"""
    for nm, w in ({bone: 1.0} if isinstance(bone, str) else bone).items():
        g = o.vertex_groups.new(name=nm)
        g.add(list(range(len(o.data.vertices))), float(w), "REPLACE")
    md = o.modifiers.new("Armature", "ARMATURE"); md.object = arm
    o.parent = arm; o.matrix_parent_inverse = arm.matrix_world.inverted()


_px = {}


def base_pixels(mat):
    """(pixels HxWx3 as stored - sRGB, w, h) of the picture behind a material's base colour, or None"""
    if mat is None or not mat.use_nodes:
        return None
    if mat.name not in _px:
        _px[mat.name] = None
        bsdf = next((nd for nd in mat.node_tree.nodes if nd.type == "BSDF_PRINCIPLED"), None)
        stack = [l.from_node for l in bsdf.inputs["Base Color"].links] if bsdf else []
        while stack:
            nd = stack.pop()
            if nd.type == "TEX_IMAGE" and nd.image and nd.image.size[0]:
                w, h = nd.image.size
                a = np.empty(w * h * 4, dtype=np.float32)
                nd.image.pixels.foreach_get(a)
                _px[mat.name] = (a.reshape(h, w, 4)[..., :3], w, h)
                break
            stack += [l.from_node for i in nd.inputs for l in i.links]
    return _px[mat.name]


def rim_colour(o, tris, lts, hits):
    """the socket's colour: the skin's along the opening's edge (its picture at the edge's UVs, the median), a little
    darker - a dark socket showed as a hole in the corners the ball does not fill (the user's nurgl). Linear."""
    from mathutils.geometry import barycentric_transform
    uvl = o.data.uv_layers.active
    cols = []
    for k, p in hits:
        lt = lts[k]
        px = base_pixels(o.data.materials[lt.material_index] if lt.material_index < len(o.data.materials) else None)
        if px is None or uvl is None:
            continue
        a, b, c = tris[k]
        bc = barycentric_transform(p, a, b, c, Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1)))
        uv = sum((uvl.data[li].uv * max(0.0, w) for w, li in zip(bc, lt.loops)), Vector((0, 0)))
        arr, w_, h_ = px
        cols.append(arr[int(min(h_ - 1, (uv.y % 1) * h_)), int(min(w_ - 1, (uv.x % 1) * w_))])
    if not cols:
        return (0.06, 0.03, 0.025)
    med = np.median(np.array(cols), axis=0) * 0.7
    return tuple(float(((v + 0.055) / 1.055) ** 2.4 if v > 0.04045 else v / 12.92) for v in med)


def socket_material(col):
    m = bpy.data.materials.new("eye_socket"); m.use_nodes = True
    b = next(nd for nd in m.node_tree.nodes if nd.type == "BSDF_PRINCIPLED")
    b.inputs["Base Color"].default_value = (*col, 1); b.inputs["Roughness"].default_value = 0.85
    m.diffuse_color = (*col, 1)   # (the preview's Workbench draws this one, not the nodes)
    return m


def lids(side, c, r, n, ex, ey, rim, width, bone, col_dark):
    """The eyelids: an upper and a lower shell over the ball (parts of spheres 1.13 and 1.10 of it: the cornea bulges past the ball), the skin's colour at
    the opening's edge with a darker rim, behind the skin at rest - seen only through the opening as they close. A key
    eyeBlinkLeft / eyeBlinkRight turns the upper one down about the eye's across line to a quarter up from the lower
    edge, the lower one up to it (the upper, the bigger, over it). On the head bone with the ball; the game drives the
    key (the creature viewer in Godot blinks now and then)."""
    el = lambda p: math.atan2((p - c).dot(ey), (p - c).dot(n))  # noqa: E731  (up from the gaze, about ex)
    mid = [p for p in rim if abs((p - c).dot(ex)) < 0.3 * width] or rim
    e_up, e_lo = max(el(p) for p in mid), min(el(p) for p in mid)
    meet = e_lo + 0.25 * (e_up - e_lo)
    skin = tuple(min(1.0, v / 0.7) for v in col_dark)   # (the edge's own skin: the socket's was darkened)
    name = {"L": "Left", "R": "Right"}[side]
    NA, NE = 25, 9
    bm = bmesh.new()
    rows = {}
    for sh, R, e0, e1 in (("up", 1.13 * r, e_up, e_up + math.radians(105)), ("lo", 1.10 * r, e_lo, e_lo - math.radians(95))):   # (over the cornea: it bulges 8 % past the ball)
        grid = []
        for i in range(NA):
            az = math.radians(-80 + 160 * i / (NA - 1))
            col = []
            for j in range(NE):
                e = e0 + (e1 - e0) * (j / (NE - 1)) ** 1.3
                d = (n * math.cos(e) + ey * math.sin(e)) * math.cos(az) + ex * math.sin(az)
                col.append(bm.verts.new(c + d * R))
            grid.append(col)
        for i in range(NA - 1):
            for j in range(NE - 1):
                f = bm.faces.new((grid[i][j], grid[i + 1][j], grid[i + 1][j + 1], grid[i][j + 1]))
                f.material_index = 1 if j == 0 else 0
                f.smooth = True
        rows[sh] = grid
    bm.normal_update()
    for f in bm.faces:   # (outward)
        if f.normal.dot(f.calc_center_median() - c) < 0:
            f.normal_flip()
    bm.verts.index_update()
    idx = {sh: [v.index for col in g for v in col] for sh, g in rows.items()}
    me = bpy.data.meshes.new(f"EyeLid_{side}")
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(me.name, me)
    scene.collection.objects.link(ob)
    for nm, k in (("eyelid_skin", 1.0), ("eyelid_rim", 0.45)):
        m = bpy.data.materials.new(f"{nm}_{side}")
        m.use_nodes = True
        bs = next(x for x in m.node_tree.nodes if x.type == "BSDF_PRINCIPLED")
        bs.inputs["Base Color"].default_value = (*(v * k for v in skin), 1.0)
        bs.inputs["Roughness"].default_value = 0.65
        m.diffuse_color = (*(v * k for v in skin), 1.0)
        me.materials.append(m)
    attach(ob, bone)
    ob.shape_key_add(name="Basis")
    kb = ob.shape_key_add(name=f"eyeBlink{name}", from_mix=False)
    for sh, turn in (("up", -(e_up - meet)), ("lo", (meet + 0.04 * (e_up - e_lo)) - e_lo)):
        R = Matrix.Rotation(-turn, 3, ex)   # (ey = n x ex: a turn about -ex raises the elevation, n toward ey)
        for i in idx[sh]:
            kb.data[i].co = c + R @ (me.vertices[i].co - c)
    kb.value = 0.0


# ---------------------------------------------------------------- magic eyes
def srgb_lin(c):
    return [((v + 0.055) / 1.055) ** 2.4 if v > 0.04045 else v / 12.92 for v in c]


def magic_place(tris, centre0, n, ex, ey, width, height, d_lids, d_back):
    """A sphere in an empty socket: its front "depth" opening widths behind the rim's plane, radius 0.3 of the opening
    times "size" - never through the socket's back (the middle's ray) nor its walls (rays from the centre to 48 points
    spread evenly round it: 24 across and slanted back left 2 % of a skull's core in the wall): it moves forward off the
    back, then shrinks to fit. -> (centre, r)"""
    r = 0.30 * max(width, height) * size
    cd = d_lids - float(MAGIC["depth"]) * width - r   # (the centre's depth along the gaze, from the outline's middle)
    pts = [p for tr in tris for p in tr]
    big = BVHTree.FromPolygons(pts, [(3 * j, 3 * j + 1, 3 * j + 2) for j in range(len(tris))])
    if d_back is not None and d_back < d_lids:   # (the back wall: the sphere's back a hair in front of it)
        cd = max(cd, d_back + 1.04 * r)
        if cd + r > d_lids:   # (a shallow socket: smaller, sitting on its back)
            r = max(0.08 * width, (d_lids - d_back) / 2.08)
            cd = d_back + 1.04 * r
    dirs = fib_dirs(ex, ey, n)   # (a Fibonacci sphere: 48 even directions)
    for _ in range(4):   # the walls: shrink to the nearest one (its centre kept)
        c = centre0 + n * cd
        near = 1e9
        for d in dirs:
            h = big.ray_cast(c, d, 4 * r)
            if h[0] is not None:
                near = min(near, h[3])
        if near >= 1.06 * r:
            break
        r = max(0.06 * width, near / 1.08)
    return centre0 + n * cd, r


def fib_dirs(ex, ey, n, k=48):
    """k directions spread evenly round a point (a Fibonacci sphere) in the eye's frame"""
    out = []
    for i in range(k):
        z = 1 - 2 * (i + 0.5) / k
        a = i * math.pi * (3 - math.sqrt(5))
        q = math.sqrt(1 - z * z)
        out.append(ex * (q * math.cos(a)) + ey * (q * math.sin(a)) + n * z)
    return out


def cut_bvh(face, c=None, reach=None):
    """the cut skin, whole: what a sphere behind a cut must stay inside (all of it - a helmet's big flat triangles have
    their corners far from the eye: picked by their corners near it, the plate in front was missed and the core and
    halo stood out through the metal)"""
    face.data.calc_loop_triangles()
    mw = face.matrix_world
    return BVHTree.FromPolygons([mw @ v.co for v in face.data.vertices], [tuple(lt.vertices) for lt in face.data.loop_triangles])


def room_behind_cut(bvh, c, r, ex, ey, n):
    """BEHIND A CUT (a painted eye, a helmet's visor): the nearest skin from the sphere's centre - rays in 48 directions
    through what is left after the cut (out through the opening they meet nothing). The core is kept inside it and the
    halo's shells cut down to it: a helmet's plate a hair in front of a sphere 1.75 r wide let the outer shell out over
    the metal - a green blob on the helmet round the slit (the user's skeleton_knight). -> (core r, (inner k, outer k))"""
    near = 1e9
    for d in fib_dirs(ex, ey, n):
        h = bvh.ray_cast(c, d, 4 * r)
        if h[0] is not None:
            near = min(near, h[3])
    rc = min(r, near / 1.04)
    return rc, (min(1.35, 0.97 * near / rc), min(1.75, 0.97 * near / rc))


def magic_texture(col, pupil, pupil_size, w=256, h=128):
    """the core's light (equirect as eye_tex.py's: row = the angle from the gaze, column = the azimuth, 0 = across,
    a quarter turn = up): the colour, whiter toward the front's middle (a hot heart), a dark slit / round pupil"""
    th = ((np.arange(h)[:, None] + 0.5) / h * math.pi) * np.ones((1, w))
    ph = ((np.arange(w)[None, :] + 0.5) / w * 2 * math.pi) * np.ones((h, 1))
    c = np.array(col, dtype=np.float64)
    hot = np.clip(1 - th / (math.pi * 0.42), 0, 1) ** 2 * 0.55
    img = c[None, None, :] * (1 - hot[..., None]) + hot[..., None]
    img *= (0.55 + 0.45 * np.clip(1 - th / math.pi, 0, 1))[..., None]   # (dimmer to the back: it is never seen lit)
    x, y = np.sin(th) * np.cos(ph), np.sin(th) * np.sin(ph)
    front = th < math.pi / 2
    k = float(pupil_size)
    if pupil == "slit":
        m = front & (np.abs(x) < 0.16 * k * np.clip(1 - (y / (0.85 * max(k, 0.2) + 0.15)) ** 2, 0, 1))
    elif pupil == "round":
        m = front & (np.hypot(x, y) < 0.38 * k)
    else:
        m = np.zeros_like(front)
    img[m] = c * 0.03
    return np.clip(img, 0, 1)


_magic_mats = {}


def magic_tag():
    """the settings in a material's name (godot/sf3d_magic_eyes.gd reads them back): sRGB colour hex, the rest x100"""
    c = "".join(f"{max(0, min(255, round(float(v) * 255))):02x}" for v in MAGIC["color"])
    pc = lambda k: int(round(float(MAGIC[k]) * 100))  # noqa: E731
    return (f"c{c}_p{pc('pulse')}_s{pc('pulse_speed')}_f{pc('flicker')}_h{pc('halo')}_l{1 if MAGIC['light'] else 0}"
            f"_e{pc('light_energy')}_r{pc('light_range')}_k{1 if MAGIC.get('_cut') else 0}")


def magic_materials():
    """the core's (emissive picture x strength, a dark base) and the halo's two shells (see-through emissive)"""
    if _magic_mats:
        return _magic_mats
    col = [float(v) for v in MAGIC["color"]]
    arr = magic_texture(col, MAGIC["pupil"], MAGIC["pupil_size"])
    h, w, _ = arr.shape
    img = bpy.data.images.new("magic_eye", w, h, alpha=False)
    img.pixels.foreach_set(np.concatenate([arr[::-1], np.ones((h, w, 1))], axis=2).astype(np.float32).ravel())
    img.pack()
    lin = srgb_lin(col)
    m = bpy.data.materials.new("magic_eye_core__" + magic_tag()); m.use_nodes = True
    b = next(nd for nd in m.node_tree.nodes if nd.type == "BSDF_PRINCIPLED")
    t = m.node_tree.nodes.new("ShaderNodeTexImage"); t.image = img
    b.inputs["Base Color"].default_value = (*[v * 0.08 for v in lin], 1)
    b.inputs["Roughness"].default_value = 0.35
    key = "Emission Color" if "Emission Color" in b.inputs else "Emission"
    m.node_tree.links.new(t.outputs["Color"], b.inputs[key])
    b.inputs["Emission Strength"].default_value = float(MAGIC["strength"])
    m.diffuse_color = (*lin, 1)
    _magic_mats["core"] = m
    for nm, a in (("magic_eye_halo", 0.22), ("magic_eye_halo_outer", 0.09)):
        hm = bpy.data.materials.new(nm); hm.use_nodes = True
        hb = next(nd for nd in hm.node_tree.nodes if nd.type == "BSDF_PRINCIPLED")
        hb.inputs["Base Color"].default_value = (0, 0, 0, 1)
        hb.inputs["Alpha"].default_value = a * float(MAGIC["halo"])
        hb.inputs[key].default_value = (*lin, 1)
        hb.inputs["Emission Strength"].default_value = max(1.0, 0.5 * float(MAGIC["strength"]))
        hb.inputs["Roughness"].default_value = 1.0
        for attr, val in (("surface_render_method", "BLENDED"), ("blend_method", "BLEND"), ("use_backface_culling", True)):
            try:
                setattr(hm, attr, val)
            except (AttributeError, TypeError):
                pass
        hm.diffuse_color = (*lin, a)
        _magic_mats[nm] = hm
    return _magic_mats


def ring_weights(o, idx):
    """the skin round an opening's own blend of bones (its vertices' weights summed, the 4 biggest, to 1): a magic eye,
    its halo and cup weighted so go with the edge of their opening in every pose - weighted 100 % to the head, the eyes
    of the user's skeleton_knight rode up out of the helmet's slits in a clip (the helmet's metal there is part neck)"""
    bones = {b.name for b in arm.data.bones}
    tot = {}
    for i in idx:
        for g in o.data.vertices[i].groups:
            nm = o.vertex_groups[g.group].name
            if nm in bones and g.weight > 0:
                tot[nm] = tot.get(nm, 0.0) + g.weight
    top = sorted(tot.items(), key=lambda kv: -kv[1])[:4]
    s_ = sum(w for _, w in top)
    return {nm: w / s_ for nm, w in top} if s_ > 0 else None


def magic_eye(side, centre, r, n, ex, ey, bone, halo_k=(1.35, 1.75)):
    """MagicEye_<side> (the core, UV mapped with its pole along the gaze) and MagicHalo_<side> (two shells, 1.35 and
    1.75 of it - or as given: behind a cut they are cut down to the room there, a shell hardly bigger than the core
    left out), on the eye's bone; the core carries the settings in its extras"""
    mats = magic_materials()
    rot = Matrix((ex, -n, ey)).transposed()
    me = ball_mesh(f"MagicEye_{side}", r, bulge=False, seg=32)
    me.transform(Matrix.Translation(centre) @ rot.to_4x4())
    me.materials.append(mats["core"])
    ob = bpy.data.objects.new(me.name, me); scene.collection.objects.link(ob)
    attach(ob, bone)
    ob["sf3d_magic"] = json.dumps({**{k: MAGIC[k] for k in ("color", "strength", "halo", "pupil", "pulse_speed", "pulse",
                                                             "flicker", "light", "light_energy", "light_range")},
                                   "cut": bool(MAGIC.get("_cut")),
                                   "side": side, "bone": bone if isinstance(bone, str) else max(bone, key=bone.get), "radius": r})
    shells = [(k, mi) for mi, k in enumerate(halo_k) if k >= 1.06]
    if float(MAGIC["halo"]) > 0 and shells:
        bm = bmesh.new()
        for k, mi in shells:
            res = bmesh.ops.create_icosphere(bm, subdivisions=3, radius=r * k)
            for f in {f for v in res["verts"] for f in v.link_faces}:
                f.material_index = mi
                f.smooth = True
        hm = bpy.data.meshes.new(f"MagicHalo_{side}")
        bm.to_mesh(hm); bm.free()
        hm.transform(Matrix.Translation(centre) @ rot.to_4x4())
        hm.materials.append(mats["magic_eye_halo"]); hm.materials.append(mats["magic_eye_halo_outer"])
        ho = bpy.data.objects.new(hm.name, hm); scene.collection.objects.link(ho)
        attach(ho, bone)



def cup(name, rim, n, width, d_front, dn, centre_of, R1, back, col, bone, inside=None, rmin=0.0):
    """a dark cup from an opening's edge (just behind the skin) back round what sits in it to the back: for each edge
    point down the cut's wall first (along the gaze, from the skin back to the cut's depth: a skin seen at a slant or
    under a brow showed a gap between its cut edge and the cup - the user's nurgl), then round its centre (centre_of(p):
    the ball's, or for a visor's slit the nearest point of the line between its two spheres - a capsule) to the pole
    behind `back`"""
    sm = bpy.data.meshes.new(name)
    sock = bpy.data.objects.new(sm.name, sm); scene.collection.objects.link(sock)
    bm = bmesh.new()
    mer = []
    bottom = d_front - 0.6 * width   # (the cut's depth)
    for p in rim[::max(1, len(rim) // 40)]:
        centre = centre_of(p)
        top = p - n * (0.01 * width)
        q = p + n * min(0.0, bottom - dn(p))
        d = q - centre
        lat = d - n * d.dot(n)
        if lat.length < 1e-9:
            continue
        ax = lat.normalized()
        th0 = math.atan2(lat.length, d.dot(n))
        rho0 = max(d.length, R1 * 0.98)
        cl = [bm.verts.new(top)]
        for k in range(9):
            t = k / 8
            th = th0 + (math.pi * 0.92 - th0) * t
            rho = rho0 + (R1 - rho0) * min(1.0, t * 2.5)
            dv = n * math.cos(th) + ax * math.sin(th)
            if inside is not None and k > 0:   # (behind a cut: never out through the skin - a helmet's side curving
                # back let the far eye's cup show past its edge; never into the core either)
                h = inside.ray_cast(centre, dv, rho * 1.3)
                if h[0] is not None and h[3] * 0.95 < rho:
                    rho = max(rmin, h[3] * 0.95)
            cl.append(bm.verts.new(centre + dv * rho))
        mer.append(cl)
    pole = bm.verts.new(back - n * R1)
    for i in range(len(mer)):
        a_, b_ = mer[i], mer[(i + 1) % len(mer)]
        for k in range(len(a_) - 1):
            bm.faces.new((a_[k], b_[k], b_[k + 1], a_[k + 1]))
        bm.faces.new((a_[-1], b_[-1], pole))
    bm.normal_update()
    for f in bm.faces:   # seen from inside: toward what sits in it
        if f.normal.dot(centre_of(f.calc_center_median()) - f.calc_center_median()) < 0:
            f.normal_flip()
    bm.to_mesh(sm); bm.free()
    for pl in sm.polygons:
        pl.use_smooth = True
    sm.materials.append(socket_material(col))
    attach(sock, bone)
    return sock


def slit_eyes(face, bvh, centre0, n, ex, ey, width, height, dn, bone, rim, d_front, col):
    """SLIT: a visor's one opening for both eyes. The spheres at 27 % of its width each side of its middle (on the line
    across it), radius 0.14 of its width x "size" (wider than a narrow slit: only a glowing strip shows, and turned away
    the slit's edge hides it), their fronts just behind the surface there ("depth" pushes them back), and one dark cup
    along the opening round the line between them. -> [(centre, r), (centre, r)] (L = +X, R = -X)"""
    r = 0.14 * width * size
    out = []
    far = 3 * max(width, height)
    skin_in = cut_bvh(face)
    for side, k in (("L", 1), ("R", -1)):
        a0 = centre0 + ex * (k * 0.27 * width)
        if (ex * k).x < 0:   # (L on the model's left: +X)
            a0 = centre0 - ex * (k * 0.27 * width)
        h = bvh.ray_cast(a0 + n * far, -n, 2 * far)
        d_here = dn(h[0]) if h[0] is not None and abs(dn(h[0]) - d_front) < width else max(d_front, 0.0)
        # (the hit may be the cut-away surface's own depth or a bar between the eyes: never in front of the rim)
        d_here = min(d_here, max(dn(p) for p in rim))
        c = a0 + n * (d_here - dn(a0) - r * 0.85 - float(MAGIC["depth"]) * r)
        rc, hk = room_behind_cut(skin_in, c, r, ex, ey, n)
        magic_eye(side, c, rc, n, ex, ey, bone, hk)
        report.setdefault("halo", {})[side] = [round(rc, 5), [round(k, 3) for k in hk]]
        out.append((c, r))
    A, B = out[0][0], out[1][0]

    def on_line(p):   # (the nearest point of the line between the spheres: the capsule's axis)
        ab = B - A
        t = max(0.0, min(1.0, (p - A).dot(ab) / max(ab.length_squared, 1e-12)))
        return A + ab * t
    cup("EyeSocket_S", rim, n, width, d_front, dn, on_line, r * 1.15, (A + B) / 2, col, bone, skin_in, r * 1.02)
    return out


mat_eye = eye_material() if not MAGIC else None
size, depth = float(job.get("size", 1.0)), float(job.get("depth", 0.0))
balls = []
for side, marks in job["eyes"].items():
    pts = [bl(p) for p in marks]
    slit = side == "S" and MAGIC is not None   # (one opening for both eyes: a visor's slit)
    c0 = sum(pts, Vector()) / len(pts)
    span = (max((a - b).length for a in pts for b in pts) if slit else
            max((pts[2] - pts[0]).length, (pts[1] - pts[3]).length, 1e-4))
    # the skin round the eye only: its triangles within reach, on the mesh that has most of them (Blender's «face»)
    best = None
    for o in meshes:
        o.data.calc_loop_triangles()
        wv = [o.matrix_world @ v.co for v in o.data.vertices]
        loc = [(tuple(wv[i] for i in lt.vertices), lt) for lt in o.data.loop_triangles]
        loc = [(tr, lt) for tr, lt in loc if ((tr[0] + tr[1] + tr[2]) / 3 - c0).length < 2.5 * span]
        if loc and (best is None or len(loc) > len(best[1])):
            best = (o, [tr for tr, _ in loc], [lt for _, lt in loc])
    if best is None:
        print(f"EYES_FAIL {side}: no skin near the eye", flush=True)
        sys.exit(1)
    face, tris, lts = best
    c0, ex, ey, n = frame(pts, tris, span, slit)
    q2 = lambda p: ((p - c0).dot(ex), (p - c0).dot(ey))  # noqa: E731
    dn = lambda p: (p - c0).dot(n)  # noqa: E731
    curve = catmull(pts, 12)
    poly = [q2(p) for p in curve]
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    width, height = (max(xs) - min(xs)) or span, (max(ys) - min(ys)) or span
    mid2 = (sum(xs) / len(xs), sum(ys) / len(ys))
    centre0 = c0 + ex * mid2[0] + ey * mid2[1]
    # the skin along the gaze (the near triangles only): in front of the eye's middle and on its outline
    fw = face.matrix_world
    # (the rays' skin: within 1.3 of the span - the edge lies within ~0.6 of it; the viewer the same)
    near_k = [k for k, tr in enumerate(tris) if ((tr[0] + tr[1] + tr[2]) / 3 - c0).length < 1.3 * span]
    fw_pts = [p for k in near_k for p in tris[k]]
    bvh = BVHTree.FromPolygons(fw_pts, [(3 * j, 3 * j + 1, 3 * j + 2) for j in range(len(near_k))])
    far = 3 * max(width, height)
    hit = bvh.ray_cast(centre0 + n * far, -n, 2 * far)
    d_front = dn(hit[0]) if hit[0] is not None else 0.0
    d_front_raw = d_front if hit[0] is not None else None   # (a skull's empty socket: deep, or nothing at all)
    if abs(d_front) > span:
        d_front = 0.0
    rim, rim_hits = [], []
    for p in curve:
        h = bvh.ray_cast(p + n * far, -n, 2 * far)
        if h[0] is not None and abs(dn(h[0]) - d_front) < max(width, height):
            rim.append(h[0])
            rim_hits.append((near_k[h[2]], h[0]))
    sock_col = rim_colour(face, tris, lts, rim_hits)   # (before the cut: its UVs as they are)
    if MAGIC and len(rim) < len(curve) * 0.6:   # (a socket's rim seen edge on: the outline itself lies on the bone)
        rim = list(curve)
    if len(rim) < len(curve) * 0.6:
        print(f"EYES_FAIL {side}: outline off the skin ({len(rim)}/{len(curve)})", flush=True)
        sys.exit(1)
    d_lids = sum(dn(p) for p in rim) / len(rim)
    # a magic eye: an empty socket (the middle's ray deep behind the rim, or through) is not cut
    empty = d_front_raw is None or d_front_raw < d_lids - 0.25 * width
    do_cut = not MAGIC or MAGIC["cut"] == "yes" or (MAGIC["cut"] == "auto" and not empty) or (slit and MAGIC["cut"] != "no")
    kill = []
    # the cut: edges crossing the outline split there, the faces inside it near its plane deleted
    ins = lambda p: inside(poly, *q2(p))  # noqa: E731
    reach = 2 * max(width, height)   # (and near the eye: the head's far side, an arm, never cut)
    near_plane = lambda p: d_front - 0.6 * width < dn(p) < d_front + 1.0 * width and (p - centre0).length < reach  # noqa: E731
    bm = bmesh.new(); bm.from_mesh(face.data)
    cuts = set()
    for e in list(bm.edges) if do_cut else ():
        a_, b_ = fw @ e.verts[0].co, fw @ e.verts[1].co
        if ins(a_) == ins(b_) or not (near_plane(a_) or near_plane(b_)):
            continue
        lo, hi = 0.0, 1.0
        for _ in range(16):
            m_ = (lo + hi) / 2
            if ins(a_.lerp(b_, m_)) == ins(a_):
                lo = m_
            else:
                hi = m_
        _, nv = bmesh.utils.edge_split(e, e.verts[0], (lo + hi) / 2)
        cuts.add(nv)
    for f in list(bm.faces):
        cv = [v for v in f.verts if v in cuts]
        if len(cv) == 2 and not any(cv[1] in e.verts for e in cv[0].link_edges):
            try:
                bmesh.ops.connect_verts(bm, verts=cv)
            except Exception:  # noqa: BLE001
                pass
    kill = [f for f in bm.faces if near_plane(fw @ f.calc_center_median()) and ins(fw @ f.calc_center_median())] if do_cut else []
    bmesh.ops.delete(bm, geom=kill, context="FACES")
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    bm.to_mesh(face.data); bm.free()
    # the bone round the eye: the skin's within the opening's width of its edge
    fw_now = [fw @ v.co for v in face.data.vertices]
    ring = [i for i, p in enumerate(fw_now) if abs(dn(p) - d_lids) < width and
            min((p - q).length for q in rim[::4]) < 0.5 * width]
    bone = lead_bone(face, ring) or job.get("head_bone") or "head"
    lead = bone
    if MAGIC:   # (a magic eye, its halo and cup weighted as the skin round the opening: they go with its edge)
        bone = ring_weights(face, ring) or bone
    if MAGIC:   # (the material's name says whether the eyes sit behind a cut: the game puts the light out in front)
        MAGIC["_cut"] = bool(do_cut) or slit
    if slit:   # SLIT: two spheres behind the one opening and a dark cup along it (no lids: a visor does not blink)
        cen = slit_eyes(face, bvh, centre0, n, ex, ey, width, height, dn, bone, rim, d_front, sock_col)
        report["eyes"]["S"] = {"opening": [round(width, 5), round(height, 5)], "deleted_faces": len(kill), "bone": lead,
                               "mesh": face.name, "magic": "slit", "radius": round(cen[0][1], 5),
                               "gaze": [round(n.x, 3), round(n.z, 3), round(-n.y, 3)]}
        balls += [("L", cen[0][0], cen[0][1], n), ("R", cen[1][0], cen[1][1], n)]
        continue
    if MAGIC and not do_cut:   # the sphere in the empty socket: no cup, no lids
        centre, r = magic_place(tris, centre0, n, ex, ey, width, height, d_lids, d_front_raw)
        magic_eye(side, centre, r, n, ex, ey, bone)
        balls.append((side, centre, r, n))
        report["eyes"][side] = {"radius": round(r, 5), "opening": [round(width, 5), round(height, 5)], "deleted_faces": 0,
                                "bone": lead, "mesh": face.name, "magic": "socket", "empty": bool(empty),
                                "gaze": [round(n.x, 3), round(n.z, 3), round(-n.y, 3)]}
        continue
    # the ball: its front just behind the lids' middle (or the painted eye, whichever is further out)
    r = 0.42 * max(width, height) * size
    gap = 0.02 * width + depth * width
    centre = centre0 + n * (max(d_front, d_lids) - gap - r)
    if MAGIC:   # a painted eye cut: the glowing sphere in the cup, a little smaller than an eyeball (its halo round it)
        r *= 0.85
        centre = centre0 + n * (max(d_front, d_lids) - gap - r - float(MAGIC["depth"]) * 0.3 * width)
        skin_in = cut_bvh(face)   # (not «inside»: the outline's own test is called so)
        rc, hk = room_behind_cut(skin_in, centre, r, ex, ey, n)
        magic_eye(side, centre, rc, n, ex, ey, bone, hk)
        report.setdefault("halo", {})[side] = [round(rc, 5), [round(k, 3) for k in hk]]
        r /= 0.85
    else:
        me = ball_mesh(f"Eye_{side}", r)
        ball = bpy.data.objects.new(me.name, me); scene.collection.objects.link(ball)
        rot = Matrix((ex, -n, ey)).transposed()   # local X -> ex, -Y (the pole) -> n, Z -> ey
        me.transform(Matrix.Translation(centre) @ rot.to_4x4())
        me.materials.append(mat_eye)
        attach(ball, bone)
    # the socket: a dark cup from the opening's edge (just behind the skin) back round the ball to its back pole
    cup(f"EyeSocket_{side}", rim, n, width, d_front, dn, lambda p, c=centre: c, r * 1.12, centre, sock_col, bone,
        **({"inside": skin_in, "rmin": rc * 1.02} if MAGIC else {}))
    if job.get("lids", True) and (not MAGIC or MAGIC.get("lids")):   # (a magic eye blinks only when asked: a visor does not)
        lids(side, centre, r, n, ex, ey, rim, width, bone, sock_col)
    balls.append((side, centre, r, n))
    report["eyes"][side] = {"radius": round(r, 5), "opening": [round(width, 5), round(height, 5)],   # (the model's units)
                            "deleted_faces": len(kill), "bone": lead, "mesh": face.name, "socket": [round(v, 3) for v in sock_col],
                            "gaze": [round(n.x, 3), round(n.z, 3), round(-n.y, 3)]}   # (glTF)
    if MAGIC:
        report["eyes"][side]["magic"] = "cut"
    if isinstance(bone, dict):
        report["eyes"][side]["weights"] = {k: round(v, 3) for k, v in bone.items()}
arm.data.pose_position = "POSE"
bpy.ops.object.select_all(action="DESELECT")
for o in scene.objects:
    o.select_set(o.type in ("ARMATURE", "MESH"))
bpy.context.view_layer.objects.active = arm
bpy.ops.export_scene.gltf(filepath=job["out"], export_format="GLB", use_selection=True, export_skins=True,
                          export_animations=False, export_morph=True, export_extras=True)

if job.get("preview") and balls:   # the head from the front and from the first eye's gaze
    sc = scene
    try:
        sc.render.engine = "BLENDER_WORKBENCH"
        sc.display.shading.light = "STUDIO"; sc.display.shading.color_type = "TEXTURE"
    except (TypeError, AttributeError):
        pass
    sc.render.resolution_x, sc.render.resolution_y = 520, 400
    sc.render.film_transparent = False
    sc.world = bpy.data.worlds.new("bg"); sc.world.color = (0.8, 0.8, 0.78)
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam")); sc.collection.objects.link(cam); sc.camera = cam
    mid = sum((b[1] for b in balls), Vector()) / len(balls)
    span = max(max((balls[0][1] - b[1]).length for b in balls), balls[0][2] * 6) * 2.2
    cam.data.type = "ORTHO"; cam.data.ortho_scale = span; cam.data.clip_start = 0.001; cam.data.clip_end = 100
    shots = []
    for nm, d in (("front", Vector((0, -1, 0))), ("eye", balls[0][3])):
        cam.location = mid + d * span * 4 if nm == "front" else balls[0][1] + d * span * 4
        cam.rotation_euler = (-d).to_track_quat("-Z", "Z").to_euler()
        sc.render.filepath = job["preview"].replace(".png", f"_{nm}.png")
        bpy.ops.render.render(write_still=True)
        shots.append(sc.render.filepath)
    report["previews"] = shots
print("EYES_OK " + json.dumps(report), flush=True)
