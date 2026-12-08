"""«Текстурировать готовую модель»: new colour for a model the app already has (static or rigged), from its front
picture, as a CHOICE - the model is not changed until the person keeps one of:
  before  the model as it is;
  A       TRELLIS.2 (trellis-cli) paints a copy from the picture, tool/tex_transfer.py bakes its colour / roughness /
          metal into the model's own unwrap, then the app's palette match (sf3d_tool.color_match_fn);
  B       trellis2.c `trellis2-texture-mesh` (Wimacs/trellis2.c v0.1.0, MIT, built from source; TRELLIS.2-4B texturing
          weights, MIT; DINOv3 ViT-L/16, Meta's DINOv3 License) paints THE MODEL'S OWN SHAPE at 512 from the picture
          (--image-prepared: our cut-out, never its RMBG-2.0 - non-commercial); its own unwrap is never kept: its maps
          are baked into the model's unwrap by tex_transfer.py (B'), then the palette match.
tex_transfer swaps only the GLB's pictures: geometry, unwrap, skeleton, skin weights, morphs and clips stay byte for
byte. Measured (work/direct3d_v3/NOTES.md, 2026-12-05): B' + palette won on the knight and fixed the goblin's white
head that A carried over from the TRELLIS copy; A + palette kept the shield's planks better - hence the choice.
Renders: front / side / back of each (blender_improve.py render, EEVEE under Blender's courtyard light).
Settings (tool/config.json or SF3D_<KEY> in the environment): t2c_exe, t2c_model, t2c_dino (trellis2c-install.ps1
writes them); missing -> ready() says why, the button is greyed out."""
import json
import os
import shutil
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

import sf3d_tool as T
from i18n import t as _t

ROOT = Path(__file__).resolve().parent
KEYS = ("t2c_exe", "t2c_model", "t2c_dino")
VRAM_MB = 4000          # trellis2-texture-mesh 512: the whole card 4.7-5.1 GB with ~2 GB of desktop (2026-12-05)
VIEWS = "front,left,back"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BELOW_NORMAL = 0x00004000


def opt(cfg, k):
    return os.environ.get("SF3D_" + k.upper()) or cfg.get(k) or ""


def ready(cfg) -> dict:
    try:
        exe, model, dino = (Path(opt(cfg, k)) if opt(cfg, k) else None for k in KEYS)
        if not exe or not exe.exists():
            return {"ok": False, "why": _t("web.rt_why_install")}
        need = [model / "model.json", model / "ckpts" / "shape_enc_next_dc_f16c32_fp16.safetensors",
                model / "ckpts" / "slat_flow_imgshape2tex_dit_1_3B_512_bf16.safetensors",
                model / "ckpts" / "tex_dec_next_dc_f16c32_fp16.safetensors", dino / "model.safetensors"] if model and dino else []
        miss = [p.name for p in need if not p.exists()] if need else ["t2c_model / t2c_dino"]
        if miss:
            return {"ok": False, "why": _t("web.rt_why_weights", ", ".join(miss[:3]))}
        return {"ok": True, "why": ""}
    except Exception as e:   # noqa: BLE001
        return {"ok": False, "why": f"{type(e).__name__}: {e}"}


def plain_mesh(src: Path, dst: Path) -> Path:
    """the model's textured mesh as a plain GLB for trellis2.c (no skin, no collision proxies, no clips: its shape only)"""
    import trimesh

    import model_improve as MI
    M = MI.load(src)
    trimesh.Trimesh(M["V"], M["F"], process=False).export(dst)
    return dst


def palette(glb: Path, picture: Path, out: Path) -> dict:
    """the app's palette match (strength 1, as TRELLIS_COLOR_MATCH) on the GLB's base-colour picture, nothing else"""
    import trimesh

    import tex_transfer as TT
    fn, info = T.color_match_fn([trimesh.load(str(glb), force="mesh")], [str(picture)])
    J, views = TT.read_glb(glb)
    if fn is not None:
        for mat in J.get("materials", []):
            ref = (mat.get("pbrMetallicRoughness") or {}).get("baseColorTexture")
            _, tex = TT.image_of(J, views, ref)
            if tex is not None:
                TT.put_image(J, views, mat, "baseColorTexture", fn(tex, 1.0), "PNG")
    TT.write_glb(out, J, views)
    return info


def transfer(target: Path, donor: Path, out: Path, close=False) -> str:
    """the donor's maps into the target's unwrap (tex_transfer.py); close: the donor IS the target's shape (trellis2.c
    keeps it, only scaled into a unit box: the boxes + ICP fit puts it back) - short rays, a thin plate's other side
    out of their reach"""
    r = subprocess.run([sys.executable, str(ROOT / "tex_transfer.py"), str(target), str(donor), str(out),
                        *(["--cage", "0.01", "--ray", "0.03"] if close else [])],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    if r.returncode or not out.exists():
        raise RuntimeError("tex_transfer: " + (r.stdout + r.stderr)[-400:])
    return next((x for x in r.stdout.splitlines() if x.startswith(("fit:", "draft:"))), "")


def _t2c(cfg, plain: Path, picture: Path, out: Path, live, emit):
    """trellis2-texture-mesh 512 (generator) -> (exit code, tail)"""
    import sf3d_ui as UI
    env = dict(os.environ, PATH=str(cfg.get("trellis_cuda_bin") or UI.TRELLIS_CUDA_BIN) + os.pathsep + os.environ.get("PATH", ""))
    cmd = [opt(cfg, "t2c_exe"), "--model", opt(cfg, "t2c_model"), "--dino", opt(cfg, "t2c_dino"), "--input", str(plain),
           "--image", str(picture), "--image-prepared", "--resolution", "512", "--output", str(out)]
    tail = deque(maxlen=20)
    proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                            errors="replace", creationflags=NO_WINDOW | BELOW_NORMAL)
    try:
        for line in proc.stdout:
            s = line.strip()
            if "perf_stage name=" in s:
                live[0] = _t("web.rt_stage", s.split("perf_stage name=")[1].split()[0])
                yield emit()
            elif s and "MB/s" not in s:
                tail.append(s)
        return proc.wait(), tail
    finally:
        if proc.poll() is None:
            proc.kill()


def candidates(src: Path, picture: Path, work: Path, log: list, live: list, emit, do_a=True):
    """Generator: the variants in work/ (the source untouched) -> {"before", "A", "B", "renders", "seconds", ...}"""
    import model_improve as MI
    import pixal3d_engine as P3
    import sf3d_ui as UI
    from direct3d_engine import cut_picture
    cfg = T.load_config()
    r = ready(cfg)
    if not r["ok"]:
        raise RuntimeError(_t("web.engine_missing", r["why"]))
    work.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    pic = cut_picture(picture, work / "picture.png")
    plain = plain_mesh(src, work / "plain.glb")
    out = {"source": str(src), "picture": str(pic), "variants": {}, "renders": {}}
    UI.unload_model()
    lane = None
    try:
        log.append(_t("web.rt_lane"))
        yield emit()
        lane = yield from P3.lane_take(log, live, emit)
        if not (yield from UI.vram_gate(VRAM_MB, log, emit, src.stem)):
            raise RuntimeError(_t("ui.not_enough_free_video_memory"))
        # B: trellis2.c on the model's own shape -> its maps into the model's unwrap -> palette
        log.append(_t("web.rt_b"))
        yield emit()
        t = time.time()
        donor = work / "b_donor.glb"
        donor.unlink(missing_ok=True)
        code, tail = yield from _t2c(cfg, plain, pic, donor, live, emit)
        live[0] = ""
        if code or not donor.exists():
            log += [_t("web.rt_failed", "trellis2.c", code)] + [f"  {x}" for x in list(tail)[-6:]]
            yield emit()
            raise RuntimeError(_t("web.rt_failed", "trellis2.c", code))
        b2 = work / "b_baked.glb"
        transfer(src, donor, b2, close=True)
        out["variants"]["B"] = {"glb": str(work / "B.glb"), "palette": palette(b2, pic, work / "B.glb"),
                                "seconds": round(time.time() - t, 1)}
        log.append(_t("web.rt_done_one", "B", out["variants"]["B"]["seconds"]))
        yield emit()
        # A: a TRELLIS.2 copy from the picture -> its maps into the model's unwrap -> palette
        exe = Path(cfg.get("trellis_exe") or UI.TRELLIS_EXE)
        models = Path(cfg.get("trellis_models") or UI.TRELLIS_MODELS)
        if do_a and exe.exists() and all((models / f"{w}.gguf").exists() for w in UI.TRELLIS_WEIGHTS):
            log.append(_t("web.rt_a"))
            yield emit()
            t = time.time()
            copy = work / "a_copy.glb"
            copy.unlink(missing_ok=True)
            env = dict(os.environ, PATH=str(cfg.get("trellis_cuda_bin") or UI.TRELLIS_CUDA_BIN) + os.pathsep + os.environ.get("PATH", ""))
            code, tail = yield from P3._trellis_paint([str(exe), str(pic), str(copy), "--models", str(models), "--res", "512",
                                                      "--faces", "50000", "--seed", "42", "--webp", "off", "--require-gpu"],
                                                     env, work, log, live, emit)
            live[0] = ""
            (work / "a_copy.ply").unlink(missing_ok=True)
            if code or not copy.exists():
                log.append(_t("web.rt_failed", "TRELLIS.2", code))
            else:
                a1 = work / "a_baked.glb"
                transfer(src, copy, a1)
                out["variants"]["A"] = {"glb": str(work / "A.glb"), "palette": palette(a1, pic, work / "A.glb"),
                                        "seconds": round(time.time() - t, 1)}
                log.append(_t("web.rt_done_one", "A", out["variants"]["A"]["seconds"]))
            yield emit()
        # the renders: as it is and each variant from the front, the side and the back
        log.append(_t("web.rt_renders"))
        yield emit()
        shutil.copy2(src, work / "before.glb")
        for k, g in [("before", work / "before.glb")] + [(k, Path(v["glb"])) for k, v in out["variants"].items()]:
            MI.blender(cfg, [g, work / f"view_{k}", f"render={VIEWS}", "w=480", "h=640"])
            out["renders"][k] = {v: str(work / f"view_{k}_{v}.png") for v in VIEWS.split(",")}
    finally:
        P3.lane_give(lane)
    out["seconds"] = round(time.time() - t0, 1)
    out["when"] = time.strftime("%Y-%m-%d %H:%M")
    (work / "retexture.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    log.append(_t("web.rt_ready", out["seconds"]))
    yield emit()
    return out


def keep(work: Path, choice: str, targets: list) -> dict:
    """The chosen variant's pictures into the model's files (each file's own geometry / skin / clips kept: the pictures
    are swapped by tex_transfer's GLB helpers, the files share the unwrap). Each file's previous self kept once beside
    the variants (work/kept/<name>) for «Вернуть цвет»."""
    import tex_transfer as TT
    rec = json.loads((work / "retexture.json").read_text(encoding="utf-8"))
    if choice == "before":
        return {"ok": True, "changed": []}
    src = Path(rec["variants"][choice]["glb"])
    J0, v0 = TT.read_glb(src)
    pics = {}
    for mat in J0.get("materials", []):
        pbr = mat.get("pbrMetallicRoughness") or {}
        pics[mat.get("name")] = {k: TT.image_of(J0, v0, pbr.get(k))[1] for k in ("baseColorTexture", "metallicRoughnessTexture")}
    kept = work / "kept"
    kept.mkdir(exist_ok=True)
    changed, skipped = [], []
    uv0 = _uv_key(src)
    for tgt in map(Path, targets):
        if not tgt.exists():
            continue
        if _uv_key(tgt) != uv0:   # (another unwrap - the model before its landmark rig cut the mouth and the eyelids:
            if not (kept / tgt.name).exists():   #  the pictures would land wrong; the chosen colour baked into it instead)
                shutil.copy2(tgt, kept / tgt.name)
            try:
                transfer_same(tgt, src, tgt)
                changed.append(str(tgt))
            except RuntimeError:
                skipped.append(str(tgt))
            continue
        if not (kept / tgt.name).exists():
            shutil.copy2(tgt, kept / tgt.name)
        J, views = TT.read_glb(tgt)
        for i, mat in enumerate(J.get("materials", [])):
            p = pics.get(mat.get("name")) or (list(pics.values())[i] if i < len(pics) else None)
            for slot, im in (p or {}).items():
                if im is not None:
                    TT.put_image(J, views, mat, slot, im.convert("RGB"), "PNG")
        TT.write_glb(tgt, J, views)
        changed.append(str(tgt))
    rec["kept"] = {"choice": choice, "files": changed, "skipped": skipped, "when": time.strftime("%Y-%m-%d %H:%M")}
    (work / "retexture.json").write_text(json.dumps(rec, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "changed": changed, "skipped": skipped}


def transfer_same(target: Path, donor: Path, out: Path) -> str:
    """the donor's maps into a file of the SAME shape and place but another unwrap: no fitting, short rays"""
    r = subprocess.run([sys.executable, str(ROOT / "tex_transfer.py"), str(target), str(donor), str(out),
                        "--align", "none", "--cage", "0.01", "--ray", "0.03"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    if r.returncode:
        raise RuntimeError("tex_transfer: " + (r.stdout + r.stderr)[-400:])
    return next((x for x in r.stdout.splitlines() if x.startswith(("fit:", "draft:"))), "")


def _uv_key(glb: Path):
    """the file's unwrap as a set (rounded UV pairs, sorted): equal for the model and its rigged copies"""
    import numpy as np

    import model_improve as MI
    uv = np.round(MI.load(glb)["UV"], 4)
    uv = uv[np.lexsort(uv.T[::-1])]
    return (len(uv), float(uv.sum().round(2)), hash(uv.tobytes()))


def restore(work: Path) -> dict:
    """«Вернуть цвет»: every file changed by keep() back as it was"""
    rec = json.loads((work / "retexture.json").read_text(encoding="utf-8"))
    back = []
    for f in (rec.get("kept") or {}).get("files", []):
        k = work / "kept" / Path(f).name
        if k.exists():
            shutil.copy2(k, f)
            back.append(f)
    rec.pop("kept", None)
    (work / "retexture.json").write_text(json.dumps(rec, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"ok": True, "restored": back}
