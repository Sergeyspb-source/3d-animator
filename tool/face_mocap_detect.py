"""Live face from a video file or a camera, frame by frame (MediaPipe Face Landmarker, Apache 2.0): the 52 blendshape
scores (ARKit names), the head's transform and a few landmark measures for the checks. Runs in the face model's own
environment like facemark_detect.py (config.json "facemark_python", model "facemark_model"); face_mocap.py turns the
result into a character's face clip.

python face_mocap_detect.py <model.task> <out.json> <video>
python face_mocap_detect.py <model.task> <out.json> --camera 0 --seconds 15 --save <video.mp4>
-> {"fps", "w", "h", "frames", "names": [52 names], "found",
    "t": [ms per frame], "bs": [[52 scores] | null], "m": [[16 numbers, row-major 4x4] | null],
    "lm": [[eye_open_img_left, eye_open_img_right, nose_off, iris_img_left, iris_img_right, iris_y_img_left,
           iris_y_img_right, lips_gap, mouth_width] | null]}
(nose_off: the nose tip off the cheeks' middle, in face widths, + = to the picture's right; iris_*: 0 at the eye's
outer corner .. 1 at its inner one; iris_y_*: the iris centre below the corners' line, in eye widths; lips_gap,
mouth_width: between the inner lips' middles / the mouth's corners, in distances between the eyes)
The landmark measures are in image terms (img_left = the eye on the picture's left: the person's right eye when the
picture is not mirrored), so face_mocap.py can tell which side MediaPipe calls Left."""
import json
import sys
import time

import cv2
import mediapipe as mp
import numpy as np

# MediaPipe's 478 points: eye corners, lids and iris centres (picture's left eye = 33/133, picture's right = 362/263)
EYE_IL = (33, 133, 159, 145, 468)   # outer corner, inner corner, upper lid, lower lid, iris centre
EYE_IR = (263, 362, 386, 374, 473)
NOSE, CHEEK_L, CHEEK_R = 1, 234, 454
LIP_IN_UP, LIP_IN_DOWN, MOUTH_L, MOUTH_R = 13, 14, 61, 291   # the inner lips' middles, the mouth's corners


def _eye(p, idx):
    """(lid gap / eye width, iris across the eye: 0 = outer corner .. 1 = inner, iris below the corners' line / width)."""
    o, i, u, d, c = (p[k] for k in idx)
    w = np.linalg.norm(o[:2] - i[:2]) + 1e-6
    return (float(np.linalg.norm(u[:2] - d[:2]) / w), float((c[0] - o[0]) / (i[0] - o[0] + 1e-6)),
            float((c[1] - (o[1] + i[1]) / 2) / w))


def measures(p):
    lo, li, ly = _eye(p, EYE_IL)
    ro, ri, ry = _eye(p, EYE_IR)
    w = abs(p[CHEEK_R][0] - p[CHEEK_L][0]) + 1e-6
    eyes = np.linalg.norm((p[EYE_IL[0]] + p[EYE_IL[1]] - p[EYE_IR[0]] - p[EYE_IR[1]]) / 2) + 1e-6   # between the eyes' middles
    gap = np.linalg.norm(p[LIP_IN_UP] - p[LIP_IN_DOWN]) / eyes
    mw = np.linalg.norm(p[MOUTH_L] - p[MOUTH_R]) / eyes
    return [round(lo, 4), round(ro, 4), round(float(p[NOSE][0] - (p[CHEEK_L][0] + p[CHEEK_R][0]) / 2) / w, 4),
            round(li, 4), round(ri, 4), round(ly, 4), round(ry, 4), round(float(gap), 4), round(float(mw), 4)]


def frames_of(cap, seconds=None, save=None):
    """(t_ms, RGB frame) from a capture; a camera is read for `seconds` and its frames written to `save`."""
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    writer, t0, n = None, time.time(), 0
    while True:
        ok, bgr = cap.read()
        if not ok:
            break
        if seconds is not None:
            t = (time.time() - t0) * 1000.0
            if t > seconds * 1000.0:
                break
            if save and writer is None:
                h, w = bgr.shape[:2]
                writer = cv2.VideoWriter(save, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
            if writer is not None:
                writer.write(bgr)
        else:
            pos = cap.get(cv2.CAP_PROP_POS_MSEC)
            t = pos if pos > 0 or n == 0 else n * 1000.0 / fps
        n += 1
        yield t, cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    if writer is not None:
        writer.release()


def main(argv):
    model, out = argv[0], argv[1]
    rest = argv[2:]
    if rest and rest[0] == "--camera":
        cam = int(rest[1])
        seconds = float(rest[rest.index("--seconds") + 1]) if "--seconds" in rest else 15.0
        save = rest[rest.index("--save") + 1] if "--save" in rest else None
        cap = cv2.VideoCapture(cam, cv2.CAP_DSHOW) if sys.platform == "win32" else cv2.VideoCapture(cam)
    else:
        seconds = save = None
        cap = cv2.VideoCapture(rest[0])
    if not cap.isOpened():
        sys.exit("cannot open " + " ".join(rest))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    opts = mp.tasks.vision.FaceLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=model), running_mode=mp.tasks.vision.RunningMode.VIDEO,
        num_faces=1, min_face_detection_confidence=0.3, min_face_presence_confidence=0.3, min_tracking_confidence=0.3,
        output_face_blendshapes=True, output_facial_transformation_matrixes=True)
    names, T, BS, M, LM = None, [], [], [], []
    w = h = 0
    last = -1
    with mp.tasks.vision.FaceLandmarker.create_from_options(opts) as det:
        for t, rgb in frames_of(cap, seconds, save):
            h, w = rgb.shape[:2]
            ts = max(int(round(t)), last + 1)   # VIDEO mode wants strictly growing timestamps
            last = ts
            r = det.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)), ts)
            T.append(round(t, 2))
            if r.face_blendshapes:
                cats = r.face_blendshapes[0]
                if names is None:
                    names = [c.category_name for c in cats]
                BS.append([round(float(c.score), 4) for c in cats])
                M.append([round(float(x), 5) for x in np.asarray(r.facial_transformation_matrixes[0]).reshape(-1)])
                p = np.array([[q.x * w, q.y * h, q.z * w] for q in r.face_landmarks[0]])
                LM.append(measures(p))
            else:
                BS.append(None)
                M.append(None)
                LM.append(None)
    cap.release()
    if len(T) > 2 and T[-1] > T[0]:   # the frame rate the timestamps show (a browser's webm says 1000 in its header)
        fps = (len(T) - 1) * 1000.0 / (T[-1] - T[0])
    found = sum(b is not None for b in BS)
    json.dump({"fps": fps, "w": w, "h": h, "frames": len(T), "found": found, "names": names or [], "t": T, "bs": BS,
               "m": M, "lm": LM}, open(out, "w"))
    print(json.dumps({"frames": len(T), "found": found, "fps": round(fps, 3), "size": [w, h]}))


if __name__ == "__main__":
    main(sys.argv[1:])
