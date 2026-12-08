"""A hand pose captured from pictures or videos (hand_capture.py: MediaPipe Hands, the hand's 21 points in the
hand's own frame) put on a character as its fist - the same `fistPose` the editor's «Remember the fist» writes into
the skeleton's markup, so the procedural editor's «Fist» and the Godot fitting room's grip (landmarks.fist_hand ->
fist.json -> SF3DEquip.Grip) close the hand that way.

    D:\\conda\\envs\\sf3d\\python.exe hand_pose.py capture <out.json> <picture|video> [...] [--hand R|L]
    D:\\conda\\envs\\sf3d\\python.exe hand_pose.py apply <rigged.glb> <capture.json> <out_pose.json> [--sides LR]
                                                   [--posed <out.glb>] [--markup <markup.json to write fistPose into>]
    D:\\conda\\envs\\sf3d\\python.exe hand_pose.py posed <rigged.glb> <pose.json | markup.json> <out.glb>

apply: the character's hand frame is built from its bones as landmarks.fist_hand builds it (across = little finger ->
index knuckle, along = wrist -> knuckles, palm = the thumb's side); the captured points are laid in it scaled by the
hand's length, and each finger's bones, from the knuckle out, are turned the least way so each points where the
captured finger does (knuckles stay where they are: only the bends and the spread are taken, not the lengths, which
are the character's own). A pose captured on one hand is mirrored for the other. Output: {"thumb1_R": [x, y, z, w],
...} - each bone's turn from its rest in its own glTF axes (the markup's fistPose). posed: a copy of the GLB with a
pose in its joints (to look at it in any viewer).
"""
import json
import subprocess
import sys
from pathlib import Path
if str(Path(__file__).resolve().parent) not in sys.path:   # run as a script with -I
    sys.path.append(str(Path(__file__).resolve().parent))
import sf3d_paths as _P  # noqa: E402

import numpy as np

ROOT = Path(__file__).resolve().parent
POSE_PY = Path(_P.get("freemocap_python"))   # an environment with mediapipe (hand_capture.py)
FINGERS = ("thumb", "index", "middle", "ring", "pinky")
# each finger's three bones as the captured points' segments (MediaPipe hand numbering)
SEGS = {"thumb": [(1, 2), (2, 3), (3, 4)], "index": [(5, 6), (6, 7), (7, 8)], "middle": [(9, 10), (10, 11), (11, 12)],
        "ring": [(13, 14), (14, 15), (15, 16)], "pinky": [(17, 18), (18, 19), (19, 20)]}


def unit(v):
    n = np.linalg.norm(v)
    return v / n if n > 1e-12 else v


def hand_frame(H, I, Pk, T):
    """(frame columns [across, along, palm], hand length) - landmarks.fist_hand's and hand_capture.py's"""
    across = unit(I - Pk)
    K = (I + Pk) / 2
    along = unit(K - H)
    palm = unit(np.cross(across, along))
    if np.dot(T - H, palm) < 0:
        palm = -palm
    along = unit(np.cross(palm, across))
    return np.stack([across, along, palm], axis=1), float(np.linalg.norm(K - H))


def mirrored(c):
    """the captured points of a hand as its mirror image's, in that hand's own frame"""
    P = np.array(c, float) * np.array([-1.0, 1, 1])
    F, hl = hand_frame(P[0], P[5], P[17], P[1])
    return (P - P[0]) @ F / hl


def rot_between(a, b):
    """the least rotation (3x3) turning direction a onto b"""
    a, b = unit(a), unit(b)
    v = np.cross(a, b)
    c = float(np.dot(a, b))
    s = np.linalg.norm(v)
    if s < 1e-9:
        if c > 0:
            return np.eye(3)
        o = unit(np.cross(a, [1.0, 0, 0] if abs(a[0]) < .9 else [0, 1.0, 0]))
        return 2 * np.outer(o, o) - np.eye(3)
    vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
    return np.eye(3) + vx + vx @ vx * ((1 - c) / s ** 2)


def quat(q):   # [x, y, z, w] -> 3x3
    x, y, z, w = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def to_q(r):   # 3x3 -> [x, y, z, w]
    w = np.sqrt(max(0.0, 1 + r[0, 0] + r[1, 1] + r[2, 2])) / 2
    x = np.sqrt(max(0.0, 1 + r[0, 0] - r[1, 1] - r[2, 2])) / 2
    y = np.sqrt(max(0.0, 1 - r[0, 0] + r[1, 1] - r[2, 2])) / 2
    z = np.sqrt(max(0.0, 1 - r[0, 0] - r[1, 1] + r[2, 2])) / 2
    x, y, z = np.copysign(x, r[2, 1] - r[1, 2]), np.copysign(y, r[0, 2] - r[2, 0]), np.copysign(z, r[1, 0] - r[0, 1])
    q = np.array([x, y, z, w])
    return [float(v) for v in q / np.linalg.norm(q)]


def qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return [aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz]


class Rig:
    """a rigged GLB's joints: rest world matrices, names by role"""

    def __init__(self, rigged):
        sys.path.insert(0, str(ROOT))
        import landmarks as LM
        self.path = Path(rigged)
        self.j = LM._glb_json(self.path)
        self.nodes = self.j.get("nodes", [])
        self.names = LM.bone_names(LM.rig_naming(self.path, self.j))
        self.by_name = {nd.get("name"): i for i, nd in enumerate(self.nodes)}
        self.parent = {c: i for i, nd in enumerate(self.nodes) for c in nd.get("children", [])}
        self._memo = {}

    def id(self, key):
        return self.by_name.get(self.names.get(key))

    def local(self, i, posed=None):
        nd = self.nodes[i]
        if "matrix" in nd:
            return np.array(nd["matrix"], float).reshape(4, 4).T
        q = list(nd.get("rotation", [0, 0, 0, 1]))
        t = np.array(nd.get("translation", [0, 0, 0]), float)
        if posed and i in posed:
            q = qmul(q, posed[i][:4])
            if len(posed[i]) >= 7:   # (a knuckle's shift, in its parent's axes: the markup's fistPose)
                t = t + np.array(posed[i][4:7], float)
        m = np.eye(4)
        m[:3, :3] = quat(q) * np.array(nd.get("scale", [1, 1, 1]), float)
        m[:3, 3] = t
        return m

    def world(self, i, posed=None, memo=None):
        memo = self._memo if posed is None else memo
        if i not in memo:
            memo[i] = (self.world(self.parent[i], posed, memo) if i in self.parent else np.eye(4)) @ self.local(i, posed)
        return memo[i]


def _rot(m):
    r = m[:3, :3]
    return r / np.cbrt(np.linalg.det(r))


def fist_from_capture(rigged, cap, sides="LR", knuckles=1.0):
    """{"index1_R": [x, y, z, w(, tx, ty, tz)], ...}: each finger bone's turn from rest (its own glTF axes) so the
    hand takes the captured pose (cap: hand_capture.py's json); knuckles: the share of the captured palm's arch taken
    (the middle and ring knuckles' shift, in the hand's axes)"""
    rig = Rig(rigged)
    out = {}
    for s in sides:
        ids = {f"{f}{n}_{s}": rig.id(f"{f}{n}_{s}") for f in FINGERS for n in (1, 2, 3)}
        h, i1 = rig.id(f"hand_{s}"), ids[f"index1_{s}"]
        p1 = ids[f"pinky1_{s}"] if ids[f"pinky1_{s}"] is not None else ids[f"ring1_{s}"]
        t1 = ids[f"thumb1_{s}"]
        if None in (h, i1, p1, t1):
            continue
        P = lambda i: rig.world(i)[:3, 3]
        F, hl = hand_frame(P(h), P(i1), P(p1), P(t1))
        c = np.array(cap["points"], float) if cap.get("hand", "R") == s else mirrored(cap["points"])
        T = P(h) + (c * hl) @ F.T                       # the captured points laid in the character's hand
        # the palm's arch: in a fist the middle and ring knuckles stand off the line of the index and little ones
        # (the frame's palm axis; index and little finger lie on it by the frame's making). Only that height is
        # taken - the knuckles' spread is the character's own. Shifts as the markup keeps them: in the hand's axes.
        Hw = rig.world(h)
        Rh, sh = _rot(Hw), float(np.cbrt(np.linalg.det(Hw[:3, :3])))
        shift = {}
        for f, lm in (("middle", 9), ("ring", 13)):
            b = ids[f"{f}1_{s}"]
            if b is None or knuckles <= 0:
                continue
            rest_palm = float(np.dot(P(b) - P(h), F[:, 2])) / hl
            dz = (float(c[lm][2]) - rest_palm) * knuckles
            if abs(dz) < .005:
                continue
            shift[b] = Rh.T @ (F[:, 2] * dz * hl) / sh
        # (the fingers' directions are taken at rest: a knuckle's shift carries its whole finger with it)
        for f in FINGERS:
            chain = [ids[f"{f}{n}_{s}"] for n in (1, 2, 3)]
            if None in chain:
                continue
            dW_par = np.eye(3)
            for k, b in enumerate(chain):
                Rb = _rot(rig.world(b))
                if k < 2:
                    rest_dir = P(chain[k + 1]) - P(b)
                else:   # (the last bone: its own +Y if that is along the finger, else the line of the one before)
                    y = Rb[:, 1]
                    prev = P(b) - P(chain[k - 1])
                    rest_dir = y if np.dot(unit(y), unit(prev)) > np.cos(np.radians(40)) else prev
                a_, b_ = SEGS[f][k]
                target = T[b_] - T[a_]
                dW = rot_between(dW_par @ rest_dir, target) @ dW_par
                d = Rb.T @ dW_par.T @ dW @ Rb
                out[f"{f}{k + 1}_{s}"] = to_q(d) + ([float(v) for v in shift[b]] if b in shift else [])
                dW_par = dW
        _thumb_onto_fingers(rig, ids, s, c, out)
    return out


def _thumb_onto_fingers(rig, ids, s, c, out):
    """The thumb's tip put where the captured one lies against the index and middle fingers (their middle joints and
    the index's last one), the three thumb bones turned toward it a few rounds (from the tip in). Copying the thumb's
    bends alone is not enough: a model's thumb is often longer and stands off wider than a person's (goblin_hero_2:
    its metacarpal 0.67 of the hand's length against 0.40) and, bent like a person's, it went past the fist."""
    need = [ids.get(f"thumb{n}_{s}") for n in (1, 2, 3)] + [ids.get(f"index2_{s}"), ids.get(f"index3_{s}"),
                                                             ids.get(f"middle2_{s}")]
    if None in need:
        return
    t1, t2, t3, i2, i3, m2 = need
    posed = {rig.id(k): v for k, v in out.items() if rig.id(k) is not None and isinstance(v, list)}
    memo = {}
    W = lambda i: rig.world(i, posed, memo)
    # the captured thumb tip in a frame of the captured fingers (index PIP, index DIP, middle PIP)
    c = np.asarray(c, float)

    def fr(o, a, b):
        e1 = unit(a - o)
        e2 = unit((b - o) - e1 * np.dot(b - o, e1))
        return np.stack([e1, e2, np.cross(e1, e2)], axis=1), float(np.linalg.norm(a - o))
    Fc, lc = fr(c[6], c[7], c[10])
    local = Fc.T @ (c[4] - c[6]) / lc
    Fm, lm = fr(W(i2)[:3, 3], W(i3)[:3, 3], W(m2)[:3, 3])
    target = W(i2)[:3, 3] + Fm @ local * lm
    # the thumb now: joints, and its last bone's end (its +Y, as long as 0.8 of the bone before: a glTF joint has no tail)
    chain = [t1, t2, t3]
    J = [W(i)[:3, 3].copy() for i in chain]
    l3 = .8 * np.linalg.norm(J[2] - J[1])
    y3 = _rot(W(t3))[:, 1]
    tip = J[2] + unit(y3) * l3
    rest = {i: _rot(rig.world(i)) for i in chain + [rig.parent[t1]]}
    dW = {i: _rot(W(i)) @ rest[i].T for i in chain}           # each thumb bone's world turn from rest, now
    for _ in range(12):   # CCD: the joint nearest the tip first
        for k in (2, 1, 0):
            R = rot_between(tip - J[k], target - J[k])
            for kk in range(k, 3):
                dW[chain[kk]] = R @ dW[chain[kk]]
            for kk in range(k + 1, 3):
                J[kk] = J[k] + R @ (J[kk] - J[k])
            tip = J[k] + R @ (tip - J[k])
    par = np.eye(3) if rig.parent[t1] not in posed else _rot(W(rig.parent[t1])) @ rest[rig.parent[t1]].T
    for k, i in enumerate(chain):
        p = par if k == 0 else dW[chain[k - 1]]
        Rb = rest[i]
        out[f"thumb{k + 1}_{s}"] = to_q(Rb.T @ p.T @ dW[i] @ Rb)
    out["_thumb_miss"] = out.get("_thumb_miss", {})
    out["_thumb_miss"][s] = round(float(np.linalg.norm(tip - target)), 5)


def posed_glb(rigged, pose, out):
    """a copy of the GLB with `pose` ({key: [x, y, z, w(, tx, ty, tz)]}) in its joints' rotations"""
    import struct
    rig = Rig(rigged)
    b = Path(rigged).read_bytes()
    n = struct.unpack("<I", b[12:16])[0]
    j = json.loads(b[20:20 + n])
    for k, v in pose.items():
        i = rig.id(k)
        if i is None:
            continue
        nd = j["nodes"][i]
        nd["rotation"] = qmul(nd.get("rotation", [0, 0, 0, 1]), v[:4])
        if len(v) >= 7:
            nd["translation"] = [float(a) + float(b) for a, b in zip(nd.get("translation", [0, 0, 0]), v[4:7])]
    js = json.dumps(j, separators=(",", ":")).encode()
    js += b" " * ((4 - len(js) % 4) % 4)
    rest = b[20 + n:]
    total = 12 + 8 + len(js) + len(rest)
    Path(out).write_bytes(b[:8] + struct.pack("<I", total) + struct.pack("<II", len(js), 0x4E4F534A) + js + rest)
    return Path(out)


def check(rigged, pose, cap, sides="LR"):
    """the pose's bends per finger joint on the rig against the captured ones, degrees"""
    rig = Rig(rigged)
    posed = {rig.id(k): v for k, v in pose.items() if rig.id(k) is not None and isinstance(v, list)}
    memo = {}
    res = {}
    for s in sides:
        h = rig.id(f"hand_{s}")
        if h is None:
            continue
        for f in FINGERS:
            chain = [rig.id(f"{f}{n}_{s}") for n in (1, 2, 3)]
            if None in chain:
                continue
            P = [rig.world(i, posed, memo)[:3, 3] for i in chain]
            tip = P[2] + _rot(rig.world(chain[2], posed, memo))[:, 1] * np.linalg.norm(P[2] - P[1])
            Q = [rig.world(h, posed, memo)[:3, 3]] + P + [tip]
            got = [float(np.degrees(np.arccos(np.clip(np.dot(unit(Q[k] - Q[k - 1]), unit(Q[k + 1] - Q[k])), -1, 1))))
                   for k in (1, 2, 3)]
            res[f"{f}_{s}"] = [round(g, 1) for g in got]
    return res


PICS_VIDEOS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".mp4", ".mov", ".avi", ".mkv", ".webm")
SOURCE_DIR = Path(_P.get("freemocap_dir")) / "videos"   # where the hand's pictures and videos are put (as for FreeMoCap)


def sources(folder=None):
    """the pictures and videos to take a hand pose from: [{path, name, kind}], newest first"""
    d = Path(folder or SOURCE_DIR)
    out = []
    for p in sorted(d.glob("*")) if d.is_dir() else []:
        if p.is_file() and p.suffix.lower() in PICS_VIDEOS:
            out.append({"path": str(p), "name": p.name, "when": p.stat().st_mtime,
                        "kind": "video" if p.suffix.lower() in (".mp4", ".mov", ".avi", ".mkv", ".webm") else "picture"})
    return sorted(out, key=lambda r: -r["when"])


def write_fist(rigged, pose):
    """the pose as the character's remembered fist (fistPose in its markup / passport, as «Remember the fist» writes
    it); the fist it had is kept as fistPose_before (one step back). Returns the markup's path."""
    sys.path.insert(0, str(ROOT))
    import landmarks as LM
    rigged = Path(rigged)
    if not LM.is_rig(rigged):
        raise ValueError(f"not a skeleton: {rigged}")
    meta = LM._read_meta(rigged)
    if LM.is_landmark_rig(rigged) and not meta:
        raise ValueError(f"no markup beside {rigged}")
    if meta.get("fistPose"):
        meta["fistPose_before"] = meta["fistPose"]
    fp = dict(meta.get("fistPose") or {})
    fp.update({k: v for k, v in pose.items() if isinstance(v, list)})
    meta["fistPose"] = fp
    if not LM.is_landmark_rig(rigged):
        meta.setdefault("naming", LM.rig_naming(rigged))
        meta.setdefault("path", str(rigged))
    path = LM.rig_meta(rigged)
    path.write_text(json.dumps(meta, ensure_ascii=False, indent=1 if LM.is_landmark_rig(rigged) else 2), encoding="utf-8")
    return path


def undo_fist(rigged):
    """the fist before the last captured one put back (fistPose_before); False when there is none"""
    sys.path.insert(0, str(ROOT))
    import landmarks as LM
    meta = LM._read_meta(Path(rigged))
    if not meta.get("fistPose_before"):
        return False
    meta["fistPose"] = meta.pop("fistPose_before")
    path = LM.rig_meta(Path(rigged))
    path.write_text(json.dumps(meta, ensure_ascii=False, indent=1 if LM.is_landmark_rig(Path(rigged)) else 2),
                    encoding="utf-8")
    return True


def capture(files, out_json, hand="R", overlay=None):
    cmd = [str(POSE_PY), "-I", str(ROOT / "hand_capture.py"), str(out_json), *[str(f) for f in files], "--hand", hand]
    if overlay:
        cmd += ["--overlay", str(overlay)]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if "HAND_DONE" not in r.stdout:
        err = [x for x in (r.stdout + r.stderr).splitlines() if "ERROR" in x or "Error" in x or "Traceback" in x]
        raise RuntimeError("hand_capture failed: " + (err[-1] if err else (r.stdout + r.stderr)[-500:]))
    return json.loads(Path(out_json).read_text(encoding="utf-8"))


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["capture", "apply", "posed"])
    ap.add_argument("args", nargs="+")
    ap.add_argument("--hand", default="R")
    ap.add_argument("--sides", default="LR")
    ap.add_argument("--posed")
    ap.add_argument("--markup")
    ap.add_argument("--overlay")
    a = ap.parse_args()
    if a.cmd == "capture":
        print(json.dumps(capture(a.args[1:], a.args[0], a.hand, a.overlay)["angles"]))
    elif a.cmd == "apply":
        rigged, cap_json, out = a.args[:3]
        cap = json.loads(Path(cap_json).read_text(encoding="utf-8"))
        pose = fist_from_capture(rigged, cap, a.sides)
        print("thumb tip off its place, m", pose.pop("_thumb_miss", None))
        Path(out).write_text(json.dumps(pose, indent=1), encoding="utf-8")
        print("captured", cap["angles"])
        print("on the rig", json.dumps(check(rigged, pose, cap, a.sides)))
        if a.posed:
            posed_glb(rigged, pose, a.posed)
        if a.markup:
            m = Path(a.markup)
            st = json.loads(m.read_text(encoding="utf-8"))
            fp = dict(st.get("fistPose") or {})
            fp.update(pose)
            st["fistPose"] = fp
            m.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
            print("fistPose written into", m)
    else:
        rigged, pose_json, out = a.args[:3]
        d = json.loads(Path(pose_json).read_text(encoding="utf-8"))
        posed_glb(rigged, d.get("fistPose", d), out)
        print("posed", out)
