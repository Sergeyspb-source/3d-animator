"""Direct3D-V3 «shape detail»: an existing model's shape (any engine's) + its front picture -> the same shape with fine
relief, as a dense mesh that «Improve»'s relief step (model_improve.py D) bakes into the model's own normal map - the
model keeps its faces, unwrap, colour and skeleton. Shape only, no colour. Chosen by work/direct3d_v3/NOTES.md
(2026-12-05): rivets, mail, muscles, wood grain no other engine here gives; silhouette within 1-3 % of the source.

One run, in order:
  1. the picture: the model's front picture cut out (alpha kept / flat colour / rembg u2net, as Pixal3D's views);
  2. the machine-wide heavy lane (pixal3d_engine.lane_take: the named mutex shared with tool/blender_queue.py and the
     game's run_queued.ps1), the VRAM gate (UI.vram_gate);
  3. Direct3D-V3 in WSL (its own distribution, tool/config.json «direct3d_distro», default SF3D-D3: tool/direct3d/run.sh
     -> d3run.py): 512 -> 1024, int8 stage weights, ~50k tokens (the RTX 4060 8 GB setting: 250-360 s, torch peak
     4.0-5.5 GB; 75k tokens spilled into shared memory on a shield: 1180 s). Its stages are the task's progress;
     «Cancel» stops it inside WSL (pkill by the run's id).
Licences: Direct3D-V3 MIT (code and weights), DINOv3 ViT-H+ Meta's DINOv3 License. Never: VecShape (Tencent FlashVDM
code: not licensed in the EU / UK / South Korea), Qwen-Image «enhance» (research licence), BiRefNet (remote code), the
MostAadTech ComfyUI node code (its int8 weights are read by d3run.py's own reader).
OPTIONAL: installed by direct3d-install.ps1; not there -> ready() says why, the buttons are greyed out, nothing fails.
No warm worker: its model load is 3-7 s of a 250-360 s run (2026-12-05)."""
import json
import os
import subprocess
import time
from collections import deque
from pathlib import Path

import pixal3d_engine as P3
import sf3d_tool as T
from i18n import t as _t

ROOT = Path(__file__).resolve().parent
D3 = ROOT / "direct3d"
VRAM_MB = 5000          # torch peak 4.0-5.5 GB (int8, 50k tokens) - the shield's 5.5 still ran in VRAM
RES, TOKENS = 1024, 50000
NO_WINDOW = P3.NO_WINDOW


def distro(cfg) -> str:
    return os.environ.get("SF3D_DIRECT3D_DISTRO") or cfg.get("direct3d_distro") or ""


def _registered(name: str) -> bool:
    """the WSL distribution is there (Windows' own list in the registry: asking wsl.exe would start a VM)"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Lxss") as k:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    return False
                with winreg.OpenKey(k, sub) as s:
                    try:
                        if winreg.QueryValueEx(s, "DistributionName")[0] == name:
                            base = winreg.QueryValueEx(s, "BasePath")[0]
                            return Path(base.replace("\\\\?\\", "")).exists()
                    except OSError:
                        pass
                i += 1
    except OSError:
        return False


def ready(cfg) -> dict:
    """Can it run here? -> {"ok", "why"}. Never raises."""
    try:
        if not P3.wsl_exe():
            return {"ok": False, "why": _t("web.d3_why_wsl")}
        name = distro(cfg)
        if not name or not _registered(name):
            return {"ok": False, "why": _t("web.d3_why_install")}
        return {"ok": True, "why": ""}
    except Exception as e:   # noqa: BLE001
        return {"ok": False, "why": f"{type(e).__name__}: {e}"}


def cut_picture(src: Path, dst: Path) -> Path:
    """the front picture with its background cut (RGBA), specks off"""
    im, _, _how = P3._cut(src, None)
    im, m = P3._clean_alpha(im)
    if not m.any():
        raise ValueError(f"nothing left of {src} after the background cut")
    im.save(dst)
    return dst


def detail(coarse_glb: Path, picture: Path, out_ply: Path, log: list, live: list, emit, label="", tokens=TOKENS,
           lo_faces=0):
    """Generator (yield emit() while it runs; the caller's log / live lines). Returns the run's info dict (faces,
    seconds, torch_peak_gb, card_peak_mb, tokens) or raises RuntimeError with the reason in the log."""
    import sf3d_ui as UI
    cfg = T.load_config()
    r = ready(cfg)
    if not r["ok"]:
        raise RuntimeError(_t("web.engine_missing", r["why"]))
    out_ply = Path(out_ply)
    out_ply.parent.mkdir(parents=True, exist_ok=True)
    ref = cut_picture(Path(picture), out_ply.with_name("d3_picture.png"))
    for old in (out_ply, out_ply.with_suffix(".run.json"), out_ply.with_name(out_ply.stem + "_lo.ply")):
        old.unlink(missing_ok=True)
    UI.unload_model()
    lane = None
    try:
        log.append(_t("web.d3_lane"))
        yield emit()
        lane = yield from P3.lane_take(log, live, emit)
        if not (yield from UI.vram_gate(VRAM_MB, log, emit, label or out_ply.stem)):
            raise RuntimeError(_t("ui.not_enough_free_video_memory"))
        name = distro(cfg)
        run_id = f"sf3dd3_{int(time.time() * 1000)}"
        wsl = P3.wsl_exe() or "wsl.exe"
        cmd = [wsl, "-d", name, "-u", "root", "--", "bash", P3.wsl_path(D3 / "run.sh"),
               "--ref", P3.wsl_path(ref), "--coarse", P3.wsl_path(coarse_glb), "--out", P3.wsl_path(out_ply),
               "--res", str(RES), "--max-tokens", str(int(tokens)), "--lo-faces", str(int(lo_faces)), "--run-id", run_id]
        tail, info = deque(maxlen=30), {}
        t0 = time.time()
        log.append(_t("web.d3_start"))
        yield emit()
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", creationflags=NO_WINDOW)
        try:
            for raw in proc.stdout:
                s = raw.replace("\x00", "").strip()
                if not s:
                    continue
                if s.startswith("D3STEP "):
                    _, frac, what = (s.split(" ", 2) + [""])[:3]
                    live[0] = ""
                    log.append(_t("web.d3_clean") if what == "clean" else _t("web.d3_stage", what))
                    yield emit()
                elif s.startswith("D3SAMPLE "):
                    _, stage, done, total = s.split()
                    live[0] = _t("web.d3_sampling", stage, P3._bar(int(done) / max(1, int(total))))
                    yield emit()
                elif s.startswith("D3DONE "):
                    info = json.loads(s[7:])
                elif "it/s" not in s and "s/it" not in s:
                    tail.append(s)
            code = proc.wait()
        finally:
            if proc.poll() is None:   # (cancelled: wsl.exe dies with the task, the Linux process might not)
                proc.kill()
            subprocess.run([wsl, "-d", name, "-u", "root", "--", "pkill", "-f", run_id], capture_output=True,
                           creationflags=NO_WINDOW)
        live[0] = ""
        if code != 0 or not out_ply.exists():
            log.append(_t("web.d3_failed", code))
            log += [f"  {x}" for x in list(tail)[-8:]]
            yield emit()
            raise RuntimeError(_t("web.d3_failed", code))
        info.setdefault("seconds", round(time.time() - t0, 1))
        log.append(_t("web.d3_done", info.get("seconds"), info.get("faces"), info.get("torch_peak_gb"),
                      round((info.get("card_peak_mb") or 0) / 1024, 1)))
        yield emit()
        return info
    finally:
        P3.lane_give(lane)


def simplify(src_ply: Path, dst_ply: Path, faces: int) -> int:
    """a dense mesh simplified to the budget inside WSL (pyfqmr: exact and quick; Blender's Decimate stops far above a
    25k budget from millions of faces) -> its face count"""
    cfg = T.load_config()
    wsl = P3.wsl_exe() or "wsl.exe"
    r = subprocess.run([wsl, "-d", distro(cfg), "-u", "root", "--", "bash", P3.wsl_path(D3 / "run.sh"), "--simplify",
                        P3.wsl_path(src_ply), P3.wsl_path(dst_ply), str(int(faces))],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    line = next((x for x in r.stdout.replace("\x00", "").splitlines() if x.startswith("D3SIMPLE ")), None)
    if r.returncode or not line or not Path(dst_ply).exists():
        raise RuntimeError("simplify: " + (r.stdout + r.stderr)[-300:])
    return int(line.split()[1])
