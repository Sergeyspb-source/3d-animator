"""Skeleton templates by the number of supports: a quadruped (four legs, a tail, a neck), a dragon (the same with a
wing on each side), a bird (two legs, wings, a tail), a serpent (a chain without legs), a multi-legged creature (3 to
20 pairs of legs: a beetle, a spider, a scorpion, a centipede - with pincers, a tail with a stinger, wings, antennae as
asked). A template is a list of joints the user places on the model (the markup page creature_markup.html) and the
bones between them; blender_creature_template.py builds the skeleton and its heat weights from them, creature_gait.py
makes its clips.

The bones are named as the creature tools name them (blender_creature_auto.py): hips, spine_01.., chest, neck_01..,
head, tail_01.., leg_FL_1..5 / leg_BL_1..5 (a bird's legs are the hind ones, leg_BL / leg_BR), wing_L_1..3; a serpent's
body spine_01 by the head back to the tail's end. So the jaw, the eyes, the Mesh2Motion clips, the keyed clips, the
viewer and the Godot view take a template's skeleton as they take UniRig's. Every name is plain ASCII with the side
last (_L / _R in joints, FL / BR in legs): Godot keeps them as they are.

Coordinates are glTF (Y up), the creature turned to look along +Z (its left +X) by the markup's `yaw` (degrees about
the up axis), the same frame as <name>_auto.glb's.

    guess(glb, template, yaw=None) -> {"template", "yaw", "cx", "joints": {id: [x, y, z]}, "mouth": None, "height"}
"""
import math
from pathlib import Path

import numpy as np

# ---------------------------------------------------------------- the templates
# A joint: (id, kind) - kind "mid" (on the middle plane x = cx), "L" (its mirror "_R" made from it), "between"
# joints are placed on the line between two others at a share t (+ the user's offset) - the markup page keeps them there
# when their ends move. A bone: (name, head joint, tail joint, parent bone); "{s}" a side (L / R).
QUADRUPED = {
    "id": "quadruped",
    "joints": [
        ("hips", "mid"), ("spine_1", "mid"), ("spine_2", "mid"), ("chest", "mid"), ("neck_1", "mid"), ("neck_2", "mid"),
        ("head", "mid"), ("nose", "mid"),
        ("tail_1", "mid"), ("tail_2", "mid"), ("tail_3", "mid"), ("tail_4", "mid"), ("tail_end", "mid"),
        ("scapula_L", "L"), ("shoulder_L", "L"), ("elbow_L", "L"), ("wrist_L", "L"), ("fpaw_L", "L"), ("ftoe_L", "L"),
        ("pelvis_L", "L"), ("hip_L", "L"), ("knee_L", "L"), ("hock_L", "L"), ("hpaw_L", "L"), ("htoe_L", "L"),
    ],
    "between": {"spine_1": ("hips", "chest", 1 / 3), "spine_2": ("hips", "chest", 2 / 3), "neck_2": ("neck_1", "head", 0.5),
                "tail_2": ("tail_1", "tail_end", 0.25), "tail_3": ("tail_1", "tail_end", 0.5),
                "tail_4": ("tail_1", "tail_end", 0.75)},
    "bones": [
        ("hips", "hips", "spine_1", None), ("spine_01", "spine_1", "spine_2", "hips"),
        ("spine_02", "spine_2", "chest", "spine_01"), ("chest", "chest", "neck_1", "spine_02"),
        ("neck_01", "neck_1", "neck_2", "chest"), ("neck_02", "neck_2", "head", "neck_01"), ("head", "head", "nose", "neck_02"),
        ("tail_01", "tail_1", "tail_2", "hips"), ("tail_02", "tail_2", "tail_3", "tail_01"),
        ("tail_03", "tail_3", "tail_4", "tail_02"), ("tail_04", "tail_4", "tail_end", "tail_03"),
        ("leg_F{s}_1", "scapula_{s}", "shoulder_{s}", "chest"), ("leg_F{s}_2", "shoulder_{s}", "elbow_{s}", "leg_F{s}_1"),
        ("leg_F{s}_3", "elbow_{s}", "wrist_{s}", "leg_F{s}_2"), ("leg_F{s}_4", "wrist_{s}", "fpaw_{s}", "leg_F{s}_3"),
        ("leg_F{s}_5", "fpaw_{s}", "ftoe_{s}", "leg_F{s}_4"),
        ("leg_B{s}_1", "pelvis_{s}", "hip_{s}", "hips"), ("leg_B{s}_2", "hip_{s}", "knee_{s}", "leg_B{s}_1"),
        ("leg_B{s}_3", "knee_{s}", "hock_{s}", "leg_B{s}_2"), ("leg_B{s}_4", "hock_{s}", "hpaw_{s}", "leg_B{s}_3"),
        ("leg_B{s}_5", "hpaw_{s}", "htoe_{s}", "leg_B{s}_4"),
    ],
    # the bones' local Z: "up" (the spine, the neck, the tail, the head), "fwd" (the legs: they bend about X)
    "roll": {"leg_": "fwd"},
}

BIRD = {
    "id": "bird",
    "joints": [
        ("hips", "mid"), ("spine_1", "mid"), ("chest", "mid"), ("neck_1", "mid"), ("neck_2", "mid"), ("neck_3", "mid"),
        ("head", "mid"), ("beak", "mid"), ("tail_1", "mid"), ("tail_2", "mid"), ("tail_end", "mid"),
        ("pelvis_L", "L"), ("hip_L", "L"), ("knee_L", "L"), ("ankle_L", "L"), ("foot_L", "L"), ("toe_L", "L"),
        ("wshoulder_L", "L"), ("welbow_L", "L"), ("wwrist_L", "L"), ("wtip_L", "L"),
    ],
    "between": {"spine_1": ("hips", "chest", 0.5), "neck_2": ("neck_1", "head", 1 / 3), "neck_3": ("neck_1", "head", 2 / 3),
                "tail_2": ("tail_1", "tail_end", 0.5)},
    "bones": [
        ("hips", "hips", "spine_1", None), ("spine_01", "spine_1", "chest", "hips"), ("chest", "chest", "neck_1", "spine_01"),
        ("neck_01", "neck_1", "neck_2", "chest"), ("neck_02", "neck_2", "neck_3", "neck_01"),
        ("neck_03", "neck_3", "head", "neck_02"), ("head", "head", "beak", "neck_03"),
        ("tail_01", "tail_1", "tail_2", "hips"), ("tail_02", "tail_2", "tail_end", "tail_01"),
        ("leg_B{s}_1", "pelvis_{s}", "hip_{s}", "hips"), ("leg_B{s}_2", "hip_{s}", "knee_{s}", "leg_B{s}_1"),
        ("leg_B{s}_3", "knee_{s}", "ankle_{s}", "leg_B{s}_2"), ("leg_B{s}_4", "ankle_{s}", "foot_{s}", "leg_B{s}_3"),
        ("leg_B{s}_5", "foot_{s}", "toe_{s}", "leg_B{s}_4"),
        ("wing_{s}_1", "wshoulder_{s}", "welbow_{s}", "chest"), ("wing_{s}_2", "welbow_{s}", "wwrist_{s}", "wing_{s}_1"),
        ("wing_{s}_3", "wwrist_{s}", "wtip_{s}", "wing_{s}_2"),
    ],
    "roll": {"leg_": "fwd", "wing_": "fwd"},
}

# A dragon: a quadruped's body and four legs with a wing on each side (a bat's wing: the arm and the hand's finger,
# three bones; the wings' names are the bird's, so the Mesh2Motion dragon's clips find them). The neck is short and
# the skull long, the tail long: the first guess reads the skull's back off the model (the neck's narrow section) and
# the wings off the side masses (the peak and the farthest point), creature_templates._guess_dragon.
DRAGON = {
    "id": "dragon",
    "joints": [
        ("hips", "mid"), ("spine_1", "mid"), ("spine_2", "mid"), ("chest", "mid"), ("neck_1", "mid"), ("neck_2", "mid"),
        ("head", "mid"), ("nose", "mid"),
        ("tail_1", "mid"), ("tail_2", "mid"), ("tail_3", "mid"), ("tail_4", "mid"), ("tail_5", "mid"), ("tail_end", "mid"),
        ("scapula_L", "L"), ("shoulder_L", "L"), ("elbow_L", "L"), ("wrist_L", "L"), ("fpaw_L", "L"), ("ftoe_L", "L"),
        ("pelvis_L", "L"), ("hip_L", "L"), ("knee_L", "L"), ("hock_L", "L"), ("hpaw_L", "L"), ("htoe_L", "L"),
        ("wshoulder_L", "L"), ("welbow_L", "L"), ("wwrist_L", "L"), ("wtip_L", "L"),
    ],
    "between": {"spine_1": ("hips", "chest", 1 / 3), "spine_2": ("hips", "chest", 2 / 3), "neck_2": ("neck_1", "head", 0.5),
                "tail_2": ("tail_1", "tail_end", 0.2), "tail_3": ("tail_1", "tail_end", 0.4),
                "tail_4": ("tail_1", "tail_end", 0.6), "tail_5": ("tail_1", "tail_end", 0.8)},
    "bones": [
        ("hips", "hips", "spine_1", None), ("spine_01", "spine_1", "spine_2", "hips"),
        ("spine_02", "spine_2", "chest", "spine_01"), ("chest", "chest", "neck_1", "spine_02"),
        ("neck_01", "neck_1", "neck_2", "chest"), ("neck_02", "neck_2", "head", "neck_01"), ("head", "head", "nose", "neck_02"),
        ("tail_01", "tail_1", "tail_2", "hips"), ("tail_02", "tail_2", "tail_3", "tail_01"),
        ("tail_03", "tail_3", "tail_4", "tail_02"), ("tail_04", "tail_4", "tail_5", "tail_03"),
        ("tail_05", "tail_5", "tail_end", "tail_04"),
        ("leg_F{s}_1", "scapula_{s}", "shoulder_{s}", "chest"), ("leg_F{s}_2", "shoulder_{s}", "elbow_{s}", "leg_F{s}_1"),
        ("leg_F{s}_3", "elbow_{s}", "wrist_{s}", "leg_F{s}_2"), ("leg_F{s}_4", "wrist_{s}", "fpaw_{s}", "leg_F{s}_3"),
        ("leg_F{s}_5", "fpaw_{s}", "ftoe_{s}", "leg_F{s}_4"),
        ("leg_B{s}_1", "pelvis_{s}", "hip_{s}", "hips"), ("leg_B{s}_2", "hip_{s}", "knee_{s}", "leg_B{s}_1"),
        ("leg_B{s}_3", "knee_{s}", "hock_{s}", "leg_B{s}_2"), ("leg_B{s}_4", "hock_{s}", "hpaw_{s}", "leg_B{s}_3"),
        ("leg_B{s}_5", "hpaw_{s}", "htoe_{s}", "leg_B{s}_4"),
        ("wing_{s}_1", "wshoulder_{s}", "welbow_{s}", "chest"), ("wing_{s}_2", "welbow_{s}", "wwrist_{s}", "wing_{s}_1"),
        ("wing_{s}_3", "wwrist_{s}", "wtip_{s}", "wing_{s}_2"),
    ],
    "roll": {"leg_": "fwd", "wing_": "fwd"},
}

SERPENT_N = 12   # the body's bones from the neck to the tail's end
SERPENT = {
    "id": "serpent",
    # the user places the head (its base and its tip) and points along the body (body_1 .. body_7, tail_end); the
    # bones are spaced evenly along a smooth line through them
    "joints": [("nose", "mid"), ("head", "mid")] + [(f"body_{i}", "free") for i in range(1, 8)] + [("tail_end", "free")],
    "between": {},
    "bones": [],   # made along the line (blender_creature_template.py: spine_01 .. spine_NN, the head under spine_01)
    "roll": {},
    "segments": SERPENT_N,
}

# A multi-legged creature (an insect, a spider, a scorpion, a centipede): built for its options (multileg(opts)) -
# legs (pairs, front to back), pincers, a tail with a stinger, wings, antennae; the body: the head (to the face), the
# trunk the legs grow from (hips at its back .. chest up to the head), the abdomen behind it, mandibles on the head.
# Its joints: <part>_<pair>_<side> on a leg (coxa_1_L: the front pair's root on the body), the trunk's in-between
# points kept on the line from the waist to the head. A leg's bones: leg_L1_1 coxa (the root, turning the leg forward
# and back), _2 femur (up to the knee - the arch's top), _3 tibia (down to the ankle), _4 tarsus (to the foot's tip on
# the ground) - UniRig's naming of a spider's legs (blender_creature_auto.py), so the Mesh2Motion spider's clips find them.
MULTILEG_OPTS = {"pairs": 4, "claws": False, "tail": False, "wings": False, "antennae": False}
MULTILEG_TAIL_N = 5   # a tail's segments before the stinger (a scorpion's metasoma)


def multileg_opts(opts: dict | None = None, joints: dict | None = None) -> dict:
    """the options, from what was asked, else read off a markup's joints (its legs, pincers, tail, wings, antennae)"""
    o = dict(MULTILEG_OPTS)
    if joints:
        o["pairs"] = max([int(j.split("_")[1]) for j in joints if j.startswith("coxa_") and j.split("_")[1].isdigit()] or [o["pairs"]])
        o["claws"] = "palp_L" in joints
        o["tail"] = "sting" in joints
        o["wings"] = "wbase_L" in joints
        o["antennae"] = "ant_L" in joints
    for k, v in (opts or {}).items():
        if k in o:
            o[k] = v
    o["pairs"] = max(2, min(20, int(o["pairs"])))
    for k in ("claws", "tail", "wings", "antennae"):
        o[k] = bool(o[k])
    return o


def multileg_trunk(pairs: int) -> int:
    """the trunk's bones (the legs' body): 2 for a short one (a spider's, a beetle's), up to 8 along a centipede"""
    return max(2, min(8, round(pairs / 2)))


def multileg(opts: dict | None = None) -> dict:
    o = multileg_opts(opts)
    N, K = o["pairs"], multileg_trunk(o["pairs"])
    joints = [("face", "mid"), ("head", "mid")] + [(f"trunk_{i}", "mid") for i in range(K - 1, 0, -1)] + \
             [("waist", "mid"), ("abd_1", "mid"), ("abd_end", "mid"), ("mand_L", "L"), ("mtip_L", "L")]
    between = {f"trunk_{i}": ("waist", "head", i / K) for i in range(1, K)}
    between["abd_1"] = ("waist", "abd_end", 0.5)
    trunk = ["waist"] + [f"trunk_{i}" for i in range(1, K)] + ["head"]
    names = ["hips"] + [f"spine_{i:02d}" for i in range(1, K - 1)] + ["chest"]
    bones = [(names[i], trunk[i], trunk[i + 1], names[i - 1] if i else None) for i in range(K)]
    bones += [("head", "head", "face", "chest"), ("abdomen_01", "waist", "abd_1", "hips"),
              ("abdomen_02", "abd_1", "abd_end", "abdomen_01"), ("mandible_{s}", "mand_{s}", "mtip_{s}", "head")]
    for i in range(1, N + 1):
        joints += [(f"coxa_{i}_L", "L"), (f"femur_{i}_L", "L"), (f"knee_{i}_L", "L"), (f"ankle_{i}_L", "L"), (f"toe_{i}_L", "L")]
        bones += [(f"leg_{{s}}{i}_1", f"coxa_{i}_{{s}}", f"femur_{i}_{{s}}", "@trunk"),
                  (f"leg_{{s}}{i}_2", f"femur_{i}_{{s}}", f"knee_{i}_{{s}}", f"leg_{{s}}{i}_1"),
                  (f"leg_{{s}}{i}_3", f"knee_{i}_{{s}}", f"ankle_{i}_{{s}}", f"leg_{{s}}{i}_2"),
                  (f"leg_{{s}}{i}_4", f"ankle_{i}_{{s}}", f"toe_{i}_{{s}}", f"leg_{{s}}{i}_3")]
    if o["claws"]:   # a pincer: the arm (palp .. elbow .. wrist), the hand with its fixed finger, the movable finger
        joints += [("palp_L", "L"), ("pelbow_L", "L"), ("pwrist_L", "L"), ("claw_L", "L"), ("hinge_L", "L"), ("pinch_L", "L")]
        bones += [("claw_{s}_1", "palp_{s}", "pelbow_{s}", "chest"), ("claw_{s}_2", "pelbow_{s}", "pwrist_{s}", "claw_{s}_1"),
                  ("claw_{s}_3", "pwrist_{s}", "claw_{s}", "claw_{s}_2"), ("claw_{s}_4", "hinge_{s}", "pinch_{s}", "claw_{s}_3")]
    if o["antennae"]:
        joints += [("ant_L", "L"), ("amid_L", "L"), ("atip_L", "L")]
        bones += [("antenna_{s}_1", "ant_{s}", "amid_{s}", "head"), ("antenna_{s}_2", "amid_{s}", "atip_{s}", "antenna_{s}_1")]
    if o["wings"]:   # a wing (a beetle's wing case): its base on the back, folded along it to its tip
        joints += [("wbase_L", "L"), ("wmid_L", "L"), ("wtip_L", "L")]
        bones += [("wing_{s}_1", "wbase_{s}", "wmid_{s}", "@trunk"), ("wing_{s}_2", "wmid_{s}", "wtip_{s}", "wing_{s}_1")]
    if o["tail"]:    # a scorpion's: from the abdomen's end, curled as it is (free points), the stinger last
        T = MULTILEG_TAIL_N
        joints += [(f"tail_{i}", "mid") for i in range(1, T + 2)] + [("sting", "mid")]
        bones += [(f"tail_{i:02d}", f"tail_{i}", f"tail_{i + 1}", f"tail_{i - 1:02d}" if i > 1 else "abdomen_02") for i in range(1, T + 1)]
        bones += [("tail_sting", f"tail_{T + 1}", "sting", f"tail_{T:02d}")]
    return {"id": "multileg", "opts": o, "joints": joints, "between": between, "bones": bones, "roll": {}}


TEMPLATES = {"quadruped": QUADRUPED, "dragon": DRAGON, "bird": BIRD, "serpent": SERPENT, "multileg": multileg()}


def suggest_template(name: str) -> str:
    """the template a model is first opened with: a dragon by its name (the user picks another with one click), else
    the quadruped (the commonest body)"""
    n = (name or "").lower()
    return "dragon" if "dragon" in n or "дракон" in n else "quadruped"


def template(tpl_id: str, opts: dict | None = None, joints: dict | None = None) -> dict:
    """the template; a multi-legged one built for its options (asked, else read off the joints)"""
    if tpl_id == "multileg":
        return multileg(multileg_opts(opts, joints))
    return TEMPLATES[tpl_id]

# ---------------------------------------------------------------- the procedural clips (creature_gait.py) by body kind
PROC_CLIPS = {"quadruped": ["idle", "walk", "walk_left", "walk_right", "trot", "run", "run_left", "run_right", "jump", "attack"],
              "bird": ["idle", "walk", "run", "flap", "glide", "attack"],
              "serpent": ["idle", "walk", "run", "attack"],
              "multileg": ["idle", "walk", "walk_left", "walk_right", "run", "run_left", "run_right", "attack", "attack_strong", "claw_snap",
                           "claw_attack", "sting", "death"]}
PROC_LOOPS = {"idle", "walk", "walk_left", "walk_right", "trot", "run", "run_left", "run_right", "flap", "glide"}
# the clips that need a part: pincers, a tail's stinger (a multi-legged creature without them takes the rest)
PROC_NEEDS = {"claw_snap": "claw_L_4", "claw_attack": "claw_L_4", "sting": "tail_sting"}

# mechanisms' templates (a drone, a turret: mech_templates.py, the «Mechanisms and robots» work) join these when present
try:
    import mech_templates as _MT
except ImportError:
    _MT = None
if _MT is not None:
    TEMPLATES.update(_MT.TEMPLATES)
    PROC_CLIPS.update(_MT.PROC_CLIPS)
    PROC_LOOPS |= _MT.PROC_LOOPS


def proc_name(c: str) -> str:
    """the clip's name in the GLB: loops end in Godot's «_loop» (imported looping, the suffix taken off)"""
    return c + "_loop" if c in PROC_LOOPS else c


def proc_clips(names) -> list:
    """the procedural clips a skeleton takes: its body's, less those needing a part it has not (pincers, a stinger)"""
    names = set(names)
    return [c for c in PROC_CLIPS.get(body_kind(names) or "", []) if c not in PROC_NEEDS or PROC_NEEDS[c] in names]


def body_kind(names) -> str | None:
    """a skeleton's body by its bones' names: four legs - a quadruped; two hind legs and wings - a bird; no legs and a
    long spine - a serpent; legs by number (leg_L1_ .. leg_R3_ and more: three pairs and up) - a multi-legged one"""
    names = set(names)
    k = _MT.body_kind(names) if _MT is not None else None
    if k:
        return k
    legs = {n[4:6] for n in names if n.startswith("leg_") and len(n) > 6}
    import re
    numbered = {m[1] for n in names for m in [re.match(r"leg_([LR]\d+)_\d+$", n)] if m}
    if sum(k[0] == "L" for k in numbered) >= 3 and sum(k[0] == "R" for k in numbered) >= 3:
        return "multileg"
    if {"FL", "FR", "BL", "BR"} <= legs:
        return "quadruped"
    if {"BL", "BR"} <= legs and any(n.startswith("wing_L_") for n in names):
        return "bird"
    if not legs and sum(n.startswith("spine_") for n in names) >= 6:
        return "serpent"
    return None


def mirror_id(j: str) -> str | None:
    return j[:-2] + "_R" if j.endswith("_L") else j[:-2] + "_L" if j.endswith("_R") else None


def joint_ids(tpl: dict) -> list:
    """every joint, the right side's too"""
    out = []
    for j, kind in tpl["joints"]:
        out.append(j)
        if kind == "L":
            out.append(mirror_id(j))
    return out


def bones(tpl: dict) -> list:
    """[(name, head, tail, parent)] with both sides"""
    out = []
    for name, h, t, p in tpl["bones"]:
        if "{s}" in name or "{s}" in h:
            for s in "LR":
                out.append((name.format(s=s), h.format(s=s), t.format(s=s), p.format(s=s) if p else None))
        else:
            out.append((name, h, t, p))
    return out


def mirrored(joints: dict, cx: float) -> dict:
    """the right side made from the left one (x mirrored about cx) where the right is missing"""
    out = dict(joints)
    for j, p in joints.items():
        m = mirror_id(j)
        if m and j.endswith("_L") and m not in joints:
            out[m] = [2 * cx - p[0], p[1], p[2]]
    return out


# ---------------------------------------------------------------- the model's points
def load_points(glb: Path):
    """(vertices N x 3, face areas' share per vertex N) of every mesh of a GLB in glTF world space (scene transforms
    applied), skinned or not."""
    import trimesh
    sc = trimesh.load(str(glb), force="scene", process=False, skip_materials=True)
    vs, ws = [], []
    for node in sc.graph.nodes_geometry:
        T, gname = sc.graph[node]
        g = sc.geometry[gname]
        if not hasattr(g, "vertices") or len(g.vertices) == 0:
            continue
        v = trimesh.transform_points(np.asarray(g.vertices, dtype=np.float64), T)
        w = np.zeros(len(v))
        if hasattr(g, "faces") and len(g.faces):
            a = trimesh.triangles.area(v[g.faces])
            np.add.at(w, g.faces.ravel(), np.repeat(a / 3, 3))
        else:
            w[:] = 1.0
        vs.append(v)
        ws.append(w)
    if not vs:
        raise RuntimeError("no meshes")
    return np.concatenate(vs), np.concatenate(ws)


def turn(P: np.ndarray, yaw: float) -> np.ndarray:
    """points turned about +Y by yaw degrees (glTF): the markup's frame"""
    a = math.radians(yaw)
    c, s = math.cos(a), math.sin(a)
    out = P.copy()
    out[:, 0] = c * P[:, 0] + s * P[:, 2]
    out[:, 2] = -s * P[:, 0] + c * P[:, 2]
    return out


def guess_yaw(P: np.ndarray, W: np.ndarray, kind: str) -> float:
    """which way the creature looks: the body's long horizontal axis (0 / 90 degrees), then its end with more mass
    beyond the legs (the head and neck weigh more than a rump and a tail); a serpent's head is the thicker end"""
    best = None
    for yaw in (0.0, 90.0, 180.0, 270.0):
        Q = turn(P, yaw)
        if kind == "bird":
            # (spread wings are longer than the body: the body is the middle strip's long axis; the head's end is
            # the higher one - a standing bird holds its head over its tail)
            cxq = (Q[:, 0].min() + Q[:, 0].max()) / 2
            strip = Q[np.abs(Q[:, 0] - cxq) < 0.12 * np.ptp(Q[:, 0])]
            if len(strip) < 20:
                continue
            z0s, z1s = strip[:, 2].min(), strip[:, 2].max()
            k = 0.2 * (z1s - z0s)
            front, back = strip[strip[:, 2] > z1s - k], strip[strip[:, 2] < z0s + k]
            if np.ptp(strip[:, 2]) < np.ptp(strip[:, 0]):
                continue
            score = np.percentile(front[:, 1], 90) - np.percentile(back[:, 1], 90)
            if best is None or score > best[0]:
                best = (score, yaw)
            continue
        lx, lz = np.ptp(Q[:, 0]), np.ptp(Q[:, 2])
        if lz < lx * 0.8:   # (the long axis across: not this way)
            continue
        y0, H = Q[:, 1].min(), np.ptp(Q[:, 1])
        z0, z1 = Q[:, 2].min(), Q[:, 2].max()
        if kind in ("serpent", "dragon"):
            # the head's end: thicker (its cross-section) than the tail's tapering end (a dragon's skull too, its tail low)
            k = 0.12 * (z1 - z0)
            front = Q[Q[:, 2] > z1 - k]
            back = Q[Q[:, 2] < z0 + k]
            score = (np.ptp(front[:, 1]) + np.ptp(front[:, 0])) - (np.ptp(back[:, 1]) + np.ptp(back[:, 0])) if len(front) and len(back) else 0
        else:
            low = Q[Q[:, 1] < y0 + 0.12 * H]
            if len(low) < 8:
                continue
            lf, lb = np.percentile(low[:, 2], 95), np.percentile(low[:, 2], 5)
            score = W[Q[:, 2] > lf].sum() - W[Q[:, 2] < lb].sum()
        if best is None or score > best[0]:
            best = (score, yaw)
    return best[1] if best else 0.0


def _kmeans(X, init, iters=30):
    C = np.array(init, dtype=float)
    for _ in range(iters):
        d = ((X[:, None, :] - C[None, :, :]) ** 2).sum(-1)
        lab = d.argmin(1)
        for k in range(len(C)):
            if (lab == k).any():
                C[k] = X[lab == k].mean(0)
    return C, lab


def _slice(P, z, half):
    return P[np.abs(P[:, 2] - z) < half]


def _spine_y(P, z, half, cx, lo=None):
    """the height of the spine at z: 72 % from the body's underside to its top (robust: percentiles, the mid strip)"""
    S = _slice(P, z, half)
    if lo is not None:
        S = S[S[:, 1] > lo]
    w = np.ptp(P[:, 0])
    S2 = S[np.abs(S[:, 0] - cx) < 0.25 * w] if len(S) else S
    S = S2 if len(S2) > 10 else S
    if not len(S):
        return None, None, None
    top, bot = np.percentile(S[:, 1], 97), np.percentile(S[:, 1], 3)
    return bot + 0.72 * (top - bot), bot, top


def _spine_y_body(P, z, half, cx, lo, w):
    """the spine's height on a body strip `w` wide (a dragon's wings kept out): the top of the body's own points,
    93 % of the way from the belly to the back (the vertebrae lie just under the back's line)"""
    S = _slice(P, z, half)
    if lo is not None:
        S = S[S[:, 1] > lo]
    S2 = S[np.abs(S[:, 0] - cx) < 0.5 * w] if len(S) else S
    S = S2 if len(S2) > 10 else S
    if not len(S):
        return None, None, None
    top, bot = np.percentile(S[:, 1], 95), np.percentile(S[:, 1], 3)
    return bot + 0.93 * (top - bot), bot, top


def _column(P, x, z, y, r):
    """the leg's middle at height y: the vertices within r of (x, z) in a thin band"""
    band = P[np.abs(P[:, 1] - y) < r * 0.5]
    near = band[(band[:, 0] - x) ** 2 + (band[:, 2] - z) ** 2 < r * r]
    if len(near) < 4:
        return x, z
    return float(near[:, 0].mean()), float(near[:, 2].mean())


def _legs(Q, y0, H, cx, n_front=2, n_back=2):
    """the paws on the ground: the lowest band of vertices in four groups (k-means from the corners) - their middles,
    toe tips and widths; a bird's two feet the same with two"""
    low = Q[Q[:, 1] < y0 + 0.08 * H]
    if len(low) < 8:
        low = Q[Q[:, 1] < y0 + 0.15 * H]
    X = low[:, [0, 2]]
    xs, zs = np.percentile(X[:, 0], [10, 90]), np.percentile(X[:, 1], [10, 90])
    init = []
    if n_front:
        init += [(xs[1], zs[1]), (xs[0], zs[1])]
    if n_back:
        init += [(xs[1], zs[0]), (xs[0], zs[0])]
    C, lab = _kmeans(X, init)
    out = []
    for k in range(len(C)):
        pts = low[lab == k]
        if not len(pts):
            out.append(None)
            continue
        out.append({"x": float(pts[:, 0].mean()), "z": float(pts[:, 2].mean()), "toe_z": float(np.percentile(pts[:, 2], 97)),
                    "w": float(max(np.ptp(pts[:, 0]), np.ptp(pts[:, 2]), 1e-3))})
    return out


def _side_pair(a, b, cx):
    """(left, right) of two paws: left is +X; one missing - the other's mirror"""
    if a is None and b is None:
        return None, None
    if a is None:
        a = {**b, "x": 2 * cx - b["x"]}
    if b is None:
        b = {**a, "x": 2 * cx - a["x"]}
    return (a, b) if a["x"] >= b["x"] else (b, a)


def guess(glb: Path, template: str, yaw: float | None = None, opts: dict | None = None) -> dict:
    """the template's joints placed on the model by its shape (a first guess the user moves on the markup page)"""
    if _MT is not None and template in _MT.TEMPLATES:
        return _MT.guess(Path(glb), template, yaw)
    if template == "multileg":   # (its own: legs traced through the model's volume, creature_multileg.py)
        import creature_multileg
        return creature_multileg.guess(Path(glb), multileg_opts(opts), yaw, auto_pairs=not (opts or {}).get("pairs"))
    P0, W = load_points(Path(glb))
    if yaw is None:
        yaw = guess_yaw(P0, W, template)
    Q = turn(P0, yaw)
    lo, hi = Q.min(0), Q.max(0)
    cx = float((lo[0] + hi[0]) / 2)
    y0, H = float(lo[1]), float(hi[1] - lo[1])
    z0, z1 = float(lo[2]), float(hi[2])
    L = z1 - z0
    J = {}
    fn = {"quadruped": _guess_quadruped, "dragon": _guess_dragon, "bird": _guess_bird, "serpent": _guess_serpent}[template]
    fn(Q, J, cx, y0, H, z0, z1, L)
    J = {k: [round(float(v[0]), 5), round(float(v[1]), 5), round(float(v[2]), 5)] for k, v in J.items()}
    return {"template": template, "yaw": yaw, "cx": round(cx, 5), "joints": mirrored(J, cx), "mouth": None,
            "height": round(H, 5), "length": round(L, 5)}


def _lerp(a, b, t):
    return [a[i] + (b[i] - a[i]) * t for i in range(3)]


def _guess_quadruped(Q, J, cx, y0, H, z0, z1, L):
    legs = _legs(Q, y0, H, cx)
    fl, fr = _side_pair(legs[0], legs[1], cx)
    bl, br = _side_pair(legs[2], legs[3], cx)
    if fl is None or bl is None:
        raise RuntimeError("no legs found")
    zf, zb = (fl["z"] + fr["z"]) / 2, (bl["z"] + br["z"]) / 2
    half = 0.04 * L
    # the underside between the legs (the belly) and the back's line
    mid = _slice(Q, (zf + zb) / 2, half)
    belly = float(np.percentile(mid[np.abs(mid[:, 0] - cx) < 0.3 * np.ptp(Q[:, 0])][:, 1], 3)) if len(mid) else y0 + 0.45 * H
    belly = min(max(belly, y0 + 0.2 * H), y0 + 0.7 * H)
    yf, _, top_f = _spine_y(Q, zf, half, cx, lo=belly)
    yb, _, top_b = _spine_y(Q, zb, half, cx, lo=belly)
    yf = yf if yf is not None else y0 + 0.8 * H
    yb = yb if yb is not None else y0 + 0.8 * H
    top_f = top_f if top_f is not None else y0 + H
    top_b = top_b if top_b is not None else y0 + H
    J["chest"] = [cx, yf, zf + 0.02 * L]
    J["hips"] = [cx, yb, zb + 0.02 * L]
    J["spine_1"] = _lerp(J["hips"], J["chest"], 1 / 3)
    J["spine_2"] = _lerp(J["hips"], J["chest"], 2 / 3)
    # the head: the front-most part of the model (the snout's tip on the middle line), its base a head's length back
    front = Q[Q[:, 2] > z1 - 0.03 * L]
    nose_y = float(np.median(front[:, 1])) if len(front) else yf
    J["nose"] = [cx, nose_y, z1 - 0.01 * L]
    head_len = max(0.22 * L, min(0.32 * L, (z1 - zf) * 0.6))
    zh = z1 - head_len
    yh, bh, th = _spine_y(Q, zh, half, cx, lo=y0 + 0.25 * H)
    J["head"] = [cx, (bh + 0.6 * (th - bh)) if yh is not None else nose_y, zh]
    # the neck: on the line from the withers to the head, a little above it (a neck's top arches)
    J["neck_1"] = _lerp(J["chest"], J["head"], 0.4)
    J["neck_1"][1] += 0.02 * H
    J["neck_2"] = _lerp(J["neck_1"], J["head"], 0.5)
    # the tail: from the rump's top-back to the furthest point behind it
    rear = Q[Q[:, 2] < z0 + 0.06 * L]
    t1 = [cx, yb + 0.05 * H, max(z0 + 0.04 * L, zb - 0.16 * L)]
    behind = Q[(Q[:, 2] < t1[2]) & (np.abs(Q[:, 0] - cx) < 0.12 * np.ptp(Q[:, 0]) + 0.02 * L)]
    if len(behind):
        d = np.linalg.norm(behind - np.array(t1), axis=1)
        tip = behind[int(d.argmax())]
        J["tail_end"] = [cx, float(tip[1]), float(tip[2])]
    else:
        J["tail_end"] = [cx, t1[1] - 0.05 * H, t1[2] - 0.1 * L]
    if len(rear) and J["tail_end"][2] > t1[2] - 0.03 * L:
        J["tail_end"][2] = t1[2] - 0.05 * L
    J["tail_1"] = t1
    for k, t in (("tail_2", .25), ("tail_3", .5), ("tail_4", .75)):
        J[k] = _lerp(t1, J["tail_end"], t)
    # the legs: front - the scapula's top under the back, the shoulder joint, the elbow at the chest's underside, the
    # wrist a quarter up, the paw's ball and the toe's tip; hind - the pelvis, the hip joint, the knee (forward), the
    # hock (back), the paw and the toe
    hf, hb = top_f - y0, top_b - y0
    for paw, s in ((fl, "L"), (fr, "R")):
        x, zp = paw["x"], paw["z"]
        r = max(paw["w"] * 0.9, 0.04 * L)
        xw, zw = _column(Q, x, zp, y0 + 0.25 * hf, r)
        xe, ze = _column(Q, x, zp, belly + 0.02 * H, r * 1.4)
        J[f"ftoe_{s}"] = [x, y0, max(paw["toe_z"], zp + 0.02 * L)]
        J[f"fpaw_{s}"] = [x, y0 + 0.05 * hf, zp]
        J[f"wrist_{s}"] = [xw, y0 + 0.25 * hf, zw]
        xe = 0.75 * x + 0.25 * xe
        J[f"elbow_{s}"] = [xe, belly + 0.02 * H, ze - 0.03 * L]
        J[f"shoulder_{s}"] = [xe * 0.95 + cx * 0.05, belly + 0.45 * (yf - belly) + 0.05 * H, ze + 0.06 * L]
        J[f"scapula_{s}"] = [cx + (xe - cx) * 0.55, yf + 0.04 * H, ze - 0.02 * L]
    for paw, s in ((bl, "L"), (br, "R")):
        x, zp = paw["x"], paw["z"]
        r = max(paw["w"] * 0.9, 0.04 * L)
        xh, zk = _column(Q, x, zp, y0 + 0.3 * hb, r)
        xk, zkn = _column(Q, x, zp, belly + 0.02 * H, r * 1.4)
        J[f"htoe_{s}"] = [x, y0, max(paw["toe_z"], zp + 0.02 * L)]
        J[f"hpaw_{s}"] = [x, y0 + 0.05 * hb, zp]
        xk = 0.75 * x + 0.25 * xk
        xh = 0.75 * x + 0.25 * xh
        J[f"hock_{s}"] = [xh, y0 + 0.3 * hb, zk - 0.03 * L]
        J[f"knee_{s}"] = [xk, belly + 0.02 * H, zkn + 0.05 * L]
        J[f"hip_{s}"] = [xk * 0.95 + cx * 0.05, belly + 0.55 * (yb - belly), zkn - 0.02 * L]
        J[f"pelvis_{s}"] = [cx + (xk - cx) * 0.5, yb, zkn]


def _guess_dragon(Q, J, cx, y0, H, z0, z1, L):
    """a dragon's joints: the quadruped's legs and a body whose chest and hips stand on the leg roots (a dragon's
    front legs reach forward under the neck), the skull's back found by the neck's narrow section, the tail along the
    middle line, the wings' root at the shoulder's side, the elbow at the wing's peak and the tip at its farthest
    point (the first guess the user moves on the markup page)"""
    legs = _legs(Q, y0, H, cx)
    fl, fr = _side_pair(legs[0], legs[1], cx)
    bl, br = _side_pair(legs[2], legs[3], cx)
    if fl is None or bl is None:
        raise RuntimeError("no legs found")
    zf, zb = (fl["z"] + fr["z"]) / 2, (bl["z"] + br["z"]) / 2
    body_hw = max(abs(fl["x"] - cx), abs(fr["x"] - cx), abs(bl["x"] - cx), abs(br["x"] - cx), 0.04 * L)
    half = 0.04 * L
    mid = _slice(Q, (zf + zb) / 2, half)
    belly = float(np.percentile(mid[np.abs(mid[:, 0] - cx) < 0.6 * body_hw][:, 1], 3)) if len(mid) else y0 + 0.45 * H
    belly = min(max(belly, y0 + 0.2 * H), y0 + 0.7 * H)

    # the legs' x and z first: their roots place the chest and the hips
    def front(paw, s):
        x, zp = paw["x"], paw["z"]
        r = max(paw["w"] * 0.9, 0.04 * L)
        xw, zw = _column(Q, x, zp, y0 + 0.25 * H, r)
        xe, ze = _column(Q, x, zp, belly + 0.02 * H, r * 1.4)
        xe = 0.75 * x + 0.25 * xe
        J[f"ftoe_{s}"] = [x, y0, max(paw["toe_z"], zp + 0.02 * L)]
        J[f"fpaw_{s}"] = [x, y0 + 0.05 * H, zp]
        J[f"wrist_{s}"] = [xw, y0 + 0.25 * H, zw]
        J[f"elbow_{s}"] = [xe, belly + 0.02 * H, ze - 0.03 * L]
        J[f"shoulder_{s}"] = [xe * 0.95 + cx * 0.05, belly + 0.45 * (y0 + 0.75 * H - belly) + 0.05 * H, ze + 0.06 * L]
        J[f"scapula_{s}"] = [cx + (xe - cx) * 0.55, y0 + 0.78 * H, ze - 0.02 * L]
        return J[f"scapula_{s}"][2], J[f"shoulder_{s}"][2]

    def hind(paw, s):
        x, zp = paw["x"], paw["z"]
        r = max(paw["w"] * 0.9, 0.04 * L)
        xh, zk = _column(Q, x, zp, y0 + 0.3 * H, r)
        xk, zkn = _column(Q, x, zp, belly + 0.02 * H, r * 1.4)
        xk = 0.75 * x + 0.25 * xk
        xh = 0.75 * x + 0.25 * xh
        J[f"htoe_{s}"] = [x, y0, max(paw["toe_z"], zp + 0.02 * L)]
        J[f"hpaw_{s}"] = [x, y0 + 0.05 * H, zp]
        J[f"hock_{s}"] = [xh, y0 + 0.3 * H, zk - 0.03 * L]
        J[f"knee_{s}"] = [xk, belly + 0.02 * H, zkn + 0.05 * L]
        J[f"hip_{s}"] = [xk * 0.95 + cx * 0.05, belly + 0.55 * (y0 + 0.75 * H - belly), zkn - 0.02 * L]
        J[f"pelvis_{s}"] = [cx + (xk - cx) * 0.5, y0 + 0.78 * H, zkn]
        return J[f"pelvis_{s}"][2]

    z_chest = (front(fl, "L")[0] + front(fr, "R")[0]) / 2 + 0.03 * L
    z_hips = (hind(bl, "L") + hind(br, "R")) / 2 + 0.03 * L
    yf, _, top_f = _spine_y_body(Q, z_chest, half, cx, belly, 0.8 * body_hw)
    yb, _, top_b = _spine_y_body(Q, z_hips, half, cx, belly, 0.8 * body_hw)
    yf = yf if yf is not None else y0 + 0.75 * H
    yb = yb if yb is not None else y0 + 0.75 * H
    hf, hb = (top_f or y0 + 0.8 * H) - y0, (top_b or y0 + 0.8 * H) - y0
    J["chest"] = [cx, yf, z_chest]
    J["hips"] = [cx, yb, z_hips]
    J["spine_1"] = _lerp(J["hips"], J["chest"], 1 / 3)
    J["spine_2"] = _lerp(J["hips"], J["chest"], 2 / 3)
    # the legs' heights: the back's top at their roots
    for s in "LR":
        J[f"fpaw_{s}"][1] = y0 + 0.05 * hf
        J[f"wrist_{s}"][1] = y0 + 0.25 * hf
        J[f"shoulder_{s}"][1] = belly + 0.45 * (yf - belly) + 0.05 * H
        J[f"scapula_{s}"][1] = yf + 0.03 * H
        J[f"hpaw_{s}"][1] = y0 + 0.05 * hb
        J[f"hock_{s}"][1] = y0 + 0.3 * hb
        J[f"pelvis_{s}"][1] = yb

    # the head's base: the neck's narrowest section, then the skull's wide start
    head_z = None
    zs, widths = [], []
    for i in range(40):
        a = z_chest + (z1 - z_chest) * i / 40
        b = z_chest + (z1 - z_chest) * (i + 1) / 40
        S = Q[(Q[:, 2] >= a) & (Q[:, 2] < b) & (Q[:, 1] > y0 + 0.22 * H) & (Q[:, 1] < y0 + 0.9 * H)
              & (np.abs(Q[:, 0] - cx) < 1.3 * body_hw)]
        if len(S) > 30:
            zs.append((a + b) / 2)
            widths.append(float(np.ptp(S[:, 0])))
    if len(zs) > 6:
        k = int(np.argmin(widths[: max(2, int(0.7 * len(widths)))]))
        wmin = widths[k]
        for i in range(k, len(zs)):
            if widths[i] > 1.25 * wmin and widths[i] > 0.25 * body_hw:
                head_z = zs[i]
                break
    if head_z is None:
        head_z = z1 - 0.16 * L
    head_z = max(head_z, z_chest + 0.02 * L)
    front_pts = Q[Q[:, 2] > z1 - 0.03 * L]
    nose_y = float(np.median(front_pts[:, 1])) if len(front_pts) else yf
    J["nose"] = [cx, nose_y, z1 - 0.01 * L]
    S = Q[(Q[:, 2] > head_z - half) & (Q[:, 2] < head_z + half) & (np.abs(Q[:, 0] - cx) < 0.8 * body_hw)]
    head_y = float(np.percentile(S[:, 1], 60)) + 0.01 * H if len(S) > 10 else nose_y
    J["head"] = [cx, head_y, head_z]

    # the neck: 2 bones on the line chest -> head, the middle line's height
    for i, nm in ((1, "neck_1"), (2, "neck_2")):
        p = _lerp(J["chest"], J["head"], i / 3)
        S = Q[(Q[:, 2] > p[2] - half) & (Q[:, 2] < p[2] + half) & (np.abs(Q[:, 0] - cx) < 0.6 * body_hw)]
        if len(S) > 10:
            p[1] = float(np.median(S[:, 1])) + 0.01 * H
        J[nm] = p

    # the tail: from the rump to the rearmost point, 5 bones
    behind = Q[(Q[:, 2] < z_hips) & (np.abs(Q[:, 0] - cx) < 0.6 * body_hw)]
    if len(behind):
        zt = float(behind[:, 2].min())
        tail_y = float(np.median(behind[behind[:, 2] < zt + 0.03 * L][:, 1]))
    else:
        zt, tail_y = z0, yb - 0.1 * H
    J["tail_end"] = [cx, tail_y, zt]
    J["tail_1"] = [cx, yb - 0.03 * H, z_hips - 0.03 * L]
    for i, t in ((2, .2), (3, .4), (4, .6), (5, .8)):
        J[f"tail_{i}"] = _lerp(J["tail_1"], J["tail_end"], t)

    # the wings: the root at the shoulder's side, the elbow the wing's peak, the tip its farthest point
    sh = [cx + 0.8 * body_hw, yf + 0.1 * H, z_chest - 0.02 * L]
    J["wshoulder_L"] = sh
    S = Q[(Q[:, 0] - cx > 0.9 * body_hw) & (Q[:, 1] > y0 + 0.25 * H)]
    if len(S) > 50:
        elbow = S[int(S[:, 1].argmax())]
        d = np.linalg.norm(S - np.array(sh), axis=1)
        tip = S[int(d.argmax())]
        J["welbow_L"] = [float(elbow[0]), float(elbow[1]), float(elbow[2])]
        J["wtip_L"] = [float(tip[0]), float(tip[1]), float(tip[2])]
    else:
        J["welbow_L"] = [sh[0] + 0.1 * L, sh[1] + 0.08 * H, sh[2] - 0.1 * L]
        J["wtip_L"] = [sh[0] + 0.25 * L, sh[1] + 0.02 * H, sh[2] - 0.3 * L]
    J["wwrist_L"] = _lerp(J["welbow_L"], J["wtip_L"], 0.55)


def _guess_bird(Q, J, cx, y0, H, z0, z1, L):
    legs = _legs(Q, y0, H, cx, n_front=2, n_back=0)
    fl, fr = _side_pair(legs[0], legs[1], cx)
    if fl is None:
        fl = {"x": cx + 0.08 * L, "z": (z0 + z1) / 2, "toe_z": (z0 + z1) / 2 + 0.05 * L, "w": 0.03 * L}
    zl = fl["z"]
    W = np.ptp(Q[:, 0])
    # the body: the bulk above the legs; the hips over the feet, the chest in front of them
    body = Q[Q[:, 1] > y0 + 0.3 * H]
    by = float(np.percentile(body[:, 1], 50)) if len(body) else y0 + 0.55 * H
    J["hips"] = [cx, by, zl - 0.02 * L]
    J["chest"] = [cx, by + 0.05 * H, zl + 0.16 * L]
    J["spine_1"] = _lerp(J["hips"], J["chest"], 0.5)
    # the head: the highest part in front (a standing bird's) - its top's front, the beak its front-most point
    upper = Q[(Q[:, 1] > y0 + 0.65 * H) & (Q[:, 2] > zl)]
    if len(upper) > 10:
        hz = float(np.percentile(upper[:, 2], 50))
        hy = float(np.percentile(upper[:, 1], 50))
        tip = upper[int(upper[:, 2].argmax())]
        J["head"] = [cx, hy, hz]
        J["beak"] = [cx, float(tip[1]), float(tip[2])]
    else:
        J["head"] = [cx, y0 + 0.85 * H, z1 - 0.15 * L]
        J["beak"] = [cx, y0 + 0.85 * H, z1]
    J["neck_1"] = _lerp(J["chest"], J["head"], 0.25)
    J["neck_2"] = _lerp(J["neck_1"], J["head"], 1 / 3)
    J["neck_3"] = _lerp(J["neck_1"], J["head"], 2 / 3)
    back = Q[(Q[:, 2] < z0 + 0.1 * L)]
    ty = float(np.median(back[:, 1])) if len(back) else by
    J["tail_1"] = [cx, by, zl - 0.12 * L]
    J["tail_end"] = [cx, ty, z0]
    J["tail_2"] = _lerp(J["tail_1"], J["tail_end"], 0.5)
    x = fl["x"]
    J["toe_L"] = [x, y0, max(fl["toe_z"], fl["z"] + 0.03 * L)]
    J["foot_L"] = [x, y0 + 0.02 * H, fl["z"]]
    J["ankle_L"] = [x, y0 + 0.22 * H, fl["z"] - 0.02 * L]
    J["knee_L"] = [cx + (x - cx) * 0.9, by - 0.12 * H, fl["z"] + 0.06 * L]
    J["hip_L"] = [cx + (x - cx) * 0.8, by, fl["z"] - 0.04 * L]
    J["pelvis_L"] = [cx + (x - cx) * 0.4, by + 0.03 * H, fl["z"] - 0.04 * L]
    # the wings: the furthest point to the left above the legs is the wing's tip (a spread wing), else folded along
    # the body's side
    side = Q[(Q[:, 0] > cx) & (Q[:, 1] > y0 + 0.3 * H)]
    tipw = side[int(side[:, 0].argmax())] if len(side) else np.array([cx + W / 2, by, zl])
    sh = [cx + 0.35 * (W / 2 if np.ptp(Q[:, 0]) < 0.6 * L else 0.12 * L), by + 0.12 * H, J["chest"][2] - 0.02 * L]
    J["wshoulder_L"] = sh
    if tipw[0] - cx > 0.4 * L:   # spread
        J["wtip_L"] = [float(tipw[0]), float(tipw[1]), float(tipw[2])]
        J["welbow_L"] = _lerp(sh, J["wtip_L"], 0.3)
        J["wwrist_L"] = _lerp(sh, J["wtip_L"], 0.58)
    else:   # folded along the side, the tip back
        J["welbow_L"] = [sh[0] + 0.03 * L, sh[1] - 0.06 * H, sh[2] - 0.08 * L]
        J["wwrist_L"] = [sh[0] + 0.03 * L, sh[1] - 0.02 * H, sh[2] + 0.02 * L]
        J["wtip_L"] = [sh[0] + 0.02 * L, sh[1] + 0.02 * H, z0 + 0.1 * L]


def _guess_serpent(Q, J, cx, y0, H, z0, z1, L):
    # the body's middle line: slices along the long axis, each slice's middle (a stretched or wavy snake)
    n = 40
    zs = np.linspace(z0, z1, n + 1)
    mids = []
    for a, b in zip(zs[:-1], zs[1:]):
        S = Q[(Q[:, 2] >= a) & (Q[:, 2] < b)]
        if len(S):
            mids.append([float(np.median(S[:, 0])), float(np.median(S[:, 1])), float((a + b) / 2)])
    mids = np.array(mids)
    # arc length along the middles, the points spaced evenly from the head (the front) to the tail's end
    mids = mids[::-1]
    seg = np.r_[0, np.cumsum(np.linalg.norm(np.diff(mids, axis=0), axis=1))]
    total = seg[-1]
    at = lambda s: [float(np.interp(s, seg, mids[:, i])) for i in range(3)]  # noqa: E731
    head_len = 0.07 * total
    J["nose"] = [mids[0][0], mids[0][1], z1]
    J["head"] = at(head_len)
    for i in range(1, 8):
        J[f"body_{i}"] = at(head_len + (total - head_len) * i / 8)
    J["tail_end"] = [mids[-1][0], mids[-1][1], z0]


# ---------------------------------------------------------------- a serpent's bones along its line
def catmull(pts: list, n: int) -> list:
    """n + 1 points spaced evenly (by arc length) along a Catmull-Rom line through pts"""
    P = [np.array(p, dtype=float) for p in pts]
    P = [2 * P[0] - P[1]] + P + [2 * P[-1] - P[-2]]
    dense = []
    for i in range(1, len(P) - 2):
        p0, p1, p2, p3 = P[i - 1], P[i], P[i + 1], P[i + 2]
        for t in np.linspace(0, 1, 24, endpoint=False):
            t2, t3 = t * t, t * t * t
            dense.append(0.5 * (2 * p1 + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t2 + (-p0 + 3 * p1 - 3 * p2 + p3) * t3))
    dense.append(P[-2])
    D = np.array(dense)
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(D, axis=0), axis=1))]
    return [[float(np.interp(v, s, D[:, i])) for i in range(3)] for v in np.linspace(0, s[-1], n + 1)]


def serpent_bones(joints: dict, n: int = SERPENT_N) -> list:
    """[(name, head point, tail point, parent)]: spine_01 .. spine_NN from the head's base back to the tail's end,
    the head bone from its base to the nose under spine_01"""
    line = [joints["head"]] + [joints[f"body_{i}"] for i in range(1, 8) if f"body_{i}" in joints] + [joints["tail_end"]]
    pts = catmull(line, n)
    out = [("head", joints["head"], joints["nose"], "spine_01")]
    for i in range(n):
        out.append((f"spine_{i + 1:02d}", pts[i], pts[i + 1], f"spine_{i:02d}" if i else None))
    return out


def _seg_dist(p, a, b) -> float:
    p, a, b = (np.asarray(x, dtype=float) for x in (p, a, b))
    ab = b - a
    t = float(np.clip(np.dot(p - a, ab) / max(np.dot(ab, ab), 1e-12), 0.0, 1.0))
    return float(np.linalg.norm(p - (a + ab * t)))


def build_list(tpl_id: str, joints: dict, opts: dict | None = None) -> list:
    """the bones to build: [(name, head [x,y,z], tail [x,y,z], parent)]; a multi-legged creature's legs and wings hang
    from the trunk's bone nearest their root"""
    if tpl_id == "serpent":
        return serpent_bones(joints, TEMPLATES["serpent"].get("segments", SERPENT_N))
    out = [(n, joints[h], joints[t], p) for n, h, t, p in bones(template(tpl_id, opts, joints))]
    trunk = [(n, h, t) for n, h, t, _p in out if n in ("hips", "chest") or n.startswith("spine_")]
    return [(n, h, t, min(trunk, key=lambda b: _seg_dist(h, b[1], b[2]))[0] if p == "@trunk" else p) for n, h, t, p in out]


def page_data(tpl_id: str, opts: dict | None = None) -> dict:
    """the template as the markup page draws it: joints (id, kind), lines between them, the in-between rules (a
    multi-legged one: for its options, given back to the page)"""
    tpl = template(tpl_id, opts)
    if tpl_id == "serpent":
        ids = [j for j, _ in tpl["joints"]]
        lines = [["nose", "head"], ["head", "body_1"]] + [[f"body_{i}", f"body_{i + 1}"] for i in range(1, 7)] + [["body_7", "tail_end"]]
    else:
        lines = [[h, t] for _n, h, t, _p in bones(tpl)]
        ids = joint_ids(tpl)
    return {"id": tpl_id, "joints": [{"id": j, "kind": k} for j, k in tpl["joints"]], "all": ids, "lines": lines,
            "between": {k: list(v) for k, v in tpl.get("between", {}).items()}, "opts": tpl.get("opts")}


if __name__ == "__main__":
    import json
    import sys
    print(json.dumps(guess(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "quadruped",
                           opts=json.loads(sys.argv[3]) if len(sys.argv) > 3 else None), indent=1))
