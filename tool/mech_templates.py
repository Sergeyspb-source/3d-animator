"""Skeleton templates for machines that are not animals: a DRONE (a body that hovers, an eye lens, rotors on arms)
and a TURRET (a hovering ring, a column that turns, guns that pitch). They plug into creature_templates.py (the same
markup page, creature_markup.html; the same build, blender_creature_template.py) and their clips come from
mech_clips.py (creature_gait.make_clips hands a drone or a turret over to it).

Coordinates: glTF (Y up), the machine turned to look along +Z (its left +X), as every template.

    TEMPLATES, PROC_CLIPS, PROC_LOOPS     merged into creature_templates' own
    guess(glb, template, yaw) -> markup   (the first guess the user moves on the page)
    body_kind(names) -> "drone" | "turret" | None
    plan_joints(markup) -> {bone: {...}}  the mechanical rig's per-joint options from the template's marks (a rotor's
                                          cut radius from its rim mark)
"""
import math
from pathlib import Path

import numpy as np

DRONE = {
    "id": "drone",
    # ground: under the body (the root); body: its middle; top: over it; lens: the eye's middle, lens_end in front of
    # it; arm: where a rotor's arm leaves the body; rotor: the hub; rotor_up: along the spin axis; rim: the edge of
    # what spins (the duct stays)
    "joints": [("ground", "mid"), ("body", "mid"), ("top", "mid"), ("lens", "mid"), ("lens_end", "mid"),
               ("arm_L", "L"), ("rotor_L", "L"), ("rotor_up_L", "L"), ("rim_L", "L")],
    "between": {},
    "bones": [("root", "ground", "body", None), ("body", "body", "top", "root"), ("lens", "lens", "lens_end", "body"),
              ("arm_{s}", "arm_{s}", "rotor_{s}", "body"), ("rotor_{s}", "rotor_{s}", "rotor_up_{s}", "arm_{s}")],
    "roll": {},
}
TURRET = {
    "id": "turret",
    # ground: under it; ring: the hovering ring's middle, ring_top over it; yaw: the turning column's foot; turret: the
    # head's middle; pivot: a gun's trunnion; muzzle: its front end
    "joints": [("ground", "mid"), ("ring", "mid"), ("ring_top", "mid"), ("yaw", "mid"), ("turret", "mid"),
               ("pivot_L", "L"), ("muzzle_L", "L")],
    "between": {},
    "bones": [("root", "ground", "ring", None), ("ring", "ring", "ring_top", "root"), ("yaw", "yaw", "turret", "ring"),
              ("gun_{s}", "pivot_{s}", "muzzle_{s}", "yaw")],
    "roll": {},
}
TEMPLATES = {"drone": DRONE, "turret": TURRET}
PROC_CLIPS = {"drone": ["idle", "fly", "strafe_left", "strafe_right", "turn_left", "turn_right", "attack", "hit", "death"],
              "turret": ["idle", "scan", "aim_left", "aim_right", "aim_up", "aim_down", "fire", "hit", "death"]}
PROC_LOOPS = {"fly", "strafe_left", "strafe_right", "turn_left", "turn_right", "scan"}


def body_kind(names):
    names = set(names)
    if "body" in names and any(n.startswith("rotor_") for n in names):
        return "drone"
    if "yaw" in names and any(n.startswith("gun_") for n in names):
        return "turret"
    return None


def _strip(Q, cx, frac):
    W = np.ptp(Q[:, 0])
    return Q[np.abs(Q[:, 0] - cx) < frac * W]


def guess_drone(Q, J, cx, y0, H, z0, z1, L):
    W = np.ptp(Q[:, 0])
    mid = _strip(Q, cx, 0.18)
    by, bz = float(np.median(mid[:, 1])), float(np.median(mid[:, 2]))
    J["body"] = [cx, by, bz]
    J["top"] = [cx, float(np.percentile(mid[:, 1], 97)), bz]
    J["ground"] = [cx, y0, bz]
    front = mid[mid[:, 2] > np.percentile(mid[:, 2], 92)]
    lz = float(mid[:, 2].max())
    J["lens"] = [cx, float(np.median(front[:, 1])), lz - 0.04 * L]
    J["lens_end"] = [cx, float(np.median(front[:, 1])), lz + 0.12 * L]
    # a rotor: what stands out to the side above the body's middle (a duct and its fan); its box's middle is the
    # hub, the fan's edge 0.7 of the smaller half-width (the duct round it stays on the arm)
    high = float(np.percentile(mid[:, 1], 70))
    side = Q[((Q[:, 0] - cx) > 0.25 * W) & (Q[:, 1] > high)]
    if len(side) < 30:
        side = Q[(Q[:, 0] - cx) > 0.3 * W]
    if len(side) < 10:
        side = Q[Q[:, 0] > cx]
    hx = float((side[:, 0].min() + side[:, 0].max()) / 2)
    hz = float((np.percentile(side[:, 2], 2) + np.percentile(side[:, 2], 98)) / 2)
    hy = float(np.median(side[:, 1]))
    half = 0.5 * float(min(np.ptp(side[:, 0]), np.percentile(side[:, 2], 98) - np.percentile(side[:, 2], 2)))
    J["rotor_L"] = [hx, hy, hz]
    J["rotor_up_L"] = [hx, hy + 0.15 * H, hz]
    J["rim_L"] = [hx + 0.7 * half, hy, hz]
    J["arm_L"] = [cx + 0.55 * (hx - cx), by + 0.55 * (hy - by), 0.5 * (bz + hz)]


def guess_turret(Q, J, cx, y0, H, z0, z1, L):
    W = np.ptp(Q[:, 0])
    cz = float(np.median(Q[:, 2]))
    ys = np.linspace(y0 + 0.02 * H, y0 + 0.98 * H, 60)
    wid = []
    for y in ys:
        s = Q[(Q[:, 1] >= y - 0.01 * H) & (Q[:, 1] < y + 0.01 * H)]
        wid.append(np.ptp(s[:, 0]) if len(s) > 5 else 0.0)
    wid = np.array(wid)
    low = ys < y0 + 0.6 * H
    yr = float(ys[low][np.argmax(wid[low])])
    J["ground"] = [cx, y0, cz]
    J["ring"] = [cx, yr, cz]
    J["ring_top"] = [cx, yr + 0.1 * H, cz]
    up = (ys > yr + 0.05 * H) & (ys < y0 + 0.85 * H) & (wid > 0)
    yn = float(ys[up][np.argmin(wid[up])]) if up.any() else yr + 0.15 * H
    J["yaw"] = [cx, yn, cz]
    head = Q[(Q[:, 1] > yn) & (np.abs(Q[:, 0] - cx) < 0.15 * W)]
    J["turret"] = [cx, float(np.median(head[:, 1])) if len(head) else yn + 0.2 * H,
                   float(np.median(head[:, 2])) if len(head) else cz]
    guns = Q[(Q[:, 1] > yn) & ((Q[:, 0] - cx) > 0.18 * W)]
    if len(guns) < 10:
        guns = Q[(Q[:, 1] > yn) & (Q[:, 0] > cx)]
    gy = float(np.median(guns[:, 1]))
    gx = float(np.median(guns[:, 0]))
    zb, zf = float(np.percentile(guns[:, 2], 5)), float(guns[:, 2].max())
    J["pivot_L"] = [gx, gy, zb + 0.3 * (zf - zb)]
    J["muzzle_L"] = [gx, gy, zf]


def guess(glb, template, yaw=None):
    import creature_templates as CT
    P0, W = CT.load_points(Path(glb))
    yaw = 0.0 if yaw is None else yaw   # (machines are made facing the front: turn by 90 on the page if not)
    Q = CT.turn(P0, yaw)
    lo, hi = Q.min(0), Q.max(0)
    cx = float((lo[0] + hi[0]) / 2)
    y0, H = float(lo[1]), float(hi[1] - lo[1])
    z0, z1 = float(lo[2]), float(hi[2])
    J = {}
    {"drone": guess_drone, "turret": guess_turret}[template](Q, J, cx, y0, H, z0, z1, z1 - z0)
    J = {k: [round(float(v[0]), 5), round(float(v[1]), 5), round(float(v[2]), 5)] for k, v in J.items()}
    return {"template": template, "yaw": yaw, "cx": round(cx, 5), "joints": CT.mirrored(J, cx), "mouth": None,
            "height": round(H, 5), "length": round(z1 - z0, 5)}


def plan_joints(markup):
    """the mechanical rig's options from a drone's / turret's marks: what spins is cut as a cylinder out to its rim
    (the duct round a rotor stays on the arm)"""
    J = markup.get("joints") or {}
    out = {}
    for s in "LR":
        h, up, rim = J.get(f"rotor_{s}"), J.get(f"rotor_up_{s}"), J.get(f"rim_{s}")
        if h and up and rim:
            h, up, rim = (np.array(x, float) for x in (h, up, rim))
            a = (up - h) / (np.linalg.norm(up - h) or 1.0)
            d = rim - h
            r = float(np.linalg.norm(d - a * (d @ a)))
            out[f"rotor_{s}"] = {"mode": "split", "piece": "none", "cyl": {"r": round(r, 5), "h": round(0.5 * r, 5)}}
    return out
