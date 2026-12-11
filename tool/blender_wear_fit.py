"""Runs INSIDE Blender (background): put a piece of armour on a landmark-rigged character as the editor placed it.

    blender -b -P blender_wear_fit.py -- job.json

job.json: {"character": rigged.glb, "armour": piece.glb, "out": out.glb, "item": name,
           "placements": [{"side": "L", "matrix": [16 floats, column-major, glTF space],
                           "limb": {"a": [x, y, z], "b": [x, y, z]} (the limb's two joints, glTF space),
                           "bone": name of the limb's bone,
                           "weights": {bone: weight} (instead of "limb": a rigid piece, the same weights everywhere),
                           "tight": [[x, y, z], ...] (the joints of neighbouring limbs: those sides fit closely)}, ...],
           "offset": gap to the skin (model units), "conform": 0..1, "rigidity": 0..1, "deforms": [...],
           "wall": {"k": wall thickness factor, "mid", "axis": the piece's tube axis in its own space},
           "rings": [{"c", "n", "r", "s", "b"}: openings drawn in, piece space],
           "under": [fitted.glb, ...]: pieces already put on that this one goes over,
           "keep_weights": true (a piece made in «Equipment: procedural», corrected by hand: it keeps its own weights,
                           is not fitted or pushed again, only moved and reshaped as the editor shows it),
           "mask_keep": its own mask.json (what it hid as made: ears under a helmet, hair under a coif) added to the new one,
           "report": path.json}

The editor (landmark_editor.html, mode «Броня») already placed each copy: along the limb between its joints, sized
to the limb's thickness, turned and nudged by the user. Here every copy gets that matrix (a mirrored copy has a
negative determinant: its faces are flipped back), then:
- fits the limb's shape: around the limb axis, in cells of (position along the limb, angle), the piece is scaled
  away from the axis so its inner wall clears the skin by the gap («conform» > 0 also draws loose cells in towards
  it). One smooth factor per cell moves the inner and the outer wall together, so the piece keeps its shape and
  wall thickness, instead of single vertices being snapped onto the skin;
- goes over the pieces in "under": where one of them lies on the limb, its outer wall counts as the skin there, so
  the new piece's inner wall clears it instead of cutting through it (a boot over a greave, a cuirass over a cuisse);
- takes its skin weights from the nearest point of the body, only from the limb's own bone, its parent and its
  children (a bracer must not follow the fingers or the torso), smooths them over the piece and, by «rigidity»,
  draws them towards the limb's own bone (1 = the piece moves as one with the bone);
- is exported with the character's skeleton only: the game puts it on the same skeleton by bone names.
"""
import json
import re
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector, kdtree
from mathutils.bvhtree import BVHTree
from mathutils.geometry import barycentric_transform
sys.path.insert(0, str(Path(__file__).resolve().parent))   # Blender does not put the script's folder on the path
from i18n import t as _t

job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))
report = {}
KEEP = bool(job.get("keep_weights"))
# «Заменить стопу» (a boot, a shoe): the body's skin moving mostly with the bones below the limb's own (the foot, the
# toes) goes into the mask whole, so the game shows the boot in the foot's place (a goblin's big toes stood out of a
# boot's flat toe). The boot's foot is as placed anyway (FOOT_T); its shaft is still fitted to the shin - left as
# placed, the shaft's dark inner rim showed through the goblin's thicker shin
REPLACE = bool(job.get("replace"))


def fail(msg):
    print("WEAR_FAIL " + msg, flush=True)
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
character_objs = set(bpy.data.objects)

# the armour as one plain mesh in world space (a skinned source loses its old skin: the vertices are its rest pose)
bpy.ops.import_scene.gltf(filepath=job["armour"])
new = [o for o in bpy.data.objects if o not in character_objs]
src_meshes = [o for o in new if o.type == "MESH" and not o.name.startswith("Icosphere")
              and not re.search(r"-(conv)?colonly$|-col$", o.name)]   # a collision hull of the export is no armour
if not src_meshes:
    fail(_t("blender.the_piece_s_file_has_no_mesh"))
for o in src_meshes:
    for m in list(o.modifiers):
        o.modifiers.remove(m)
    mw = o.matrix_world.copy()
    o.parent = None
    o.data = o.data.copy()
    o.data.transform(mw)
    o.matrix_world = Matrix()
    if not KEEP:
        o.vertex_groups.clear()
    if o.data.shape_keys:
        o.shape_key_clear()
new_names = [o.name for o in new]   # the join removes objects: keep names, not references
bpy.ops.object.select_all(action="DESELECT")
for o in src_meshes:
    o.select_set(True)
bpy.context.view_layer.objects.active = src_meshes[0]
if len(src_meshes) > 1:
    bpy.ops.object.join()
src = bpy.context.view_layer.objects.active
for n in new_names:
    o = bpy.data.objects.get(n)
    if o is not None and o is not src:
        bpy.data.objects.remove(o, do_unlink=True)

# glTF (Y up, +Z forward) -> Blender (Z up, -Y forward): x' = x, y' = -z, z' = y
CONV = Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))

# «Толщина стенки» (piece space, glTF; the same as the editor's wallGrid / wallApply): about the piece's own tube
# axis, in cells (12 along x 24 around), the inner wall is the nearest point to the axis; each vertex's depth above
# it is scaled by k, so the inner wall stays where the fit put it and only the outer surface moves
WALL_T, WALL_A = 12, 24


def wall_thickness(me, wall):
    k = float(wall.get("k", 1.0))
    a, m = Vector(wall["axis"]).normalized(), Vector(wall["mid"])
    p1 = (Vector((1, 0, 0)) if abs(a.x) < .9 else Vector((0, 0, 1))).cross(a).normalized()
    p2 = a.cross(p1)
    back = CONV.inverted()
    cyl = []
    for v in me.vertices:
        d = (back @ v.co) - m
        t = d.dot(a)
        rad = d - a * t
        cyl.append((t, math.atan2(rad.dot(p2), rad.dot(p1)), rad))
    t0 = min(c[0] for c in cyl)
    t1 = max(c[0] for c in cyl)
    t1 += 1e-9 * (1 + abs(t1))
    g = [None] * (WALL_T * WALL_A)
    for t, ang, rad in cyl:
        i = min(WALL_T - 1, int((t - t0) / (t1 - t0) * WALL_T))
        j = min(WALL_A - 1, int((ang + math.pi) / (2 * math.pi) * WALL_A))
        if g[i * WALL_A + j] is None or rad.length < g[i * WALL_A + j]:
            g[i * WALL_A + j] = rad.length
    for _ in range(WALL_T + WALL_A):   # empty cells: the mean of filled neighbours
        if None not in g:
            break
        upd = []
        for i in range(WALL_T):
            for j in range(WALL_A):
                if g[i * WALL_A + j] is not None:
                    continue
                nb = [g[ii * WALL_A + jj % WALL_A] for ii, jj in ((i - 1, j), (i + 1, j), (i, j - 1), (i, j + 1)) if 0 <= ii < WALL_T]
                nb = [x for x in nb if x is not None]
                if nb:
                    upd.append((i * WALL_A + j, sum(nb) / len(nb)))
        if not upd:
            break
        for idx, x in upd:
            g[idx] = x
    g = [0.0 if x is None else x for x in g]
    for v, (t, ang, rad) in zip(me.vertices, cyl):
        r = rad.length
        if r < 1e-12:
            continue
        x = min(WALL_T - 1.0, max(0.0, (t - t0) / (t1 - t0) * WALL_T - .5))
        i0 = int(x); i1 = min(WALL_T - 1, i0 + 1); fx = x - i0
        y = (ang + math.pi) / (2 * math.pi) * WALL_A - .5
        jf = math.floor(y); fy = y - jf; j0 = jf % WALL_A; j1 = (j0 + 1) % WALL_A
        rin = ((g[i0 * WALL_A + j0] * (1 - fy) + g[i0 * WALL_A + j1] * fy) * (1 - fx)
               + (g[i1 * WALL_A + j0] * (1 - fy) + g[i1 * WALL_A + j1] * fy) * fx)
        v.co = CONV @ ((back @ v.co) + rad * ((rin + (r - rin) * k) / r - 1))


_orig = [v.co.copy() for v in src.data.vertices]   # the handles' falloff is measured on the piece as it came
if job.get("wall") and abs(float(job["wall"].get("k", 1.0)) - 1) > 1e-3:
    wall_thickness(src.data, job["wall"])
report["wall"] = float((job.get("wall") or {}).get("k", 1.0))
# openings marked in the editor («Отверстие»): everything near the circle drawn towards its axis by s of its radius,
# a smooth falloff over the band b; measured on the piece as it came, as the editor's ringApply
for g in job.get("rings", []):
    c, n = CONV @ Vector(g["c"]), (CONV.to_3x3() @ Vector(g["n"])).normalized()
    r, s, b = float(g["r"]), float(g["s"]), float(g["b"])
    for v, o in zip(src.data.vertices, _orig):
        q = o - c
        h = q.dot(n)
        rad = q - n * h
        rho = rad.length
        if rho < 1e-12:
            continue
        d = math.hypot(h, rho - r)
        if d >= b:
            continue
        t = d / b
        v.co += rad * (-s * r * (1 - t * t * (3 - 2 * t)) / rho)
report["rings"] = len(job.get("rings", []))

# surface points pulled in the editor (piece space, glTF): the same smooth falloff as the editor's preview. _edited: how
# much each vertex was moved by hand (0..1, the falloff's weight) - the fit by the limb below does not draw those back
# in by «conform» (a cuirass's strap pulled out was pulled back onto the body by «Надеть»: the user, 2026-12-08); it
# still pushes them out of the skin
_edited = [0.0] * len(src.data.vertices)
for df in job.get("deforms", []):
    p, d, r = CONV @ Vector(df["p"]), CONV.to_3x3() @ Vector(df["d"]), float(df["r"])
    moved = d.length > 1e-9
    for k, (v, o) in enumerate(zip(src.data.vertices, _orig)):
        x = (o - p).length / r
        if x < 1:
            w = 1 - x * x * (3 - 2 * x)
            v.co += d * w
            if moved and w > _edited[k]:
                _edited[k] = w
report["deforms"] = len(job.get("deforms", []))

# a boot bent at the ankle onto the shin (the editor's bootBend: it stands upright, its sole flat on the floor, the
# shaft along the shin that leans at rest): above the ankle turned by the shin's lean, coming in over the shaft's
# lowest third. Piece space, glTF; after the points, as the editor
bend = job.get("bend")
if bend:
    A, up, u = CONV @ Vector(bend["a"]), (CONV.to_3x3() @ Vector(bend["up"])).normalized(), (CONV.to_3x3() @ Vector(bend["u"])).normalized()
    ang = up.angle(u, 0.0)
    if ang > 1e-3:
        ax = up.cross(u).normalized()
        top = max(((v.co - A).dot(up) for v in src.data.vertices), default=0.0)
        k = max(1e-6, top / 3)
        for v in src.data.vertices:
            d = v.co - A
            h = d.dot(up)
            if h > 0:
                t = min(1.0, h / k)
                v.co = A + Matrix.Rotation(ang * t * t * (3 - 2 * t), 3, ax) @ d
    report["bend_deg"] = round(math.degrees(ang), 1)

# the body at rest, for the fit and the weights
verts, tris, owner = [], [], []
for o in body:
    o.data.calc_loop_triangles()
    base = len(verts)
    verts += [o.matrix_world @ v.co for v in o.data.vertices]
    for t in o.data.loop_triangles:
        tris.append(tuple(base + i for i in t.vertices))
        owner.append((o, tuple(t.vertices)))
bvh = BVHTree.FromPolygons(verts, tris)

# «Закрытый шлем: уши и голова под ним не мешают» (the editor's tick on a helmet, job "head_hide": {"bone": the head's
# bone, "eyes": [L, R], "chin": the jaw's tip, glTF}): the head's skin out of the face - the ears, the top and the back
# of the head, what a closed helmet covers - neither shapes the fit (a goblin's ears widened a helmet into bumps or
# stood out through it) nor shows (into the body mask). The face in front - between the cheeks, from the brows to the
# chin, as far back as a little behind the eyes - is fitted against and seen as before (the user, 2026-12-11:
# «переднюю часть я бы не трогал, ее и должно быть видно»). The skin stays whole - taken out of it, the face was an open
# sheet and everything of the helmet behind it counted as under the skin, pushed out through it into spikes; its hidden
# triangles (HIDDEN_TRI) push nothing and widen nothing: a cell whose ray meets them, a vertex nearest to them, stays.
# The face is the region, and all the jaw (the skin the jaw's bone moves by a third or more: its back by the cheek too),
# and it is never hidden: the body mask hid it under a skull helmet's face plate whole - eyelids, nose, jaw gone, the
# eyes and the teeth hanging in the dark behind the eye holes and the cheek gap (the user: «челюсть, брови, нос, глаза -
# вот эту часть бы не удалял в закрытом шлеме»); its places are taken back out of the mask (face_keys)
HEAD_HIDE = job.get("head_hide") or None
FACE_W, FACE_BACK, FACE_UP, FACE_DOWN = 2.4, 1.2, 1.8, .8   # in half the eyes' distance: across, behind them, up, below the chin
head_keys, face_keys, HIDDEN_TRI = set(), set(), set()
if HEAD_HIDE:
    _hb = arm.data.bones.get(HEAD_HIDE.get("bone") or "") or next(
        (arm.data.bones.get(pl.get("bone") or "") for pl in job["placements"] if arm.data.bones.get(pl.get("bone") or "")), None)
    if _hb is not None:
        _fam = {_hb.name} | {c.name for c in _hb.children_recursive}
        _jb = arm.data.bones.get(HEAD_HIDE.get("jaw") or "") or next((c for c in _hb.children_recursive if "jaw" in c.name.lower()), None)
        _jaw = ({_jb.name} | {c.name for c in _jb.children_recursive}) if _jb is not None else set()
        _up = Vector((0, 0, 1))
        _eyes = [(CONV @ Vector(p).to_4d()).to_3d() for p in HEAD_HIDE.get("eyes") or []]
        if len(_eyes) == 2 and (_eyes[0] - _eyes[1]).length > 1e-6:
            _c = (_eyes[0] + _eyes[1]) / 2
            _e = (_eyes[0] - _eyes[1]).length / 2
            _side = _eyes[0] - _eyes[1]
        else:   # no eyes marked: the head's bone - its eyes about a third up it, as wide apart as a fifth of it
            _J, _T = arm.matrix_world @ _hb.head_local, arm.matrix_world @ _hb.tail_local
            _c, _e, _side = _J + (_T - _J) * .35, .2 * (_T - _J).length, Vector((1, 0, 0))
        _side.z = 0
        _side = _side.normalized() if _side.length > 1e-9 else Vector((1, 0, 0))
        _fwd = _up.cross(_side).normalized()
        if _fwd.y > 0:   # (Blender's front is -Y: glTF's +Z)
            _fwd = -_fwd
        _chin = (CONV @ Vector(HEAD_HIDE["chin"]).to_4d()).to_3d() if HEAD_HIDE.get("chin") else _c - _up * (2.4 * _e)
        _low = (_chin - _c).dot(_up) - FACE_DOWN * _e

        def _face(p):
            q = p - _c
            return abs(q.dot(_side)) < FACE_W * _e and q.dot(_fwd) > -FACE_BACK * _e and _low < q.dot(_up) < FACE_UP * _e

        _hid, _nface = [], 0   # _hid aligned with verts: the body's vertices in the order they were gathered
        for o in body:
            names = [g.name for g in o.vertex_groups]
            W = o.matrix_world
            for v in o.data.vertices:
                on = tot = jw = 0.0
                for g in v.groups:
                    tot += g.weight
                    if names[g.group] in _fam:
                        on += g.weight
                    if names[g.group] in _jaw:
                        jw += g.weight
                h = tot > 1e-9 and on / tot > .5   # the head's own skin (its bone and the jaw, the eyes... below it)
                key = (round(v.co.x * 1000), round(v.co.z * 1000), round(-v.co.y * 1000))   # (body_mask's: at rest, x z -y)
                if h and (jw / tot > .3 or _face(W @ v.co)):
                    h = False
                    _nface += 1
                    face_keys.add(key)
                _hid.append(h)
                if h:
                    head_keys.add(key)
        HIDDEN_TRI = {k for k, t in enumerate(tris) if all(_hid[i] for i in t)}
        report["head_hidden"] = len(head_keys)
        report["head_face_kept"] = _nface


def skin_of(idx, words):
    """The share of a body triangle's weight on the bones whose names have one of the words (Arm, Hand: the arms)."""
    o, tv = owner[idx]
    names = [g.name for g in o.vertex_groups]
    on = tot = 0.0
    for vi in tv:
        for g in o.data.vertices[vi].groups:
            tot += g.weight
            if any(w in names[g.group] for w in words):
                on += g.weight
    return on / tot if tot > 1e-9 else 0.0

# the pieces this one goes over, as they are put on (the rest pose: their skinned meshes as stored)
under_bvh = None
before = set(bpy.data.objects)
uv, ut = [], []
for path in job.get("under") or []:
    if not Path(path).exists():
        continue
    bpy.ops.import_scene.gltf(filepath=path)
    added = [o for o in bpy.data.objects if o not in before]
    before |= set(added)
    for o in added:
        if o.type != "MESH":
            continue
        o.data.calc_loop_triangles()
        base = len(uv)
        uv += [o.matrix_world @ v.co for v in o.data.vertices]
        ut += [tuple(base + i for i in t.vertices) for t in o.data.loop_triangles]
    for o in added:
        bpy.data.objects.remove(o, do_unlink=True)
if ut:
    under_bvh = BVHTree.FromPolygons(uv, ut)
report["under"] = len(job.get("under") or [])
offset = float(job.get("offset", 0.0))
conform = min(1.0, max(0.0, float(job.get("conform", 0.0))))
rigidity = min(1.0, max(0.0, float(job.get("rigidity", 0.0))))

# ---------------------------------------------------------------- fitting the limb's shape
NT, NA = 16, 24   # cells along the limb and around it
FOOT_T = .08   # a boot: below this share of the shin up from the ankle it is the foot part (not fitted, not pushed)
# a boot's shaft widened by this much at most, and not pushed out vertex by vertex: an oval shin in a round shaft had
# the shaft's top widened by half and the push swelled it further - «blown up». A closed boot keeps its look; the
# shin it still cuts is hidden by the body mask (body_mask: skin just through a piece goes)
BOOT_WIDEN = 1.2
BOOT_SHOW = .5   # the skin under the shaft's upper half (ankle to rim) is not taken away: seen down the opening
BOOT_RIM = .2    # ... and in the rim's own band (its top fifth) none of it, whatever rays say


class Limb:
    """Cylinder coordinates about the limb axis: t along it (0 at joint a, 1 at joint b), angle, distance."""

    def __init__(self, a, b):
        self.a, self.len = a, (b - a).length
        self.u = (b - a) / self.len
        self.p1 = (Vector((1, 0, 0)) if abs(self.u.x) < .9 else Vector((0, 0, 1))).cross(self.u).normalized()
        self.p2 = self.u.cross(self.p1)

    def cyl(self, co):
        d = co - self.a
        t = d.dot(self.u)
        rad = d - self.u * t
        return t / self.len, math.atan2(rad.dot(self.p2), rad.dot(self.p1)), rad

    def axis(self, t):
        return self.a + self.u * (t * self.len)

    def out(self, ang):
        return self.p1 * math.cos(ang) + self.p2 * math.sin(ang)


def fill(grid):
    """Empty cells (None) take the mean of their filled neighbours, repeatedly; the angle wraps around."""
    for _ in range(NT + NA):
        holes = [(i, j) for i in range(NT) for j in range(NA) if grid[i][j] is None]
        if not holes:
            break
        upd = {}
        for i, j in holes:
            nb = [grid[ii][(j + dj) % NA] for ii, dj in ((i - 1, 0), (i + 1, 0), (i, -1), (i, 1)) if 0 <= ii < NT]
            nb = [x for x in nb if x is not None]
            if nb:
                upd[(i, j)] = sum(nb) / len(nb)
        if not upd:
            break
        for (i, j), x in upd.items():
            grid[i][j] = x
    return [[1.0 if x is None else x for x in row] for row in grid]


def soften(grid, keep_max=True):
    """Max over the 3x3 neighbourhood (so no cell drops below what it needs), then a 1-2-1 blur, twice."""
    for _ in range(2):
        if keep_max:
            grid = [[max(grid[ii][(j + dj) % NA] for ii in (i - 1, i, i + 1) if 0 <= ii < NT for dj in (-1, 0, 1))
                     for j in range(NA)] for i in range(NT)]
        grid = [[sum(w * grid[min(NT - 1, max(0, i + di))][(j + dj) % NA]
                     for di, dj, w in ((0, 0, 4), (-1, 0, 2), (1, 0, 2), (0, -1, 2), (0, 1, 2),
                                       (-1, -1, 1), (-1, 1, 1), (1, -1, 1), (1, 1, 1))) / 16
                 for j in range(NA)] for i in range(NT)]
    return grid


def scale_radially(me, limb, t0, t1, grid):
    """Every vertex moves away from (or towards) the limb axis by the factor of its cell, bilinear between cells."""
    for v in me.vertices:
        t, ang, rad = limb.cyl(v.co)
        x = min(NT - 1.0, max(0.0, (t - t0) / (t1 - t0) * NT - .5))
        y = (ang + math.pi) / (2 * math.pi) * NA - .5
        i0, j0 = int(x), math.floor(y)
        fx, fy = x - i0, y - j0
        i1, j0, j1 = min(NT - 1, i0 + 1), j0 % NA, (j0 + 1) % NA
        f = ((grid[i0][j0] * (1 - fy) + grid[i0][j1] * fy) * (1 - fx) + (grid[i1][j0] * (1 - fy) + grid[i1][j1] * fy) * fx)
        v.co += rad * (f - 1)


def cell(limb, t0, t1, co):
    t, ang, rad = limb.cyl(co)
    i = min(NT - 1, max(0, int((t - t0) / (t1 - t0) * NT)))
    j = min(NA - 1, int((ang + math.pi) / (2 * math.pi) * NA))
    return i, j, rad.length


def centred(limb):
    """The limb's real middle line: the joints of a markup sit off the middle of the flesh (often by a fifth of the
    limb's radius), so the centres of the skin around the bone are found slice by slice and a line is fitted to them.
    Fitting about the joint line instead leaves air on one side and presses the piece onto the other."""
    centres = []
    for i in range(9):
        t = .1 + .8 * i / 8
        o = limb.axis(t)
        hits = [h[0] for j in range(24) for h in [bvh.ray_cast(o, limb.out(j / 24 * 2 * math.pi), limb.len)] if h[0] is not None]
        if len(hits) >= 18:
            centres.append(sum(hits, Vector()) / len(hits))
    if len(centres) < 3:
        return limb
    c = sum(centres, Vector()) / len(centres)
    d = limb.u.copy()
    for _ in range(20):   # the main direction of the centres (power iteration on their spread), started at the bone
        w = sum(((p - c) * (p - c).dot(d) for p in centres), Vector())
        if w.length < 1e-12:
            break
        d = w.normalized()
    if d.dot(limb.u) < 0:
        d = -d
    if d.dot(limb.u) < .9:   # a bent or stubby limb: keep the bone's direction, move only to the middle
        d = limb.u
    a, b = limb.a, limb.a + limb.u * limb.len
    return Limb(c + d * (a - c).dot(d), c + d * (b - c).dot(d))


def under_outer(o, d, skin_d, near_r):
    """Where the pieces underneath reach along the ray from the limb axis: the outer wall of the first shell met,
    if that shell lies on this limb (less than a limb radius of air between the skin and it, on this ray: the axis
    is off the middle of a thin shin, so a fixed distance from it would drop one side); None otherwise. A shell on
    another limb (the other leg's greave) is farther and does not count."""
    if under_bvh is None:
        return None
    hits, start, gone = [], o.copy(), 0.0
    for _ in range(12):
        h = under_bvh.ray_cast(start, d, 4 * near_r)
        if h[0] is None:
            break
        gone += h[3]
        hits.append(gone)
        step = 1e-4 * near_r
        start = h[0] + d * step
        gone += step
    if not hits or hits[0] - skin_d > near_r:
        return None
    outer = hits[0]
    for x in hits[1:]:   # the same shell: its walls close together (a gap of air under a skirt ends it)
        if x - outer > .45 * near_r:
            break
        outer = x
    return outer


def fit_limb(me, limb, tight=(), foreign=(), tube=True):
    """Scale the piece about the limb's middle line, cell by cell, so its inner wall clears the skin by the offset.
    tight: the joints of neighbouring limbs, a cuirass's shoulder joints: the cells facing them are drawn in onto the
    skin fully, whatever «conform» is (a loose side stands out when the arm is raised), and there the body's own side
    ends short of the joint: skin farther out on such a ray is the arm's (the shoulder's ball).
    foreign: bone name words of other limbs: skin mostly weighted to them is not this limb's (a ray from the spine
    through the armpit meets the arm, and the cuirass was widened to wrap it); it is not pushed out of either."""
    shift = (centred(limb).axis(.5) - limb.axis(.5)).length
    limb = centred(limb)
    tdir = []   # (direction across the axis, distance of the joint from the axis)
    for J in tight:
        t, ang, rad = limb.cyl(J)
        if rad.length > 1e-9:
            tdir.append((rad.normalized(), rad.length))
    ts = [limb.cyl(v.co)[0] for v in me.vertices]
    t0, t1 = min(ts), max(ts)
    if t1 - t0 < 1e-6:
        return {}
    t1 += 1e-6
    skin = [[None] * NA for _ in range(NT)]
    # the inner wall on the same ray as the skin: the drawing in goes by it (the nearest vertex of a cell is often a
    # rim or a rivet bent inwards, and the wall beside it stands well off the skin); widening goes by the nearest one
    wall = [[None] * NA for _ in range(NT)]
    free = [[False] * NA for _ in range(NT)]   # the ray met the head hidden under a closed helmet: kept as placed
    own = BVHTree.FromPolygons([v.co.copy() for v in me.vertices], [tuple(p.vertices) for p in me.polygons])
    for i in range(NT):
        o = limb.axis(t0 + (i + .5) / NT * (t1 - t0))
        for j in range(NA):
            d = limb.out(-math.pi + (j + .5) / NA * 2 * math.pi)
            hit = bvh.ray_cast(o, d, limb.len)
            if hit[0] is not None and hit[2] in HIDDEN_TRI:
                free[i][j] = True
            elif hit[0] is not None and not (foreign and skin_of(hit[2], foreign) > .5) \
                    and not any(d.dot(td) > .8 and hit[3] > .85 * rj for td, rj in tdir):
                skin[i][j] = hit[3]
            hit = own.ray_cast(o, d, limb.len)
            if hit[0] is not None:
                wall[i][j] = hit[3]
    # a ray that ran far is not this limb's skin (from the foot up inside the shin, along the arm into the torso):
    # such cells are unknown and take their neighbours' factor, or the piece would be stretched into a spike
    near = sorted(x for row in skin for x in row if x is not None)
    if near:
        far = 2.5 * near[len(near) // 2]
        skin = [[x if x is not None and x <= far else None for x in row] for row in skin]
    # the inner wall: the vertices nearest to the axis in each cell, but not deeper than 3/4 of the skin's distance:
    # that is what is left of a cap or a membrane across the tube (a closed image-to-3D piece opened up), hidden inside
    # the limb; counted, it blew the piece's ends up into a funnel (pieces with a real inner side have none there)
    # Not the very nearest vertex either but the tenth percentile of the cell: a few ragged bits poking in (a torn
    # rim) do not widen the whole cell; what is left of them is pushed out below with its neighbours
    rs, junk = [[[] for _ in range(NA)] for _ in range(NT)], set()
    for v in me.vertices:
        i, j, r = cell(limb, t0, t1, v.co)
        if tube and skin[i][j] and r < .75 * skin[i][j]:   # not a boot: its rays from the shin meet the foot
            junk.add(v.index)
        elif r > 1e-9:
            rs[i][j].append(r)
    inner = [[sorted(c)[len(c) // 10] if c else None for c in row] for row in rs]
    edited = [[0.0] * NA for _ in range(NT)]   # the cells the editor's points moved: kept as shaped, not drawn in
    for v in me.vertices:
        e = _edited[v.index] if v.index < len(_edited) else 0.0
        if e > 0:
            i, j, _r = cell(limb, t0, t1, v.co)
            edited[i][j] = max(edited[i][j], e)
    # the pieces underneath: where one lies on the limb, its outer wall is the surface to clear
    over = 0
    if under_bvh is not None and near:
        med = near[len(near) // 2]
        for i in range(NT):
            o = limb.axis(t0 + (i + .5) / NT * (t1 - t0))
            for j in range(NA):
                if skin[i][j] is None:
                    continue
                u = under_outer(o, limb.out(-math.pi + (j + .5) / NA * 2 * math.pi), skin[i][j], med)
                if u is not None and u > skin[i][j]:
                    skin[i][j] = u
                    over += 1
    need, want = [[None] * NA for _ in range(NT)], [[None] * NA for _ in range(NT)]
    side = [max([0.0] + [min(1.0, max(0.0, (limb.out(-math.pi + (j + .5) / NA * 2 * math.pi).dot(d) - .5) / .4)) for d, _ in tdir])
            for j in range(NA)]   # 1 within about 25° of a neighbour's direction, 0 from 60° off
    for i in range(NT):
        for j in range(NA):
            if inner[i][j] and skin[i][j]:
                f = (skin[i][j] + offset) / inner[i][j]
                c = (conform + (1 - conform) * side[j]) * (1 - edited[i][j])
                need[i][j] = f if f > 1 else 0.0                        # never inside the skin (a loose cell needs nothing)
                fw = (skin[i][j] + offset) / wall[i][j] if wall[i][j] and wall[i][j] >= .75 * skin[i][j] else f
                want[i][j] = f if f > 1 else 1 + c * (min(1.0, fw) - 1)   # loose cells drawn in by «conform»
            elif free[i][j]:   # (over the hidden head: needs nothing, drawn in by nothing - not filled from the face's cells)
                need[i][j], want[i][j] = 0.0, 1.0
    # a row with no skin around it (above the top of a head under a helmet's dome, past the end of a limb) stays as
    # it is: filled from its neighbours it would take their widening and blow the dome up into a brim. A boot's foot
    # (below the ankle - tube False: the limb is the shin, a = the ankle) is no tube round the shin's axis: its rays
    # meet the instep and the heel, and widening those rows blew hero_armor_10 up by a third (0.113 -> 0.15 wide,
    # 0.20 -> 0.27 long); it keeps the shape the editor gave it - the foot inside is hidden by the body mask
    foot_rows = set()
    if not tube:
        foot_rows = {i for i in range(NT) if t0 + (i + .5) / NT * (t1 - t0) < FOOT_T}
    for i in range(NT):
        if all(x is None for x in skin[i]) or i in foot_rows:
            need[i] = [1.0] * NA
            want[i] = [1.0] * NA
    # the cells that must widen keep their need through the smoothing (max first); the rest follow «conform» only,
    # so a widening near the elbow does not spread over the whole piece (a loose cell's need is 0, not 1: with 1 the
    # max below kept every cell at least as wide as it was, and «conform» never drew anything in)
    cap = 1.8 if tube else BOOT_WIDEN
    own = [[min(cap, n) for n in row] for row in fill(need)]
    need = soften([row[:] for row in own])
    # a cell the points moved needs only its own widening (out of the skin), not its neighbours' spread over it: a
    # cuirass's edge pulled in at the waist was pushed back out by the wider cells beside it
    need = [[n + (o - n) * edited[i][j] for j, (n, o) in enumerate(zip(rn, ro))] for i, (rn, ro) in enumerate(zip(need, own))]
    want = soften([[min(cap, max(.6, w)) for w in row] for row in fill(want)], keep_max=False)
    grid = [[max(w, n) for w, n in zip(rw, rn)] for rw, rn in zip(want, need)]
    scale_radially(me, limb, t0, t1, grid)
    # what is still too close (the skin varies inside a cell, or the limb is no tube there, as at the ankle under
    # a shoe): pushed out along the skin's normal, not away from the axis. Not a boot: each vertex under the skin went
    # out as far as it needed (no cap), its foot swelled at the toe and its shaft in bumps; a closed boot keeps its
    # look, the shin and the foot it still cuts are hidden by the body mask
    left = push_out(me, .6 * near[len(near) // 2] if near else .1 * limb.len, foreign=foreign, skip=junk) if tube else 0   # about the limb's radius
    rep = {"close_to_skin": left, "axis_shift": round(shift / max(limb.len, 1e-9), 3), "over_cells": over, "inside_limb": len(junk)}
    # a piece underneath can stand off the limb farther than a cell may widen (a bulky greave under a boot that
    # hugs the shin): what is still under it moves out along the ray from the axis, spread like the skin push
    if under_bvh is not None and near:
        rep["inside_under"] = push_out(me, .6 * near[len(near) // 2], under_need(limb, near[len(near) // 2]), skip=junk)
    return rep


def under_need(limb, med):
    """The push for a vertex still under a piece underneath: along the ray from the limb axis through it, out to that
    piece's outer wall plus the gap; None when it is clear (or no piece underneath lies on this limb there)."""
    def need(co):
        t, ang, rad = limb.cyl(co)
        r = rad.length
        if r < 1e-9:
            return None
        d = rad / r
        o = co - rad
        h = bvh.ray_cast(o, d, 4 * med)
        u = under_outer(o, d, h[3] if h[0] is not None else r, med)
        if u is None or r - u >= offset:
            return None
        return d * (offset - (r - u))
    return need


def cap_under_need(J, near_r):
    """under_need for a pauldron: along the ray from its shoulder joint through the vertex."""
    def need(co):
        d = co - J
        r = d.length
        if r < 1e-9:
            return None
        d = d / r
        h = bvh.ray_cast(J, d, r + 4 * near_r)
        u = under_outer(J, d, h[3] if h[0] is not None else r, near_r)
        if u is None or r - u >= offset:
            return None
        return d * (offset - (r - u))
    return need


def hang_out(me, hang):
    """A ready thing hung on a belt (the editor's «На поясе»): moved whole along its way out (hang["dir"], glTF) until it
    clears the skin and the pieces it lies over (job "under": the belt, the clothes under it) by hang["gap"] - pushed
    vertex by vertex it would be dented; it keeps its shape, as SF3DEquip moves a scabbard, a hip quiver out over the
    clothes. Rays from out past each vertex back in: the first surface met that is at it or out past it (not farther
    out than half the thing: an arm hanging by) sets how far. Returns how far it went (model units)."""
    d = (CONV.to_3x3() @ Vector(hang["dir"])).normalized()
    gap = float(hang.get("gap", 0.0))
    trees = [t for t in (bvh, under_bvh) if t is not None]
    if not trees or not len(me.vertices):
        return 0.0
    lo = Vector([min(v.co[i] for v in me.vertices) for i in range(3)])
    size = (Vector([max(v.co[i] for v in me.vertices) for i in range(3)]) - lo).length
    need = 0.0
    for k in range(0, len(me.vertices), max(1, len(me.vertices) // 4000)):
        co = me.vertices[k].co
        for t in trees:
            hit = t.ray_cast(co + d * size, -d, 2 * size)
            if hit[0] is not None:
                ts = (hit[0] - co).dot(d)
                if -gap < ts < .5 * size:
                    need = max(need, ts + gap)
    if need > 0:
        for v in me.vertices:
            v.co += d * need
    return need


def push_out(me, radius, need_of=None, rigid=False, foreign=(), skip=()):
    """Stage 2: what is under the skin or nearer than the offset moves out along the normal of the nearest skin
    point (or by need_of(co): a push vector or None). The push of every vertex spreads over its neighbours within the radius (on a sample of at most ~3000
    points, with a smooth falloff), so the inner and the outer wall move together and the piece keeps its shape
    instead of single vertices being snapped onto the skin. A few rounds; returns how many vertices are still too
    close."""
    n = len(me.vertices)
    sample = list(range(0, n, max(1, n // 3000)))
    kd = kdtree.KDTree(len(sample))
    for k, vi in enumerate(sample):
        kd.insert(me.vertices[vi].co, k)
    kd.balance()
    left = 0
    for _ in range(4):
        need = {}
        for v in me.vertices:
            if v.index in skip:   # left inside the limb on purpose (a cap's remnant): pushed out it spreads into a brim
                continue
            if need_of is not None:
                p = need_of(v.co)
                if p is not None:
                    need[v.index] = p
                continue
            loc, nrm, idx, dist = bvh.find_nearest(v.co)
            if loc is None or idx in HIDDEN_TRI or (foreign and skin_of(idx, foreign) > .5):   # another limb's skin (an arm
                continue   # by a cuirass), the head under a closed helmet (HEAD_HIDE: hidden, it pushes nothing)
            gap = (v.co - loc).dot(nrm)
            if gap < offset:
                need[v.index] = nrm * (offset - gap)
        left = sum(1 for d in need.values() if d.length > .5 * offset)
        if not need:
            break
        # each sample takes the strongest push near it (scaled by the falloff), then every vertex blends the pushes
        # of its four nearest samples, plus whatever it still needs itself along its own normal
        kd_need = kdtree.KDTree(len(need))
        for k, vi in enumerate(need):
            kd_need.insert(me.vertices[vi].co, vi)
        kd_need.balance()
        at = []
        for vi in sample:
            best = Vector()
            for co, k, d in kd_need.find_range(me.vertices[vi].co, radius):
                w = 1 - (d / radius) ** 2
                if need[k].length * w > best.length:
                    best = need[k] * w
            at.append(best)
        for v in me.vertices:
            acc, tot = Vector(), 0.0
            for co, k, d in kd.find_n(v.co, 4):
                w = 1 / (d + 1e-6 * radius)
                acc += at[k] * w
                tot += w
            move = acc / tot if tot else Vector()
            own = None if rigid else need.get(v.index)   # a rigid piece only moves with its neighbourhood
            if own is not None:
                u = own.normalized()
                move += u * max(0.0, own.length - move.dot(u))
            v.co += move
        kd = kdtree.KDTree(len(sample))   # the sample moved with the piece
        for k, vi in enumerate(sample):
            kd.insert(me.vertices[vi].co, k)
        kd.balance()
    return left


def bone_family(name, up=True):
    """The limb's own bone, its parent and everything below it: the bones a piece on this limb may follow."""
    b = arm.data.bones.get(name)
    if b is None:
        return None
    fam = {b.name} | {c.name for c in b.children_recursive}
    if b.parent and up:   # up=False: a boot follows the shin and the foot, not the thigh above the knee
        fam.add(b.parent.name)
    # a piece on the body (a cuirass on the spine, a helmet) does not follow the arms or the legs below it: those are
    # limbs of their own; a piece on a limb keeps its limb's bones
    LIMB = ("Arm", "Hand", "UpLeg", "Leg", "Foot", "Toe")
    if not any(w in b.name for w in LIMB):
        fam = {n for n in fam if not any(w in n for w in LIMB)}
    return fam


def skin_weights(o, me, main, radius, allowed=None, up=True):
    """Nearest body point (barycentric, by vertex group), only the limb's bones (or the given ones: the bones a piece
    placed by the skeleton was weighted to), smoothed over the piece within the radius, then drawn towards the main
    bone by the rigidity. Returns the bone names used."""
    fam = bone_family(main, up) if main else (set(allowed) & {b.name for b in arm.data.bones}) or None if allowed else None
    raw = []
    for v in me.vertices:
        acc = {}
        loc, nrm, idx, dist = bvh.find_nearest(v.co)
        if loc is not None:
            bo, tv = owner[idx]
            a, b, c = (bo.matrix_world @ bo.data.vertices[i].co for i in tv)
            bc = barycentric_transform(loc, a, b, c, Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1)))
            for w, vi in zip(bc, tv):
                for g in bo.data.vertices[vi].groups:
                    name = bo.vertex_groups[g.group].name
                    if fam is None or name in fam:
                        acc[name] = acc.get(name, 0.0) + max(0.0, w) * g.weight
        tot = sum(acc.values())
        raw.append({k: w / tot for k, w in acc.items()} if tot > 1e-6 else ({main: 1.0} if fam and main else {}))
    if fam and radius > 0:   # a piece is stiffer than skin: weights averaged over nearby points of the piece
        # on a sample of at most ~3000 points (a whole-arm piece has 55k vertices), then every vertex blends its
        # four nearest samples
        n = len(me.vertices)
        sample = list(range(0, n, max(1, n // 3000)))
        kd = kdtree.KDTree(len(sample))
        for k, vi in enumerate(sample):
            kd.insert(me.vertices[vi].co, k)
        kd.balance()
        smooth = []
        for vi in sample:
            acc, tot = {}, 0.0
            for co, k, d in kd.find_range(me.vertices[vi].co, radius):
                w = 1 - (d / radius) ** 2
                tot += w
                for name, x in raw[sample[k]].items():
                    acc[name] = acc.get(name, 0.0) + w * x
            smooth.append({nm: x / tot for nm, x in acc.items()} if tot else raw[vi])
        out = []
        for v in me.vertices:
            acc, tot = {}, 0.0
            for co, k, d in kd.find_n(v.co, 4):
                w = 1 / (d + 1e-6 * radius)
                tot += w
                for name, x in smooth[k].items():
                    acc[name] = acc.get(name, 0.0) + w * x
            out.append({nm: x / tot for nm, x in acc.items()})
        raw = out
    groups = {}
    for v, acc in zip(me.vertices, raw):
        if fam and main and rigidity > 0:
            acc = {n: x * (1 - rigidity) for n, x in acc.items()}
            acc[main] = acc.get(main, 0.0) + rigidity
        top = sorted(acc.items(), key=lambda kv: -kv[1])[:4]
        tot = sum(w for _, w in top) or 1.0
        for name, w in top:
            if w / tot < 1e-3:
                continue
            g = groups.get(name) or o.vertex_groups.new(name=name)
            groups[name] = g
            g.add([v.index], w / tot, "REPLACE")
    return sorted(groups)


# «Надеть как есть» (the editor's checkbox, job "as_is"): the shape exactly as the editor shows it - no fit by the skin,
# no push out of it or over the pieces underneath; only the weights (the user, 2026-12-09: «подмышкой всегда часть
# доспеха будет в коже, селяви, геометрия не подходит … запекание должно быть как на скрине»)
AS_IS = bool(job.get("as_is"))
pieces = []
for pl in job["placements"]:
    m = pl["matrix"]
    mg = Matrix([[m[c * 4 + r] for c in range(4)] for r in range(4)])   # column-major -> rows
    mb = CONV @ mg @ CONV.inverted()
    me = src.data.copy()
    me.transform(mb)
    if mb.determinant() < 0:   # a mirrored copy: turn the faces back outward
        bm = bmesh.new(); bm.from_mesh(me)
        bmesh.ops.reverse_faces(bm, faces=bm.faces[:])
        bm.to_mesh(me); bm.free()
    o = bpy.data.objects.new(f"Wear_{job.get('item', 'item')}_{pl.get('side', 'L')}", me)
    bpy.context.scene.collection.objects.link(o)
    rep = {"vertices": len(me.vertices)}
    limb = None
    if KEEP:   # its own weights: the mesh's groups by the same names, in the same order
        for g in src.vertex_groups:
            o.vertex_groups.new(name=g.name)
        used = {g.group for v in me.vertices for g in v.groups if g.weight > 1e-3}
        rep["bones"] = [g.name for g in o.vertex_groups if g.index in used]
    elif pl.get("limb"):
        limb = Limb((CONV @ Vector(pl["limb"]["a"]).to_4d()).to_3d(), (CONV @ Vector(pl["limb"]["b"]).to_4d()).to_3d())
        tight = [(CONV @ Vector(p).to_4d()).to_3d() for p in pl.get("tight") or []]   # glTF -> Blender
        if not AS_IS:
            rep.update(fit_limb(me, limb, tight, ("Arm", "Hand") if tight else (), pl.get("follow") != "down"))
    elif pl.get("hang"):   # a ready thing on a belt: out over the belt and the clothes whole (hang_out), rigid (its weights)
        lo = Vector([min(v.co[i] for v in me.vertices) for i in range(3)])
        size = (Vector([max(v.co[i] for v in me.vertices) for i in range(3)]) - lo).length
        if not AS_IS:
            rep["moved_out"] = round(hang_out(me, pl["hang"]), 5)
    else:   # placed by the skeleton in the editor (a boot, a whole arm), or a pauldron: no limb axis, only the push
        # along the normal (a pauldron is rigid: its push spreads over a third of it, so it moves rather than dents)
        lo = Vector([min(v.co[i] for v in me.vertices) for i in range(3)])
        size = (Vector([max(v.co[i] for v in me.vertices) for i in range(3)]) - lo).length   # the piece's diagonal
        if not AS_IS:
            rep["close_to_skin"] = push_out(me, max((.3 if pl.get("weights") else .08) * size, 1e-6), rigid=bool(pl.get("weights")))
        if not AS_IS and under_bvh is not None and pl.get("joint"):   # a pauldron over a cuirass's straps
            J = (CONV @ Vector(pl["joint"]).to_4d()).to_3d()
            rep["inside_under"] = push_out(me, .3 * size, cap_under_need(J, float(pl.get("r", .1 * size))), rigid=True)
    if AS_IS:
        rep["as_is"] = True
    me.update()
    radius = 0.0
    if KEEP:
        pass
    elif limb:   # about half the limb's thickness: the piece bends smoothly, never vertex by vertex
        rs = sorted(limb.cyl(v.co)[2].length for v in me.vertices)
        radius = min(.5 * rs[len(rs) // 2], .25 * limb.len)
    else:      # by the skeleton: a tenth of the piece, so a boot still bends at the ankle
        radius = .1 * size
    if KEEP:
        pass
    elif pl.get("weights"):   # the same weights for every vertex (a pauldron: between the collarbone and the arm)
        ws = {n: w for n, w in pl["weights"].items() if n in arm.data.bones and w > 1e-3}
        tot = sum(ws.values()) or 1.0
        sp = pl.get("split")
        if sp and sp.get("bone") in arm.data.bones and pl.get("joint"):
            # a pauldron with an arm guard (bent at the shoulder in the editor): the dome these weights, the guard
            # past the shoulder ball along the arm (r0 -> r1, smoothly) the upper arm's bone alone
            J = (CONV @ Vector(pl["joint"]).to_4d()).to_3d()
            ax = (CONV.to_3x3() @ Vector(sp["axis"])).normalized()
            r0, r1 = float(sp["r0"]), max(float(sp["r1"]), float(sp["r0"]) + 1e-6)
            groups = {n: o.vertex_groups.new(name=n) for n in set(ws) | {sp["bone"]}}
            for v in me.vertices:
                x = min(1.0, max(0.0, ((v.co - J).dot(ax) - r0) / (r1 - r0)))
                k = x * x * (3 - 2 * x)
                acc = {n: (1 - k) * w / tot for n, w in ws.items()}
                acc[sp["bone"]] = acc.get(sp["bone"], 0.0) + k
                for n, w in acc.items():
                    if w > 1e-4:
                        groups[n].add([v.index], w, "REPLACE")
            rep["bones"] = sorted(groups)
            rep["split"] = True
        else:
            for n, w in ws.items():
                o.vertex_groups.new(name=n).add(range(len(me.vertices)), w / tot, "REPLACE")
            rep["bones"] = sorted(ws)
    else:
        rep["bones"] = skin_weights(o, me, pl.get("bone"), radius, pl.get("bones"), pl.get("follow") != "down")
    mod = o.modifiers.new("Armature", "ARMATURE"); mod.object = arm
    o.parent = arm; o.matrix_parent_inverse = arm.matrix_world.inverted()
    for p in me.polygons:
        p.use_smooth = True
    pieces.append(o)
    report[o.name] = rep
bpy.data.objects.remove(src, do_unlink=True)

if job.get("mask"):   # what of the body the pieces hide (the game takes it away while they are on: body_mask.py)
    from body_mask import body_mask
    keys = {tuple(x) for x in body_mask(body, pieces)}
    if job.get("mask_keep") and Path(job["mask_keep"]).exists():
        keys |= {tuple(x) for x in json.loads(Path(job["mask_keep"]).read_text(encoding="utf-8"))}
    keys |= head_keys   # (a closed helmet: the head under it out of the face - HEAD_HIDE)
    if face_keys:   # ... and its face never hidden, whatever lies over it (HEAD_HIDE)
        back = len(keys & face_keys)
        keys -= face_keys
        for o in pieces:
            report.setdefault(o.name, {})["face_shown"] = back
    if REPLACE:   # the foot under the boot whole: the skin moving mostly with the bones below the limb's own
        # (first: the give-back below then keeps what of it is the shin seen down the shaft - this rig's lower
        # shin moves mostly with the foot's bone, and hidden after it, it left holes there)
        from body_mask import where
        below = set()
        for pl in job["placements"]:
            b = arm.data.bones.get(pl.get("bone") or "")
            if b is not None:
                below |= {c.name for c in b.children_recursive}
        if below:
            got = where(body, below, lambda p: True)
            keys |= {tuple(x) for x in got}
            for o in pieces:
                report.setdefault(o.name, {})["replaced"] = len(got)
    # a boot: the shin under its shaft's upper part stays - seen down the opening; cut at the rim, the shin ended
    # there and the shaft showed empty inside. Given back: the hidden skin higher than BOOT_SHOW of the shaft (ankle
    # to rim) under the rim that is inside the shaft (below); what is out through the wall stays hidden
    boots = [pl for pl in job["placements"] if pl.get("follow") == "down" and pl.get("limb")]
    if boots and keys and pieces:
        ptree = BVHTree.FromPolygons([o.matrix_world @ v.co for o in pieces for v in o.data.vertices],
                                     [tuple(i + sum(len(q.data.vertices) for q in pieces[:k]) for i in p.vertices)
                                      for k, o in enumerate(pieces) for p in o.data.polygons])
        top = max((o.matrix_world @ v.co).z for o in pieces for v in o.data.vertices)
        shins = [((CONV @ Vector(pl["limb"]["a"]).to_4d()).to_3d(), (CONV @ Vector(pl["limb"]["b"]).to_4d()).to_3d()) for pl in boots]
        ankle = min(a.z for a, _ in shins)
        low = top - BOOT_SHOW * max(top - ankle, 0.0)
        reach = .5 * (top - ankle)
        back = 0
        for o in body:
            W = o.matrix_world
            for v in o.data.vertices:
                c = v.co
                key = (round(c.x * 1000), round(c.z * 1000), round(-c.y * 1000))
                if key not in keys:
                    continue
                p = W @ c
                if p.z < low:
                    continue
                # inside the shaft: a ray out from the shin's axis through it, across the shin, meets the boot (the
                # skin's own normal said nothing near the rim - it faces up, into the opening: 18 of 21 hidden
                # vertices there were not «under» by it, and left holes); outside the boot's wall it stays hidden
                # the rim's own band (its top fifth): all of it - the rim is uneven, the shin there sees no wall on its
                # ray yet is no more than the leg going in (25 vertices there stayed hidden as dark specks)
                a, b = min(shins, key=lambda s: (p - s[0]).length)
                u = (b - a).normalized()
                r = p - (a + u * (p - a).dot(u))
                if p.z >= top - BOOT_RIM * (top - ankle) or \
                        (r.length > 1e-9 and ptree.ray_cast(p, r.normalized(), reach)[0] is not None):
                    keys.discard(key)
                    back += 1
        for o in pieces:
            report.setdefault(o.name, {})["shin_shown"] = back
    Path(job["mask"]).write_text(json.dumps([list(x) for x in sorted(keys)]), encoding="utf-8")

# export the skeleton and the pieces only
for o in list(bpy.data.objects):
    if o.type == "MESH" and o not in pieces:
        bpy.data.objects.remove(o, do_unlink=True)
arm.data.pose_position = "POSE"
bpy.ops.object.select_all(action="DESELECT")
for o in pieces + [arm]:
    o.select_set(True)
bpy.context.view_layer.objects.active = arm
Path(job["out"]).parent.mkdir(parents=True, exist_ok=True)
bpy.ops.export_scene.gltf(filepath=job["out"], export_format="GLB", use_selection=True, export_skins=True,
                          export_animations=False, export_influence_nb=4)
if job.get("report"):
    Path(job["report"]).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
print("WEAR_OK " + json.dumps(report, ensure_ascii=False), flush=True)
