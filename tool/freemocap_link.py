"""FreeMoCap recordings -> clips for our characters.

FreeMoCap (github.com/freemocap/freemocap, AGPL-3.0) is a separate program in its own environment
(D:\\conda\\envs\\freemocap): it records with ordinary cameras and writes 3D points into the recording's output_data/.
Nothing of its code is here: this only reads those files (MediaPipe's 33 body points and 21 points per hand, in mm)
and turns them into a skeleton with Mixamo names that our Mixamo retarget copies onto any character
(blender_retarget_fbx.py, the same as Animations/Mixamo): points -> bone turns (blender_mocap_rig.py) -> FBX.
The clips recorded are the user's own.

    python freemocap_link.py <recording folder> <out.fbx> [--name clip] [--start s] [--end s] [--smooth 2]
                                                          [--facing start|mean] [--fps 30]

The points are made upright (+Z), the actor facing -Y at the start (Blender's front), the floor at Z = 0 and the hips
over the origin at the first frame; gaps (frames a point was not seen) are filled between the frames around them;
an extra Gaussian smoothing (sigma in frames) calms MediaPipe's shake (FreeMoCap already low-passes its output).
The hands' own tracker loses a hand in fast moves and still gives points (in FreeMoCap's sample a quarter of the
frames: the hand's wrist 0.2-0.8 m off the body's, the fingers squashed to 5 mm): such frames are dropped and the
fingers there come from the good frames around them, the hand's shape carried in the body's own hand frame.
"""
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
CLIPS = ROOT.parent / "Animations" / "FreeMoCap"   # the clips made (the gallery's group «Own recordings»)
# where FreeMoCap keeps recordings: our sample folder, its own default under the home it is started with (the
# launcher puts that home on D:), the user's real home; config "freemocap_recordings" adds one
ROOTS = [Path(r"D:\conda\freemocap\recordings"), Path(r"D:\conda\freemocap\home\freemocap_data\recording_sessions"),
         Path.home() / "freemocap_data" / "recording_sessions"]

# MediaPipe pose (33) and hand (21) points: our names
BODY = ["nose", "eye_in_L", "eye_L", "eye_out_L", "eye_in_R", "eye_R", "eye_out_R", "ear_L", "ear_R", "mouth_L",
        "mouth_R", "shoulder_L", "shoulder_R", "elbow_L", "elbow_R", "wrist_L", "wrist_R", "pinky_L", "pinky_R",
        "index_L", "index_R", "thumb_L", "thumb_R", "hip_L", "hip_R", "knee_L", "knee_R", "ankle_L", "ankle_R",
        "heel_L", "heel_R", "toe_L", "toe_R"]
HAND = ["wrist", "thumb_cmc", "thumb_mcp", "thumb_ip", "thumb_tip", "index_mcp", "index_pip", "index_dip", "index_tip",
        "middle_mcp", "middle_pip", "middle_dip", "middle_tip", "ring_mcp", "ring_pip", "ring_dip", "ring_tip",
        "pinky_mcp", "pinky_pip", "pinky_dip", "pinky_tip"]
B = {n: i for i, n in enumerate(BODY)}


def output_dir(rec):
    """the recording's output_data folder (the recording itself or its output_data given)"""
    rec = Path(rec)
    for d in (rec / "output_data", rec):
        if (d / "mediapipe_body_3d_xyz.npy").exists():
            return d
    hits = sorted(rec.rglob("mediapipe_body_3d_xyz.npy"))
    if hits:
        return hits[0].parent
    raise FileNotFoundError(f"no mediapipe_body_3d_xyz.npy under {rec}")


def recordings(extra=None):
    """FreeMoCap recordings with 3D points made: [{path, name, frames, seconds, when}], newest first"""
    seen, out = set(), []
    for root in ([Path(extra)] if extra else []) + ROOTS:
        if not root.is_dir():
            continue
        for npy in list(root.glob("*/output_data/mediapipe_body_3d_xyz.npy")) + list(root.glob("*/*/output_data/mediapipe_body_3d_xyz.npy")):
            rec = npy.parent.parent
            if rec in seen:
                continue
            seen.add(rec)
            try:
                n = int(np.load(npy, mmap_mode="r").shape[0])
            except (OSError, ValueError):
                continue
            fps = fps_of(rec)
            out.append({"path": str(rec), "name": rec.name, "frames": n, "seconds": round(n / fps, 1), "fps": fps,
                        "when": npy.stat().st_mtime})
    return sorted(out, key=lambda r: -r["when"])


def fps_of(rec, default=30.0):
    """the cameras' frame rate: from a synchronized video (OpenCV is not needed: ffprobe), else default"""
    rec = Path(rec)
    vids = sorted((rec / "synchronized_videos").glob("*.mp4")) if (rec / "synchronized_videos").is_dir() else []
    for v in vids[:1]:
        try:
            r = subprocess.run(["ffprobe", "-v", "0", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate",
                                "-of", "csv=p=0", str(v)], capture_output=True, text=True, timeout=30)
            a, b = r.stdout.strip().split("/")
            f = float(a) / float(b)
            if 5 <= f <= 240:
                return f
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return default


def load(rec):
    """{"body": (F, 33, 3), "hand_L": (F, 21, 3) | None, "hand_R": ...} in metres, as FreeMoCap wrote them"""
    d = output_dir(rec)
    body = np.load(d / "mediapipe_body_3d_xyz.npy").astype(np.float64)[:, :33] / 1000.0
    hands = {}
    for side, fname in (("R", "mediapipe_right_hand_3d_xyz.npy"), ("L", "mediapipe_left_hand_3d_xyz.npy")):
        p = d / fname
        hands[side] = np.load(p).astype(np.float64)[:, :21] / 1000.0 if p.exists() else None
    # which hand is which: by the body's wrists (a tracker may name them from the camera's side)
    if hands["L"] is not None and hands["R"] is not None:
        def dist(h, w):
            return np.nanmedian(np.linalg.norm(h[:, 0] - body[:, B[w]], axis=1))
        if dist(hands["L"], "wrist_R") + dist(hands["R"], "wrist_L") < dist(hands["L"], "wrist_L") + dist(hands["R"], "wrist_R"):
            hands["L"], hands["R"] = hands["R"], hands["L"]
    return {"body": body, "hand_L": hands["L"], "hand_R": hands["R"]}


def fill_gaps(a):
    """NaN frames of every point filled linearly between the seen frames around them (ends held)"""
    a = a.copy()
    F = a.shape[0]
    t = np.arange(F)
    flat = a.reshape(F, -1)
    seen_any = np.zeros(flat.shape[1], bool)
    for j in range(flat.shape[1]):
        ok = np.isfinite(flat[:, j])
        if ok.sum() >= 2:
            flat[:, j] = np.interp(t, t[ok], flat[ok, j])
            seen_any[j] = True
        elif ok.sum() == 1:
            flat[:, j] = flat[ok, j][0]
            seen_any[j] = True
    return flat.reshape(a.shape), seen_any.reshape(a.shape[1:]).all(axis=-1)


def _frame3(d, lat):   # rotations (F, 3, 3), columns: across, along d, their cross
    d = _unit(d)
    lat = _unit(lat - d * (lat * d).sum(-1, keepdims=True))
    return np.stack([lat, d, np.cross(lat, d)], axis=-1)


def _hand_frame(body, side, sigma=3.0):
    """(origin, rotation (F, 3, 3)) of the body tracker's hand: its wrist, the knuckles' line and the hand's way,
    smoothed (sigma frames: in a blurred fast move it spins too)"""
    w = body[:, B["wrist_" + side]]
    lat = gauss(_unit(body[:, B["index_" + side]] - body[:, B["pinky_" + side]]), sigma)
    d = gauss((body[:, B["index_" + side]] + body[:, B["pinky_" + side]]) / 2 - w, sigma)
    return w, _frame3(d, lat)


def _steps(R):   # the turn between neighbouring frames, degrees (F - 1)
    m = np.einsum("fji,fjk->fik", R[:-1], R[1:])
    return np.degrees(np.arccos(np.clip((np.trace(m, axis1=1, axis2=2) - 1) / 2, -1, 1)))


SPIN = 45.0   # a hand turning more than this between two frames (1/30 s) is the tracker's spin, not the hand's
HAND_SEGS = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (0, 9), (9, 10), (10, 11), (11, 12),
             (0, 13), (13, 14), (14, 15), (15, 16), (0, 17), (17, 18), (18, 19), (19, 20)]


def clean_hand(body, hand, side):
    """The hand's frames that agree with the body (its wrist on the body's wrist, its knuckles the same way, no
    finger bone squashed or stretched) kept; the others' fingers filled from them, the shape carried in the body's
    hand frame. Returns (hand, share of good frames)."""
    w, R = _hand_frame(body, side)
    dist = np.linalg.norm(hand[:, 0] - w, axis=-1)
    palm = np.nanmedian(np.linalg.norm(hand[:, 9] - hand[:, 0], axis=-1))
    lat_h = _unit(hand[:, 5] - hand[:, 17])
    agree = (lat_h * R[:, :, 0]).sum(-1)
    seg = np.stack([np.linalg.norm(hand[:, b] - hand[:, a], axis=-1) for a, b in HAND_SEGS], axis=1)
    near = dist < .6 * palm
    med = np.nanmedian(seg[near], axis=0) if near.sum() > 10 else np.nanmedian(seg, axis=0)
    ratio = seg / np.where(med > 1e-6, med, 1.0)
    ok = near & (agree > 0) & np.all((ratio > .5) & (ratio < 1.8), axis=1)
    spin = _steps(_frame3(hand[:, 9] - hand[:, 0], hand[:, 5] - hand[:, 17])) > SPIN   # (a blurred fast move)
    ok[1:] &= ~spin
    ok[:-1] &= ~spin
    if ok.sum() < 3:
        return None, float(ok.mean())
    local = np.einsum("fji,fkj->fki", R, hand - hand[:, :1])   # R^T (p - wrist), each frame
    local[~ok] = np.nan
    local, _ = fill_gaps(local)
    return w[:, None] + np.einsum("fij,fkj->fki", R, local), float(ok.mean())


def gauss(a, sigma):
    """Gaussian smoothing along frames (edges mirrored)"""
    if sigma <= 0:
        return a
    r = int(3 * sigma + .5)
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    pad = np.concatenate([a[r:0:-1], a, a[-2:-r - 2:-1]], axis=0)
    out = np.zeros_like(a)
    for i, w in enumerate(k):
        out += w * pad[i:i + a.shape[0]]
    return out


def jitter(a, fps):
    """the shake: mean size of the third difference of the points' paths, m/s^3 (a smooth motion has little)"""
    d3 = np.diff(a, n=3, axis=0) * fps ** 3
    return float(np.nanmean(np.linalg.norm(d3, axis=-1)))


def _unit(v):
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.where(n > 1e-9, n, 1.0)


def normalise(data, facing="start"):
    """The points turned upright (+Z), the actor facing -Y, the floor at 0, the first frame's hips over the origin.
    Returns (data, info)."""
    body = data["body"]
    mid = lambda a, b: (body[:, B[a]] + body[:, B[b]]) / 2
    hips, sh = mid("hip_L", "hip_R"), mid("shoulder_L", "shoulder_R")
    ank = mid("ankle_L", "ankle_R")
    up = _unit(np.nanmedian(sh - ank, axis=0))
    # turn up onto +Z
    z = np.array([0.0, 0.0, 1.0])
    v = np.cross(up, z)
    s, c = np.linalg.norm(v), float(up @ z)
    if s < 1e-9:
        R1 = np.eye(3) if c > 0 else np.diag([1.0, -1.0, -1.0])
    else:
        vx = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
        R1 = np.eye(3) + vx + vx @ vx * ((1 - c) / s ** 2)
    rot = lambda a, R: None if a is None else a @ R.T
    out = {k: rot(a, R1) for k, a in data.items()}
    body = out["body"]
    # facing: the body's front = up x (left -> right)... the left hip minus the right hip is the actor's left
    left = (body[:, B["hip_L"]] - body[:, B["hip_R"]]) + (body[:, B["shoulder_L"]] - body[:, B["shoulder_R"]])
    left[:, 2] = 0
    front = np.cross(left, np.array([0.0, 0.0, 1.0]))   # left x up = forward (a right-handed actor's front)
    front = _unit(front)
    sel = front[:max(3, min(len(front), 15))] if facing == "start" else front
    f = _unit(np.nanmean(sel, axis=0))
    ang = np.arctan2(f[0], -f[1])   # the turn about Z that brings f onto -Y
    ca, sa = np.cos(-ang), np.sin(-ang)
    R2 = np.array([[ca, -sa, 0], [sa, ca, 0], [0, 0, 1.0]])
    out = {k: rot(a, R2) for k, a in out.items()}
    body = out["body"]
    feet = body[:, [B["heel_L"], B["heel_R"], B["toe_L"], B["toe_R"], B["ankle_L"], B["ankle_R"]], 2]
    low = np.nanmin(feet, axis=1)
    floor = float(np.nanpercentile(low, 10))
    hips0 = np.nanmean(((body[:, B["hip_L"]] + body[:, B["hip_R"]]) / 2)[:5], axis=0)
    shift = np.array([hips0[0], hips0[1], floor])
    out = {k: (None if a is None else a - shift) for k, a in out.items()}
    return out, {"up_was": up.round(3).tolist(), "turn_deg": round(float(np.degrees(ang)), 1), "floor_was": round(floor, 3)}


def prepare(rec, out_npz, start=None, end=None, smooth=2.0, facing="start", fps=None):
    """The recording's points made ready for blender_mocap_rig.py: out_npz (body, hand_L, hand_R arrays in metres,
    Z up, -Y front) + info"""
    rec = Path(rec)
    fps = fps or fps_of(rec)
    data = load(rec)
    F = data["body"].shape[0]
    a = int(round((start or 0) * fps))
    b = int(round(end * fps)) if end else F
    data = {k: (None if v is None else v[a:b]) for k, v in data.items()}
    info = {"source": "freemocap", "recording": str(rec), "frames": int(b - a), "fps": fps, "source_frames": F,
            "start_frame": a}
    seen = {}
    for k, v in list(data.items()):
        if v is None:
            continue
        nan = float(np.isnan(v).any(axis=-1).mean())
        data[k], ok = fill_gaps(v)
        seen[k] = {"missing_share": round(nan, 3), "never_seen": int((~ok).sum())}
        if not ok.all() and k != "body":   # a hand never seen: dropped (the fingers stay as they are at rest)
            data[k] = None if (~ok).sum() > 3 else data[k]
    for s in "LR":   # the hands' frames that do not agree with the body: their fingers from the good ones
        if data["hand_" + s] is not None:
            data["hand_" + s], share = clean_hand(data["body"], data["hand_" + s], s)
            seen["hand_" + s]["good_share"] = round(share, 3)
            if share < .3:   # (mostly lost: the fingers stay as they are at rest)
                data["hand_" + s] = None
    info["seen"] = seen
    data, inf2 = normalise(data, facing)
    info.update(inf2)
    info["jitter_raw"] = jitter(data["body"], fps)
    for k, v in list(data.items()):
        if v is not None:
            data[k] = gauss(v, smooth)
    info["jitter"] = jitter(data["body"], fps)
    info["smooth"] = smooth
    out_npz = Path(out_npz)
    out_npz.parent.mkdir(parents=True, exist_ok=True)
    np.savez(out_npz, body=data["body"], **{k: data[k] for k in ("hand_L", "hand_R") if data[k] is not None},
             fps=np.array([fps]))
    return info


def to_fbx(blender, rec, out_fbx, name=None, start=None, end=None, smooth=2.0, facing="start", fps=None,
           queue=False, glb=None):
    """recording -> an FBX with a Mixamo-named skeleton and one clip (the Mixamo retarget's input). queue: Blender
    through tool/blender_queue.py (sessions; the app's own task queue calls it directly)"""
    out_fbx = Path(out_fbx)
    npz = out_fbx.with_suffix(".points.npz")
    info = prepare(rec, npz, start, end, smooth, facing, fps)
    args = ["-b", "--factory-startup", "-P", str(ROOT / "blender_mocap_rig.py"), "--", str(npz), str(out_fbx),
            f"name={name or out_fbx.stem}", *([f"glb={glb}"] if glb else [])]
    cmd = ([sys.executable, str(ROOT / "blender_queue.py"), "--"] + args) if queue else [blender] + args
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    text = r.stdout + r.stderr
    if not out_fbx.exists():
        err = [x for x in text.splitlines() if "Error" in x or "Traceback" in x]
        raise RuntimeError("mocap rig failed: " + (err[-1] if err else text[-600:]))
    for line in text.splitlines():
        if line.startswith("MOCAP_INFO "):
            info.update(json.loads(line[len("MOCAP_INFO "):]))
    out_fbx.with_suffix(".json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    return info


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("recording")
    ap.add_argument("out_fbx")
    ap.add_argument("--name")
    ap.add_argument("--start", type=float)
    ap.add_argument("--end", type=float)
    ap.add_argument("--smooth", type=float, default=2.0)
    ap.add_argument("--facing", default="start")
    ap.add_argument("--fps", type=float)
    ap.add_argument("--glb")
    ap.add_argument("--queue", action="store_true")
    ap.add_argument("--blender", default=r"D:\Blender 5.2\blender.exe")
    a = ap.parse_args()
    print(json.dumps(to_fbx(a.blender, a.recording, a.out_fbx, a.name, a.start, a.end, a.smooth, a.facing, a.fps,
                            a.queue, a.glb), indent=1))
