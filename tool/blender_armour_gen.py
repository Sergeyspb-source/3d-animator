"""Runs INSIDE Blender (background): a piece of armour made in the «Equipment: procedural» editor
(armour_gen_editor.html) finished for the game.

    blender -b -P blender_armour_gen.py -- job.json

job.json: {"character": rigged.glb, "out": piece.glb, "preview": png prefix, "work": folder, "item": name,
           "names": {naming: {joint: bone}}, "piece": the editor's piece, "sides": ["L", "R"] (a limb's; else none),
           "mesh": mesh.json, "wear": 0..1, "tex": texture size, "seed"}
mesh.json (the editor's, glTF axes, base64 little-endian arrays): {"v": float32 xyz, "uv": float32 the pattern's
           texture coordinates per vertex, "n": uint8 face sizes, "f": uint32 vertex indices, "m": uint8 material slots
           (0 the surface, 1 leather: straps, backing, lacing, 2 rivets and buckles, 3 mail, 4 quilting, 5 the rims' trim), "bi": uint16
           x4 bones per vertex (indices into "bones", three.js's names), "bw": float32 x4 their weights, "mats": the
           slots' specs (node_mat), "patterns": {"mail", "quilt": png} (red: height, green: light), "pattern_unit":
           a pattern tile's size, "radius": the limb radius the noise is scaled by, "paint": the editor's paint layers
           {"layers": [{t: brush | erase | part | all | decal, pts [[x, y, z, nx, ny, nz]] (a stroke's), r, s, sh, asp,
           ang (its brush), a (opacity), look (image: the picture's own colours), look_c (sRGB hex), look_r, look_m; a
           decal's img (a PNG), p, n, flip}], "faces": [base64 uint8 per face: a fill's faces]}}

The shape and the weights are the editor's: the piece is built there out of the skin, live, so what is seen (also in
its poses) is what is made. Here the three materials are procedural shaders baked into textures (colour, roughness,
normal) so the game gets plain PBR, and the piece is exported with the character's skeleton, like a piece put on in
the «Armour» mode, with renders of it on the character.
"""
import base64
import json
import math
import re
import sys
from array import array
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector
sys.path.insert(0, str(Path(__file__).resolve().parent))   # Blender does not put the script's folder on the path
from i18n import t as _t
import blender_lookmat as LOOKMAT

job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))


def fail(msg):
    print("ARMOUR_GEN_FAIL " + msg, flush=True)
    sys.exit(1)


PARTS = ("Eye_", "EyeSocket", "Teeth_", "Gum_", "Tongue", "MouthCavity", "Icosphere")

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=job["character"])
arm = next((o for o in bpy.data.objects if o.type == "ARMATURE"), None)
if arm is None:
    fail(_t("blender.the_character_has_no_skeleton_build"))
arm.data.pose_position = "REST"
bpy.context.view_layer.update()
body = [o for o in bpy.data.objects if o.type == "MESH" and o.vertex_groups and not o.name.startswith(PARTS)]
import body_mask as _BMF  # noqa: E402
_BMF.flatten(body)   # (a mask's places: the world's at rest, as the fitting room's GLB holds them)
if not body:
    fail(_t("blender.the_character_has_no_skin_with"))
names = next((tbl for tbl in job["names"].values() if tbl.get("hips") in arm.data.bones), None)
if names is None:
    fail(_t("ag.bones_not_recognised"))

# ---------------------------------------------------------------- materials (procedural, baked)
def node_mat(name, spec, R, pattern=None, unit=1.0):   # (blender_lookmat.py: the vendor pieces take it too)
    return LOOKMAT.node_mat(name, spec, R, job, pattern, unit)


def bake(obj, mats, size, out_dir, item, paint=None):
    """Each material's colour, roughness and normal into images (the paint laid on them), then plain image-based
    materials."""
    sc = bpy.context.scene
    try:
        sc.render.engine = "CYCLES"
    except TypeError:
        pass
    sc.cycles.samples = 4
    try:
        sc.cycles.device = "GPU"
    except (AttributeError, TypeError):
        pass
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    imgs = {}
    cut = {m.name for m, _ in mats if "stubble_alpha" in m.node_tree.nodes}   # (stubble: its colour with an alpha, cut by it)
    for m, _ in mats:
        for kind, cs in (("color", "sRGB"), ("rough", "Non-Color"), ("normal", "Non-Color")):
            im = bpy.data.images.new(f"{item}_{m.name}_{kind}", size, size, alpha=kind == "color" and m.name in cut)
            im.colorspace_settings.name = cs
            imgs[(m.name, kind)] = im
    for kind, btype in (("color", "EMIT"), ("rough", "ROUGHNESS"), ("normal", "NORMAL")):
        for m, _ in mats:
            nt = m.node_tree
            node = nt.nodes.get("bake") or nt.nodes.new("ShaderNodeTexImage")
            node.name = "bake"
            node.image = imgs[(m.name, kind)]
            nt.nodes.active = node
            out = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
            bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
            if kind == "color":   # the colour itself as emission: a metal's diffuse colour is black
                em = nt.nodes.get("bake_em") or nt.nodes.new("ShaderNodeEmission")
                em.name = "bake_em"
                nt.links.new(bsdf.inputs["Base Color"].links[0].from_socket, em.inputs[0])
                nt.links.new(em.outputs[0], out.inputs[0])
            else:
                nt.links.new(bsdf.outputs[0], out.inputs[0])
        bpy.ops.object.bake(type=btype, margin=4)
    uv_user(obj, mats, imgs, size, item)
    if paint and paint.get("layers"):
        paint_layers(obj, mats, imgs, size, item, paint)
    if cut:   # the alpha baked (as emission) into the colour's fourth channel
        def alpha_of(nt):
            a = nt.nodes.get("stubble_alpha")
            if a is None:
                a = nt.nodes.new("ShaderNodeValue"); a.outputs[0].default_value = 1.0
            return a.outputs[0]
        al = bake_aux(obj, mats, size, item, "alpha", alpha_of)
        for m, _ in mats:
            if m.name in cut:
                im = imgs[(m.name, "color")]
                px = _pixels(im, size).copy(); px[:, 3] = (al[m.name][:, 0] > .5).astype(np.float32)
                im.pixels.foreach_set(px.ravel()); im.alpha_mode = "STRAIGHT"
    # the background between the islands filled from them (no dark, glossy seams from afar: TB.pad_baked)
    TB.pad_baked(obj, _groups(mats, imgs), size, item, lambda g: [imgs[(g["mats"][0].name, k)] for k in ("color", "rough", "normal")])
    for (mn, kind), im in imgs.items():
        im.filepath_raw = str(Path(out_dir) / f"{im.name}.png")
        im.file_format = "PNG"
        im.save()
    uv_package(obj, mats, imgs, size, item)
    for m, metal in mats:   # rebuilt for the game: image textures into a Principled BSDF
        nt = m.node_tree
        for nd in list(nt.nodes):
            nt.nodes.remove(nd)
        N, L = nt.nodes.new, nt.links.new
        out = N("ShaderNodeOutputMaterial"); bsdf = N("ShaderNodeBsdfPrincipled"); L(bsdf.outputs[0], out.inputs[0])
        c = N("ShaderNodeTexImage"); c.image = imgs[(m.name, "color")]; L(c.outputs[0], bsdf.inputs["Base Color"])
        if m.name in cut:   # (cut by its alpha: glTF's MASK - a Round node is the exporter's sign of a clip at .5)
            rd = N("ShaderNodeMath"); rd.operation = "ROUND"; L(c.outputs["Alpha"], rd.inputs[0]); L(rd.outputs[0], bsdf.inputs["Alpha"])
            if hasattr(m, "blend_method"):
                try:
                    m.blend_method = "CLIP"
                except TypeError:
                    pass
        r = N("ShaderNodeTexImage"); r.image = imgs[(m.name, "rough")]; L(r.outputs[0], bsdf.inputs["Roughness"])
        nm = N("ShaderNodeTexImage"); nm.image = imgs[(m.name, "normal")]
        nmap = N("ShaderNodeNormalMap"); L(nm.outputs[0], nmap.inputs["Color"]); L(nmap.outputs[0], bsdf.inputs["Normal"])
        bsdf.inputs["Metallic"].default_value = metal
        if (m.name, "metal") in imgs:   # painted: gold on leather, paint on steel
            mt = N("ShaderNodeTexImage"); mt.image = imgs[(m.name, "metal")]; L(mt.outputs[0], bsdf.inputs["Metallic"])


# ---------------------------------------------------------------- «Texture by the unwrap»
# Each material's unwrap (its own: smart_project per material, below) given out as pictures - its islands over the
# colours baked, the islands' mask, their edges - for a texture to be painted on it elsewhere (by hand, by an image
# model: the editor gives the prompt), and that texture taken back: it is the material's colour when the unwrap is
# still the one it was painted on (the same UVs: a hash of them), the paint and the damage then laid over it.
UV_INFO = {}   # slot -> "ok" | "changed" (a texture given but the unwrap no longer its)
import blender_texbake as TB   # (the same for the pieces the vendor generators make)


def _slot(m):
    return m.name[len(item) + 1:] if m.name.startswith(item + "_") else m.name


def _groups(mats, imgs):   # each material a slot of its own here
    return [{"slot": _slot(m), "mats": [m], "mis": {mi}, "color": imgs[(m.name, "color")]} for mi, (m, _) in enumerate(mats)]


def uv_user(obj, mats, imgs, size, item):
    TB.uv_user(obj, _groups(mats, imgs), size, job, UV_INFO)


def uv_package(obj, mats, imgs, size, item):
    TB.uv_package(obj, _groups(mats, imgs), size, item, job, UV_INFO)


def _pixels(im, size):
    a = np.empty(size * size * 4, np.float32)
    im.pixels.foreach_get(a)
    return a.reshape(size * size, 4)


def bake_aux(obj, mats, size, item, what, socket):
    """socket(node_tree) -> an output: baked as emission into a float image per material (its pixels as an array)."""
    ims = {}
    for m, _ in mats:
        im = bpy.data.images.new(f"{item}_{m.name}_{what}", size, size, alpha=False, float_buffer=True)
        im.colorspace_settings.name = "Non-Color"
        nt = m.node_tree
        node = nt.nodes["bake"]; node.image = im; nt.nodes.active = node
        out = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
        em = nt.nodes.get("bake_em") or nt.nodes.new("ShaderNodeEmission"); em.name = "bake_em"
        nt.links.new(socket(nt), em.inputs[0]); nt.links.new(em.outputs[0], out.inputs[0])
        ims[m.name] = im
    bpy.ops.object.bake(type="EMIT", margin=4)
    out = {k: _pixels(im, size)[:, :3].copy() for k, im in ims.items()}
    for im in ims.values():
        bpy.data.images.remove(im)
    return out


def _smooth(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def _hash3(i, j, k):
    x = np.sin(i * 127.1 + j * 311.7 + k * 74.7) * 43758.5453
    return x - np.floor(x)


def _vnoise3(p):
    i = np.floor(p); f = p - i; u = f * f * (3 - 2 * f)
    def c(a, b, d):
        return _hash3(i[:, 0] + a, i[:, 1] + b, i[:, 2] + d)
    def lerp(a, b, t):
        return a + (b - a) * t
    return lerp(lerp(lerp(c(0, 0, 0), c(1, 0, 0), u[:, 0]), lerp(c(0, 1, 0), c(1, 1, 0), u[:, 0]), u[:, 1]),
                lerp(lerp(c(0, 0, 1), c(1, 0, 1), u[:, 0]), lerp(c(0, 1, 1), c(1, 1, 1), u[:, 0]), u[:, 1]), u[:, 2])


def patchy(P, L):
    """Rust, soot and blood lie in patches: the editor's value noise (patchy), over glTF's axes as it has them."""
    if L.get("look") not in ("rust", "soot", "blood"):
        return 1.0
    g = np.stack((P[:, 0], P[:, 2], -P[:, 1]), axis=1).astype(np.float64) / (.5 * float(L["r"]))   # Blender -> glTF
    n = .65 * _vnoise3(g) + .35 * _vnoise3(2.7 * g)
    return _smooth(.3, .7, n).astype(np.float32)


_SIDE = {"P": None, "N": None, "memo": {}}   # every material's pixels (positions, normals): where a thing was put


def _facing(P, NR, o, n):
    """How each pixel faces as the surface the thing was put on: NR·n signed so that the pixel nearest the point - of
    all the materials' (a board's back is a material of its own) - is positive (the faces' normals here may be the
    other way round from the editor's: turned outward in Blender)"""
    key = (tuple(np.round(o, 5)), tuple(np.round(n, 5)))
    s = _SIDE["memo"].get(key)
    if s is None:
        AP, AN = _SIDE["P"], _SIDE["N"]
        i = np.argmin(np.einsum("ij,ij->i", AP - o, AP - o))
        s = _SIDE["memo"][key] = float(np.sign(AN[i] @ n) or 1.)
    return (NR @ n) * s


def stroke_weight(P, L, NR=None):
    """A stroke's weight at the points P (Blender's axes): the strongest of its brush stamps, as the editor's
    pinchShapeW measures them (a circle in space; an oval, a rectangle in the surface's plane)."""
    r, soft, sh, asp, ang = float(L["r"]), float(L.get("s", .7)), L.get("sh"), float(L.get("asp") or 1), float(L.get("ang") or 0)
    W = np.zeros(len(P), np.float32)
    for c in L["pts"]:
        o = np.array((c[0], -c[2], c[1]), np.float32); n = np.array((c[3], -c[5], c[4]), np.float32)   # glTF -> Blender
        near = np.all(np.abs(P - o) <= r, axis=1)
        if not near.any():
            continue
        rel = P[near] - o
        along = rel @ n
        if not sh:
            d = np.linalg.norm(rel, axis=1)
            w = np.where(d < r, 1 - _smooth(r * (1 - soft), r, d), 0)
        else:
            t1 = np.cross(n, (0, 0, 1) if abs(n[2]) < .9 else (1, 0, 0)); t1 /= np.linalg.norm(t1); t2 = np.cross(n, t1)
            u = math.cos(ang) * t1 + math.sin(ang) * t2; v = -math.sin(ang) * t1 + math.cos(ang) * t2
            a, b = rel @ u / r, rel @ v / (r * asp)
            dn = np.hypot(a, b) if sh == "oval" else np.maximum(np.abs(a), np.abs(b))
            w = np.where((dn < 1) & (np.abs(along) <= r), 1 - _smooth(1 - soft, 1, dn), 0)
        w = np.where(along >= -.5 * r, w, 0)
        if NR is not None:   # not on a face turned away (a board's back): as the editor's strokeWAt
            w = np.where(_facing(P[near], NR[near], o, n) > 0, w, 0)
        W[near] = np.maximum(W[near], w)
    return W


_DECALS = {}


def decal_weight(P, L, NR=None):
    """A picture's (alpha, rgb) at the points P: projected along the surface's direction where it was put, its right
    across the up direction then turned, as the editor's decalFrame has it."""
    im = _DECALS.get(L["img"])
    if im is None:
        b = bpy.data.images.load(L["img"])
        w, h = b.size
        im = _DECALS[L["img"]] = (_pixels_wh(b, w, h).reshape(h, w, 4), w / h)
        bpy.data.images.remove(b)
    px, asp = im
    o = np.array((L["p"][0], -L["p"][2], L["p"][1]), np.float32); n = np.array((L["n"][0], -L["n"][2], L["n"][1]), np.float32)
    up = np.array((0, 0, 1) if abs(n[2]) < .9 else (1, 0, 0), np.float32)
    right = np.cross(up, n); right /= np.linalg.norm(right); upv = np.cross(n, right)
    a = float(L.get("ang") or 0); R = math.cos(a) * right + math.sin(a) * upv; U = -math.sin(a) * right + math.cos(a) * upv
    r = float(L["r"]); rel = P - o
    if L.get("proj"):   # a view's picture («Texture from a picture»): its own width (the editor's asp), through all the piece
        asp = float(L.get("asp") or asp)
    x = rel @ R / (r * asp) * (-1 if L.get("flip") else 1); y = rel @ U / r
    inside = (np.abs(x) <= 1) & (np.abs(y) <= 1) & (L.get("proj") or (np.abs(rel @ n) <= r))
    fade = None
    if L.get("proj") and NR is not None:   # what faces the view, fading as it turns away (the faces' normals turned outward)
        f = (NR @ n) * _SIDE.get("out", 1.)
        inside &= f > .05
        fade = _smooth(.05, .5, f)
    elif NR is not None:   # not the far face (a board's back)
        inside &= _facing(P, NR, o, n) > .2
    h, w = px.shape[:2]
    k = .496 if L.get("proj") else .49
    ix = np.clip(((x * k + .5) * (w - 1)).round().astype(int), 0, w - 1); iy = np.clip(((y * k + .5) * (h - 1)).round().astype(int), 0, h - 1)
    s = px[iy, ix]
    a = s[:, 3] * (fade if fade is not None else 1)
    return np.where(inside, a, 0).astype(np.float32), s[:, :3]


def _pixels_wh(im, w, h):
    a = np.empty(w * h * 4, np.float32)
    im.pixels.foreach_get(a)
    return a


def _dh(x):
    return np.mod(np.sin(x * 127.1) * 43758.5453, 1.0)


def damage_effect(P, L, col, rough, metal, NR=None):
    """Claw marks, a scratch or a hole on the colour (linear), roughness and metalness, in place: the editor's
    damages() shader, per pixel."""
    o = np.array((L["p"][0], -L["p"][2], L["p"][1])); n = np.array((L["n"][0], -L["n"][2], L["n"][1]))
    up = np.array((0, 0, 1.) if abs(n[2]) < .9 else (1., 0, 0))
    right = np.cross(up, n); right /= np.linalg.norm(right); upv = np.cross(n, right)
    ang = float(L.get("ang") or 0); R = math.cos(ang) * right + math.sin(ang) * upv; U = -math.sin(ang) * right + math.cos(ang) * upv
    r, seed, a = float(L["r"]), float(L["seed"]), float(L.get("a", 1))
    Lv = np.array((R[2], U[2])); Lv = Lv / np.linalg.norm(Lv) if np.linalg.norm(Lv) > 1e-2 else np.array((0., 1.))   # the world's up in the frame
    near = np.all(np.abs(P - o) <= 1.5 * r, axis=1)
    if not near.any():
        return
    rel = P[near] - o
    ok = np.abs(rel @ n) <= .5 * r
    if NR is not None:   # not the far face: a shield's back, a thin plate's inside (as the editor's shader)
        ok &= _facing(P[near], NR[near], o, n) > .2
    qx, qy = rel @ R / r, rel @ U / r
    ok &= (np.abs(qx) <= 1.05) & (np.abs(qy) <= 1.05)
    idx = np.nonzero(near)[0][ok]; qx, qy = qx[ok], qy[ok]
    if not len(idx):
        return
    c = col[idx]
    if L["kind"] in ("claws", "scratch"):
        core, shade = np.zeros(len(idx)), np.zeros(len(idx))
        for j in range(5 if L["kind"] == "claws" else 1):
            s = seed + j * 7.13; fj = 0. if L["kind"] == "scratch" else j - 2.
            a0, b0 = -.92 + _dh(s + 1) * .3, .92 - _dh(s + 2) * .3
            inr = (qx >= a0) & (qx <= b0)
            t = np.clip((qx - a0) / (b0 - a0), 0, 1); bend = (_dh(s + 3) - .5) * .3
            yc = fj * .2 + (_dh(s) - .5) * .05 + bend * (1 - (2 * t - 1) ** 2) + fj * .06 * (t - .5) + .012 * (_dh(np.floor(t * 23) + s) - .5)
            w = .045 * np.power(np.sin(math.pi * t), .6) * (1.3 if L["kind"] == "scratch" else 1.) + .002
            d = qy - yc; ad = np.abs(d)
            core = np.maximum(core, np.where(inr, 1 - _smooth(.35 * w, .8 * w, ad), 0))
            shade += np.where(inr, np.sign(d) * Lv[1] * _smooth(.35 * w, .8 * w, ad) * (1 - _smooth(w, 2.4 * w, ad)), 0)
        c = c + ((c * .35 + .62) - c) * (core * a)[:, None]
        c = c * (1 - .55 * np.maximum(shade, 0) * a)[:, None] + (.3 * np.maximum(-shade, 0) * a)[:, None]
        rough[idx] += (.3 - rough[idx]) * core * a
    else:
        rr = np.hypot(qx, qy); an = np.arctan2(qy, qx)
        R0 = .3 + .07 * (_dh(np.floor((an + 3.1416) * 5) + seed) - .5)
        dx, dy = np.where(rr > 1e-4, qx / np.maximum(rr, 1e-4), 0), np.where(rr > 1e-4, qy / np.maximum(rr, 1e-4), 1)
        hole = 1 - _smooth(R0 - .02, R0 + .02, rr)
        rim = _smooth(R0 - .02, R0 + .03, rr) * (1 - _smooth(R0 + .07, R0 + .2, rr))
        soot = (1 - _smooth(R0 + .05, 1, rr)) * .6
        crack = np.zeros(len(idx))
        for k in range(6):
            ca = seed * 3 + k * 1.047 + (_dh(seed + k) - .5) * .8; ln = R0 + .25 + .35 * _dh(seed + k + 9)
            al = qx * math.cos(ca) + qy * math.sin(ca); pe = np.abs(qx * math.sin(ca) - qy * math.cos(ca))
            crack = np.maximum(crack, np.where((al > R0) & (al < ln), (1 - _smooth(.006, .016, pe)) * (1 - (al - R0) / np.maximum(ln - R0, 1e-4)), 0))
        c = c * (1 - .5 * soot * a)[:, None]
        c = c + ((c * .3 + .6) - c) * (rim * .7 * a)[:, None]
        c = c * (1 - .45 * rim * np.maximum(dx * Lv[0] + dy * Lv[1], 0) * a)[:, None]
        c = c * (1 - .65 * crack * a)[:, None]
        c = c + (.012 - c) * (hole * a)[:, None]
        rough[idx] += (1 - rough[idx]) * np.maximum(hole, rim * .5) * a
        metal[idx] += (0 - metal[idx]) * hole * a
    col[idx] = c


def paint_layers(obj, mats, imgs, size, item, paint):
    """The editor's paint over the baked colour and roughness, per pixel: where each pixel lies on the piece (a baked
    position map) is weighed against each stroke, a fill's faces come as a baked mask. Layers go over one another in
    order; a look's metalness makes a metalness image."""
    layers = paint["layers"]
    lo = np.array([min(v.co[a] for v in obj.data.vertices) for a in range(3)], np.float32)
    span = np.array([max(v.co[a] for v in obj.data.vertices) for a in range(3)], np.float32) - lo + 1e-6
    def pos(nt):   # the position, 0..1 over the piece's box (an emission is not negative)
        g = nt.nodes.new("ShaderNodeNewGeometry")
        sub = nt.nodes.new("ShaderNodeVectorMath"); sub.operation = "SUBTRACT"; sub.inputs[1].default_value = tuple(lo)
        div = nt.nodes.new("ShaderNodeVectorMath"); div.operation = "DIVIDE"; div.inputs[1].default_value = tuple(span)
        nt.links.new(g.outputs["Position"], sub.inputs[0]); nt.links.new(sub.outputs[0], div.inputs[0])
        return div.outputs[0]
    P = {k: v * span + lo for k, v in bake_aux(obj, mats, size, item, "pos", pos).items()}
    # the surface's way, 0..1 (as the position): a damage or a picture only on the side facing as it was put. The faces'
    # own normals (their corners' order, as the editor's), not the shading one: Cycles turns that to the ray, a board's
    # back came out as its face
    fa = obj.data.attributes.get("fnrm") or obj.data.attributes.new("fnrm", "FLOAT_VECTOR", "FACE")
    fa.data.foreach_set("vector", [c for p in obj.data.polygons for c in p.normal])
    def nrm(nt):
        at = nt.nodes.new("ShaderNodeAttribute"); at.attribute_name = "fnrm"
        ma = nt.nodes.new("ShaderNodeVectorMath"); ma.operation = "MULTIPLY_ADD"
        ma.inputs[1].default_value = (.5, .5, .5); ma.inputs[2].default_value = (.5, .5, .5)
        nt.links.new(at.outputs["Vector"], ma.inputs[0])
        return ma.outputs[0]
    NR = {k: v * 2 - 1 for k, v in bake_aux(obj, mats, size, item, "nrm", nrm).items()}
    ks = [k for k in P if k in NR]
    live = {k: np.linalg.norm(NR[k], axis=1) > .5 for k in ks}   # (the pixels on a face: the rest of the image is empty)
    _SIDE.update(P=np.concatenate([P[k][live[k]] for k in ks]), N=np.concatenate([NR[k][live[k]] for k in ks]), memo={})
    # which way the faces' normals go here: out of the piece (as the editor's) if they point away from its middle on
    # the whole - a view's picture goes on what faces that view
    AP, AN = _SIDE["P"], _SIDE["N"]
    _SIDE["out"] = float(np.sign(np.einsum("ij,ij->i", AP - AP.mean(axis=0), AN).sum()) or 1.)
    masks = {}
    for li, L in enumerate(layers):
        if L.get("pts"):
            continue
        def fill(nt, li=li):
            at = nt.nodes.new("ShaderNodeAttribute"); at.attribute_name = f"paint{li}"
            return at.outputs["Fac"]
        masks[li] = {k: v[:, 0] for k, v in bake_aux(obj, mats, size, item, f"fill{li}", fill).items()}
    for m, metal in mats:
        col, rough = _pixels(imgs[(m.name, "color")], size), _pixels(imgs[(m.name, "rough")], size)
        C, R, M, A = np.zeros((size * size, 3), np.float32), np.zeros(size * size, np.float32), np.zeros(size * size, np.float32), np.zeros(size * size, np.float32)
        for li, L in enumerate(layers):
            if L["t"] == "damage":   # after the paint, over it (below)
                continue
            pic = decal_weight(P[m.name], L, NR[m.name]) if L["t"] == "decal" else None
            w = (pic[0] if pic else stroke_weight(P[m.name], L, NR[m.name]) if L.get("pts") else np.clip(masks[li][m.name], 0, 1)) * float(L.get("a", 1))
            if L["t"] != "erase" and w.any():
                w = w * patchy(P[m.name], L)
            if L["t"] == "erase":
                A *= 1 - w
                continue
            h = L["look_c"].lstrip("#"); c = np.array([int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)], np.float32)
            if pic and L.get("look") == "image":   # the picture's own colours, as painted (sRGB as the colour texture)
                c = pic[1]
            A2 = A + w * (1 - A); k = np.where(A2 > 0, w / np.maximum(A2, 1e-6), 0)
            C += (c - C) * k[:, None]; R += (float(L["look_r"]) - R) * k; M += (float(L["look_m"]) - M) * k; A = A2
        dmg = [L for L in layers if L["t"] == "damage"]
        if not A.any() and not dmg:
            continue
        col[:, :3] += (C - col[:, :3]) * A[:, None]; rough[:, :3] += ((R - rough[:, 0]) * A)[:, None]
        mv = metal + (M - metal) * A
        if dmg:   # in linear colour, as the editor's shader works
            lin = np.power(np.clip(col[:, :3], 0, 1), 2.2)
            rg, mt_ = rough[:, 0].copy(), mv.copy()
            for L in dmg:
                damage_effect(P[m.name], L, lin, rg, mt_, NR[m.name])
            col[:, :3] = np.power(np.clip(lin, 0, 1), 1 / 2.2); rough[:, :3] = rg[:, None]; mv = mt_
        imgs[(m.name, "color")].pixels.foreach_set(col.ravel()); imgs[(m.name, "rough")].pixels.foreach_set(rough.ravel())
        mt = bpy.data.images.new(f"{item}_{m.name}_metal", size, size, alpha=False); mt.colorspace_settings.name = "Non-Color"
        mt.pixels.foreach_set(np.repeat(mv[:, None], 4, axis=1).astype(np.float32).ravel())
        imgs[(m.name, "metal")] = mt


# ---------------------------------------------------------------- the mesh
kind = job.get("piece", "bracer")
CLOTH_KINDS = ("cloak", "skirt", "tabard")   # cloth on chains of cloth bones, swung by the game (SF3DEquip.Cloth)
sides = [x for x in job.get("sides") or [] if x in ("L", "R")] or ["C"]
item = job.get("item", kind)
mj = json.loads(Path(job["mesh"]).read_text(encoding="utf-8"))


def unpack(key, code):
    a = array(code)
    a.frombytes(base64.b64decode(mj[key]))
    if sys.byteorder != "little":
        a.byteswap()
    return a


V, N, F, M = unpack("v", "f"), unpack("n", "B"), unpack("f", "I"), unpack("m", "B")
UV, BI, BW = unpack("uv", "f"), unpack("bi", "H"), unpack("bw", "f")
if not N or not V:
    fail(_t("ag.no_geometry"))
co = [Vector((V[i], -V[i + 2], V[i + 1])) for i in range(0, len(V), 3)]   # glTF (Y up) -> Blender (Z up)
faces, k = [], 0
for n in N:
    faces.append(tuple(F[k:k + n]))
    k += n
mesh = bpy.data.meshes.new(f"Wear_{item}")
mesh.from_pydata(co, [], faces)
for p, m in zip(mesh.polygons, M):
    p.material_index = m
GRP = unpack("g", "H") if mj.get("g") else None   # a face's group: 0 the piece, k its k-th separate part (an arrow)
if GRP and any(GRP):
    mesh.attributes.new("grp", "INT", "FACE").data.foreach_set("value", list(GRP)[:len(mesh.polygons)])
PAINT = mj.get("paint") or None
for li, fb in enumerate((PAINT or {}).get("faces") or []):   # a fill's faces, baked as its mask
    if fb:
        flags = base64.b64decode(fb)
        at = mesh.attributes.new(f"paint{li}", "FLOAT", "FACE")
        at.data.foreach_set("value", [float(x) for x in flags[:len(mesh.polygons)]])
mesh.uv_layers.new(name="UVMap")   # the bake's own unwrap, made below
pat_uv = mesh.uv_layers.new(name="pattern")   # the editor's: rows along, the angle round (the mail's rings lie by it)
for lp in mesh.loops:
    pat_uv.data[lp.index].uv = (UV[2 * lp.vertex_index], UV[2 * lp.vertex_index + 1])
mesh.uv_layers.active = mesh.uv_layers["UVMap"]
mesh.uv_layers["UVMap"].active_render = True
# a weapon (a shield by its bar) held in a fist: the hands are named in the mesh's name (SF3DEquip closes their fingers round the grip)
# in both hands: the other hand's grip, in the holding hand's frame (SF3DEquip.Grip reaches it): «__two_L_<9 numbers>»;
# a spear: its head's way in that frame, kept forward in the game: «__point_<3 numbers>»; the fingers closed round the
# grip by contact (the editor's magnet): «__grasp_<15 degrees>»
hold = (f"__hold_{''.join(sides)}" + (f"__two_{job['two']}" if job.get("two") else "") + (f"__point_{job['point']}" if job.get("point") else "")
        + (f"__grasp_{job['grasp']}" if job.get("grasp") else "")
        if (kind == "weapon" or job.get("fist_grip")) and sides != ["C"] else "")
obj = bpy.data.objects.new(f"Wear_{item}" + hold, mesh)
bpy.context.scene.collection.objects.link(obj)
# the editor's weights, by bone: its names are three.js's (whitespace to _, [ ] . : / dropped)
real = {re.sub(r"[\[\]\.:/]", "", re.sub(r"\s", "_", b.name)): b.name for b in arm.data.bones}
groups = {}
for vi in range(len(co)):
    for kk in range(4):
        w = BW[4 * vi + kk]
        if w <= 1e-4:
            continue
        nm = real.get(mj["bones"][BI[4 * vi + kk]])
        if nm is None:
            continue
        g = groups.get(nm) or obj.vertex_groups.new(name=nm)
        groups[nm] = g
        g.add([vi], w, "ADD")
bones = sorted(groups)
R = float(mj.get("radius") or .05)
bm = bmesh.new()
bm.from_mesh(mesh)
bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-5 * R)   # a tube's seam: two columns of the same points
bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
bm.to_mesh(mesh)
bm.free()
for p in mesh.polygons:
    p.use_smooth = True
# the material slots the editor used (plates, leather, details, mail, quilting, trim): only those get a material and textures
used = sorted(set(M))
for p in mesh.polygons:
    p.material_index = used.index(p.material_index)
patterns = {}
for nm, png in (mj.get("patterns") or {}).items():
    if png and any(mj["mats"][u].get("pattern") == nm for u in used):
        pf = Path(job.get("work") or Path(job["out"]).parent) / f"pattern_{nm}.png"
        pf.write_bytes(base64.b64decode(png))
        patterns[nm] = bpy.data.images.load(str(pf))
        patterns[nm].colorspace_settings.name = "Non-Color"
SLOTS = ("plate", "strap", "detail", "mail", "quilt", "trim", "wood")
mats = [node_mat(f"{item}_{SLOTS[u]}", mj["mats"][u], R, patterns.get(mj["mats"][u].get("pattern")), float(mj.get("pattern_unit") or R))
        for u in used]
for m, _ in mats:
    mesh.materials.append(m)
bpy.context.view_layer.objects.active = obj
obj.select_set(True)
import blender_texbake as TB
# each material its own unwrap filling its own texture (rivets get more than a pixel); the one given out with the piece
# last time when the mesh is the same (a texture painted on it finds it again)
TB.unwrap(obj, [{mi} for mi in range(len(mats))], job, "UVMap",   # (mail anywhere, a trousers' cloth: bigger islands - their rings,
         wide={mi for mi, u in enumerate(used) if u == 3 or (kind == "trousers" and u in (0, 4))})   # their weave broke at each)
_keep = {used.index(u) for u in (mj.get("uv_keep") or []) if u in used}
if _keep:   # (a plate cut by its pattern - the editor's cuirassPattern: its unwrap is the pattern, the breastplate and the
    _uvm, _pat = mesh.uv_layers["UVMap"].data, mesh.uv_layers["pattern"].data   # backplate side by side, kept for the texture painted on it)
    for _poly in mesh.polygons:
        if _poly.material_index in _keep:
            for _li in _poly.loop_indices:
                _uvm[_li].uv = _pat[_li].uv
out_dir = Path(job["out"]).parent
out_dir.mkdir(parents=True, exist_ok=True)
tex_dir = Path(job.get("work") or out_dir) / f"{Path(job['out']).stem}_tex"   # the GLB embeds them; kept for a look
tex_dir.mkdir(parents=True, exist_ok=True)
bake(obj, mats, int(job.get("tex", 1024)), tex_dir, item, PAINT)

def arms_down():
    """The arms hanging, 18° off the body, as the editor's «Arms down»: a cloak is made over them."""
    arm.data.pose_position = "POSE"
    W = arm.matrix_world
    for s in "LR":
        ua, fa = arm.pose.bones.get(names.get(f"arm_{s}", "")), arm.pose.bones.get(names.get(f"forearm_{s}", ""))
        if ua is None or fa is None:
            continue
        down = (Vector((0, 0, -1)) + Vector((1 if s == "L" else -1, 0, 0)) * math.tan(math.radians(18))).normalized()
        for pb in (ua, fa):
            bpy.context.view_layer.update()
            M = W @ pb.matrix
            turn = (W.to_3x3() @ (pb.tail - pb.head)).normalized().rotation_difference(down).to_matrix().to_4x4()   # (R: the piece's size)
            pb.matrix = W.inverted() @ (Matrix.Translation(M.translation) @ turn @ Matrix.Translation(-M.translation) @ M)
    bpy.context.view_layer.update()


# a cloak is cloth from the collar down (the game: SF3DEquip.Cloth, as the editor's «Cloth»): NC chains of cloth bones
# round it, NS bones each from V0 of the way down (below the collar) to the hem, the first on the chest's bone; a vertex
# below V0 goes on the two columns beside it and the two bones by its height (blended into its own weights just under
# the collar), by the editor's pattern coordinates (across, down). The editor sends the cloak un-posed to the rest (the
# arms out): the chains carry the cloth as it was made (over the arms hanging), so that is its rest; the collar keeps
# the body's weights. Beside it a hidden grid «__clothhome»: a point per chain joint with the cloak's own weights there
# (the trunk and the arms), at its rest as sent: where each particle belongs in any pose (the cloth follows it loosely).
home_obj = None
if kind in CLOTH_KINDS:
    NC, NS, V0 = 13, 10, .08   # round it, front edge to front edge; the collar (the editor's CLOTH_V0, pinned)
    pat = mesh.uv_layers["pattern"].data
    uvv = [None] * len(mesh.vertices)
    cloth_mi = used.index(0) if 0 in used else 0   # the cloth itself (slot 0), not the brooch's metal
    for poly in mesh.polygons:
        if poly.material_index != cloth_mi:
            continue
        for li in poly.loop_indices:
            uvv[mesh.loops[li].vertex_index] = tuple(pat[li].uv)
    grid = {}
    for vi, uv in enumerate(uvv):
        if uv is not None:
            grid.setdefault((round(uv[0], 3), round(uv[1], 3)), []).append(vi)
    gname = {g.index: g.name for g in obj.vertex_groups}
    arms_down()   # each vertex where it was made: its weights with the arms hanging
    Wm, Wmi = arm.matrix_world, arm.matrix_world.inverted()
    D = {pb.name: Wm @ pb.matrix @ pb.bone.matrix_local.inverted() @ Wmi for pb in arm.pose.bones}
    for pb in arm.pose.bones:
        pb.matrix_basis.identity()
    bpy.context.view_layer.update()
    rest_co = [v.co.copy() for v in mesh.vertices]
    made = []
    for v in mesh.vertices:
        acc, tw = Vector(), 0.0
        for g in v.groups:
            d = D.get(gname[g.group])
            if d is not None and g.weight > 0:
                acc += (d @ v.co) * g.weight
                tw += g.weight
        made.append(acc / tw if tw > 0 else v.co.copy())

    def at(u, v):   # the cloak's middle (between its two sheets) at (u, v): the nearest point of its pattern (the
        key = min(grid, key=lambda k: (k[0] - u) ** 2 + (k[1] - v) ** 2)   # brooch's coordinates are not on its grid)
        return grid[key]

    def mean(ids, P):
        return sum((P[i] for i in ids), Vector()) / len(ids)

    vk = [V0 + (1 - V0) * k / NS for k in range(NS + 1)]

    def bspline2(x, n, ring=False):   # quadratic B-spline weights at x over knots 0 .. n-1: {knot: weight}, the ends clamped
        m = int(math.floor(x + .5))   # (ring: round, the last knot the first: a seam, sewn, its two sides one)
        t = x - m
        w = {}
        for d, x2 in ((-1, (.5 - t) ** 2 / 2), (0, .75 - t * t), (1, (.5 + t) ** 2 / 2)):
            kk = (m + d) % (n - 1) if ring else min(max(m + d, 0), n - 1)
            w[kk] = w.get(kk, 0.0) + x2
        return w
    # the editor's cloth: its cuts (a tabard's sides: cells between a line and the next, open from a row down), its
    # belt's row, its rules (n: not thrown back off a raised arm; l: over a thigh it goes with it). For the game, by the
    # chains: the cuts between chain c and c + 1 from joint kc down, the belt's joint kb, in the grid's name
    spec = mj.get("cloth") or {}
    snu, snv = spec.get("nu", 32), spec.get("nv", 22)
    cut_u = [(c + .5) / snu for c in spec.get("cuts") or []]
    cut_v = spec["cutRow"] / snv if spec.get("cutRow", -1) >= 0 else 2.0
    seam_v = (spec.get("seamRows", 0) - .5) / snv if spec.get("seamRows", 0) > snv else (spec.get("seamRows", 0) - 1) / snv if spec.get("seamRows", 0) else -1.0   # (closed round down to there)
    kc = max(0, math.ceil((cut_v - V0) / (1 - V0) * NS - 1e-6)) if cut_u else -1
    kb = round((spec["beltRow"] / snv - V0) / (1 - V0) * NS) if spec.get("beltRow", -1) > 0 else -1
    opts = "-".join([x for x in spec.get("flags", "")] + [f"c{int(u * (NC - 1))}" for u in cut_u] + ([f"k{kc}"] if cut_u else []) + ([f"b{kb}"] if kb >= 0 else []))
    hm = bpy.data.meshes.new(f"Wear_{item}__clothhome")   # the particles' places: the grid, its own weights
    hv, hw = [], []
    for c in range(NC):
        for k in range(NS + 1):
            ids = at(c / (NC - 1), vk[k])
            hv.append(mean(ids, rest_co))
            w = {}
            for i in ids:
                for g in mesh.vertices[i].groups:
                    w[gname[g.group]] = w.get(gname[g.group], 0.0) + g.weight / len(ids)
            hw.append(w)
    hm.from_pydata(hv, [], [(c * (NS + 1) + k, (c + 1) * (NS + 1) + k, (c + 1) * (NS + 1) + k + 1, c * (NS + 1) + k + 1)
                           for c in range(NC - 1) for k in range(NS)])
    huv = hm.uv_layers.new(name="UVMap")   # which particle: (column / (NC - 1), joint / NS)
    for lp in hm.loops:
        huv.data[lp.index].uv = ((lp.vertex_index // (NS + 1)) / (NC - 1), (lp.vertex_index % (NS + 1)) / NS)
    home_obj = bpy.data.objects.new(f"Wear_{item}__clothhome" + (f"__o{opts}" if opts else ""), hm)
    bpy.context.scene.collection.objects.link(home_obj)
    home_obj.hide_render = True
    for vi, w in enumerate(hw):
        for nm, x in w.items():
            if x > 1e-4:
                (home_obj.vertex_groups.get(nm) or home_obj.vertex_groups.new(name=nm)).add([vi], x, "REPLACE")
    hmod = home_obj.modifiers.new("Armature", "ARMATURE")
    hmod.object = arm
    home_obj.parent = arm
    home_obj.matrix_parent_inverse = arm.matrix_world.inverted()

    spine = names.get("hips") if kind == "skirt" else names.get("spine2") if names.get("spine2") in arm.data.bones else names.get("spine1")   # (the chains' first bones' parent)
    Wi = arm.matrix_world.inverted()
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm.data.edit_bones
    for c in range(NC):
        u = c / (NC - 1)
        parent = eb[spine]
        for k in range(NS):
            b = eb.new(f"Cloth_{c}_{k}")
            b.head, b.tail = Wi @ mean(at(u, vk[k]), made), Wi @ mean(at(u, vk[k + 1]), made)
            b.parent = parent
            parent = b
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.objects.active = obj
    cloth = {(c, k): obj.vertex_groups.new(name=f"Cloth_{c}_{k}") for c in range(NC) for k in range(NS)}
    for vi, uv in enumerate(uvv):
        if uv is None:
            continue
        u, v = uv
        # on the 3×3 bones round it by a quadratic B-spline (not the 2×2 nearest, linearly): the cloth smooth between
        # its bones, not creased along their lines (at rest it lies as made whatever the weights). The collar (above
        # the chains) on their first bones: the game slides it back round the neck with them when an arm is raised (the
        # editor's clothBack), it is carried by the body's skin through them otherwise
        wc = bspline2(min(max(u, 0.0), 1.0) * (NC - 1), NC, v <= seam_v)
        if v >= cut_v - 1e-6:   # (below a cut's top: the chains of its own panel only, the panels apart; round a seam
            def panel(x):           # the panels between the last cut and the first one: one, through the seam)
                k = sum(x > uc for uc in cut_u)
                return k % len(cut_u) if v <= seam_v else k
            wc = {cc: x for cc, x in wc.items() if panel(cc / (NC - 1)) == panel(u)} or wc
        wk = {0: 1.0} if v <= V0 else bspline2((v - V0) / (1 - V0) * NS - .5, NS)   # (a bone's middle: between its head and the next one's)
        mesh.vertices[vi].co = made[vi]
        for g in list(mesh.vertices[vi].groups):
            obj.vertex_groups[g.group].remove([vi])
        ws = sorted(((cc, kk, x * y) for cc, x in wc.items() for kk, y in wk.items()), key=lambda t: -t[2])[:8]
        tw = sum(t[2] for t in ws)   # (the strongest: glTF gives the game 8 a vertex)
        for cc, kk, w in ws:
            if w > 1e-4:
                cloth[(cc, kk)].add([vi], w / tw, "ADD")
    bones = sorted(set(bones) | {f"Cloth_{c}_{k}" for c in range(NC) for k in range(NS)})

# an everyday garment's hem on spring bones (job «hem_spring», the editor's tick): below the hip joints it hangs on NC
# chains round the body «Hem_<column>_<joint>» (from the hips' bone down to its lowest edge, the mean of its cloth in each
# column and height), swung in the game by Godot's spring bones (SF3DEquip: SpringBoneSimulator3D, the legs as capsules).
# A vertex there goes over from its own weights (the thighs') to its column's chain: none at the hip joints' height, all
# of it a quarter of the way down; between two links and two columns by where it is. The skin under the hem is not hidden.
HEM_KINDS = ("tunic", "vest", "apron")
hem_top = None
if kind in HEM_KINDS and job.get("hem_spring"):
    hb_ = arm.data.bones.get(names.get("hips", ""))
    if hb_ is not None:
        HP = arm.matrix_world @ hb_.head_local
        P_ = [v.co.copy() for v in mesh.vertices]
        zt, zb = HP.z, min(p.z for p in P_)
        Hb = max((o.matrix_world @ v.co).z for o in body for v in o.data.vertices) - min((o.matrix_world @ v.co).z for o in body for v in o.data.vertices)
        if zt - zb > .06 * Hb:   # (a short vest: nothing hangs below the hips)
            NC, NS = 12, 4
            dz = (zt - zb) / NS
            az = [math.atan2(p.x - HP.x, -(p.y - HP.y)) for p in P_]
            col_of = [round((a + math.pi) / (2 * math.pi) * NC) % NC for a in az]   # (column c's middle at -pi + c 2pi/NC: one
            # straight behind, one straight in front - between the legs)
            chains = {}
            for c in range(NC):
                ac = -math.pi + c * 2 * math.pi / NC   # (the column's own middle angle)
                J, r_prev = [], None
                for k in range(NS + 1):
                    zk = zt - dz * k
                    rs = [math.hypot(P_[i].x - HP.x, P_[i].y - HP.y) for i in range(len(P_)) if col_of[i] == c and abs(P_[i].z - zk) <= .6 * dz]
                    r = sum(rs) / len(rs) if rs else r_prev
                    if r is None:
                        break
                    J.append(Vector((HP.x + r * math.sin(ac), HP.y - r * math.cos(ac), zk)))
                    r_prev = r
                if len(J) == NS + 1 and sum(1 for i in range(len(P_)) if col_of[i] == c and P_[i].z < zt - .5 * dz) > 6:
                    chains[c] = J
            if chains:
                Wi = arm.matrix_world.inverted()
                bpy.context.view_layer.objects.active = arm
                bpy.ops.object.mode_set(mode="EDIT")
                eb = arm.data.edit_bones
                legs = {s: names.get(f"upleg_{s}") for s in "LR" if names.get(f"upleg_{s}") in eb}
                col_side = {}
                for c, J in chains.items():
                    # a column over a thigh hangs from that thigh (it goes with the leg, swinging round it: spring chains
                    # on the hips alone slid off a thigh coming forward and it went through the cloth); the middle ones,
                    # front and back between the legs, from the hips (the thighs push them as capsules)
                    ac = -math.pi + c * 2 * math.pi / NC
                    side = ("L" if math.sin(ac) > 0 else "R") if abs(math.sin(ac)) > .3 else None
                    parent = eb[legs[side]] if side in legs else eb[hb_.name]
                    col_side[c] = side if side in legs else None
                    for k in range(NS + 1):
                        b = eb.new(f"Hem_{c}_{k}")
                        b.head = Wi @ J[k]
                        b.tail = Wi @ (J[k + 1] if k < NS else J[k] + (J[k] - J[k - 1]) * .5)
                        b.parent = parent
                        b.use_connect = k > 0
                        parent = b
                bpy.ops.object.mode_set(mode="OBJECT")
                bpy.context.view_layer.objects.active = obj
                hg = {}
                cols = sorted(chains)
                Wm = arm.matrix_world
                leg_dx = max([abs((Wm @ arm.data.bones[legs[sd]].head_local).x - HP.x) for sd in legs] or [.05])
                for vi, p in enumerate(P_):
                    if p.z >= zt:
                        continue
                    t = (zt - p.z) / (zt - zb)
                    w = min(1., t / .25) ** 2 * (3 - 2 * min(1., t / .25))
                    if w <= 1e-4:
                        continue
                    x = (az[vi] + math.pi) / (2 * math.pi) * NC   # (between the two columns' middles round it)
                    c0 = int(math.floor(x)) % NC
                    c1, fc = (c0 + 1) % NC, x - math.floor(x)
                    wc = {cc: ww for cc, ww in ((c0, 1 - fc), (c1, fc)) if cc in chains and ww > 1e-4}
                    if not wc:   # (no chain either side: the nearest one round)
                        cn = min(cols, key=lambda cc: min(abs(cc - x) % NC, NC - abs(cc - x) % NC))
                        wc = {cn: 1.}
                    dx = p.x - HP.x   # (off the middle more than a quarter of the way to a thigh's axis: that thigh's columns
                    vs = "L" if dx > 0 else "R"   # only - half on the middle one, the thigh came forward through the cloth)
                    if abs(dx) > .25 * leg_dx and any(col_side.get(cc) == vs for cc in cols):
                        keep = {cc: ww for cc, ww in wc.items() if col_side.get(cc) == vs}
                        wc = keep or {min((cc for cc in cols if col_side.get(cc) == vs), key=lambda cc: min(abs(cc - x) % NC, NC - abs(cc - x) % NC)): 1.}
                    tw = sum(wc.values())
                    u = t * NS
                    k0 = min(int(u), NS - 1)
                    fk = u - k0
                    wk = {k0: 1 - fk, k0 + 1: fk} if k0 + 1 <= NS else {k0: 1.}
                    for g in list(mesh.vertices[vi].groups):   # its own weights (the thighs') by what the chain does not take
                        g.weight *= (1 - w)
                    for cc, wcc in wc.items():
                        for kk, wkk in wk.items():
                            x_ = w * wcc / tw * wkk
                            if x_ > 1e-4:
                                nm = f"Hem_{cc}_{kk}"
                                g = hg.get(nm) or obj.vertex_groups.new(name=nm)
                                hg[nm] = g
                                g.add([vi], x_, "ADD")
                bones = sorted(set(bones) | set(hg))
                hem_top = zt
                print("hem springs", len(chains), "chains", flush=True)
mesh.uv_layers.remove(mesh.uv_layers["pattern"])   # baked in: the game gets the one unwrap
mod = obj.modifiers.new("Armature", "ARMATURE")
mod.object = arm
obj.parent = arm
obj.matrix_parent_inverse = arm.matrix_world.inverted()



GRIP_DEG = {"finger": (60, 75, 55), "thumb": (25, 35, 35)}   # armour_gen_editor.html, SF3DEquip.Grip


def hold_pose(hold, fist):
    """The hands holding a weapon closed round it for the previews, as the editor's «Fist» and the game: the fist
    remembered in the markup (landmarks.fist_hand: each finger bone's turn and a knuckle's shift in the hand's frame),
    else each finger bent in its own plane towards the palm (GRIP_DEG)."""
    W, bones = arm.matrix_world, arm.data.bones

    def head(jid):
        n = names.get(jid)
        return W @ bones[n].head_local if n in bones else None

    arm.data.pose_position = "POSE"
    for s in hold:
        H, I, P, T = head(f"hand_{s}"), head(f"index1_{s}"), head(f"pinky1_{s}") or head(f"ring1_{s}"), head(f"thumb1_{s}")
        if not (H and I and P):
            continue
        across = (I - P).normalized()
        K = (I + P) / 2
        palm = across.cross((K - H).normalized()).normalized()
        if T and (T - H).dot(palm) < 0:
            palm = -palm
        F = Matrix((across, palm.cross(across).normalized(), palm)).transposed()   # the hand's frame: its columns
        hl = (K - H).length
        mine = {k: v for k, v in (fist or {}).items() if k.endswith("_" + s)}
        for f in ("thumb", "index", "middle", "ring", "pinky"):
            pbs = [arm.pose.bones.get(names.get(f"{f}{k}_{s}", "")) for k in (1, 2, 3)]
            if not pbs[0] or not pbs[1]:
                continue
            if not mine:   # the closed fingers' own plane: about the finger x the palm (the thumb towards the little finger)
                to = palm if f != "thumb" else (palm * .6 + (P - I).normalized() * .8).normalized()
                ax = (head(f"{f}2_{s}") - head(f"{f}1_{s}")).cross(to).normalized()
                degs = GRIP_DEG["thumb" if f == "thumb" else "finger"]
            prev_head, prev_rest, prev_R = None, None, None
            for k, pb in enumerate(pbs, 1):
                if pb is None:
                    break
                rest = W @ pb.bone.matrix_local
                if mine:
                    e = mine.get(f"{f}{k}_{s}") or {}
                    q = e.get("q") or [0, 0, 0, 1]
                    R = F @ Quaternion((q[3], q[0], q[1], q[2])).to_matrix() @ F.inverted()
                else:
                    R = Matrix.Rotation(math.radians(sum(degs[:k])), 3, ax)
                if k == 1:
                    loc = rest.translation + (F @ Vector(e["o"]) * hl if mine and e.get("o") else Vector())
                else:   # where its parent, turned, carries it
                    loc = prev_head + prev_R @ (rest.translation - prev_rest)
                target = Matrix.Translation(loc) @ (R @ rest.to_3x3()).to_4x4()
                pb.matrix = W.inverted() @ target
                bpy.context.view_layer.update()
                prev_head, prev_rest, prev_R = loc, rest.translation, R


def arms_two(turns):
    """The arms posed by the editor's turns (bone name -> its world turn from rest, glTF [x, y, z, w]), parents first,
    each bone at the head its posed parent carries it to (the fingers, closed before, ride along)."""
    A = Matrix(((1, 0, 0), (0, 0, -1), (0, 1, 0)))   # glTF -> Blender axes
    arm.data.pose_position = "POSE"
    W = arm.matrix_world
    todo = []
    for k, q in turns.items():
        n = real.get(k, k)
        if n in arm.pose.bones:
            todo.append((len(arm.pose.bones[n].bone.parent_recursive), n, q))
    for _, n, q in sorted(todo):
        pb = arm.pose.bones[n]
        bpy.context.view_layer.update()
        D = A @ Quaternion((q[3], q[0], q[1], q[2])).to_matrix() @ A.transposed()
        head_w = W @ pb.head
        rest = W.to_3x3() @ pb.bone.matrix_local.to_3x3()
        pb.matrix = W.inverted() @ (Matrix.Translation(head_w) @ (D @ rest).to_4x4())
    bpy.context.view_layer.update()


def rest_pose():
    for pb in arm.pose.bones:
        pb.matrix_basis.identity()
    arm.data.pose_position = "REST"
    bpy.context.view_layer.update()


# previews: the character with the piece, front and side, framed on it (the hands holding a weapon closed round it)
sc = bpy.context.scene
pv = job.get("preview")
if pv and kind == "weapon" and sides != ["C"]:
    two_side = (job.get("two") or "")[:1]
    hold_pose(sides + ([two_side] if two_side in ("L", "R") and two_side not in sides else []), job.get("fist"))
    if job.get("two_pose"):   # in both hands: the arms as the editor's «Fist» holds it - in front, the other hand on the haft
        arms_two(job["two_pose"])
if pv and kind in CLOTH_KINDS:   # a cloak is fitted over the arms hanging (a skirt beside them): so they are shown
    arms_down()
if pv:
    try:
        sc.render.engine = "BLENDER_EEVEE_NEXT"
    except TypeError:
        try:
            sc.render.engine = "BLENDER_EEVEE"
        except TypeError:
            pass
    sc.render.resolution_x, sc.render.resolution_y = 640, 640
    sc.world = sc.world or bpy.data.worlds.new("w")
    sc.world.use_nodes = True
    bg = next(n for n in sc.world.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs[0].default_value = (.55, .55, .58, 1)
    bg.inputs[1].default_value = .9
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
    sun.data.energy = 3.5
    sun.rotation_euler = (math.radians(50), math.radians(10), math.radians(30))
    sc.collection.objects.link(sun)
    skin = bpy.data.materials.new("skin")   # the character in one plain colour: the piece is what is looked at
    skin.use_nodes = True
    sb = next(n for n in skin.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    sb.inputs["Base Color"].default_value = (.42, .45, .32, 1)
    sb.inputs["Roughness"].default_value = .7
    for o in bpy.data.objects:
        if o.type == "MESH" and o is not obj:
            o.data.materials.clear()
            o.data.materials.append(skin)
    bpy.context.view_layer.update()   # (framed as posed: a weapon held in both hands is out in front)
    _ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    _me = _ev.to_mesh()
    pts = [_ev.matrix_world @ v.co for v in _me.vertices]
    _ev.to_mesh_clear()
    hx = (arm.matrix_world @ arm.data.bones[names["hips"]].head_local).x
    one = [p for p in pts if p.x > hx] if len(sides) > 1 else pts   # the close-up: the left one
    cd = bpy.data.cameras.new("c"); cd.type = "ORTHO"
    cam = bpy.data.objects.new("c", cd); sc.collection.objects.link(cam); sc.camera = cam
    for vn, eye, P_, k in (("front", Vector((0, -1, .12)), pts, 1.25), ("side", Vector((1, -.35, .12)), pts, 1.25),
                           ("close", Vector((.55, -1, .25)), one, 1.1)):
        lo = Vector([min(p[i] for p in P_) for i in range(3)])
        hi = Vector([max(p[i] for p in P_) for i in range(3)])
        c, size = (lo + hi) / 2, max((hi - lo).length, 1e-6)
        cd.ortho_scale = k * size
        cd.clip_start, cd.clip_end = size * 1e-3, size * 100
        eye.normalize()
        cam.location = c + eye * 6 * size
        cam.rotation_euler = (-eye).to_track_quat("-Z", "Y").to_euler()
        sc.render.filepath = f"{pv}_{vn}.png"
        bpy.ops.render.render(write_still=True)
    rest_pose()   # the mask and the export: at rest

if job.get("mask"):   # what of the body the piece hides (the game takes it away while it is on: body_mask.py)
    from body_mask import body_mask, held, where
    if mj.get("skin_mask") is not None:   # (hair, a beard: the editor's own - the skin under their base)
        keys = {tuple(int(c) for c in x) for x in mj["skin_mask"]}
    elif mj.get("limb_keep") is not None and kind in ("bracer", "greave", "cuisse", "rerebrace"):   # (their own smooth tube: the limb in it hidden but for
        from body_mask import limb_cover                                    # what is seen and a band round it, body_mask.limb_cover)
        zs = [(o.matrix_world @ v.co).z for o in body for v in o.data.vertices]
        keys = {tuple(x) for x in limb_cover(body, [obj], float(mj["limb_keep"]) / 1750 * (max(zs) - min(zs)), arm)}
        if kind in ("cuisse", "rerebrace", "bracer", "greave") and float(mj.get("press_in") or 0) > 0:   # (pressed in, not hidden: the limb's skin under it
            from body_mask import press_under                                      # 25 / 18 mm into it - no hole, a third of the skin out; the
            H_ = max(zs) - min(zs)                                                 # limb_cover mask left holes at an inner thigh)
            keys = {tuple(m) for m in press_under(body, [obj], float(mj["press_in"]) / 1750 * H_, 30 / 1750 * H_, by_bone=True)}
    else:
        keys = {tuple(x) for x in body_mask(body, [obj], cover=30, erode=int(job.get("mask_erode", 1)))}   # only what it really covers: no holes beside a strap or at a rim (a garment: more, job mask_erode)
        if mj.get("limb_keep") is not None and kind == "cuirass":   # (a cuirass keeps its own shape and this much skin round its edge:
            from body_mask import keep_band                          # the waist, the hips, the shoulder blades open far in the clips)
            zs = [(o.matrix_world @ v.co).z for o in body for v in o.data.vertices]
            keys = {tuple(x) for x in keep_band(body, [list(k) for k in keys], [obj], float(mj["limb_keep"]) / 1750 * (max(zs) - min(zs)))}
            if float(mj.get("press_in") or 0) > 0:   # (the skin under it pressed in instead of hidden: the belly came out through its rigid lower
                from body_mask import press_under   # edge in a step; pressed, it stays under it, and with nothing hidden no hole opens -
                H_ = max(zs) - min(zs)               # what was still hidden opened at its rim once the skin round it went in; 3 cm of fade)
                keys = {tuple(m) for m in press_under(body, [obj], float(mj["press_in"]) / 1750 * H_, 30 / 1750 * H_)}
            if mj.get("weld"):   # (the skin welded to the plate - body_weld.py, 2026-12-02, the user's: «stretch the skin in the bends where the
                import bmesh as _bmw  # armour joins it», «a reserve of skin, not joined right at its edge»: the skin under the plate's own faces on
                from body_weld import weld   # its weights, the reserve by the edge going over from its own to them; pressed as above all the same and
                H_ = max(zs) - min(zs)       # nothing hidden - measured on the rigid plate: press 750/79 skin out (hero/archer), weld 641/130, hidden
                wslots = {used.index(u) for u in (mj["weld"].get("slots") or []) if u in used}   # past the reserve 82/19 holes, this 419/55 and 0)
                po = obj.copy()
                po.data = obj.data.copy()
                bpy.context.scene.collection.objects.link(po)
                bw = _bmw.new()
                bw.from_mesh(po.data)
                _bmw.ops.delete(bw, geom=[f for f in bw.faces if f.material_index not in wslots], context="FACES")
                bw.to_mesh(po.data)
                bw.free()
                _deep, wd = weld(body, [po], float(mj["weld"].get("r_min", 12)) / 1750 * H_, float(mj["weld"].get("r_max", 60)) / 1750 * H_)
                bpy.data.objects.remove(po, do_unlink=True)
                if mj["weld"].get("shoulders"):   # (the collarbones held under a cap while it is worn: SF3DEquip.ShoulderCap;
                    _sh = dict(mj["weld"]["shoulders"])   # the bones' own names - the editor's three.js dropped mixamorig:'s «:»)
                    _ar = next((md.object for o in body for md in o.modifiers if md.type == "ARMATURE" and md.object), None)
                    if _ar is not None:
                        _nk = lambda n: "".join(c for c in n.lower() if c.isalnum())  # noqa: E731
                        _real = {_nk(b.name): b.name for b in _ar.data.bones}
                        _sh["pairs"] = [[_real.get(_nk(x), x), _real.get(_nk(y), y)] for x, y in _sh.get("pairs", [])]
                    wd["shoulders"] = _sh
                _wp = Path(job["mask"])   # (beside the mask: mask.json -> weld.json, <item>.mask.json -> <item>.weld.json)
                _wp.with_name(_wp.name.replace("mask.json", "weld.json")).write_text(json.dumps(wd), encoding="utf-8")
        elif kind in ("pauldron", "brayette", "tassets", "pelerine", "hauberk") and float(mj.get("press_in") or 0) > 0:
            from body_mask import press_under   # (a pauldron, a codpiece, tassets, a mail cape, a mail shirt: their body_mask masks left
            zs = [(o.matrix_world @ v.co).z for o in body for v in o.data.vertices]   # 360-3650 hole vertices in the clips; pressed
            H_ = max(zs) - min(zs)               # in by the bone line, nothing hidden - 0 holes, a half to a third of the skin out)
            keys = {tuple(m) for m in press_under(body, [obj], float(mj["press_in"]) / 1750 * H_, 30 / 1750 * H_, by_bone=True)}
    if hem_top is not None:   # (a hem on springs swings off the thighs: the skin under it stays - hidden it showed as holes)
        mz = (body[0].matrix_world.inverted() @ Vector((0, 0, hem_top))).z * 1000   # (the keys: mesh-local, glTF axes, mm)
        keys = {k for k in keys if k[1] >= mz}
    if mj.get("mask_free"):   # (a sleeve's end: the arm inside it left - the editor's clothPiece; within a thousandth: the import moves it)
        free = {(x + i, y + j, z + k) for x, y, z in (tuple(int(c) for c in q) for q in mj["mask_free"]) for i in (-1, 0, 1) for j in (-1, 0, 1) for k in (-1, 0, 1)}
        keys -= free
    head_b = arm.data.bones.get(names.get("head", ""))
    if job.get("style") == "coif" and head_b:
        # the hair goes under a coif (a bag round the head, the hair may be sculpted on the skin): on the head what it
        # holds round, and only that (an ear through it stays whole)
        Wa = arm.matrix_world
        HJ = Wa @ head_b.head_local
        eyes = [Wa @ arm.data.bones[names[f"eye_{s}"]].head_local for s in "LR" if names.get(f"eye_{s}") in arm.data.bones]
        E = sum(eyes, Vector()) / len(eyes) if len(eyes) == 2 else HJ
        hb = {head_b.name} | {b.name for b in head_b.children_recursive}
        keys -= {tuple(x) for x in where(body, hb, lambda q: True)}
        keys |= {tuple(x) for x in held(body, hb, [obj], Vector((HJ.x, HJ.y, E.z)))}
    if job.get("piece") == "coif" and head_b:   # a mail coif: the ears past the skull's sides go under its hood (as the editor's preview)
        from body_mask import _bvh
        Wa = arm.matrix_world
        HJ = Wa @ head_b.head_local
        neck_b = arm.data.bones.get(names.get("neck", ""))
        zn = (Wa @ neck_b.head_local).z if neck_b else HJ.z - .1
        hb = {head_b.name} | {b.name for b in head_b.children_recursive}
        tree = _bvh(body)
        def _half(z):
            ds = [tree.ray_cast(Vector((HJ.x, HJ.y, z)), Vector((sx, 0, 0)), 2.0) for sx in (1, -1)]
            ds = [h[3] for h in ds if h[0] is not None]
            return max(ds) if ds else None
        hs = {}
        def half(z):
            k = round(z, 3)
            if k not in hs:
                hs[k] = _half(k)
            return hs[k]
        keys |= {tuple(x) for x in where(body, hb, lambda q: q.z > zn and half(q.z) is not None and abs(q.x - HJ.x) >= 1.1 * half(q.z))}
    if job.get("piece") == "glove":   # the hand goes whole under a glove: it is smoother than the hand (a nail's edge would come through)
        for s in sides:
            hb = arm.data.bones.get(names.get(f"hand_{s}", ""))
            if hb:
                keys |= {tuple(x) for x in where(body, {hb.name} | {b.name for b in hb.children_recursive}, lambda q: True)}
    Path(job["mask"]).write_text(json.dumps([list(x) for x in sorted(keys)]), encoding="utf-8")

# the separate parts (a quiver's arrows) their own objects, «Wear_<item>__arrow_<k>»: the game shows as many as are left
extra = [home_obj] if home_obj else []   # (the cloak's grid of places goes along)
if "grp" in obj.data.attributes:
    bpy.context.view_layer.objects.active = obj
    while True:
        vals = [0] * len(obj.data.polygons)
        obj.data.attributes["grp"].data.foreach_get("value", vals)
        rest = sorted(set(vals) - {0})
        if not rest:
            break
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        me_ = obj.data   # only that group's faces (and their corners) selected: no leftovers of the unwrap's selections
        for x in (*me_.vertices, *me_.edges):
            x.select = False
        for p, v in zip(me_.polygons, vals):
            p.select = v == rest[0]
            if p.select:
                for vi in p.vertices:
                    me_.vertices[vi].select = True
        for e in me_.edges:
            e.select = me_.vertices[e.vertices[0]].select and me_.vertices[e.vertices[1]].select
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_mode(type="FACE")
        bpy.ops.mesh.separate(type="SELECTED")
        bpy.ops.object.mode_set(mode="OBJECT")
        new = next((o for o in bpy.context.selected_objects if o is not obj), None)
        if new is None:
            break
        new.name = f"Wear_{item}__arrow_{rest[0]}"
        new.data.attributes.remove(new.data.attributes["grp"])
        extra.append(new)
    obj.data.attributes.remove(obj.data.attributes["grp"])
for o in list(bpy.data.objects):   # the skeleton and the piece only
    if o.type == "MESH" and o is not obj and o not in extra:
        bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.object.select_all(action="DESELECT")
obj.select_set(True)
for o in extra:
    o.select_set(True)
arm.select_set(True)
bpy.context.view_layer.objects.active = arm
bpy.ops.export_scene.gltf(filepath=job["out"], export_format="GLB", use_selection=True, export_skins=True,
                          export_animations=False, export_influence_nb=8)
print("ARMOUR_GEN_OK " + json.dumps({"vertices": len(mesh.vertices), "bones": bones, "radius": round(R, 4),
                                     "sides": sides, "over_clothes": bool(mj.get("over_clothes")), "uvtex": UV_INFO}), flush=True)
