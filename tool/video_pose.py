"""One camera -> 3D points for freemocap_link (the same files FreeMoCap writes, so the same bridge reads them).

FreeMoCap with one camera keeps only the picture's pixels and puts the depth to zero (its project_3d_data_to_z_plane):
a bow toward the camera or a step forward is lost. MediaPipe Holistic (Apache 2.0) also gives "world" points of the
body - metres, the depth guessed by the network, origin between the hips - and those are kept here. The hands get the
picture's points (x, y in pixels, z the network's depth on the same scale) scaled to metres by the body's own hand
(wrist -> index and pinky knuckle points, world vs picture); the bridge puts them on the body's wrist.

    D:\\conda\\envs\\freemocap\\python.exe video_pose.py <video> <out folder> [--start s] [--end s] [--complexity 2]

Runs in an environment with mediapipe 0.10 (solutions API): D:\\conda\\envs\\freemocap has it. Writes
<out>/output_data/mediapipe_{body,left_hand,right_hand}_3d_xyz.npy (mm, axes: x right, y down, z away from the
camera, the hips' middle at 0 every frame) and <out>/recording.json {"source": "video", "single_camera": true, fps,
frames, start_frame, video}. Prints VIDEO_POSE progress lines.
"""
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("out")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float)
    ap.add_argument("--complexity", type=int, default=2)
    a = ap.parse_args()
    import mediapipe as mp

    cap = cv2.VideoCapture(a.video)
    if not cap.isOpened():
        raise SystemExit(f"VIDEO_POSE_ERROR cannot open {a.video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    W, H = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    f0 = int(round(a.start * fps))
    f1 = min(total, int(round(a.end * fps))) if a.end else total
    cap.set(cv2.CAP_PROP_POS_FRAMES, f0)
    n = max(0, f1 - f0)
    body = np.full((n, 33, 3), np.nan)
    body_px = np.full((n, 33, 2), np.nan)
    hands = {s: np.full((n, 21, 3), np.nan) for s in "LR"}
    t0 = time.time()
    with mp.solutions.holistic.Holistic(static_image_mode=False, model_complexity=a.complexity,
                                        smooth_landmarks=True, refine_face_landmarks=False) as hol:
        for i in range(n):
            ok, im = cap.read()
            if not ok:
                n = i
                break
            r = hol.process(cv2.cvtColor(im, cv2.COLOR_BGR2RGB))
            if r.pose_world_landmarks is not None:
                body[i] = [(p.x, p.y, p.z) for p in r.pose_world_landmarks.landmark]
            if r.pose_landmarks is not None:
                body_px[i] = [(p.x * W, p.y * H) for p in r.pose_landmarks.landmark]
            for s, lm in (("L", r.left_hand_landmarks), ("R", r.right_hand_landmarks)):
                if lm is not None:
                    hands[s][i] = [(p.x * W, p.y * H, p.z * W) for p in lm.landmark]
            if i % 60 == 0:
                print(f"VIDEO_POSE {i}/{n} {time.time() - t0:.0f} s", flush=True)
    body, body_px = body[:n], body_px[:n]
    hands = {s: h[:n] for s, h in hands.items()}
    # the hands: pixels -> metres by the body's own hand (its wrist to its index and pinky points, world / picture),
    # the scale smoothed over a second; then the hand's wrist on the body's world wrist
    for s, (w, idx, pk) in {"L": (15, 19, 17), "R": (16, 20, 18)}.items():
        dw = np.linalg.norm(body[:, idx] - body[:, w], axis=-1) + np.linalg.norm(body[:, pk] - body[:, w], axis=-1)
        dp = np.linalg.norm(body_px[:, idx] - body_px[:, w], axis=-1) + np.linalg.norm(body_px[:, pk] - body_px[:, w], axis=-1)
        k = dw / np.where(dp > 1e-6, dp, np.nan)
        good = np.isfinite(k)
        if good.sum() == 0:
            hands[s][:] = np.nan
            continue
        ks = np.array([np.nanmedian(k[max(0, i - int(fps // 2)):i + int(fps // 2) + 1]) if np.isfinite(
            k[max(0, i - int(fps // 2)):i + int(fps // 2) + 1]).any() else np.nanmedian(k) for i in range(n)])
        h = hands[s]
        hands[s] = (h - h[:, :1]) * ks[:, None, None] + body[:, w][:, None]
    out = Path(a.out)
    (out / "output_data").mkdir(parents=True, exist_ok=True)
    np.save(out / "output_data" / "mediapipe_body_3d_xyz.npy", body * 1000.0)
    np.save(out / "output_data" / "mediapipe_left_hand_3d_xyz.npy", hands["L"] * 1000.0)
    np.save(out / "output_data" / "mediapipe_right_hand_3d_xyz.npy", hands["R"] * 1000.0)
    info = {"source": "video", "single_camera": True, "fps": fps, "frames": n, "start_frame": f0, "video": str(a.video),
            "size": [W, H], "seconds_taken": round(time.time() - t0, 1),
            "seen": {"body": round(float(np.isfinite(body[:, 0, 0]).mean()), 3),
                     "hand_L": round(float(np.isfinite(hands["L"][:, 0, 0]).mean()), 3),
                     "hand_R": round(float(np.isfinite(hands["R"][:, 0, 0]).mean()), 3)}}
    (out / "recording.json").write_text(json.dumps(info, indent=1), encoding="utf-8")
    print("VIDEO_POSE_DONE " + json.dumps(info), flush=True)


if __name__ == "__main__":
    main()
