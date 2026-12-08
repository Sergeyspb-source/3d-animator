"""Live face from a video (or a camera recording) -> a character's face clip, the same "face-curves/1" a lip-sync line
is: <model folder>/<stem>.face.json + its sound <stem>.ogg (the video's own, or silence of the same length), played by
the face tab's viewer, godot/face_curves_player.gd, the fitting room and sf3d_face_rig.gd.

1. face_mocap_detect.py in the face model's environment (MediaPipe Face Landmarker, Apache 2.0, config
   "facemark_python" / "facemark_model"): 52 ARKit-named scores, the head's transform and eye measures per frame.
2. Rest: the median of the first `rest_s` seconds is the person's calm face; every score is measured from it
   ((v - rest) / FULL[k]: MediaPipe gives a brow raise ~0.35, a broad smile ~0.5, a closed eye ~0.4 over the rest, so
   FULL scales each to 0..1); a small dead zone keeps a calm face still.
3. Smoothing: One Euro (forward and backward, averaged: no lag) - slow changes smoothed hard, fast ones (a blink)
   kept; blinks keep their own looser filter.
4. Onto the rig: the model's own keys by name (Left/Right pairs averaged for a face that has one key), keys it lacks
   folded into near ones (mouthRoll -> mouthPress, mouthDimple -> mouthStretch, mouthClose takes back jawOpen),
   eyeWide from the lids' gap (MediaPipe's is near zero), the gaze (eyeLook*) -> eyeYaw / eyePitch, the head's
   turn -> headPitch / headYaw / headRoll in degrees (the lip-sync line's angle curves, same signs: + = to the
   character's left / up; a nod is negative). Dropped: jawLeft/Right/Forward, mouthLeft/Right, mouthShrug*, cheekPuff.

python face_mocap.py <video> <model.glb | out folder> [--name stem] [--rest 1.0] [--strength 1.0] [--fps 30] [--nosound]
python face_mocap.py --camera 0 --seconds 15 <model.glb | out folder> [...]   (the video is saved next to the clip)
python face_mocap.py <video> <model.glb> --mouth-lipsync [--text "..."] [--lang ru]   (the mouth from our lip sync)

Mixed clip (--mouth-lipsync, 2026-12-01): the lip sync of the video's own sound (lipsync_link: Whisper + phonemes, the
exact text if given) draws the mouth - crisper than a filmed mouth (MediaPipe misses o/u, a small soft mouth hardly
opens) - and the recording keeps everything else: brows, lids, blinks, cheeks, nose, the head and the gaze; a smile,
a frown, a stretch from both (1 - (1-a)(1-b)). Where a voice is heard but the filmed lips do not move (someone else
speaking off screen), the mouth stays the recording's: the lip sync's mouth is let in only while both move.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import wave
from pathlib import Path
if str(Path(__file__).resolve().parent) not in sys.path:   # run as a script with -I
    sys.path.append(str(Path(__file__).resolve().parent))
import sf3d_paths as _P  # noqa: E402

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from i18n import t as _t  # noqa: E402

ROOT = Path(__file__).resolve().parent
FORMAT = "face-curves/1"
ANGLES = ["eyeYaw", "eyePitch", "headPitch", "headYaw", "headRoll"]
# a MediaPipe score this far over the rest = the full expression (1.0 on the rig)
FULL = {"browInnerUp": .38, "browOuterUp": .3, "browDown": .32, "eyeBlink": .38, "eyeSquint": .3, "eyeWide": .25,
        "cheekSquint": .35, "noseSneer": .35, "jawOpen": .55, "mouthFunnel": .45, "mouthPucker": .55, "mouthSmile": .5,
        "mouthFrown": .35, "mouthStretch": .35, "mouthUpperUp": .45, "mouthLowerDown": .45, "mouthPress": .6,
        "mouthRollLower": .5, "mouthRollUpper": .5, "mouthDimple": .3, "mouthClose": .3, "mouthShrugLower": .45,
        "mouthShrugUpper": .45, "cheekPuff": .4, "jawForward": .3, "jawLeft": .3, "jawRight": .3, "mouthLeft": .3,
        "mouthRight": .3, "eyeLook": .5}
HEADROOM = 0.15       # a score's range over the rest is never taken below this (noise would be blown up)
DEAD = 0.05            # calibrated values below this are the calm face (no twitching at rest)
WIDE_OPEN = 0.45       # the lids' gap this much over the rest = eyeWide 1
EYE_YAW, EYE_PITCH = 30.0, 22.0   # degrees: a full eyeLook, and the gaze's limits
JAW_GAP = 0.35         # the inner lips this far apart (in distances between the eyes) over the rest = jawOpen 1
IRIS_R = 0.42          # the eyeball's radius in eye widths: the iris moved d across the eye = asin(d / IRIS_R)
HEAD_MAX = 40.0        # degrees, a turn is clamped to this
GAP_HOLD = 0.5         # s: a lost face is bridged straight; longer losses ease to the calm face
DROPPED = ["jawLeft", "jawRight", "jawForward", "mouthLeft", "mouthRight", "mouthShrugLower", "mouthShrugUpper",
           "cheekPuff", "tongueOut"]


def _base(name: str) -> str:
    """eyeLookOutLeft -> eyeLook, mouthSmileLeft -> mouthSmile, jawOpen -> jawOpen."""
    b = re.sub(r"(Left|Right)$", "", name)
    return "eyeLook" if b.startswith("eyeLook") else b


# ------------------------------------------------------------------ paths
def detector(cfg: dict) -> tuple[Path, Path]:
    py = Path(cfg.get("facemark_python") or _P.get("facemark_python"))
    task = Path(cfg.get("facemark_model") or _P.get("facemark_model"))
    return py, task


def ffmpeg(cfg: dict) -> str | None:
    exe = cfg.get("ffmpeg") or shutil.which("ffmpeg")
    if exe:
        return exe
    for p in Path(os.environ.get("LOCALAPPDATA", "")).glob("Microsoft/WinGet/Packages/*FFmpeg*/*/bin/ffmpeg.exe"):
        return str(p)
    return None


def shape_keys(glb: Path) -> list[str]:
    b = Path(glb).read_bytes()
    doc = json.loads(b[20:20 + struct.unpack_from("<I", b, 12)[0]])
    names = []
    for m in doc.get("meshes", []):
        for n in (m.get("extras") or {}).get("targetNames", []):
            if n not in names:
                names.append(n)
    return names


# ------------------------------------------------------------------ filters
def one_euro(x: np.ndarray, fps: float, min_cut: float, beta: float, d_cut: float = 1.0) -> np.ndarray:
    """One Euro filter (Casiez 2012) along axis 0, forward and backward averaged (zero lag offline)."""
    def run(sig):
        out = np.empty_like(sig)
        te = 1.0 / fps
        a_d = 1.0 / (1.0 + 1.0 / (2 * math.pi * d_cut * te))
        prev, dprev = sig[0].copy(), np.zeros_like(sig[0])
        out[0] = prev
        for i in range(1, len(sig)):
            dx = (sig[i] - prev) * fps
            dprev = dprev + a_d * (dx - dprev)
            cut = min_cut + beta * np.abs(dprev)
            a = 1.0 / (1.0 + 1.0 / (2 * math.pi * cut * te))
            prev = prev + a * (sig[i] - prev)
            out[i] = prev
        return out
    return 0.5 * (run(x) + run(x[::-1])[::-1])


def median3(x: np.ndarray) -> np.ndarray:
    """Single-frame spikes out (a median of 3 along axis 0; an end takes the median of its first three)."""
    if len(x) < 3:
        return x
    y = x.copy()
    y[1:-1] = np.median(np.stack([x[:-2], x[1:-1], x[2:]]), axis=0)
    y[0], y[-1] = np.median(x[:3], 0), np.median(x[-3:], 0)
    return y


def fill_gaps(t: np.ndarray, rows: list, rest: np.ndarray) -> np.ndarray:
    """Per-frame vectors with None where the face was lost -> a full array: short losses bridged straight, long ones
    eased to `rest` (the calm face)."""
    ok = np.array([r is not None for r in rows])
    out = np.array([r if r is not None else rest for r in rows], dtype=float)
    if ok.all():
        return out
    idx = np.nonzero(ok)[0]
    for i in np.nonzero(~ok)[0]:
        lo = idx[idx < i]
        hi = idx[idx > i]
        a = out[lo[-1]] if len(lo) else rest
        b = out[hi[0]] if len(hi) else rest
        ta = t[lo[-1]] if len(lo) else t[i] - 1e3
        tb = t[hi[0]] if len(hi) else t[i] + 1e3
        if tb - ta <= GAP_HOLD:
            w = (t[i] - ta) / max(tb - ta, 1e-6)
            out[i] = a + (b - a) * w
        else:   # eased to the calm face over a quarter second from the nearer edge
            near = a if t[i] - ta <= tb - t[i] else b
            e = min(1.0, min(t[i] - ta, tb - t[i]) / 0.25)
            out[i] = near + (rest - near) * e
    return out


# ------------------------------------------------------------------ head
def head_angles(m: np.ndarray, rest_rows: np.ndarray) -> np.ndarray:
    """4x4 face transforms (row-major, MediaPipe: x to the picture's right = the person's left, y up, z towards the
    camera) -> [pitch, yaw, roll] degrees relative to the calm face, signs of the lip-sync line (+ yaw = to the
    character's left, + pitch = chin up, + roll = top of the head to the character's left shoulder)."""
    R = m.reshape(-1, 4, 4)[:, :3, :3]
    R = R / np.linalg.norm(R, axis=1, keepdims=True)   # columns unit (MediaPipe's matrix may carry scale)
    R0 = _mean_rot(R[rest_rows])
    rel = R @ R0.T
    f = rel[:, :, 2]                          # where the face looks
    xcol = rel[:, :, 0]
    yaw = np.degrees(np.arctan2(f[:, 0], f[:, 2]))
    pitch = np.degrees(np.arcsin(np.clip(f[:, 1], -1, 1)))
    cb = np.cos(np.radians(pitch))
    roll = -np.degrees(np.arcsin(np.clip(xcol[:, 1] / np.maximum(cb, 1e-6), -1, 1)))
    return np.clip(np.stack([pitch, yaw, roll], 1), -HEAD_MAX, HEAD_MAX)


def _mean_rot(Rs: np.ndarray) -> np.ndarray:
    M = Rs.mean(0)
    u, _, vt = np.linalg.svd(M)
    R = u @ vt
    if np.linalg.det(R) < 0:
        u[:, -1] *= -1
        R = u @ vt
    return R


# ------------------------------------------------------------------ the clip
def build(raw: dict, keys: list[str] | None, rest_s: float = 1.0, strength: float = 1.0, fps: float = 30.0,
          stem: str = "mocap") -> dict:
    """The detector's result -> a face-curves/1 clip on `keys` (the model's shape keys; None = every ARKit name)."""
    names = raw["names"]
    if not names or not raw["found"]:
        raise RuntimeError(_t("mocap.no_face_found"))
    t = np.array(raw["t"], dtype=float) / 1000.0
    n_src = len(t)
    nb = len(names)
    bs_rows = raw["bs"]
    first = np.array([r for r in bs_rows if r is not None][:max(1, int(rest_s * raw["fps"]))])
    found_t = np.array([t[i] for i, r in enumerate(bs_rows) if r is not None])
    rest_mask = np.array([r is not None for r in bs_rows]) & (t <= found_t[0] + rest_s)
    B = fill_gaps(t, bs_rows, np.median(first, 0))
    ix = {k: i for i, k in enumerate(names)}
    rest = np.median(B[rest_mask], 0)

    # eye measures (image sides: picture-left eye = the person's right) -> per side gap ratio to the rest
    lm_rows = raw.get("lm") or [None] * n_src
    L = fill_gaps(t, lm_rows, np.median(np.array([r for r in lm_rows if r is not None][:len(first)]), 0))
    L_rest = np.median(L[rest_mask], 0)
    gap_right, gap_left = L[:, 0] / max(L_rest[0], 1e-6), L[:, 1] / max(L_rest[1], 1e-6)

    # head transform
    M_rows = raw.get("m") or [None] * n_src
    M = fill_gaps(t, M_rows, np.array([r for r in M_rows if r is not None][0]))
    ang = head_angles(M, np.nonzero(rest_mask)[0])

    # resample onto the output grid
    dur = float(t[-1] + 1.0 / raw["fps"]) if n_src > 1 else 1.0 / raw["fps"]
    frames = max(2, int(round(dur * fps)))
    to = np.arange(frames) / fps
    rs = lambda a: np.stack([np.interp(to, t, a[:, j]) for j in range(a.shape[1])], 1)
    B, L2, ang = rs(median3(B)), rs(median3(np.stack([gap_left, gap_right], 1))), rs(median3(ang))
    jitter_raw = _jitter(B, to, rest_s)

    # calibrate: measured from the rest, scaled to the full expression, dead zone
    C = {}
    for k, i in ix.items():
        if k == "_neutral":
            continue
        # (a calm face already high on a score leaves it little room: what is left to 1 is the full expression)
        full = FULL.get(_base(k), .4)
        if not k.startswith(("mouthRoll", "eyeLook")):
            full = min(full, max(HEADROOM, (1.0 - rest[i]) * .9))
        v = (B[:, i] - rest[i]) / full
        C[k] = v
    for side, j in (("Left", 0), ("Right", 1)):
        C["eyeWide" + side] = np.maximum(C.get("eyeWide" + side, 0), (L2[:, j] - 1.0) / WIDE_OPEN)
    # the gaze: both eyes together (one gaze in the clip), from the iris between the eye's corners (MediaPipe's eyeLook*
    # follow the lids: wide eyes read as looking down), held through blinks (no iris under a closed lid)
    blink = 0.5 * (C["eyeBlinkLeft"] + C["eyeBlinkRight"])
    closed = blink > 0.35
    if L.shape[1] >= 7:
        I = rs(median3(L[:, 3:7]))
        I0 = np.median(L[rest_mask][:, 3:7], 0)
        dx = 0.5 * ((I[:, 0] - I0[0]) - (I[:, 1] - I0[1]))   # + = to the picture's right = the person's left
        dy = 0.5 * ((I[:, 2] - I0[2]) + (I[:, 3] - I0[3]))   # + = down the picture
        gaze = np.degrees(np.arcsin(np.clip(np.stack([dx, -dy * 1.3], 1) / IRIS_R, -1, 1)))
    else:   # an older detector result: MediaPipe's eyeLook scores
        look = lambda nm: C.get(nm, np.zeros(frames))
        yaw = 0.5 * ((look("eyeLookOutLeft") + look("eyeLookInRight")) - (look("eyeLookInLeft") + look("eyeLookOutRight")))
        pitch = 0.5 * ((look("eyeLookUpLeft") + look("eyeLookUpRight")) - (look("eyeLookDownLeft") + look("eyeLookDownRight")))
        gaze = np.stack([yaw * EYE_YAW, pitch * EYE_PITCH], 1)
    gaze = np.clip(gaze, [-EYE_YAW, -EYE_PITCH], [EYE_YAW, EYE_PITCH])
    if closed.any() and (~closed).any():
        for j in range(2):
            gaze[closed, j] = np.interp(to[closed], to[~closed], gaze[~closed, j])

    # the inner lips' gap (landmarks), over the rest, as a jaw opening
    lips = None
    if L.shape[1] >= 9:
        g = rs(median3(L[:, 7:8]))[:, 0]
        # closed lips are the zero: a take that starts talking has its «rest» mouth half open
        g0 = min(float(np.median(L[rest_mask][:, 7])), float(np.percentile(L[:, 7], 10)))
        lips = (g - g0) / JAW_GAP * strength
        lips = one_euro(lips[:, None], fps, 2.5, 3.0)[:, 0]
        lips = np.clip((np.maximum(lips, 0) - DEAD) / (1 - DEAD), 0, 1)

    # smoothing: blinks looser (fast), the rest firmer; angles in degrees
    for k in list(C):
        v = np.clip(C[k] * (1 if k.startswith("eyeLook") else strength), -1, 1.5)
        fast = k.startswith(("eyeBlink", "eyeSquint"))
        v = one_euro(v[:, None], fps, 3.0 if fast else 1.6, 4.0 if fast else 1.5)[:, 0]
        C[k] = np.clip((np.maximum(v, 0) - DEAD) / (1 - DEAD), 0, 1)
    gaze = one_euro(gaze, fps, 1.2, 0.05)
    ang = one_euro(ang, fps, 0.8, 0.02)

    # folds for keys a face lacks
    for side in ("Left", "Right"):
        C["mouthPress" + side] = np.maximum(C["mouthPress" + side], .7 * np.maximum(C["mouthRollLower"], C["mouthRollUpper"]))
        C["mouthStretch" + side] = np.maximum(C["mouthStretch" + side], .6 * C["mouthDimple" + side])
    C["jawOpen"] = np.clip(C["jawOpen"] - C.get("mouthClose", 0) * .8, 0, 1)
    if lips is not None:   # the lips' own gap: MediaPipe's jawOpen hardly moves on soft speech (a small, blurred mouth)
        C["jawOpen"] = np.maximum(C["jawOpen"], lips)
    angles = {"eyeYaw": gaze[:, 0], "eyePitch": gaze[:, 1], "headPitch": ang[:, 0], "headYaw": ang[:, 1], "headRoll": ang[:, 2]}

    curves, used_from = {}, {}
    want = [k for k in keys if not k.endswith("_arc")] if keys else \
        [k for k in C if not k.startswith(("eyeLook", "mouthRoll", "mouthDimple", "mouthClose")) and _base(k) not in DROPPED]
    for k in want:
        if k in C:
            curves[k] = C[k]
        elif k + "Left" in C and k + "Right" in C:
            curves[k] = 0.5 * (C[k + "Left"] + C[k + "Right"])
    for k, v in angles.items():
        curves[k] = v
    out = {k: [round(float(x), 3 if k not in ANGLES else 2) for x in v] for k, v in curves.items()}
    jitter = _jitter(np.stack([curves[k] for k in curves if k not in ANGLES], 1), to, rest_s) if curves else 0
    blinks = _blinks(curves.get("eyeBlinkLeft", curves.get("eyeBlink")), fps)
    return {"format": FORMAT, "id": stem, "fps": fps, "lead_in": 0.0, "tail": 0.0, "frames": frames,
            "duration": round(dur, 3), "source": "SF3D face_mocap (MediaPipe Face Landmarker)", "curves": out,
            "mocap": {"rest_s": rest_s, "strength": strength, "found": round(raw["found"] / max(1, n_src), 3),
                      "src_fps": raw["fps"], "size": [raw["w"], raw["h"]], "folded": {
                          "mouthRoll": "mouthPress", "mouthDimple": "mouthStretch", "mouthClose": "jawOpen",
                          "eyeLook": "eyeYaw/eyePitch", "head": "headPitch/headYaw/headRoll"},
                      "dropped": DROPPED, "own_blinks": True},
            "qa": {"jitter_raw": round(jitter_raw, 4), "jitter": round(float(jitter), 4), "blinks": blinks,
                   "head_max_deg": round(float(np.abs(ang).max()), 1),
                   "max": {k: round(float(np.max(v)), 2) for k, v in curves.items() if k not in ANGLES}}}


def _jitter(A: np.ndarray, to: np.ndarray, rest_s: float) -> float:
    """Mean |second difference| over the calm start (the trembling of a still face)."""
    sel = to <= rest_s
    a = A[sel] if sel.sum() > 3 else A
    return float(np.abs(np.diff(a, 2, axis=0)).mean()) if len(a) > 3 else 0.0


def _blinks(v, fps: float) -> int:
    if v is None:
        return 0
    v = np.asarray(v)
    up = (v[1:] >= .6) & (v[:-1] < .6)
    return int(up.sum())


# ------------------------------------------------------------------ sound
def write_sound(video: Path | None, dst: Path, dur: float, cfg: dict, sound: bool) -> str:
    """<dst>.ogg from the video's own sound, else silence of the clip's length (the players are clocked by it).
    Returns 'video' / 'silence'."""
    ff = ffmpeg(cfg)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if sound and video and ff:
        r = subprocess.run([ff, "-v", "error", "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "44100", "-c:a", "libvorbis",
                            "-q:a", "4", "-t", f"{dur:.3f}", str(dst)], capture_output=True, text=True, creationflags=flags)
        if r.returncode == 0 and dst.exists() and dst.stat().st_size > 400:
            return "video"
    if ff:
        r = subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=22050:cl=mono", "-t", f"{dur:.3f}",
                            "-c:a", "libvorbis", "-q:a", "0", str(dst)], capture_output=True, text=True, creationflags=flags)
        if r.returncode == 0 and dst.exists():
            return "silence"
    wav = dst.with_suffix(".wav")   # no ffmpeg: a silent WAV
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\0\0" * int(dur * 8000))
    return "silence"


# ------------------------------------------------------------------ the whole job
def detect(cfg: dict, video: Path | None, raw_out: Path, camera: int | None = None, seconds: float = 15.0,
           save: Path | None = None) -> dict:
    py, task = detector(cfg)
    if not py.exists():
        raise RuntimeError(_t("mocap.no_mediapipe_env", py))
    if not task.exists():
        raise RuntimeError(_t("mocap.no_face_model", task))
    args = [str(py), "-I", str(ROOT / "face_mocap_detect.py"), str(task), str(raw_out)]
    args += ["--camera", str(camera), "--seconds", str(seconds), "--save", str(save)] if camera is not None else [str(video)]
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0 or not raw_out.exists():
        raise RuntimeError(_t("mocap.detector_failed") + (r.stdout + r.stderr)[-1500:])
    return json.loads(raw_out.read_text(encoding="utf-8"))


def make_clip(video: Path | None, target: Path, cfg: dict, name: str = "", sound: bool = True, strength: float = 1.0,
              rest_s: float = 1.0, fps: float = 30.0, camera: int | None = None, seconds: float = 15.0,
              lipsync: bool = False, text: str = "", lang: str = "ru"):
    """Generator of log lines; the last item is {clip, audio, keys, qa}. `target`: the rigged model (its folder gets
    the clip, its shape keys pick the curves) or a folder (every ARKit name kept). lipsync: the mouth from our lip
    sync of the video's sound (`text` = the exact line, empty = as Whisper hears it; needs the model and a sound)."""
    if lipsync and Path(target).suffix.lower() != ".glb":
        raise RuntimeError(_t("mocap.mix_needs_model"))
    target = Path(target)
    keys = shape_keys(target) if target.suffix.lower() == ".glb" else None
    if keys is not None and not [k for k in keys if not k.endswith("_arc")]:
        raise RuntimeError(_t("lip.the_model_has_no_shape_keys_build"))
    out_dir = target.parent if target.suffix.lower() == ".glb" else target
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^\w\-]+", "_", name or (Path(video).stem if video else "camera")).strip("_") or "mocap"
    work = Path(cfg["work_dir"]) / "face_mocap" / stem
    work.mkdir(parents=True, exist_ok=True)
    if camera is not None:
        video = out_dir / f"{stem}.mp4"
        yield _t("mocap.recording_camera", camera, seconds)
    else:
        yield _t("mocap.reading_video", Path(video).name)
    raw = detect(cfg, video, work / "raw.json", camera, seconds, video if camera is not None else None)
    for old in work.glob("source.*"):   # the source kept beside the work files (the face tab shows it by the clip)
        old.unlink()
    shutil.copy2(video, work / ("source" + Path(video).suffix.lower()))
    yield _t("mocap.face_found", raw["found"], raw["frames"], round(raw["fps"], 2))
    clip = build(raw, keys, rest_s, strength, fps, stem)
    clip["video"] = Path(video).name if video else ""
    src = write_sound(video, out_dir / f"{stem}.ogg", clip["duration"], cfg, sound)
    audio = out_dir / f"{stem}.ogg"
    if not audio.exists():
        audio = out_dir / f"{stem}.wav"
    clip["mocap"]["sound"] = src
    dst = out_dir / f"{stem}.face.json"
    qa = clip["qa"]
    used = [k for k in clip["curves"] if k not in ANGLES]
    yield _t("mocap.clip_done", clip["frames"], clip["fps"], len(used), qa["blinks"], qa["head_max_deg"],
             qa["jitter_raw"], qa["jitter"], _t("mocap.sound_" + src))
    if lipsync:
        if src != "video":
            raise RuntimeError(_t("mocap.mix_needs_sound"))
        (work / "mocap.face.json").write_text(json.dumps(clip, ensure_ascii=False, separators=(",", ":")),
                                              encoding="utf-8", newline="\n")   # (the recording alone, for comparing)
        import lipsync_link as LL
        voice = work / f"{stem}.wav"   # the lip sync's half stays in the work folder (no extra line beside the model)
        r = subprocess.run([ffmpeg(cfg), "-v", "error", "-y", "-i", str(audio), "-ac", "1", "-ar", "16000", str(voice)],
                           capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0:
            raise RuntimeError(r.stderr[-800:])
        ls_clip = None
        for step in LL.make_clip(voice, text, lang, target, cfg, out_dir=work):
            if isinstance(step, dict):
                ls_clip = json.loads(Path(step["clip"]).read_text(encoding="utf-8"))
            else:
                yield step
        clip = mix(clip, ls_clip)
        mx = clip["mix"]
        yield _t("mocap.mix_done", round(100 * mx["mouth_from_lipsync"]), round(100 * mx["voice_without_lips"]))
    dst.write_text(json.dumps(clip, ensure_ascii=False, separators=(",", ":")), encoding="utf-8", newline="\n")
    yield {"clip": str(dst), "audio": str(audio), "keys": used, "qa": qa}


def source_of(cfg: dict, stem: str) -> Path | None:
    """The video a face clip was made from (kept in work_dir/face_mocap/<stem>/source.*), None for other clips."""
    return next(iter(sorted((Path(cfg["work_dir"]) / "face_mocap" / stem).glob("source.*"))), None)


# ------------------------------------------------------------------ mouth from the lip sync, the rest from the video
MOUTH = ("jawOpen", "mouthFunnel", "mouthPucker", "mouthPress", "mouthLowerDown", "mouthUpperUp", "mouthClose",
         "mouthRoll", "mouthShrug")   # articulation: the lip sync's (while the filmed person speaks)
SHARED = ("mouthSmile", "mouthStretch", "mouthFrown", "mouthDimple")   # both: articulation and emotion
VOICE_ON = 0.06        # the lip sync's jawOpen over this somewhere within +-WINDOW s = a voice is heard
OWN_ON = 0.05          # the recording's jawOpen over this within +-WINDOW s = the filmed lips move
WINDOW = 0.3           # s
RAMP = 0.12            # s: the mouth's source changes over this much


def _grid(c: dict, k: str, t: np.ndarray, hold: bool = False) -> np.ndarray:
    """Curve k of clip c at the times t (audio seconds); outside the clip 0 (no lip sync before the voice), or its
    end values held (`hold`: the recording, a fraction of a frame short of the video's end)."""
    if k not in c["curves"]:
        return np.zeros_like(t)
    tt = np.arange(c["frames"]) / c["fps"] - c.get("lead_in", 0.0)
    v = np.asarray(c["curves"][k], float)
    return np.interp(t, tt, v) if hold else np.interp(t, tt, v, left=0.0, right=0.0)


def mix(mc: dict, ls: dict, fps: float = 60.0) -> dict:
    """A recording's clip `mc` and the lip sync `ls` of its sound (both on the same model's keys) -> one clip on the
    recording's time base (audio 0 .. the video's end) at `fps`: the mouth from the lip sync while the filmed lips move
    and a voice is heard, else the recording's; smile / frown / stretch from both; the rest from the recording."""
    from scipy.ndimage import maximum_filter1d, uniform_filter1d
    dur = float(mc["duration"])
    n = max(2, int(round(dur * fps)))
    t = np.arange(n) / fps
    w = max(1, int(round(2 * WINDOW * fps)) + 1)
    voice = maximum_filter1d(_grid(ls, "jawOpen", t), w) > VOICE_ON
    own = maximum_filter1d(_grid(mc, "jawOpen", t, True), w) > OWN_ON
    r = max(1, int(round(RAMP * fps)))
    gate = np.clip(uniform_filter1d((voice & own).astype(float), r), 0, 1)
    out = {}
    for k in mc["curves"]:
        m = _grid(mc, k, t, True)
        base = _base(k)
        if k in ANGLES or not base.startswith(MOUTH + SHARED):
            out[k] = m
        elif base.startswith(MOUTH):
            out[k] = gate * _grid(ls, k, t) + (1 - gate) * m
        else:
            out[k] = 1 - (1 - m) * (1 - gate * _grid(ls, k, t))
    for k in ls["curves"]:   # (a mouth key only the lip sync made)
        if k not in out and _base(k).startswith(MOUTH):
            out[k] = gate * _grid(ls, k, t)
    clip = {**mc, "fps": fps, "frames": n, "lead_in": 0.0, "tail": 0.0,
            "source": "SF3D face_mocap: mouth from lipsync_link, the rest from MediaPipe",
            "curves": {k: [round(float(x), 3 if k not in ANGLES else 2) for x in v] for k, v in out.items()}}
    lq = ls.get("qa", {})
    clip["mix"] = {"lipsync_qa": {k: lq[k] for k in ("ok", "pp_closures", "max_jaw") if k in lq},
                   "mouth_from_lipsync": round(float(gate.mean()), 3),
                   "voice_without_lips": round(float((voice & ~own).mean()), 3)}
    return clip


def _config() -> dict:
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video", nargs="?")
    ap.add_argument("target")
    ap.add_argument("--camera", type=int)
    ap.add_argument("--seconds", type=float, default=15.0)
    ap.add_argument("--name", default="")
    ap.add_argument("--rest", type=float, default=1.0)
    ap.add_argument("--strength", type=float, default=1.0)
    ap.add_argument("--fps", type=float, default=30.0)
    ap.add_argument("--nosound", action="store_true")
    ap.add_argument("--mouth-lipsync", action="store_true", help="the mouth from our lip sync of the video's sound")
    ap.add_argument("--text", default="", help="the exact line for the lip sync (empty: as Whisper hears it)")
    ap.add_argument("--lang", default="ru")
    a = ap.parse_args()
    if a.camera is None and not a.video:
        ap.error("a video or --camera")
    cfg = _config()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    for step in make_clip(Path(a.video) if a.video else None, Path(a.target), cfg, a.name, not a.nosound, a.strength,
                          a.rest, a.fps, a.camera, a.seconds, a.mouth_lipsync, a.text, a.lang):
        print(step if not isinstance(step, dict) else json.dumps(step, ensure_ascii=False))
