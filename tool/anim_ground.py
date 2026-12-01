"""Runs INSIDE Blender: a clip's poses put on the ground - the feet on it, the body never in it.

The procedural clips (blender_humanoid_anim.py) and the retargeted mocap clips (blender_retarget_fbx.py, clips with
"ground") share it. Each clip's poses are made first, then put on the ground: a foot that stands (its sole low, the shin
about upright) for a few frames keeps a straight, even way in that time (in place it goes back as on a treadmill; a
stance in the world stays) and its sole flat, by two-bone IK of the thigh and the shin; a foot never goes below the
floor; a body lying or kneeling is raised until its lowest skin is on the floor. The floor: the skin's lowest point at
rest.

    g = Ground(arm, name, up, fwd, height)     # name: {"hips", "thigh_L", "shin_L", "foot_L", "toe_L", ...: bone name}
    g.run(frames, loop, down=False)            # frames: [{"q": {bone: quaternion}, "loc": hips location}], changed in place

Mocap clips (air, gap): every frame first lowered or raised so the character's lower foot is as high over the floor
as the actor's (on the floor while the actor stands, up while it jumps): the actor's floor is not the character's,
its legs bend otherwise; and stances broken by a frame or two of noise joined into one. (settle: the whole clip moved
by one height instead - left in for a clip without the actor's heights.)
"""
import math

import bpy
from mathutils import Matrix


AIR_SIGMA = 4.0   # frames: how smoothly a mocap clip's body follows its lower foot's height (air)


class Ground:
    def __init__(self, arm, name, up, fwd, height, skins=None):
        self.arm, self.name, self.up, self.fwd, self.height = arm, name, up, fwd, height
        bones = arm.data.bones
        self.rest = {n: bones[n].matrix_local.to_3x3() for n in name.values()}
        self.skins = skins if skins is not None else [
            o for o in bpy.context.scene.objects if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers)]
        self.Ai = arm.matrix_world.inverted()
        self.sole_pts, self.floor = ({"L": [], "R": []}, 0.0)
        self.hips_up = 1.0
        if self.skins:
            self.sole_pts, self.floor = self._sole_points()
            self.hips_up = bones[name["hips"]].head_local.dot(up) - self.floor

    def reset_pose(self):
        for pb in self.arm.pose.bones:
            pb.rotation_quaternion = (1, 0, 0, 0)
            pb.location = (0, 0, 0)

    def _sole_points(self):
        """{side: [(bone name, the point in that bone's rest frame)]}: the skin under each foot at rest (its lowest
        vertices led by the foot or the toes), and the floor's height along up."""
        name, up, bones = self.name, self.up, self.arm.data.bones
        self.reset_pose()
        bpy.context.view_layer.update()
        pts, low = {"L": [], "R": []}, None
        lead = {name[k]: k[-1] for k in ("foot_L", "foot_R", "toe_L", "toe_R") if k in name}
        cand = {"L": [], "R": []}
        for o in self.skins:
            M = self.Ai @ o.matrix_world
            gn = {g.index: g.name for g in o.vertex_groups}
            for v in o.data.vertices:
                p = M @ v.co
                h = p.dot(up)
                low = h if low is None else min(low, h)
                if v.groups:
                    g = max(v.groups, key=lambda g: g.weight)
                    bn = gn.get(g.group)
                    if bn in lead:
                        cand[lead[bn]].append((h, bn, p))
        for s in "LR":
            c = sorted(cand[s], key=lambda x: x[0])
            if not c:
                continue
            lim = c[0][0] + .025 * self.height   # the sole: the foot's skin within a little of its lowest
            sel = [x for x in c if x[0] < lim]
            step = max(1, len(sel) // 40)
            pts[s] = [(bn, bones[bn].matrix_local.inverted() @ p) for _, bn, p in sel[::step]]
        return pts, (low if low is not None else 0.0)

    def sole(self, side):   # the sole's points now (armature space)
        pb = self.arm.pose.bones
        return [pb[bn].matrix @ q for bn, q in self.sole_pts[side]]

    @staticmethod
    def _aim(pb, to):   # the bone turned (least) so its tail points at `to` (armature space)
        M = pb.matrix
        q = (M.to_3x3().col[1]).normalized().rotation_difference((to - M.translation).normalized())
        pb.matrix = Matrix.LocRotScale(M.translation, q @ M.to_quaternion(), None)
        bpy.context.view_layer.update()

    def leg_to(self, side, ankle, flat, soft=0.0):
        """The thigh and the shin turned so the ankle is at `ankle` (two-bone IK, the knee bent the way it was); the
        foot then kept as it was in the world, turned flat by `flat` (0..1). soft (share of the leg's length): near
        full stretch the reach eases off (soft IK) - a leg pulled straight turns its knee a lot for a millimetre of
        the hips' shake (mocap's standing knees shook)."""
        name, up = self.name, self.up
        pb = self.arm.pose.bones
        th, sh, ft = pb[name["thigh_" + side]], pb[name["shin_" + side]], pb[name["foot_" + side]]
        R_ft = ft.matrix.to_quaternion()
        A, K = th.head.copy(), sh.head.copy()
        F = ft.head.copy()
        l1, l2 = (K - A).length, (F - K).length
        d = ankle - A
        dist = d.length
        if soft > 0:
            s_ = soft * (l1 + l2)
            da = l1 + l2 - s_
            if dist > da:
                dist = da + s_ * (1 - math.exp(-(dist - da) / s_))
        dist = min(max(dist, abs(l1 - l2) + 1e-5), l1 + l2 - 1e-5)
        e = d.normalized()
        bend = (K - A) - e * (K - A).dot(e)
        if bend.length < 1e-6:
            bend = self.fwd.copy()
        bend.normalize()
        ca = (l1 * l1 + dist * dist - l2 * l2) / (2 * l1 * dist)
        Kn = A + e * (l1 * ca) + bend * (l1 * math.sqrt(max(0.0, 1 - ca * ca)))
        self._aim(th, Kn)
        self._aim(sh, A + e * dist)
        # the foot: its world turn kept, then flat on the ground by `flat` (its sole's up made the world's up)
        q = R_ft
        if flat > 0:
            n_rest = self.arm.data.bones[name["foot_" + side]].matrix_local.to_quaternion().inverted() @ up
            q_flat = (R_ft @ n_rest).rotation_difference(up) @ R_ft
            q = R_ft.slerp(q_flat, flat)
        ft.matrix = Matrix.LocRotScale(ft.matrix.translation, q, None)
        bpy.context.view_layer.update()

    def apply(self, fr):
        pb = self.arm.pose.bones
        for bn, q in fr["q"].items():
            pb[bn].rotation_quaternion = q
        pb[self.name["hips"]].location = fr["loc"]
        bpy.context.view_layer.update()

    def lowest_skin(self):
        dg = bpy.context.evaluated_depsgraph_get()
        low = None
        for o in self.skins:
            ev = o.evaluated_get(dg)
            me = ev.to_mesh()
            M = self.Ai @ o.matrix_world
            h = min((M @ v.co).dot(self.up) for v in me.vertices) if len(me.vertices) else None
            ev.to_mesh_clear()
            if h is not None:
                low = h if low is None else min(low, h)
        return low

    def _lift(self, fr, dz):   # the whole body moved along up by dz (the hips' location is in its rest frame)
        fr["loc"] = fr["loc"] + self.rest[self.name["hips"]].inverted() @ (self.up * dz)

    def run(self, frames, loop, down=False, settle=False, gap=0, stats=None, air=None, ease_n=2, exact=False, soft=0.0,
            tol=.02, air_sigma=AIR_SIGMA):
        """The clip's poses put on the ground, in place. down: a foot always on the ground (walking, standing: the
        body as low as puts its lower foot on the floor). air: per frame the height the lower foot should have over
        the floor (0 while the actor stands; mocap), the body moved up or down to it, the moves smoothed a little.
        settle: the whole clip moved up or down so its standing frames' lower foot is on the floor. gap: stances
        broken by up to this many frames joined. ease_n: frames a foot takes to come onto its stance and off it (2:
        the procedural clips' step; more, smoothstepped, for mocap: a foot snapped in 2 frames jerked the leg).
        exact: a standing sole always put on the floor (mocap: with the 0.2 % tolerance it was put there in some frames
        and not in the next ones), and a stance at the clip's first or last frame not eased there (the foot stood
        before the clip began: easing it in popped the leg by 1 % of the height). soft: soft IK (leg_to)."""
        name, up, H = self.name, self.up, self.height
        n = len(frames)
        if not self.sole_pts["L"] or not self.sole_pts["R"] or n < 2:
            return
        sides = [s for s in "LR" if "thigh_" + s in name and "shin_" + s in name and "foot_" + s in name]
        tol = tol * H   # (a stance: the sole this near the floor; mocap's noisy feet take a wider band)
        if down:
            for fr in frames:
                self.apply(fr)
                dz = min(min(p.dot(up) for p in self.sole(s)) for s in sides) - self.floor
                if dz > 0:
                    fr["loc"] = fr["loc"] - self.rest[name["hips"]].inverted() @ (up * dz)
        if air is not None and len(air) == n:
            moves = []
            # the lower foot's height as it will stand: a standing foot is laid flat, so its ankle's height over its
            # height at rest, not the lowest point of a tilted sole (one camera's feet point their toes down ~20 deg:
            # put on the floor by the toe, the foot laid flat then hung 2-5 % of the height, the leg too short)
            ank0 = {s: self.arm.data.bones[name["foot_" + s]].head_local.dot(up) - self.floor for s in sides}
            for i, fr in enumerate(frames):
                self.apply(fr)
                pb = self.arm.pose.bones
                if exact:
                    h = min(pb[name["foot_" + s]].head.dot(up) - self.floor - ank0[s] for s in sides)
                else:
                    h = min(min(p.dot(up) for p in self.sole(s)) for s in sides) - self.floor
                moves.append(air[i] - h)
            # (a gaussian of AIR_SIGMA frames: the lower foot's own shake does not shake the body - 1.5 made the
            # standing goblin 4x shakier than the clip; the planted foot is put on the floor by the IK pass anyway)
            sm = [0.0] * n
            r = max(1, int(3 * air_sigma + .5))
            w = [math.exp(-.5 * (k / max(air_sigma, 1e-3)) ** 2) for k in range(-r, r + 1)]
            for i in range(n):
                acc = tot = 0.0
                for k, wk in zip(range(-r, r + 1), w):
                    j = (i + k) % n if loop else min(max(i + k, 0), n - 1)
                    acc += wk * moves[j]
                    tot += wk
                sm[i] = acc / tot
            for fr, dz in zip(frames, sm):
                self._lift(fr, dz)
            if stats is not None:
                srt = sorted(moves)
                stats["air_moves"] = [round(srt[int(q * (n - 1))] / H, 4) for q in (.05, .5, .95)]
                stats["air_frames"] = sum(1 for a in air if a > .005 * H)
        elif settle:
            lows = []
            for fr in frames:
                self.apply(fr)
                lows.append(min(min(p.dot(up) for p in self.sole(s)) for s in sides) - self.floor)
            srt = sorted(lows)
            dz = srt[int(.2 * (len(srt) - 1))]   # (the lower fifth: a jump or a kneel does not set it)
            for fr in frames:
                self._lift(fr, -dz)
            if stats is not None:
                stats["settle"] = round(-dz / H, 4)
        # pass 1: each frame's soles and shins as made
        low, at, upright = {s: [] for s in sides}, {s: [] for s in sides}, {s: [] for s in sides}
        for fr in frames:
            self.apply(fr)
            pb = self.arm.pose.bones
            for s in sides:
                pts = self.sole(s)
                low[s].append(min(p.dot(up) for p in pts) - self.floor)
                at[s].append(pb[name["foot_" + s]].head.copy())
                shin = (pb[name["shin_" + s]].tail - pb[name["shin_" + s]].head).normalized()
                upright[s].append(-shin.dot(up))
        # the stances: runs of 3 frames or more, the sole near the floor and the shin within ~50° of upright (not
        # lying); a looping clip's run may go on over its end into its start
        plan = {s: [None] * n for s in sides}   # frame -> (ankle target, flat share)
        for s in sides:
            on = [low[s][i] < tol and upright[s][i] > .64 for i in range(n)]
            if stats is not None:   # (why a foot is not standing: too high, or its shin too far from upright)
                stats.setdefault("low_frames", {})[s] = sum(1 for i in range(n) if low[s][i] < tol)
                stats.setdefault("upright_frames", {})[s] = sum(1 for i in range(n) if upright[s][i] > .64)
            if gap and not all(on):   # (mocap noise: a foot standing lifts for a frame or two)
                k = 0
                while k < n:
                    if on[k]:
                        k += 1
                        continue
                    j = k
                    while j < n and not on[j]:
                        j += 1
                    if 0 < k and j < n and j - k <= gap:
                        for i in range(k, j):
                            on[i] = True
                    k = j
            if all(on):
                runs = [list(range(n))]
            else:
                runs, i0 = [], (on.index(False) + 1) % n if loop else 0
                cur = []
                for k in range(n):
                    i = (i0 + k) % n if loop else k
                    if on[i]:
                        cur.append(i)
                    elif cur:
                        runs.append(cur)
                        cur = []
                if cur:
                    runs.append(cur)
            for run in runs:
                if len(run) < 3:
                    continue
                a, b = at[s][run[0]], at[s][run[-1]]
                m = len(run) - 1
                head = exact and not loop and run[0] == 0          # (standing when the clip begins / ends)
                tail = exact and not loop and run[-1] == n - 1
                for k, i in enumerate(run):
                    p = a.lerp(b, k / m) if m else a.copy()
                    ease = min(1.0, 1.0 if head else (k + 1) / ease_n, 1.0 if tail else (m - k + 1) / ease_n)   # (a frame at each end: on its way in, out)
                    if ease_n > 2:
                        ease = ease * ease * (3 - 2 * ease)
                    plan[s][i] = (p, ease)
            if stats is not None:
                stats.setdefault("stance_frames", {})[s] = sum(1 for x in plan[s] if x is not None)
        # pass 2: the legs to their places, the feet out of the floor, the body out of it
        for i, fr in enumerate(frames):
            self.apply(fr)
            for s in sides:
                pb = self.arm.pose.bones
                F = pb[name["foot_" + s]].head.copy()
                if plan[s][i] is not None:
                    p, ease = plan[s][i]
                    tgt = F.lerp(p, ease)
                    self.leg_to(s, tgt, ease, soft)
                    for _ in range(2):   # the flat sole on the floor (it may hang a little, or be in it, as made)
                        dz = min(q.dot(up) for q in self.sole(s)) - self.floor
                        if abs(dz) > (1e-5 if exact else .002) * H:   # (mocap: out of the floor whole, eased or not)
                            self.leg_to(s, pb[name["foot_" + s]].head - up * dz * (1.0 if exact and dz < 0 else ease),
                                        ease, soft)
                else:
                    dz = min(q.dot(up) for q in self.sole(s)) - self.floor
                    if dz < -.002 * H:   # a foot in the swing through the floor: up out of it
                        self.leg_to(s, F - up * dz, 0.0)
            hb0 = self.arm.pose.bones[name["hips"]]
            lowest = self.lowest_skin() if hb0.head.dot(up) - self.floor < self.hips_up * .85 else None   # (standing: no part of it near the floor)
            if lowest is not None and lowest < self.floor - .006 * H:   # a body down: raised onto the floor (lying, kneeling)
                hb = self.arm.pose.bones[name["hips"]]
                hb.location = hb.location + self.rest[name["hips"]].inverted() @ (up * (self.floor - lowest))
                bpy.context.view_layer.update()
            pb = self.arm.pose.bones
            for bn in fr["q"]:
                fr["q"][bn] = pb[bn].rotation_quaternion.copy()
            fr["loc"] = pb[name["hips"]].location.copy()
            if stats is not None and exact:   # (how high a planted foot ended: it should be on the floor)
                for s in sides:
                    if plan[s][i] is not None and plan[s][i][1] >= 1.0:
                        h = (min(q.dot(up) for q in self.sole(s)) - self.floor) / H
                        stats.setdefault("_planted_high", []).append(h)
        if stats is not None and stats.get("_planted_high"):
            hs = sorted(stats.pop("_planted_high"))
            stats["planted_high_pct"] = [round(hs[int(q * (len(hs) - 1))] * 100, 2) for q in (.5, .9, .99)]


# bone roles by name (Mixamo, Godot humanoid, any prefix): the same table as blender_humanoid_anim.py's SEM
SEM = {"hips": ["Hips"], "spine": ["Spine"], "spine1": ["Spine1", "Chest"], "spine2": ["Spine2", "UpperChest"],
       "neck": ["Neck"], "head": ["Head"]}
for _s, (_m, _g) in {"L": ("Left", "Left"), "R": ("Right", "Right")}.items():
    SEM[f"arm_{_s}"] = [f"{_m}Arm", f"{_g}UpperArm"]
    SEM[f"forearm_{_s}"] = [f"{_m}ForeArm", f"{_g}LowerArm"]
    SEM[f"hand_{_s}"] = [f"{_m}Hand"]
    SEM[f"thigh_{_s}"] = [f"{_m}UpLeg", f"{_g}UpperLeg"]
    SEM[f"shin_{_s}"] = [f"{_m}Leg", f"{_g}LowerLeg"]
    SEM[f"foot_{_s}"] = [f"{_m}Foot"]
    SEM[f"toe_{_s}"] = [f"{_m}ToeBase", f"{_g}Toes"]


def roles(arm):
    """{role: bone name} found on the armature"""
    out = {}
    for key, cands in SEM.items():
        for c in cands:
            for b in arm.data.bones:
                if b.name == c or b.name == "mixamorig:" + c or b.name.endswith(":" + c) or b.name.endswith("_" + c):
                    out[key] = b.name
                    break
            if key in out:
                break
    return out


def frame_of(arm, name):
    """(up, fwd, height) of the character in armature space, as blender_humanoid_anim.py measures them"""
    from mathutils import Vector
    bones = arm.data.bones
    B = lambda k: bones[name[k]]
    hips_h = B("hips").head_local.copy()
    up = (B("head").tail_local - hips_h)
    up = up.normalized() if up.length > 1e-6 else Vector((0, 0, 1))
    up = Vector((0, 0, 1)) if abs(up.z) > 0.7 else up
    right = (B("thigh_R").head_local - B("thigh_L").head_local)
    right = (right - up * right.dot(up))
    right = right.normalized() if right.length > 1e-6 else Vector((1, 0, 0))
    fwd = up.cross(right).normalized()
    toe = (B("toe_L").tail_local if "toe_L" in name else B("foot_L").tail_local) - B("foot_L").head_local
    if toe.dot(fwd) < 0:
        fwd = -fwd
    height = max(0.2, (B("head").tail_local - min((B("foot_L").tail_local, B("foot_R").tail_local),
                                                  key=lambda v: v.dot(up))).dot(up))
    return up, fwd, height
