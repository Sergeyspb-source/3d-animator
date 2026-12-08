"""Checks what of the toolkit is installed and works on this machine (the installer's last page, install.bat -Check).

    python tool/install/doctor.py [--json]

Standard library only, any Python 3.8+: the sf3d env's or conda's own. Each check is one of
    ok       installed and working
    missing  not installed (fine for an optional part that was not chosen)
    broken   installed but failing (the detail says what)
The last line is «DOCTOR_JSON [...]» for the installer window.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL))
import sf3d_paths as P  # noqa: E402

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CFG = P.fill(P._read_config())
HF = Path(CFG["hf_home"])


def _run(cmd, timeout=180) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                           creationflags=NO_WINDOW)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def _py(python: str, code: str, timeout=240) -> tuple[bool, str]:
    rc, out = _run([python, "-I", "-c", code], timeout)
    last = out.splitlines()[-1] if out else ""
    return rc == 0, last[-300:]


def _hub(repo: str) -> bool:
    snaps = HF / "hub" / ("models--" + repo.replace("/", "--")) / "snapshots"
    return snaps.is_dir() and any(snaps.iterdir())


def check_base_env():
    py = CFG["sf3d_python"]
    if not Path(py).is_file():
        return "missing", f"no {py}"
    ok, out = _py(py, "import torch, texture_baker, uv_unwrapper, fastapi, rembg; "
                      "print('cuda', torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else '')")
    if not ok:
        return "broken", out
    return ("ok" if "cuda True" in out else "broken"), out


def check_base_page():
    p = TOOL / "web" / "front" / "dist" / "index.html"
    return ("ok", str(p)) if p.is_file() else ("missing", "the page is not built (Node.js 18+: npm install, npm run build)")


def check_base_weights():
    if _hub("stabilityai/stable-fast-3d"):
        return "ok", "in the cache"
    if (HF / "token").is_file():
        return "ok", "a Hugging Face token is saved: the weights download on the first model"
    return "missing", "no Hugging Face token: SF3D's weights are gated (accept the licence, save a token)"


def check_blender():
    exe = CFG["blender_exe"]
    if not exe or not Path(exe).is_file():
        return "missing", "Blender is not found (Blender 5.2)"
    rc, out = _run([exe, "--version"], 120)
    line = out.splitlines()[0] if out else ""
    return ("ok" if rc == 0 and line.startswith("Blender") else "broken"), f"{line} ({exe})"


def check_godot():
    exe = CFG["godot_exe"]
    if not exe or not Path(exe).is_file():
        return "missing", "Godot 4 (console exe) is not found: the fitting room, effects, kits need it"
    rc, out = _run([exe, "--version", "--headless"], 120)
    return ("ok" if rc == 0 else "broken"), f"{(out.splitlines() or [''])[-1]} ({exe})"


def check_git_bash():
    b = CFG["git_bash"]
    return ("ok", b) if b and Path(b).is_file() else ("missing", "Git for Windows (bash.exe) is not found: UniRig needs it")


def check_hunyuan():
    py = CFG["hunyuan_python"]
    if not Path(py).is_file():
        return "missing", f"no {py}"
    ok, out = _py(py, "import torch, hy3dgen, custom_rasterizer, mesh_processor; print('cuda', torch.cuda.is_available())")
    if not ok:
        return "broken", out
    lack = [r for r in ("tencent/Hunyuan3D-2mv", "tencent/Hunyuan3D-2") if not _hub(r)]
    return ("broken", "weights missing: " + ", ".join(lack)) if lack else ("ok", out)


TRELLIS_WEIGHTS = ("ss_flow", "ss_dec", "shape_flow_512", "shape_dec", "tex_flow_512", "tex_dec", "dinov3", "birefnet")


def check_trellis():
    exe, models = Path(CFG["trellis_exe"]), Path(CFG["trellis_models"])
    if not exe.is_file():
        return "missing", f"no {exe}"
    lack = [w for w in TRELLIS_WEIGHTS if not (models / f"{w}.gguf").is_file()]
    if lack:
        return "broken", "weights missing: " + ", ".join(lack)
    cascade = all((models / f"{w}.gguf").is_file() for w in ("shape_flow_1024", "tex_flow_1024"))
    return "ok", "detail 512 + 1024" if cascade else "detail 512 (the 1024 cascade: trellis2-weights.ps1 -Cascade)"


def check_unirig():
    py = Path(CFG["unirig_env"]) / "python.exe"
    if not py.is_file():
        return "missing", f"no {py}"
    ok, out = _py(str(py), "import torch, spconv, torch_scatter, torch_cluster; print('cuda', torch.cuda.is_available())")
    if not ok:
        return "broken", out
    lowmem = Path(CFG["unirig_src"]) / "configs" / "task" / "quick_inference_skeleton_articulationxl_ar_256_lowmem.yaml"
    if not lowmem.is_file():
        return "broken", "the low-memory configs are not copied (patches/unirig/configs)"
    if " " in str(Path(CFG["rig_stage"])):
        return "broken", f"rig_stage has a space: {CFG['rig_stage']}"
    return "ok", out


def check_facemark():
    py, model = Path(CFG["facemark_python"]), Path(CFG["facemark_model"])
    if not py.is_file():
        return "missing", f"no {py}"
    if not model.is_file():
        return "broken", f"no {model}"
    ok, out = _py(str(py), "import mediapipe; print('mediapipe', mediapipe.__version__)")
    return ("ok" if ok else "broken"), out


def _wsl_list() -> list[str]:
    rc, out = _run(["wsl.exe", "-l", "-q"], 60)
    return [x.replace("\x00", "").strip() for x in out.splitlines() if x.replace("\x00", "").strip()] if rc == 0 else []


def check_pixal3d():
    root, w = CFG.get("pixal3d_root") or "", CFG.get("pixal3d_weights") or ""
    if not root:
        return "missing", "optional (WSL)"
    if not Path(root).is_dir() or not w or not Path(w).is_dir():
        return "broken", f"pixal3d_root / pixal3d_weights do not exist: {root} | {w}"
    d = CFG.get("pixal3d_distro") or "Ubuntu"
    return ("ok", f"WSL {d}") if d in _wsl_list() else ("broken", f"no WSL distribution {d}")


def check_direct3d():
    d = CFG.get("direct3d_distro") or ""
    if not d:
        return "missing", "optional (WSL)"
    return ("ok", f"WSL {d}") if d in _wsl_list() else ("broken", f"no WSL distribution {d}")


def check_t2c():
    exe = CFG.get("t2c_exe") or ""
    if not exe:
        return "missing", "optional"
    return ("ok", exe) if Path(exe).is_file() else ("broken", f"no {exe}")


CHECKS = [("base_env", check_base_env), ("base_page", check_base_page), ("base_weights", check_base_weights),
          ("blender", check_blender), ("godot", check_godot), ("git_bash", check_git_bash),
          ("hunyuan", check_hunyuan), ("trellis", check_trellis), ("unirig", check_unirig),
          ("facemark", check_facemark), ("pixal3d", check_pixal3d), ("direct3d", check_direct3d), ("t2c", check_t2c)]


def main() -> int:
    only = [a for a in sys.argv[1:] if not a.startswith("-")]
    res = []
    for cid, fn in CHECKS:
        if only and cid not in only:
            continue
        try:
            state, detail = fn()
        except Exception as e:   # a check must never stop the others
            state, detail = "broken", f"{type(e).__name__}: {e}"
        res.append({"id": cid, "state": state, "detail": detail})
        print(f"{state:8} {cid:13} {detail}", flush=True)
    print("DOCTOR_JSON " + json.dumps(res, ensure_ascii=True), flush=True)
    return 0 if all(r["state"] != "broken" for r in res) else 2


if __name__ == "__main__":
    sys.exit(main())
