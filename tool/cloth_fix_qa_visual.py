# Visual outfit QA: ID renders of the fitting room and the three counts (body visible, background holes, pieces).
#   python tool/cloth_fix_qa_visual.py --project <wardrobe project> --out <dir> \
#          --clips Idle,Walk,Run,BowAim,BowShoot --frames 0,11 --angles 0,80,180,280 [--outer cuirass_leather]
import argparse, json, shutil, subprocess, sys
from pathlib import Path
import numpy as np
from PIL import Image
from scipy import ndimage

ROOT = Path(__file__).resolve().parent
PROBE = ROOT / "godot" / "sf3d_qa_probe.gd"


def cfg() -> dict:
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))


def measure(path: Path) -> dict:
    a = np.array(Image.open(path).convert("RGB"))
    cyan = (a[:, :, 0] < 40) & (a[:, :, 1] > 200) & (a[:, :, 2] > 200)
    mag = (a[:, :, 0] > 200) & (a[:, :, 1] < 40) & (a[:, :, 2] > 200)
    pieces = ((a[:, :, 0] > 200) & (a[:, :, 1] < 40) & (a[:, :, 2] < 40)) | \
             ((a[:, :, 0] < 40) & (a[:, :, 1] > 200) & (a[:, :, 2] < 40))
    lab, n = ndimage.label(mag)
    edge = set(lab[0, :]) | set(lab[-1, :]) | set(lab[:, 0]) | set(lab[:, -1])
    outer = np.isin(lab, [x for x in edge if x])
    holes = mag & ~outer
    return {"body": int(cyan.sum()), "pieces": int(pieces.sum()), "holes": int(holes.sum())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--clips", default="Idle,Walk,Run,BowAim,BowShoot")
    ap.add_argument("--frames", default="0")
    ap.add_argument("--angles", default="0,80,180,280")
    ap.add_argument("--ratio", type=float, default=0.6)
    ap.add_argument("--outer", default="")
    a = ap.parse_args()
    c = cfg()
    project = Path(a.project)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    script = project / "sf3d_qa_probe.gd"
    if not script.exists() or script.read_bytes() != PROBE.read_bytes():
        shutil.copy2(PROBE, script)
    rows = []
    for clip in [x for x in a.clips.split(",") if x]:
        for frame in [int(x) for x in a.frames.split(",") if x]:
            for yaw in [float(x) for x in a.angles.split(",") if x]:
                png = out / f"{clip}_{frame:03d}_{int(yaw)}.png"
                args = [c["godot_exe"], "--path", str(project), "--resolution", "1000x800", "--position", "-2400,-1000",
                        "--audio-driver", "Dummy", "--script", "res://sf3d_qa_probe.gd", "--",
                        str(png), clip, str(frame), str(yaw), str(a.ratio), a.outer]
                r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if not png.is_file():
                    print("FAILED", clip, frame, yaw, (r.stdout + r.stderr)[-400:], flush=True)
                    continue
                m = measure(png)
                row = {"clip": clip, "frame": frame, "yaw": yaw, "png": str(png), **m}
                rows.append(row)
                print(row, flush=True)
    report = {"project": str(project), "outer": a.outer, "rows": rows,
              "bad": any(r["holes"] > 500 for r in rows)}
    (out / "qa_visual.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print("QA_VISUAL", out / "qa_visual.json", "rows", len(rows), flush=True)


if __name__ == "__main__":
    main()
