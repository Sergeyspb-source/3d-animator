"""Runs INSIDE Blender (imported by creature_gait.make_clips for a drone or a turret): a machine's procedural clips
from its template skeleton (mech_templates.py).

Drone (bones root, body, lens, arm_L/R, rotor_L/R): idle (hover: a slow bob, a little sway, the lens glancing),
fly (nose down, the arms' ducts tilted with it), strafe_left/right (rolled into the move), turn_left/right (rolled and
turned into the turn), attack (a lunge), hit (thrown back), death (the rotors run down, it drops and rolls over).
The rotors spin in every clip, whole turns per loop.
Turret (root, ring, yaw, gun_L/R): idle (the ring hovers, the head looks a little about), scan (sweeps ±60°),
aim_left/right/up/down (held poses: 90° to a side, guns up 40° / down 20° - a blend space in Godot, or turn the bones
by script: tool/godot/sf3d_mech.gd aim()), fire (the guns recoil left then right), hit, death (the ring sinks and
tips, the guns droop).

Everything is keyed as deltas in the armature's space about each bone's own pivot (its head), the hierarchy folded in,
then made each bone's basis: B = R^-1 · D_parent^-1 · D · R (creature_gait's rule). In place: the game moves the node;
the json gives a speed (m/s) and a turn rate (deg/s).
"""
import math

import bpy
from mathutils import Matrix, Quaternion, Vector

TAU = 2 * math.pi
UP, FWD, LEFT = Vector((0, 0, 1)), Vector((0, -1, 0)), Vector((1, 0, 0))   # Blender: Z up, the front -Y, its left +X


class MRig:
    def __init__(self, arm, meshes):
        self.arm = arm
        bones = arm.data.bones
        self.rest = {b.name: b.matrix_local.copy() for b in bones}
        self.parent = {b.name: (b.parent.name if b.parent else None) for b in bones}
        depth = {}
        for b in bones:
            k, x = 0, b
            while x.parent:
                x, k = x.parent, k + 1
            depth[b.name] = k
        self.order = sorted(self.rest, key=lambda n: depth[n])
        names = set(self.rest)
        self.kind = "drone" if "body" in names and any(n.startswith("rotor_") for n in names) else (
            "turret" if "yaw" in names and any(n.startswith("gun_") for n in names) else None)
        zs = []
        for o in meshes:
            mw = o.matrix_world
            zs += [(mw @ v.co).z for v in o.data.vertices]
        self.floor = min(zs) if zs else 0.0
        self.top = max(zs) if zs else 1.0
        self.H = max(self.top - self.floor, 1e-3)

    def head(self, n):
        return self.rest[n].to_translation()

    def axis(self, n):
        return (self.rest[n].to_3x3() @ Vector((0, 1, 0))).normalized()

    def has(self, n):
        return n in self.rest

    def basis(self, D):
        """D: {bone: armature-space delta (already holding its parents' motion)}; bones not given follow their parent"""
        full = {}
        for n in self.order:
            p = self.parent[n]
            full[n] = D.get(n, full[p] if p else Matrix.Identity(4))
        out = {}
        for n in self.order:
            p = self.parent[n]
            Dp = full[p] if p else Matrix.Identity(4)
            B = self.rest[n].inverted() @ Dp.inverted() @ full[n] @ self.rest[n]
            out[n] = B.decompose()
        return out


def about(p, axis, ang):
    """a turn by ang about axis through the point p"""
    return Matrix.Translation(p) @ Quaternion(axis, ang).to_matrix().to_4x4() @ Matrix.Translation(-p)


def move(v):
    return Matrix.Translation(Vector(v))


def wave(ph, terms):
    return sum(a * math.sin(TAU * k * ph + f) for a, k, f in terms)


def ease(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def key_clip(rig, name, n, loop, pose, fps):
    """pose(ph 0..1, t seconds) -> D; n frames (a loop gets n + 1 keys, the last its first)"""
    arm = rig.arm
    ad = arm.animation_data or arm.animation_data_create()
    for tr in [tr for tr in ad.nla_tracks if tr.name == name]:
        ad.nla_tracks.remove(tr)
    if name in bpy.data.actions:
        bpy.data.actions.remove(bpy.data.actions[name])
    act = bpy.data.actions.new(name)
    ad.action = act
    last = {}
    for pb in arm.pose.bones:
        pb.rotation_mode = "QUATERNION"
    for i in range(n + 1):
        ph = i / n
        B = rig.basis(pose(ph, ph * n / fps))
        for nm, pb in arm.pose.bones.items():
            loc, q, sc = B[nm]
            if nm in last and q.dot(last[nm]) < 0:
                q.negate()
            last[nm] = q.copy()
            pb.location, pb.rotation_quaternion, pb.scale = loc, q, sc
            for path in ("location", "rotation_quaternion", "scale"):
                pb.keyframe_insert(path, frame=i + 1)
    act.use_frame_range = True
    act.frame_start, act.frame_end = 1, n + 1
    act.use_fake_user = True
    tr = ad.nla_tracks.new()
    tr.name = name
    tr.strips.new(name, 1, act).frame_end = n + 1
    ad.action = None
    return n + 1


# ---------------------------------------------------------------- a drone
def drone_fns(rig, clip, fps):
    H = rig.H
    body = rig.head("body") if rig.has("body") else Vector((0, 0, rig.floor + H / 2))
    rotors = [n for n in rig.rest if n.startswith("rotor_")]
    arms = [n for n in rig.rest if n.startswith("arm_")]

    def build(ph, t, bob=0.0, pitch=0.0, roll=0.0, yaw=0.0, push=(0, 0, 0), spin=2.0, arm_tilt=0.0, arm_roll=0.0,
              lens=(0.0, 0.0), drop=0.0, flip=0.0, seconds=1.0):
        Db = move(Vector(push) + UP * (bob - drop)) @ about(body, UP, yaw) @ about(body, LEFT, pitch) @ about(body, FWD, -roll)
        if flip:
            Db = Db @ about(body, FWD, flip)
        D = {"body": Db, "root": Matrix.Identity(4)}
        for a in arms:
            D[a] = Db @ about(rig.head(a), LEFT, arm_tilt) @ about(rig.head(a), FWD, -arm_roll)
        for r in rotors:
            par = rig.parent[r]
            base = D.get(par, Db)
            sgn = 1 if r.endswith("_L") else -1
            D[r] = base @ about(rig.head(r), rig.axis(r), sgn * spin)
        if rig.has("lens"):
            D["lens"] = Db @ about(rig.head("lens"), UP, lens[0]) @ about(rig.head("lens"), LEFT, lens[1])
        return D
    amp = 0.03 * H
    if clip == "idle":
        n, turns = 90, 6     # 3 s, 2 turns a second
        return (lambda ph, t: build(ph, t, bob=amp * math.sin(TAU * ph), pitch=math.radians(wave(ph, ((2.0, 1, 0.5), (0.8, 2, 0.0)))),
                                    roll=math.radians(wave(ph, ((2.5, 1, 1.7), (0.7, 3, 0.2)))), spin=TAU * turns * ph,
                                    lens=(math.radians(wave(ph, ((12, 1, 0.0),))), math.radians(wave(ph, ((5, 2, 1.0),)))))), n, 0.0, {}
    if clip == "fly":
        n, turns = 60, 6
        return (lambda ph, t: build(ph, t, bob=0.4 * amp * math.sin(TAU * 2 * ph), pitch=math.radians(14 + wave(ph, ((1.5, 2, 0.0),))),
                                    roll=math.radians(wave(ph, ((1.5, 1, 0.3),))), spin=TAU * turns * ph,
                                    arm_tilt=math.radians(18))), n, 2.6 * math.sqrt(H), {}
    if clip in ("strafe_left", "strafe_right"):
        s = 1 if clip.endswith("left") else -1
        n, turns = 60, 6
        return (lambda ph, t: build(ph, t, bob=0.4 * amp * math.sin(TAU * 2 * ph), roll=math.radians(s * 13 + wave(ph, ((1.2, 2, 0.0),))),
                                    spin=TAU * turns * ph, arm_roll=math.radians(s * 16))), n, 1.8 * math.sqrt(H), {"side": s}
    if clip in ("turn_left", "turn_right"):
        s = 1 if clip.endswith("left") else -1
        n, turns = 60, 6
        return (lambda ph, t: build(ph, t, bob=0.4 * amp * math.sin(TAU * 2 * ph), roll=math.radians(s * 9), yaw=math.radians(s * 12),
                                    pitch=math.radians(6), spin=TAU * turns * ph, arm_tilt=math.radians(8),
                                    arm_roll=math.radians(s * 10))), n, 1.2 * math.sqrt(H), {"turn": s * 90.0}
    if clip == "attack":
        n = 30

        def atk(ph, t):
            k = ease(ph / 0.3) if ph < 0.3 else 1 - ease((ph - 0.45) / 0.55)
            return build(ph, t, pitch=math.radians(22 * k), push=FWD * (0.25 * H * k) + UP * (-0.06 * H * k), spin=TAU * 3 * ph,
                         arm_tilt=math.radians(25 * k))
        return atk, n, 0.0, {}
    if clip == "hit":
        n = 18

        def hit(ph, t):
            k = math.sin(math.pi * min(1.0, ph / 0.9)) * math.exp(-2 * ph)
            return build(ph, t, pitch=math.radians(-20 * k), roll=math.radians(10 * k), push=-FWD * (0.12 * H * k), spin=TAU * 1.5 * ph)
        return hit, n, 0.0, {}
    if clip == "death":
        n = 48
        h_body = body.z - rig.floor

        def die(ph, t):
            fall = ease((ph - 0.15) / 0.6)
            spin = TAU * (1.2 * ph - 0.6 * ph * ph)   # the rotors run down
            return build(ph, t, drop=fall * max(0.0, h_body - 0.45 * H) + 0.0, roll=math.radians(35 * fall),
                         pitch=math.radians(-15 * fall), spin=spin, flip=math.radians(55 * ease((ph - 0.55) / 0.35)))
        return die, n, 0.0, {}
    return None


# ---------------------------------------------------------------- a turret
def turret_fns(rig, clip, fps):
    H = rig.H
    ring = rig.head("ring") if rig.has("ring") else Vector((0, 0, rig.floor + 0.3 * H))
    yawp = rig.head("yaw")
    guns = [n for n in rig.rest if n.startswith("gun_")]

    def build(ph, t, bob=0.0, yaw=0.0, pitch=0.0, recoil=None, tilt=0.0, drop=0.0, droop=0.0, kick=0.0):
        Dr = move(UP * (bob - drop)) @ about(ring, LEFT, tilt)
        Dy = Dr @ about(yawp, UP, yaw) @ about(yawp, LEFT, -kick)
        D = {"ring": Dr, "yaw": Dy}
        for g in guns:
            gp = rig.head(g)
            back = (recoil or {}).get(g, 0.0)
            # (a turn about +X by a positive angle takes the front, -Y, DOWN: the elevation goes in negated)
            D[g] = Dy @ about(gp, LEFT, droop - pitch) @ move(-rig.axis(g) * back)
        return D
    amp = 0.012 * H
    glen = max(((rig.arm.data.bones[g].tail_local - rig.arm.data.bones[g].head_local).length for g in guns), default=0.1)
    if clip == "idle":
        n = 120
        return (lambda ph, t: build(ph, t, bob=amp * math.sin(TAU * ph), yaw=math.radians(wave(ph, ((10, 1, 0.0), (3, 2, 1.0)))),
                                    pitch=math.radians(wave(ph, ((3, 2, 0.4),))), tilt=math.radians(wave(ph, ((1.2, 1, 1.0),))))), n, 0.0, {}
    if clip == "scan":
        n = 180
        return (lambda ph, t: build(ph, t, bob=amp * math.sin(TAU * 2 * ph), yaw=math.radians(60 * math.sin(TAU * ph)),
                                    pitch=math.radians(8 * math.sin(TAU * 2 * ph + 0.7)))), n, 0.0, {}
    poses = {"aim_left": dict(yaw=math.radians(90)), "aim_right": dict(yaw=math.radians(-90)),
             "aim_up": dict(pitch=math.radians(40)), "aim_down": dict(pitch=math.radians(-20))}
    if clip in poses:
        p = poses[clip]
        return (lambda ph, t: build(ph, t, **p)), 1, 0.0, {"pose": True}
    if clip == "fire":
        n = 15

        def fire(ph, t):
            rec = {}
            for g in guns:
                t0 = 0.0 if g.endswith("_L") else 0.5
                x = (ph - t0) / 0.5
                rec[g] = 0.18 * glen * ((x / 0.15) if 0 <= x < 0.15 else (1 - ease((x - 0.15) / 0.7)) if 0.15 <= x < 1 else 0.0)
            k = math.exp(-6 * (ph % 0.5)) * 0.8
            return build(ph, t, recoil=rec, kick=math.radians(3 * k))
        return fire, n, 0.0, {"shots": [0.0, 0.5]}
    if clip == "hit":
        n = 18

        def hit(ph, t):
            k = math.sin(math.pi * min(1.0, ph / 0.9)) * math.exp(-2 * ph)
            return build(ph, t, tilt=math.radians(-8 * k), yaw=math.radians(12 * k), kick=math.radians(6 * k))
        return hit, n, 0.0, {}
    if clip == "death":
        n = 45
        hr = ring.z - rig.floor

        def die(ph, t):
            f = ease(ph / 0.7)
            return build(ph, t, drop=f * max(0.0, hr - 0.12 * H), tilt=math.radians(22 * f), droop=math.radians(35 * ease((ph - 0.2) / 0.6)),
                         yaw=math.radians(25 * f))
        return die, n, 0.0, {}
    return None


CLIPS = {"drone": ["idle", "fly", "strafe_left", "strafe_right", "turn_left", "turn_right", "attack", "hit", "death"],
         "turret": ["idle", "scan", "aim_left", "aim_right", "aim_up", "aim_down", "fire", "hit", "death"]}
LOOPS = {"idle", "fly", "strafe_left", "strafe_right", "turn_left", "turn_right", "scan"}


def clip_name(c):
    return c + "_loop" if c in LOOPS else c


def make_clips(arm, meshes, names=None, fps=30, close_deg=None):
    """the machine's clips keyed as NLA tracks; returns [{name, frames, seconds, loop, speed, gait, body, ...}]"""
    rig = MRig(arm, meshes)
    if rig.kind is None:
        raise RuntimeError("not a drone or a turret by its bones' names")
    out = []
    for c in (names or CLIPS[rig.kind]):
        if c not in CLIPS[rig.kind]:
            continue
        got = (drone_fns if rig.kind == "drone" else turret_fns)(rig, c, fps)
        if got is None:
            continue
        pose, n, v, extra = got
        loop = c in LOOPS
        name = clip_name(c)
        count = key_clip(rig, name, n, loop, pose, fps)
        out.append(dict(name=name, frames=count, seconds=round((count - 1) / fps, 3), loop=loop, speed=round(v, 4),
                        gait=c, body=rig.kind, **extra))
        print("GAIT_CLIP", name, count, round(v, 3), flush=True)
    for pb in arm.pose.bones:
        pb.rotation_quaternion, pb.location, pb.scale = (1, 0, 0, 0), (0, 0, 0), (1, 1, 1)
    return out
