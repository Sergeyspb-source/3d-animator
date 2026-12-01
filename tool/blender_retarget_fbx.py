"""Runs INSIDE Blender (background): copy Mixamo FBX animations (same bone names) onto a rigged GLB character.

    blender -b -P blender_retarget_fbx.py -- character.glb out.glb map.json [mesh=0|1]

map.json: {"<fbx file name without .fbx>": {"name": "Slash", "loop": false}, ...}
(or {"<key>": {"name": ..., "fbx": path}}: the FBX by its own path)
A clip may also come from a GLB with many clips: {"<any key>": {"name": ..., "glb": path, "action": clip name in the GLB,
"bones": "ue"}}; "bones": "ue" reads an Unreal-style skeleton (pelvis, spine_01, upperarm_l, thigh_l ... as in
Mesh2Motion), without it the GLB uses the character's own names (another SF3D export of the same rig).
Each bone of the target points the way the FBX bone points (two-vector: its direction and roll), so the FBX file may
use another bone orientation, scale or axis convention (Mixamo FBX is in centimetres, Y-up, rotated) and another rest
pose of the limbs (a T-pose onto an A-pose). The neck and the collarbones (option delta=Neck,Shoulder: bone name
endings) and the bones without a driven child (the head) get the FBX bone's *world-space* rotation change from its rest
instead: their rest shape is the character's anatomy, not a pose. Hips translation is scaled by the ratio of the hips heights.
A clip with "mirror": true is the mirror image of the FBX (a left strafe becomes a right strafe): every bone takes the reflected motion of its
left/right partner, reflected across the sagittal plane of the FBX skeleton.
Exports a GLB with one NLA track per clip. Prints RETARGET_ lines.
"""
import json
import math
import re
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Quaternion, Vector

argv = sys.argv[sys.argv.index("--") + 1:]
src, dst, mapfile = Path(argv[0]), Path(argv[1]), Path(argv[2])
opt = dict(a.split("=", 1) for a in argv[3:] if "=" in a)
CLIPS = json.loads(mapfile.read_text(encoding="utf-8"))
FBX_DIR = Path(opt.get("fbx", str(mapfile.parent)))
FPS = 30
CLAVICLE_KEEP = float(opt.get("clavicle", "0.3"))   # the share of a Mesh2Motion collarbone's own turn kept
# bones that take the source's turn from its rest, not its direction: their shape is the character's own. A neck leaning
# forward 55° at rest aimed as Mixamo's upright one was stretched (the head 3 cm up and 5 cm back), collarbones 10° down
# at rest aimed as Mixamo's 18° sank the shoulders: in Mixamo's idles the head stood 5 % of the height higher over them
DELTA = tuple(x for x in opt.get("delta", "Neck,Shoulder").split(",") if x)

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.render.fps = FPS
bpy.ops.import_scene.gltf(filepath=str(src))
gob = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE")
if gob.animation_data:
    gob.animation_data_clear()
for a in list(bpy.data.actions):
    bpy.data.actions.remove(a)
for pb in gob.pose.bones:
    pb.rotation_mode = "QUATERNION"
Wg = gob.matrix_world.to_3x3().normalized()
order = []                     # bones, parents first


def walk(b):
    order.append(b)
    for c in b.children:
        walk(c)


for b in gob.data.bones:
    if b.parent is None:
        walk(b)
M = {b.name: b.matrix_local.to_3x3().normalized() for b in gob.data.bones}
HIPS = next(b.name for b in gob.data.bones if b.name.endswith("Hips"))
hips_h = (gob.matrix_world @ gob.data.bones[HIPS].head_local).z


PREFER = ["Spine", "Spine1", "Spine2", "Neck", "Head", "HeadTop_End", "Arm", "ForeArm", "Hand", "Middle1", "Leg", "Foot",
          "ToeBase", "Toe_End"]


def dir_child(bone):
    """the child that defines the bone's direction (the next joint down the chain)"""
    kids = list(bone.children)
    if not kids:
        return None
    for suffix in PREFER:
        for c in kids:
            if c.name.endswith(suffix) and not c.name.endswith("Shoulder"):
                return c
    return kids[0]


def frame(d, x):
    """orthonormal frame (columns: x, d, z) from a bone direction and a roll reference"""
    d = d.normalized()
    x = (x - d * x.dot(d))
    x = x.normalized() if x.length > 1e-6 else d.orthogonal().normalized()
    return Matrix((x, d, x.cross(d))).transposed()


def import_fbx(path):
    before = set(bpy.context.scene.objects)
    bpy.ops.import_scene.fbx(filepath=str(path))
    # the importer sets the scene to the file's frame rate and keys one frame per file frame: the rate kept on the
    # skeleton (the clip is sampled by it) and the scene put back to FPS - the GLB is written at the scene's rate, so a
    # 24 fps recording among Mixamo's 30 fps clips played 1.25 times too fast (or all of them too slow)
    sc = bpy.context.scene.render
    rate = sc.fps / sc.fps_base
    sc.fps, sc.fps_base = FPS, 1.0
    new = [o for o in bpy.context.scene.objects if o not in before]
    arm = next(o for o in new if o.type == "ARMATURE")
    arm["sf3d_fps"] = rate
    for o in new:
        if o.type != "ARMATURE":
            bpy.data.objects.remove(o)
    return arm


# Mixamo bone (without its prefix) -> the same bone of an Unreal-style skeleton (Mesh2Motion, UE mannequin)
UE = {"Hips": "pelvis", "Spine": "spine_01", "Spine1": "spine_02", "Spine2": "spine_03", "Neck": "neck_01", "Head": "head",
      "HeadTop_End": "head_leaf"}
for _s, _u in (("Left", "l"), ("Right", "r")):
    UE.update({f"{_s}Shoulder": f"clavicle_{_u}", f"{_s}Arm": f"upperarm_{_u}", f"{_s}ForeArm": f"lowerarm_{_u}",
               f"{_s}Hand": f"hand_{_u}", f"{_s}UpLeg": f"thigh_{_u}", f"{_s}Leg": f"calf_{_u}", f"{_s}Foot": f"foot_{_u}",
               f"{_s}ToeBase": f"ball_{_u}", f"{_s}Toe_End": f"ball_leaf_{_u}"})
    for _f, _g in (("Thumb", "thumb"), ("Index", "index"), ("Middle", "middle"), ("Ring", "ring"), ("Pinky", "pinky")):
        for _k in range(1, 5):
            UE[f"{_s}Hand{_f}{_k}"] = f"{_g}_0{_k}_{_u}" if _k < 4 else f"{_g}_04_leaf_{_u}"
PREFIX = HIPS[:-len("Hips")]
_glb_cache = {}


def import_glb(path):
    """a GLB with many clips, imported once: its armature (meshes dropped) and its actions by name"""
    if path not in _glb_cache:
        before = set(bpy.context.scene.objects)
        acts_before = set(bpy.data.actions)
        bpy.ops.import_scene.gltf(filepath=str(path))
        new = [o for o in bpy.context.scene.objects if o not in before]
        arm = next(o for o in new if o.type == "ARMATURE")
        for o in new:
            if o.type != "ARMATURE":
                bpy.data.objects.remove(o)
        if arm.animation_data is None:
            arm.animation_data_create()
        for t in list(arm.animation_data.nla_tracks):
            arm.animation_data.nla_tracks.remove(t)
        # a second GLB with the same clip names gets them as name.001 from Blender: look them up by the GLB's names
        _glb_cache[path] = (arm, {re.sub(r"\.\d{3}$", "", a.name): a for a in bpy.data.actions if a not in acts_before})
    return _glb_cache[path]


sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import anim_ground
    GROUND_OK = True
except ImportError:
    GROUND_OK = False
_ground = []


def ground():   # the feet-on-the-floor helper for this character (made once: it reads the soles off the skin at rest)
    if not _ground:
        nm = anim_ground.roles(gob)
        up, fwd, height = anim_ground.frame_of(gob, nm)
        _ground.append(anim_ground.Ground(gob, nm, up, fwd, height))
    return _ground[0]


def partner(name):
    """the same bone on the other side (Mixamo names: LeftArm <-> RightArm), itself for the middle ones"""
    if "Left" in name:
        return name.replace("Left", "Right")
    return name.replace("Right", "Left") if "Right" in name else name


done = []
for stem, spec in CLIPS.items():
    if spec.get("glb"):   # one clip of a GLB library
        af, acts = import_glb(spec["glb"])
        act_f = acts.get(spec.get("action", stem))
        if act_f is None:
            print("RETARGET_MISSING", stem)
            continue
        af.animation_data.action = act_f
        if hasattr(af.animation_data, "action_slot") and act_f.slots and af.animation_data.action_slot is None:
            af.animation_data.action_slot = act_f.slots[0]
        ue = spec.get("bones") == "ue"
    else:
        fbx = Path(spec["fbx"]) if spec.get("fbx") else FBX_DIR / f"{stem}.fbx"   # (a path of its own: the gallery's packs)
        if not fbx.exists():
            print("RETARGET_MISSING", stem)
            continue
        try:
            af = import_fbx(fbx)
        except StopIteration:   # no skeleton in it
            print("RETARGET_MISSING", stem)
            continue
        act_f = af.animation_data.action if af.animation_data else None
        if act_f is None:   # a skeleton without a clip (a model sent to Mixamo)
            bpy.data.objects.remove(af)
            print("RETARGET_MISSING", stem)
            continue
        ue = False

    def tr(name, ue=ue):   # the character's bone -> the same bone of the source skeleton
        return UE.get(name[len(PREFIX):], "?" + name) if ue else name
    f0, f1 = int(act_f.frame_range[0]), int(act_f.frame_range[1])
    Wf = af.matrix_world.to_3x3().normalized()
    names_f = {b.name for b in af.data.bones}
    common = [b for b in order if tr(b.name) in names_f]
    missing = [b.name for b in order if tr(b.name) not in names_f]
    rest_f = {b.name: Wf @ b.matrix_local.to_3x3().normalized() for b in af.data.bones}
    hips_f = (Wf @ af.data.bones[tr(HIPS)].head_local).z      # armature-local units: the importer also scales the object
    k = hips_h / hips_f if abs(hips_f) > 1e-6 else 1.0
    rest_head_f = Wf @ af.data.bones[tr(HIPS)].head_local
    if not done:             # how well do the two rest poses agree? (world positions of the bone heads, scaled)
        err = 0.0
        for b in common:
            pg = gob.matrix_world @ gob.data.bones[b.name].head_local
            pf = (Wf @ af.data.bones[tr(b.name)].head_local) * k
            err = max(err, (pg - pf).length)
        print("RETARGET_REST max head difference %.3f m (hips %.3f vs %.3f)" % (err, hips_h, hips_f))
    mirror = bool(spec.get("mirror"))
    lateral = Vector((1, 0, 0))
    if mirror:   # the sagittal plane: normal = from the left hip to the right hip of the FBX skeleton, horizontal
        lul = tr(PREFIX + "LeftUpLeg")
        lateral = (Wf @ (af.data.bones[tr(partner(PREFIX + "LeftUpLeg"))].head_local - af.data.bones[lul].head_local))
        lateral.z = 0.0
        lateral.normalize()
    S = (Matrix.Identity(3) - 2.0 * Matrix(((lateral.x * lateral.x, lateral.x * lateral.y, lateral.x * lateral.z),
                                           (lateral.y * lateral.x, lateral.y * lateral.y, lateral.y * lateral.z),
                                           (lateral.z * lateral.x, lateral.z * lateral.y, lateral.z * lateral.z)))) if mirror else Matrix.Identity(3)

    def rv(v):
        return S @ v

    def src_of(name):   # the source bone that drives this one (its partner when mirrored), by the source's names
        return tr(partner(name) if mirror else name)
    first_delta = None
    act = bpy.data.actions.new(spec["name"])
    ad = gob.animation_data_create()
    ad.action = act
    speed = float(spec.get("speed", 1.0)) * float(af.get("sf3d_fps", FPS)) / FPS   # (source frames per frame here)
    n = max(2, int(round((f1 - f0 + 1) / speed)))
    if spec.get("loop") and n > 8:
        n -= 1                 # a loop starts again at its first pose: drop the duplicate closing frame
    frames = []                # each frame's turns and hips place, keyed after the clip is put on the ground
    # a mocap clip: how high the source's lower foot is over its floor in each frame (its feet joints against their
    # rest heights, the lowest), in the character's units - the character's feet are put as high (anim_ground air)
    feet_f = [tr(PREFIX + nm) for nm in ("LeftFoot", "RightFoot", "LeftToeBase", "RightToeBase")]
    feet_f = [x for x in feet_f if x in names_f] if spec.get("ground") == "mocap" else []
    feet_rest = {x: (Wf @ af.data.bones[x].head_local).z for x in feet_f}   # (the source's own units, as hips_f)
    air, air_eps = [], .03 * hips_f   # (under it: standing, MediaPipe's shake)
    one_cam = False   # (a one-camera recording was stood on the floor in every frame: its feet never leave it - the
    try:              # joints' heights would read a toe-down foot, which one camera often gives, as a lift)
        side = Path(spec["fbx"]).with_suffix(".json") if spec.get("fbx") else FBX_DIR / f"{stem}.json"
        one_cam = bool(feet_f) and bool(json.loads(side.read_text(encoding="utf-8")).get("single_camera"))
    except (OSError, ValueError, AttributeError):
        pass
    for fi in range(n):
        ff = f0 + fi * speed
        f = int(math.floor(ff))
        bpy.context.scene.frame_set(f, subframe=ff - f)
        f = f0 + fi
        bpy.context.view_layer.update()
        tot = {}
        fq = {}
        for b in order:
            nm = b.name
            # a bone the source lacks (the jaw, the eyes, a helper) follows its parent as it is at rest: kept still in
            # the world it would leave the teeth and the eyes behind when the head turns
            tw = Wg @ tot[b.parent.name] @ Wg.inverted() if b.parent else Matrix.Identity(3)
            sn = src_of(nm)                                                    # the FBX bone that drives this one (its partner when mirrored)
            if sn in names_f:
                pf = af.pose.bones[sn]
                tw = S @ ((Wf @ pf.matrix.to_3x3().normalized()) @ rest_f[sn].inverted()) @ S      # world rotation change of the FBX bone
            kid = dir_child(b)
            if sn in names_f and kid is not None and src_of(kid.name) in names_f and not nm.endswith(DELTA):
                # two-vector retarget: the bone axis follows the FBX bone, and the roll about it follows the FBX roll
                # corrected by the constant roll offset between the two rigs (their rest rolls differ)
                bf_ = af.data.bones[sn]
                kf = af.data.bones[src_of(kid.name)]
                d_f_rest = rv(Wf @ (kf.head_local - bf_.head_local)).normalized()
                d_g_rest = (Wg @ (gob.data.bones[kid.name].head_local - b.head_local)).normalized()
                x_f_rest = rv((Wf @ bf_.matrix_local.to_3x3()).col[0]).normalized()
                x_g_rest = (Wg @ b.matrix_local.to_3x3()).col[0].normalized()
                x_g_al = d_g_rest.rotation_difference(d_f_rest).to_matrix() @ x_g_rest
                cs = (x_f_rest - d_f_rest * x_f_rest.dot(d_f_rest)).normalized()
                ca = (x_g_al - d_f_rest * x_g_al.dot(d_f_rest)).normalized()
                c = math.atan2(d_f_rest.dot(cs.cross(ca)), cs.dot(ca))               # rest roll offset
                d_now = rv(Wf @ (af.pose.bones[src_of(kid.name)].head - af.pose.bones[sn].head)).normalized()
                x_now = rv((Wf @ af.pose.bones[sn].matrix.to_3x3()).col[0]).normalized()
                x_now = (x_now - d_now * x_now.dot(d_now)).normalized()
                x_tgt = Quaternion(d_now, c).to_matrix() @ x_now
                tw_g = frame(d_now, x_tgt) @ frame(d_g_rest, x_g_rest).inverted()
            else:
                tw_g = tw                                             # leaf bones: the plain rotation change
                pn = b.parent.name if b.parent else None
                if nm.endswith("Hand") and sn in names_f and pn in tot and src_of(pn) in names_f:
                    # a hand without fingers in the source (a mocap hand its tracker never saw): its turn against the
                    # forearm, as the source's - the plain world turn, put on a hand whose forearm was aimed from another
                    # rest (the source's T-pose, the character's arms down), bent the wrist by the rests' difference
                    pp = af.pose.bones[src_of(pn)]
                    tw_p = S @ ((Wf @ pp.matrix.to_3x3().normalized()) @ rest_f[src_of(pn)].inverted()) @ S
                    tw_g = (Wg @ tot[pn] @ Wg.inverted()) @ tw_p.inverted() @ tw
            tot[nm] = Wg.inverted() @ tw_g @ Wg                       # in the target's armature axes
            par = b.parent
            rp = tot[par.name] if par else Matrix.Identity(3)
            rc = rp.inverted() @ tot[nm]
            if ue and nm.endswith("Shoulder"):
                # Mesh2Motion's collarbones shrug the shoulders up ~3 % of the height in every clip (Mixamo's lower them):
                # on a broad character the shoulders sink into the neck. Their own turn (against the chest) is kept at
                # CLAVICLE_KEEP; the arms below keep their directions (each bone follows its own source bone)
                rc = Quaternion().slerp(rc.to_quaternion(), CLAVICLE_KEEP).to_matrix()
                tot[nm] = rp @ rc
            m = M[nm]
            pg = gob.pose.bones[nm]
            pg.rotation_quaternion = (m.inverted() @ rc @ m).to_quaternion()
            fq[nm] = pg.rotation_quaternion.copy()
        pf_h = af.pose.bones[tr(HIPS)]
        delta = rv((Wf @ pf_h.head) - rest_head_f) * k
        if spec.get("inplace", True):
            if first_delta is None:
                first_delta = Vector(delta)
            delta = Vector((first_delta.x, first_delta.y, delta.z))     # hips keep their height, not their ground travel
        pg_h = gob.pose.bones[HIPS]
        pg_h.location = M[HIPS].inverted() @ (Wg.inverted() @ delta)
        frames.append({"q": fq, "loc": pg_h.location.copy()})
        if feet_f:
            h = min((Wf @ af.pose.bones[x].head).z - feet_rest[x] for x in feet_f)
            air.append(0.0 if one_cam else max(0.0, h - air_eps) * k / gob.matrix_world.to_scale().z)
    gstats = {}
    if spec.get("ground") and GROUND_OK:
        # a mocap clip: its feet put on the character's floor as the procedural clips' are (anim_ground.py): the
        # standing foot still, its sole flat, no foot in the floor; the whole clip first settled onto the floor
        ad.action = None
        ground().run(frames, bool(spec.get("loop")), down=spec.get("ground") == "down",
                     settle=spec.get("ground") == "mocap" and not air, gap=2 if spec.get("ground") == "mocap" else 0,
                     stats=gstats, air=air or None, ease_n=5 if spec.get("ground") == "mocap" else 2,
                     exact=spec.get("ground") == "mocap", soft=.02 if spec.get("ground") == "mocap" else 0.0,
                     tol=.035 if spec.get("ground") == "mocap" else .02)
        ad.action = act
    for fi, fr in enumerate(frames):
        for nm, q in fr["q"].items():
            pg = gob.pose.bones[nm]
            pg.rotation_quaternion = q
            pg.keyframe_insert("rotation_quaternion", frame=fi + 1)
        pg_h = gob.pose.bones[HIPS]
        pg_h.location = fr["loc"]
        pg_h.keyframe_insert("location", frame=fi + 1)
    act.use_frame_range = True
    act.frame_start, act.frame_end = 1, n
    tr = ad.nla_tracks.new()
    tr.name = spec["name"]
    st = tr.strips.new(spec["name"], 1, act)
    st.frame_end = n
    ad.action = None
    if not spec.get("glb"):
        bpy.data.objects.remove(af)
    done.append(dict(name=spec["name"], frames=n, seconds=round(n / FPS, 3), loop=bool(spec.get("loop")),
                     missing=missing, **({"ground": gstats} if gstats else {})))
    print("RETARGET_CLIP", spec["name"], n, "frames", "missing bones:" if missing else "", len(missing))

for pb in gob.pose.bones:
    pb.rotation_quaternion = (1, 0, 0, 0)
    pb.location = (0, 0, 0)
bpy.ops.object.select_all(action="DESELECT")
for o in bpy.context.scene.objects:
    if o.type == "ARMATURE" or (o.type == "MESH" and opt.get("mesh", "1") == "1"):
        o.select_set(True)
dst.parent.mkdir(parents=True, exist_ok=True)
Path(str(dst) + ".json").write_text(json.dumps(done, indent=1, ensure_ascii=False), encoding="utf-8")
try:
    bpy.ops.export_scene.gltf(filepath=str(dst), export_format="GLB", use_selection=True,
                              export_animation_mode="NLA_TRACKS", export_force_sampling=True)
except TypeError:
    bpy.ops.export_scene.gltf(filepath=str(dst), export_format="GLB", use_selection=True,
                              export_animation_mode="NLA_TRACKS")
print("RETARGET_GLB", dst)
