# Clearance bake / outfit capture for the fitting room (the first step of the automatic cloth fix).
#
#   python tool/cloth_fix.py capture --project <wardrobe project> --out capture.json \
#          --clips Idle,Walk,Run,BowAim,BowShoot --items undercloth_shirt,cuirass_leather
#   python tool/cloth_fix.py bake --capture capture.json --inner undercloth_shirt --outer cuirass_leather \
#          --out wear_undercloth_shirt.clearance.json [--margin 3] [--max 15] [--smooth 0]
#   python tool/cloth_fix.py fix --project <wardrobe project> --inner undercloth_shirt --outer cuirass_leather \
#          [--items ...] [--clips ...] [--margin 3] [--smooth 0] [--sidecar path]
#
# The sidecar is read by SF3DEquip._apply_clearance (tool/godot/sf3d_equip.gd): offsets in the piece's own axes,
# by vertex index, applied after the press. No sidecar: nothing changes.
import argparse, json, shutil, subprocess, sys
from pathlib import Path
if str(Path(__file__).resolve().parent) not in sys.path:   # run as a script with -I
    sys.path.append(str(Path(__file__).resolve().parent))
import sf3d_paths as _P  # noqa: E402

ROOT = Path(__file__).resolve().parent
CAPTURE = ROOT / "godot" / "sf3d_capture.gd"
BAKE = ROOT / "blender_cloth_bake.py"
MASK = ROOT / "blender_cloth_mask.py"
REACH = ROOT / "blender_press_reach.py"
QA = ROOT / "blender_cloth_qa.py"
DEFAULT_CLIPS = "Idle,Walk,Run,BowAim,BowShoot"


def cfg() -> dict:
    return _P.fill(json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig")))


def capture(project: Path, out: Path, clips: str, items: str) -> Path:
    c = cfg()
    script = project / "sf3d_capture.gd"
    if not script.exists() or script.read_bytes() != CAPTURE.read_bytes():
        shutil.copy2(CAPTURE, script)
    out.parent.mkdir(parents=True, exist_ok=True)
    args = [c["godot_exe"], "--path", str(project), "--resolution", "1000x800", "--position", "-2400,-1000",
            "--audio-driver", "Dummy", "--script", "res://sf3d_capture.gd", "--", str(out), clips, items]
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    log = r.stdout + r.stderr
    if "CAPTURE_OK" not in log:
        raise SystemExit("capture failed:\n" + log[-2000:])
    return out


def bake(capture_json: Path, inner: str, outer: str, out: Path, margin: float, cap: float, smooth: float) -> dict:
    c = cfg()
    job = {"capture": str(capture_json), "inner": inner, "outer": outer, "out": str(out),
           "margin_mm": margin, "max_mm": cap, "smooth_cm": smooth}
    job_path = out.with_suffix(".job.json")
    job_path.write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
    r = subprocess.run([c.get("blender_exe") or _P.blender(), "-b", "-P", str(BAKE), "--", str(job_path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    log = r.stdout + r.stderr
    if not out.is_file():
        raise SystemExit("bake failed:\n" + log[-2000:])
    return json.loads(out.read_text(encoding="utf-8"))


def qa(capture_json: Path, inner: str, outer: str, out: Path) -> dict:
    c = cfg()
    job = {"capture": str(capture_json), "inner": inner, "outer": outer, "out": str(out)}
    job_path = out.with_suffix(".job.json")
    job_path.write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
    r = subprocess.run([c.get("blender_exe") or _P.blender(), "-b", "-P", str(QA), "--", str(job_path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if not out.is_file():
        raise SystemExit("qa failed:\n" + (r.stdout + r.stderr)[-2000:])
    return json.loads(out.read_text(encoding="utf-8"))


def reach(character: Path, piece: Path, mask_in: Path, out: Path, near: float, far: float, arm: float) -> int:
    c = cfg()
    job = {"character": str(character), "piece": str(piece), "mask": str(mask_in), "out": str(out),
           "near_mm": near, "far_mm": far, "arm_mm": arm}
    job_path = out.with_suffix(".job.json")
    job_path.write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
    r = subprocess.run([c.get("blender_exe") or _P.blender(), "-b", "-P", str(REACH), "--", str(job_path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if not out.is_file():
        raise SystemExit("press-reach failed:\n" + (r.stdout + r.stderr)[-2000:])
    return len(json.loads(out.read_text(encoding="utf-8")))


def mask(character: Path, piece: Path, out: Path, rim: float, press: float, fade: float, erode: int) -> int:
    c = cfg()
    job = {"character": str(character), "piece": str(piece), "out": str(out),
           "rim_mm": rim, "press_mm": press, "fade_mm": fade, "erode": erode}
    job_path = out.with_suffix(".job.json")
    job_path.write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
    r = subprocess.run([c.get("blender_exe") or _P.blender(), "-b", "-P", str(MASK), "--", str(job_path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if not out.is_file():
        raise SystemExit("mask failed:\n" + (r.stdout + r.stderr)[-2000:])
    return len(json.loads(out.read_text(encoding="utf-8")))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("capture")
    p.add_argument("--project", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--clips", default=DEFAULT_CLIPS)
    p.add_argument("--items", required=True)

    p = sub.add_parser("bake")
    p.add_argument("--capture", required=True)
    p.add_argument("--inner", required=True)
    p.add_argument("--outer", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--margin", type=float, default=3.0)
    p.add_argument("--max", type=float, default=15.0)
    p.add_argument("--smooth", type=float, default=0.0)

    p = sub.add_parser("qa")
    p.add_argument("--capture", required=True)
    p.add_argument("--inner", required=True)
    p.add_argument("--outer", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("qa-visual")
    p.add_argument("--project", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--clips", default=DEFAULT_CLIPS)
    p.add_argument("--frames", default="0")
    p.add_argument("--angles", default="0,80,180,280")
    p.add_argument("--ratio", type=float, default=0.6)
    p.add_argument("--outer", default="")

    p = sub.add_parser("press-reach")
    p.add_argument("--character", required=True)
    p.add_argument("--piece", required=True)
    p.add_argument("--mask", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--near", type=float, default=20.0)
    p.add_argument("--far", type=float, default=40.0)
    p.add_argument("--arm", type=float, default=180.0)

    p = sub.add_parser("mask")
    p.add_argument("--character", required=True)
    p.add_argument("--piece", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--rim", type=float, default=40.0)
    p.add_argument("--press", type=float, default=12.0)
    p.add_argument("--fade", type=float, default=30.0)
    p.add_argument("--erode", type=int, default=0)

    p = sub.add_parser("fix")
    p.add_argument("--project", required=True)
    p.add_argument("--inner", required=True)
    p.add_argument("--outer", required=True)
    p.add_argument("--items", default="")
    p.add_argument("--clips", default=DEFAULT_CLIPS)
    p.add_argument("--margin", type=float, default=3.0)
    p.add_argument("--max", type=float, default=15.0)
    p.add_argument("--smooth", type=float, default=0.0)
    p.add_argument("--sidecar", default="")

    a = ap.parse_args()
    if a.cmd == "capture":
        capture(Path(a.project), Path(a.out), a.clips, a.items)
        print("CAPTURE", a.out)
    elif a.cmd == "bake":
        d = bake(Path(a.capture), a.inner, a.outer, Path(a.out), a.margin, a.max, a.smooth)
        print("BAKE", a.out, "moved", d.get("moved"), "verts", d.get("verts"))
    elif a.cmd == "qa":
        d = qa(Path(a.capture), a.inner, a.outer, Path(a.out))
        print("QA", a.out, "covered", d.get("covered"), "total", d.get("total"))
    elif a.cmd == "qa-visual":
        args = [sys.executable, str(ROOT / "cloth_fix_qa_visual.py"), "--project", a.project, "--out", a.out,
                "--clips", a.clips, "--frames", a.frames, "--angles", a.angles, "--ratio", str(a.ratio), "--outer", a.outer]
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
        print(r.stdout[-3000:])
        if r.returncode != 0:
            raise SystemExit(r.stderr[-2000:])
    elif a.cmd == "press-reach":
        n = reach(Path(a.character), Path(a.piece), Path(a.mask), Path(a.out), a.near, a.far, a.arm)
        print("PRESS_REACH", a.out, "keys", n)
    elif a.cmd == "mask":
        n = mask(Path(a.character), Path(a.piece), Path(a.out), a.rim, a.press, a.fade, a.erode)
        print("MASK", a.out, "keys", n)
    else:
        project = Path(a.project)
        items = a.items or f"{a.inner},{a.outer}"
        cap = project / "cloth_capture.json"
        sidecar = Path(a.sidecar) if a.sidecar else project / (f"wear_{a.inner}.clearance.json")
        # the capture must see the piece as worn, not the previous bake (it would be applied twice)
        old = sidecar.with_name(sidecar.name + ".off")
        if sidecar.exists():
            sidecar.rename(old)
        try:
            capture(project, cap, a.clips, items)
        finally:
            if old.exists():
                old.rename(sidecar)
        d = bake(cap, a.inner, a.outer, sidecar, a.margin, a.max, a.smooth)
        print("FIX", sidecar, "moved", d.get("moved"), "verts", d.get("verts"))


if __name__ == "__main__":
    main()
