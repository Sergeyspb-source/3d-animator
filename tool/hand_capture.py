"""A hand pose from pictures or videos of one held pose (a fist, a grip on a handle, a bow grip): MediaPipe Hands
(Apache 2.0) finds the hand's 21 points in 3D on every picture / frame, the points are put in the hand's own frame
(the same as the character's remembered fist: across = little finger -> index knuckle, along = wrist -> knuckles,
palm = the thumb's side; landmarks.fist_hand) and pooled over every good frame of every file - photos from several
sides, a video turning the hand. The pictures need not be filmed together: a held pose has no time.

    D:\\conda\\envs\\freemocap\\python.exe hand_capture.py <out.json> <file> [<file> ...] [--hand R|L] [--overlay <dir>]

--hand: the hand the pose is for (default R). Which hand a picture shows is read from the fingers' curl; a picture of
the other hand is mirrored into it. Good frames: the hand found, its bones'
lengths near their median, the joints within a hand's reach (a finger bends 0-125 deg at a joint, at most 30 back),
the shape near the median shape. Writes out.json {"hand", "points": 21 x [x, y, z] in the hand's frame over the hand's
length, "angles": per finger its 3 joints' bend (deg), "frames", "files", "per_file"}; --overlay draws the points
found on each picture (or the steadiest frame of a video). Prints HAND_ lines.
"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np

PICS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
FINGERS = {"thumb": [1, 2, 3, 4], "index": [5, 6, 7, 8], "middle": [9, 10, 11, 12], "ring": [13, 14, 15, 16],
           "pinky": [17, 18, 19, 20]}
LINKS = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10), (10, 11), (11, 12),
         (9, 13), (13, 14), (14, 15), (15, 16), (13, 17), (0, 17), (17, 18), (18, 19), (19, 20)]


def unit(v):
    n = np.linalg.norm(v)
    return v / n if n > 1e-9 else v


def hand_frame(p):
    """(origin, frame columns [across, along, palm], hand length) - as landmarks.fist_hand builds it on a rig"""
    H, I, Pk = p[0], p[5], p[17]
    across = unit(I - Pk)
    K = (I + Pk) / 2
    along = unit(K - H)
    palm = unit(np.cross(across, along))
    if np.dot(p[1] - H, palm) < 0:   # (the thumb's root on the palm's side)
        palm = -palm
    along = unit(np.cross(palm, across))
    return H, np.stack([across, along, palm], axis=1), float(np.linalg.norm(K - H))


def side_of(p):
    """'R' or 'L' by the curl: the fingertips lie on the palm's side, and that side is +-(across x along) by the hand;
    None when the fingers are too straight to tell"""
    H, I, Pk = p[0], p[5], p[17]
    n = np.cross(unit(I - Pk), unit((I + Pk) / 2 - H))
    tips = np.mean([p[k] for k in (8, 12, 16, 20)], axis=0) - (I + Pk) / 2
    d = np.dot(tips, unit(n)) / (np.linalg.norm((I + Pk) / 2 - H) + 1e-9)
    if abs(d) < .15:
        return None
    return "R" if d > 0 else "L"   # (checked on a right fist: MediaPipe's label agreed - "Left" on an unmirrored photo)


def bends(c, side="R"):
    """per finger the bend at its 3 joints, degrees (0 = straight, a curl positive; the first one against the palm's
    line). In the hand's frame a right hand curls about +across, a left one (its mirror image) about -across."""
    out = {}
    for f, ids in FINGERS.items():
        chain = [c[0]] + [c[i] for i in ids]
        a = []
        for k in range(1, 4):
            u, v = chain[k] - chain[k - 1], chain[k + 1] - chain[k]
            ang = np.degrees(np.arccos(np.clip(np.dot(unit(u), unit(v)), -1, 1)))
            if f != "thumb" and np.dot(np.cross(u, v), np.array([1.0, 0, 0])) * (1 if side == "R" else -1) < 0:
                ang = -ang   # bent backwards
            a.append(round(float(ang), 1))
        out[f] = a
    return out


def detect(images, still):
    """[(picture index, 21x3 world points, 21x2 pixels)] of the largest hand on each picture"""
    import mediapipe as mp
    out = []
    with mp.solutions.hands.Hands(static_image_mode=still, max_num_hands=2, model_complexity=1,
                                  min_detection_confidence=.5, min_tracking_confidence=.5) as hands:
        for i, im in enumerate(images):
            r = hands.process(cv2.cvtColor(im, cv2.COLOR_BGR2RGB))
            if not r.multi_hand_world_landmarks:
                continue
            h, w = im.shape[:2]
            best = max(range(len(r.multi_hand_landmarks)), key=lambda k: np.ptp(
                [l.x for l in r.multi_hand_landmarks[k].landmark]) * np.ptp([l.y for l in r.multi_hand_landmarks[k].landmark]))
            world = np.array([(l.x, l.y, l.z) for l in r.multi_hand_world_landmarks[best].landmark])
            px = np.array([(l.x * w, l.y * h) for l in r.multi_hand_landmarks[best].landmark])
            out.append((i, world, px))
    return out


def read(path, step):
    p = Path(path)
    if p.suffix.lower() in PICS:
        im = cv2.imread(str(p))
        return ([im] if im is not None else []), True
    cap = cv2.VideoCapture(str(p))
    frames, k = [], 0
    while True:
        ok, im = cap.read()
        if not ok:
            break
        if k % step == 0:
            frames.append(im)
        k += 1
    return frames, False


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("files", nargs="+")
    ap.add_argument("--hand", default="R")
    ap.add_argument("--overlay")
    ap.add_argument("--step", type=int, default=2, help="every n-th frame of a video")
    a = ap.parse_args()
    rows, per_file = [], {}
    for f in a.files:
        images, still = read(f, a.step)
        found = detect(images, still)
        kept = 0
        for i, world, px in found:
            side = side_of(world) or a.hand
            if side != a.hand:   # (the other hand on this picture: mirrored into the wanted one)
                world = world * np.array([-1.0, 1, 1])
            H, F, hl = hand_frame(world)
            c = (world - H) @ F / hl
            rows.append({"file": f, "i": i, "c": c, "px": px, "side_seen": side})
            kept += 1
        per_file[f] = {"pictures": len(images), "hands": kept}
        print(f"HAND_FILE {f} pictures {len(images)} hands {kept}", flush=True)
    if not rows:
        raise SystemExit("HAND_ERROR no hand found")
    C = np.array([r["c"] for r in rows])                       # (n, 21, 3)
    seg = np.stack([np.linalg.norm(C[:, b] - C[:, a_], axis=-1) for a_, b in LINKS], axis=1)
    ratio = seg / np.median(seg, axis=0)
    ok = np.all((ratio > .6) & (ratio < 1.6), axis=1)
    ang = [bends(c, a.hand) for c in C]
    for k, an in enumerate(ang):
        for f, (j1, j2, j3) in an.items():
            if max(j1, j2, j3) > 125 or min(j1, j2, j3) < -30:
                ok[k] = False
    if ok.sum() == 0:
        ok[:] = True
    med = np.median(C[ok], axis=0)
    dist = np.linalg.norm(C - med, axis=-1).mean(axis=1)
    mad = np.median(np.abs(dist[ok] - np.median(dist[ok]))) + 1e-6
    ok &= dist < np.median(dist[ok]) + 3 * 1.4826 * mad
    # per finger: its own good frames (a finger hidden on one side but seen on another)
    pts = med.copy()
    for f, ids in FINGERS.items():
        d = np.linalg.norm(C[:, ids] - med[ids], axis=-1).mean(axis=1)
        good = ok & (d < np.median(d[ok]) + 2 * np.std(d[ok]) + 1e-6)
        pts[ids] = np.median(C[good][:, ids], axis=0)
    res = {"hand": a.hand, "points": pts.round(5).tolist(), "angles": bends(pts, a.hand), "frames": int(ok.sum()),
           "frames_found": len(rows), "files": a.files, "per_file": per_file,
           "spread": round(float(np.linalg.norm(C[ok] - pts, axis=-1).mean()), 4),
           "sides_seen": sorted({r["side_seen"] for r in rows})}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=1), encoding="utf-8")
    if a.overlay:
        od = Path(a.overlay)
        od.mkdir(parents=True, exist_ok=True)
        for f in a.files:
            rs = [(k, r) for k, r in enumerate(rows) if r["file"] == f]
            if not rs:
                continue
            k, r = min(rs, key=lambda kr: dist[kr[0]])          # the frame nearest the pooled pose
            images, _ = read(f, a.step)
            im = images[r["i"]].copy()
            for p_, q_ in LINKS:
                cv2.line(im, tuple(int(v) for v in r["px"][p_]), tuple(int(v) for v in r["px"][q_]), (40, 200, 255), 3)
            for v in r["px"]:
                cv2.circle(im, (int(v[0]), int(v[1])), 6, (20, 90, 255), -1)
            cv2.imwrite(str(od / f"{Path(f).stem}_hand.png"), im)
    print("HAND_DONE " + json.dumps({k: res[k] for k in ("hand", "angles", "frames", "frames_found", "spread", "sides_seen")}),
          flush=True)


if __name__ == "__main__":
    main()
