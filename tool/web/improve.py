"""«Models → Improve»: a draft made closer to its pictures before release (the work itself: tool/model_improve.py).

The step's panel reads status(); «Improve» and «Draw the sides (ChatGPT)» run as queued tasks (gpu=False: the CPU and
Blender's CPU bake, Codex in the cloud - they still wait their turn so two heavy jobs never share the laptop); the pins
editor reads align() (the picture, the model drawn from the fitted camera) and saves pins(); pictures and Codex
candidates are switched per view. The draft's own GLB is replaced in place (Check / Release see it as it is), the
generator's file kept in work_dir/improve/<category>/<name>/before.glb for «Undo».

A released character (export/character/<name>, «category» export:character in the list) is improved the same way:
its <name>.glb changed in place, kept once as <name>_backup/<name>.before_improve.glb («Вернуть как было»), its state
in work_dir/improve/_export/character/<name>; its skeleton is then built again on the new model (the panel says so)."""
import json
import shutil
import time
from pathlib import Path

import model_improve as MI
import sf3d_tool as T
from models import drafts_root
from tasks import Task

VIEW_KEY = {"front": "web.imp_front", "back": "web.imp_back", "left": "web.imp_left", "right": "web.imp_right", "top": "web.imp_top",
            "head_front": "web.imp_head_front", "head_left": "web.imp_head_left", "head_right": "web.imp_head_right",
            "head_back": "web.imp_head_back"}


EXPORT = "export:"   # a released character's «category» in the list: export:character (its own state, its own GLB)
EXPORT_CATS = ("character",)


def _draft(cat: str, stem: str):
    """(cfg, the model's folder, the category model_improve takes): a draft (web_drafts/export/<category>/<name>) or
    a released character (export/character/<name>: «Improve» edits its <name>.glb; its state in
    work_dir/improve/_export/<category>/<name>, apart from a draft of the same name)"""
    cfg = T.load_config()
    c = cat
    if cat.startswith(EXPORT):
        c = cat[len(EXPORT):]
        if c not in EXPORT_CATS:
            raise FileNotFoundError(f"no model {cat}/{stem}")
        d = Path(cfg["export_dir"]) / c / stem
        cfg = {**cfg, "improve_root": str(Path(cfg["work_dir"]) / "improve" / "_export")}
    else:
        d = drafts_root(cfg) / cat / stem
    if not (d / f"{stem}.glb").exists():
        raise FileNotFoundError(f"no draft {cat}/{stem}")
    return cfg, d, c


def _released(cat: str) -> bool:
    return cat.startswith(EXPORT)


def _rigs(d: Path, stem: str) -> list:
    """the character's skeletons built on its model (by the markup, by the auto-rigger)"""
    return [x for x in (d / f"{stem}_landmarks_rigged.glb", d / f"{stem}_rigged.glb") if x.exists()]


def _backup(d: Path, stem: str) -> Path:
    """the released model as it was before «Improve» first changed it (beside it, as «Перевесить пальцы» keeps its)"""
    return d / f"{stem}_backup" / f"{stem}.before_improve.glb"


def _keep_original(cat: str, cfg, d: Path, c: str, stem: str):
    """A released character's model kept once before «Improve» changes it; one with its own skin (a Tripo-rigged
    source: its skeleton rebuilt from the markup anyway) is worked on as a plain mesh (landmarks.clean_glb)."""
    if not _released(cat):
        return
    glb = d / f"{stem}.glb"
    bak = _backup(d, stem)
    if not bak.exists():
        bak.parent.mkdir(exist_ok=True)
        shutil.copy2(glb, bak)
    base = MI.improve_dir(cfg, c, stem) / "before.glb"
    if not base.exists():
        import landmarks as LM
        if LM.has_skin(glb):
            shutil.copy2(LM.clean_glb(glb), base)


def characters() -> list:
    """The released characters «Improve» can take: export/character/<name>/<name>.glb, not one whose model is its only
    skeleton (a model loaded rigged, nothing built on it: «Improve» would take the skeleton away)."""
    import landmarks as LM
    from models import _scan
    cfg = T.load_config()
    out = []
    for m in _scan(Path(cfg["export_dir"]), False, EXPORT_CATS):
        d, stem = Path(m["dir"]), m["stem"]
        rigs = _rigs(d, stem)
        if not rigs and LM.has_skin(Path(m["glb"])):
            continue
        out.append({**m, "category": EXPORT + m["category"], "engine": m["engine"] if m["stats"] else "",
                    "rigged": rigs[0].as_posix() if rigs else None, "released": True})
    return sorted(out, key=lambda x: x["stem"].lower())


def _released_state(cfg, d: Path, stem: str) -> dict:
    """A released character's side of the panel: the kept original, its skeleton older than the model now (built on
    the model before the cut: to be built again), what a rebuild keeps or loses (the face's edits, the shape, the
    clips holding the old body, the pieces worn)."""
    glb = d / f"{stem}.glb"
    bak = _backup(d, stem)
    rigs = _rigs(d, stem)
    rig = rigs[0] if rigs else None
    changed = bak.exists() and not _same(bak, glb)
    clips = [x.name for x in (d / f"{stem}_fbx.glb", d / f"{stem}_anim.glb") if x.exists()]
    worn = sum(1 for k in ("armor", "clothes", "weapons") if (d / k).is_dir() for x in (d / k).glob("*.glb") if not x.name.endswith(".src.glb"))
    return {"dir": d.as_posix(), "glb": glb.as_posix(), "backup": bak.as_posix() if bak.exists() else None, "changed": changed,
            "rigged": rig.as_posix() if rig else None, "rig_kind": ("landmark" if rig and rig.name.endswith("_landmarks_rigged.glb") else "auto") if rig else None,
            "rig_old": bool(rig and changed and rig.stat().st_mtime < glb.stat().st_mtime),
            "markup": (d / f"{stem}_landmarks.json").exists(), "face_edits": bool(rig and (d / f"{stem}_face_edits.json").exists()),
            "clips": clips, "worn": worn}


def _same(a: Path, b: Path) -> bool:
    if a.stat().st_size != b.stat().st_size:
        return False
    import filecmp
    return filecmp.cmp(a, b, shallow=False)


def original(cat: str, stem: str) -> dict:
    """«Вернуть как было»: a released character's model as it was before «Improve» (the kept copy) back in place, the
    state's bases dropped (the next step starts from it); the copy goes (the model is that copy now)."""
    cfg, d, c = _draft(cat, stem)
    if not _released(cat):
        return {"ok": False, **status(cat, stem)}
    bak = _backup(d, stem)
    if not bak.exists():
        return {"ok": False, **status(cat, stem)}
    shutil.copy2(bak, d / f"{stem}.glb")
    imp = MI.improve_dir(cfg, c, stem)
    for n in ("before.glb", "before_uncut.glb"):
        (imp / n).unlink(missing_ok=True)
    info_p = d / f"{stem}.json"
    if info_p.exists():
        info = json.loads(info_p.read_text(encoding="utf-8"))
        if info.pop("improved", None) is not None:
            info_p.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    st = MI.load_state(imp)
    (st.get("fingers") or {}).pop("applied", None)
    MI.save_state(imp, st)
    bak.unlink()
    try:
        bak.parent.rmdir()   # (only when nothing else is kept there)
    except OSError:
        pass
    return {"ok": True, **status(cat, stem)}


def status(cat: str, stem: str) -> dict:
    cfg, d, c = _draft(cat, stem)
    s = MI.status(c, stem, cfg, d)
    if _released(cat):
        s["released"] = _released_state(cfg, d, stem)
    try:   # «Детализация формы (Direct3D-V3)»: optional (WSL + direct3d-install.ps1)
        import direct3d_engine as D3E
        s["d3"] = D3E.ready(cfg)
    except Exception as e:   # noqa: BLE001
        s["d3"] = {"ok": False, "why": f"{type(e).__name__}: {e}"}
    info_p = d / f"{stem}.json"
    s["detail"] = (json.loads(info_p.read_text(encoding="utf-8")).get("detail") if info_p.exists() else None)
    s["detail_undo"] = (MI.improve_dir(cfg, c, stem) / "before_detail.glb").exists()
    s["detail_draft"] = not _released(cat)
    try:   # «Текстурировать готовую модель» (trellis2.c): optional; its last variants and which one was kept
        import retexture as RT
        s["rt"] = RT.ready(cfg)
        rec = _rt_work(cfg, c, stem) / "retexture.json"
        s["retexture"] = json.loads(rec.read_text(encoding="utf-8")) if rec.exists() else None
    except Exception as e:   # noqa: BLE001
        s["rt"] = {"ok": False, "why": f"{type(e).__name__}: {e}"}
    return s


def _logger(task, lines):
    names = {"A": "web.imp_log_project", "D": "web.imp_log_relief", "C/D": "web.imp_log_blender", "brush": "web.imp_log_brush",
             "matte": "web.imp_log_matte",
             "A (for the render)": "web.imp_log_project", "fingers": "web.imp_log_fingers", "fingers fill": "web.imp_log_fingers_fill"}

    def say(msg):
        from i18n import t as _t
        key = names.get(msg)
        if msg.startswith("fit "):
            txt = _t("web.imp_log_fit", _t(VIEW_KEY.get(msg[4:], msg[4:])))
        elif msg.startswith("Codex "):
            txt = _t("web.imp_log_codex", _t(VIEW_KEY.get(msg[6:], msg[6:])))
        else:
            txt = _t(key) if key else msg
        lines.append(f"{time.strftime('%H:%M:%S')}  {txt}")
        task.set_lines(lines)
    return say


def run_task(p: dict) -> Task:
    cat, stem = p.get("category") or "", p.get("stem") or ""
    opts = {k: p.get(k) for k in ("project", "mirror", "sharp", "delight", "sym", "relief", "face", "seam", "level", "unshade", "uv", "matte") if k in p}

    def run(task):
        cfg, d, c = _draft(cat, stem)
        _keep_original(cat, cfg, d, c, stem)
        lines = []
        say = _logger(task, lines)
        r = MI.run(c, stem, cfg, d, opts, log=say)
        from i18n import t as _t
        lines.append(_t("web.imp_done", r["seconds"]["total"]))
        task.set_lines(lines)
        return {"category": cat, "stem": stem, "improved": r}
    return Task("improve", f"{stem}", run, gpu=False, meta={"category": cat, "stem": stem})


def detail_gen(c: str, stem: str, cfg, d: Path, log: list, live: list, emit):
    """Direct3D-V3 «shape detail» of a draft (generator; direct3d_engine.py): the model Improve starts from
    (before.glb, kept now if it is not yet) and its front picture -> a dense mesh with fine relief, recorded in the
    draft's JSON as info["detail"] - the relief step (D) then bakes it into the draft's own normal map."""
    import direct3d_engine as D3E
    import trimesh
    from i18n import t as _t
    info_p = d / f"{stem}.json"
    info = json.loads(info_p.read_text(encoding="utf-8")) if info_p.exists() else {}
    imp = MI.improve_dir(cfg, c, stem)
    base = imp / "before.glb"
    if not base.exists():
        shutil.copy2(d / f"{stem}.glb", base)
    front = (MI.pictures(MI.load_state(imp), info).get("front") or {}).get("path")
    if not front or not Path(front).exists():
        raise RuntimeError(_t("web.d3_need_front"))
    M = MI.load(base)   # (the textured mesh only: Godot's collision proxies have no unwrap)
    coarse = imp / "d3_coarse.ply"
    trimesh.Trimesh(M["V"], M["F"], process=False).export(coarse)
    dense = imp / "d3_dense.ply"
    res = yield from D3E.detail(coarse, Path(front), dense, log, live, emit, label=stem, lo_faces=len(M["F"]))
    info = json.loads(info_p.read_text(encoding="utf-8")) if info_p.exists() else {}
    info["detail"] = {"engine": "direct3d-v3 1024 int8", "raw": str(dense), "lo": str(dense.with_name(dense.stem + "_lo.ply")),
                      "lo_faces": len(M["F"]), "shape": str(coarse), "picture": str(front),
                      "when": time.strftime("%Y-%m-%d %H:%M"), **{k: res.get(k) for k in
                      ("faces", "seconds", "torch_peak_gb", "card_peak_mb", "tokens")}}
    info_p.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    return res


def detail_build(c: str, stem: str, cfg, d: Path, say) -> dict:
    """The draft's shape replaced by Direct3D-V3's, at the draft's own face budget: the dense mesh simplified and
    unwrapped (blender_draft_unwrap.py), the draft's colour / metal / roughness baked across (tex_transfer.py), the
    dense mesh's relief baked into the normal map of ITS OWN simplified copy (blender_improve.py D: the two surfaces
    are one, so no ray lands on another part - baking it onto the generator's mesh left bright smears where the shapes
    differ, 2026-12-08), then the app's post-processing again (scale, pivot, collision; no second palette pass).
    The draft before it: work_dir/improve/<category>/<name>/before_detail.glb («Вернуть форму»); Improve goes on from
    the detailed model (before.glb = it)."""
    import subprocess
    import sys

    import trimesh

    import sf3d_ui as UI
    t0 = time.time()
    imp = MI.improve_dir(cfg, c, stem)
    glb = d / f"{stem}.glb"
    info_p = d / f"{stem}.json"
    info = json.loads(info_p.read_text(encoding="utf-8"))
    det = info["detail"]
    base = imp / "before.glb"
    keep = imp / "before_detail.glb"
    if not keep.exists():
        shutil.copy2(base if base.exists() else glb, keep)
    src = keep   # (the colour and the budget come from the draft as it was before any detail)
    import direct3d_engine as D3E
    faces = len(MI.load(src)["F"])
    lo = Path(det.get("lo") or imp / "d3_dense_lo.ply")
    if not lo.exists() or det.get("lo_faces") != faces:   # (made with the run; again when the budget differs)
        say("detail: simplify")
        D3E.simplify(Path(det["raw"]), lo, faces)
    dense_glb = imp / "d3_dense_lo.glb"
    trimesh.load(str(lo), process=False).export(dense_glb)
    say("detail: unwrap")
    low = imp / "d3_low.glb"
    r = subprocess.run([cfg["blender_exe"], "-b", "-noaudio", "-t", "6", "--python-exit-code", "1", "-P",
                        str(Path(MI.ROOT) / "blender_draft_unwrap.py"), "--", str(dense_glb), str(low), f"faces={faces}"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=MI.NO_WINDOW)
    if r.returncode or not low.exists():
        raise RuntimeError("blender_draft_unwrap: " + (r.stdout + r.stderr)[-400:])
    say("detail: colour")
    painted = imp / "d3_painted.glb"
    r = subprocess.run([sys.executable, str(Path(MI.ROOT) / "tex_transfer.py"), str(low), str(src), str(painted),
                        "--align", "none", "--cage", "0.01", "--ray", "0.03"],   # (one place already: short rays)
                       capture_output=True, text=True, encoding="utf-8", errors="replace", creationflags=MI.NO_WINDOW)
    if r.returncode or not painted.exists():
        raise RuntimeError("tex_transfer: " + (r.stdout + r.stderr)[-400:])
    say("D")
    MI.prepare_high(Path(det["raw"]), Path(det["shape"]), painted, imp / "high.ply")
    relief = imp / "d3_relief.glb"
    MI.blender(cfg, [painted, relief, "bake=" + str(imp / "high.ply")])
    # the app's post-processing as the generator did it (its pp_params.json), the palette not again
    from models import source_work
    rec_p = (source_work(info.get("source")) or Path()) / "pp_params.json"
    if rec_p.exists():
        rec = json.loads(rec_p.read_text(encoding="utf-8"))
        pp = {**rec["pp"], "color_refs": [], "color_strength": 0.0}
        stats = UI.pp_call(relief, glb, cfg["categories"][rec["category"]], pp)
    else:
        shutil.copy2(relief, glb)
        stats = {"faces": len(MI.load(glb)["F"])}
    shutil.copy2(glb, base)   # (Improve's next run starts from the detailed model)
    try:
        T.render_previews(glb, imp, d / f"{stem}_icon.png", cfg)
    except Exception:  # noqa: BLE001
        pass
    info = json.loads(info_p.read_text(encoding="utf-8"))
    info["detail"] = {**info.get("detail", {}), "applied": time.strftime("%Y-%m-%d %H:%M"), "faces_after": stats.get("faces"),
                      "build_seconds": round(time.time() - t0, 1)}
    if stats.get("faces"):
        info["faces"] = stats["faces"]
    info_p.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"seconds": {"total": round(time.time() - t0, 1)}, "faces": stats.get("faces")}


def detail_undo(cat: str, stem: str) -> dict:
    """«Вернуть форму»: the draft as it was before the detail (and Improve's base with it)"""
    cfg, d, c = _draft(cat, stem)
    imp = MI.improve_dir(cfg, c, stem)
    keep = imp / "before_detail.glb"
    if not keep.exists():
        return {"ok": False, **status(cat, stem)}
    shutil.copy2(keep, d / f"{stem}.glb")
    shutil.copy2(keep, imp / "before.glb")
    keep.unlink()
    info_p = d / f"{stem}.json"
    if info_p.exists():
        info = json.loads(info_p.read_text(encoding="utf-8"))
        (info.get("detail") or {}).pop("applied", None)
        info_p.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        T.render_previews(d / f"{stem}.glb", imp, d / f"{stem}_icon.png", cfg)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, **status(cat, stem)}


def detail_task(p: dict) -> Task:
    """«Детализация формы (Direct3D-V3)» on a draft (not a rigged model): the dense mesh, then detail_build - the
    draft's shape replaced at its own face budget, its colour carried, the relief in the normal map («Вернуть форму»)"""
    cat, stem = p.get("category") or "", p.get("stem") or ""

    def run(task):
        from i18n import t as _t
        if _released(cat):   # (a rigged model: its shape is not changed - D3V3 is for a draft before rigging)
            raise RuntimeError(_t("web.d3_draft_only"))
        cfg, d, c = _draft(cat, stem)
        lines, live = [], [""]

        def emit():
            task.set_lines(lines + ([live[0]] if live[0] else []))

        info_p = d / f"{stem}.json"
        det = (json.loads(info_p.read_text(encoding="utf-8")).get("detail") or {}) if info_p.exists() else {}
        if p.get("reuse") and det.get("raw") and Path(det["raw"]).exists():   # (the dense mesh made before: only the build)
            res = det
        else:
            gen = detail_gen(c, stem, cfg, d, lines, live, emit)
            try:
                res = yield_from(gen)
            finally:
                gen.close()
        say = _logger(task, lines)
        r = detail_build(c, stem, cfg, d, say)
        lines.append(_t("web.d3_applied", r["seconds"]["total"]))
        task.set_lines(lines)
        return {"category": cat, "stem": stem, "detail": res, "improved": r}
    return Task("improve", f"{stem} · Direct3D-V3", run, gpu=True, meta={"category": cat, "stem": stem})


def _rt_work(cfg, c: str, stem: str) -> Path:
    return MI.improve_dir(cfg, c, stem) / "retexture"


def _rt_targets(cfg, d: Path, c: str, stem: str) -> list:
    """the files the kept colour goes into: the model, the base Improve starts from, its rigged copies and clips
    (retexture.keep() skips any with another unwrap)"""
    names = [f"{stem}.glb", f"{stem}_landmarks_rigged.glb", f"{stem}_rigged.glb", f"{stem}_anim.glb", f"{stem}_fbx.glb"]
    return [str(d / n) for n in names if (d / n).exists()] + \
        [str(p) for p in [MI.improve_dir(cfg, c, stem) / "before.glb"] if p.exists()]


def retexture_task(p: dict) -> Task:
    """«Текстурировать готовую модель» (retexture.py): the variants made aside; the model stays as it is until one is kept"""
    cat, stem = p.get("category") or "", p.get("stem") or ""

    def run(task):
        import retexture as RT
        from i18n import t as _t
        cfg, d, c = _draft(cat, stem)
        info_p = d / f"{stem}.json"
        info = json.loads(info_p.read_text(encoding="utf-8")) if info_p.exists() else {}
        st_ = MI.load_state(MI.improve_dir(cfg, c, stem))   # (its own picture, else the projection's front one)
        front = st_.get("rt_picture") or (MI.pictures(st_, info).get("front") or {}).get("path")
        if not front or not Path(front).exists():
            raise RuntimeError(_t("web.d3_need_front"))
        lines, live = [], [""]

        def emit():
            task.set_lines(lines + ([live[0]] if live[0] else []))

        src = _rig_or_model(d, stem)
        gen = RT.candidates(src, Path(front), _rt_work(cfg, c, stem), lines, live, emit, do_a=bool(p.get("a", True)))
        try:
            res = yield_from(gen)
        finally:
            gen.close()
        return {"category": cat, "stem": stem, "retexture": res}
    return Task("improve", f"{stem} · trellis2.c", run, gpu=True, meta={"category": cat, "stem": stem})


def _rig_or_model(d: Path, stem: str) -> Path:
    """what the variants are made on: the rigged copy when there is one (so its skin is what gets checked), else the model"""
    for n in (f"{stem}_landmarks_rigged.glb", f"{stem}_rigged.glb", f"{stem}.glb"):
        if (d / n).exists():
            return d / n
    raise FileNotFoundError(stem)


def retexture_keep(cat: str, stem: str, choice: str) -> dict:
    import retexture as RT
    cfg, d, c = _draft(cat, stem)
    r = RT.keep(_rt_work(cfg, c, stem), choice, _rt_targets(cfg, d, c, stem))
    try:
        T.render_previews(d / f"{stem}.glb", MI.improve_dir(cfg, c, stem), d / f"{stem}_icon.png", cfg)
    except Exception:  # noqa: BLE001  (an icon is not worth failing it)
        pass
    return {**r, **status(cat, stem)}


def retexture_restore(cat: str, stem: str) -> dict:
    import retexture as RT
    cfg, d, c = _draft(cat, stem)
    return {**RT.restore(_rt_work(cfg, c, stem)), **status(cat, stem)}


def yield_from(gen):
    """drives a generator that reports through its own emit(); -> its return value"""
    while True:
        try:
            next(gen)
        except StopIteration as e:
            return e.value


def brush3d_get(cat: str, stem: str) -> dict:
    """the strokes painted on the model (3D)"""
    cfg, _, c = _draft(cat, stem)
    st = MI.load_state(MI.improve_dir(cfg, c, stem))
    return {"strokes": st.get("brush3d") or []}


def brush3d_set(cat: str, stem: str, strokes: list) -> dict:
    cfg, _, c = _draft(cat, stem)
    MI.set_brush3d(c, stem, cfg, strokes)
    return status(cat, stem)


def brush3d_drop_head(cat: str, stem: str) -> dict:
    """the strokes on the head put aside (an AI's close-up of the head painting it instead)"""
    cfg, _, c = _draft(cat, stem)
    MI.drop_head_strokes(c, stem, cfg)
    return status(cat, stem)


SKINS = ("skin_head", "skin_ears", "skin_torso", "skin_arms", "skin_legs")


def skin_export(cat: str, stem: str, view: str) -> dict:
    """a skin for an AI to paint: the picture with its holes magenta, the holes' mask, the relief (paths)"""
    cfg, d, c = _draft(cat, stem)
    return MI.skin_export(c, stem, cfg, d, view) if view in SKINS else {"ok": False}


def skin_ai(cat: str, stem: str, view: str, path) -> dict:
    """an AI's painted skin taken in its holes (path), or dropped (None) -> the skin's editor data again"""
    cfg, d, c = _draft(cat, stem)
    if view not in SKINS:
        return {"ok": False}
    if path and not (MI.improve_dir(cfg, c, stem) / f"{view}_holes.png").exists():
        MI.skin_export(c, stem, cfg, d, view)
    r = MI.skin_ai_accept(c, stem, cfg, view, path)
    a = MI.align(c, stem, cfg, d, view)
    a["accepted"] = r
    return a


def skin_ai_task(p: dict) -> Task:
    """the skin's holes painted by ChatGPT (Codex) - a task, not on the GPU"""
    cat, stem, view = p.get("category") or "", p.get("stem") or "", p.get("view") or ""
    provider = "openrouter" if p.get("provider") == "openrouter" else "codex"

    def run(task):
        cfg, d, c = _draft(cat, stem)
        lines = []
        say = _logger(task, lines)
        r = MI.skin_ai_codex(c, stem, cfg, d, view, log=say, provider=provider)
        return {"category": cat, "stem": stem, "view": view, "skin_ai": r}
    return Task("improve_skin_ai", f"{'OpenRouter' if provider == 'openrouter' else 'ChatGPT'} · {stem} · {view}", run, gpu=False,
                meta={"category": cat, "stem": stem, "view": view})


def codex_task(p: dict) -> Task:
    cat, stem = p.get("category") or "", p.get("stem") or ""
    views = [v for v in (p.get("views") or []) if v in MI.VIEWS]
    provider = "openrouter" if p.get("provider") == "openrouter" else "codex"
    colour = "model" if p.get("color") == "model" else "concept"   # (the head: the concept's colours unless asked)

    def run(task):
        cfg, d, c = _draft(cat, stem)
        lines = []
        say = _logger(task, lines)
        sides = [v for v in views if v not in MI.HEAD_VIEWS]
        heads = [v for v in views if v in MI.HEAD_VIEWS]   # (the head close up: its own render, prompt and cut)
        r = MI.codex_sides(c, stem, cfg, d, sides, log=say, provider=provider) if sides else {}
        if heads:
            r.update(MI.codex_head(c, stem, cfg, d, heads, log=say, provider=provider, colour=colour))
        return {"category": cat, "stem": stem, "codex": r}
    return Task("improve_codex", f"{'OpenRouter' if provider == 'openrouter' else 'ChatGPT'} · {stem}", run, gpu=False,
                meta={"category": cat, "stem": stem})


def closeup_task(p: dict) -> Task:
    """a close-up framed in the brush on the model, repainted by an AI (model_improve.codex_closeup)"""
    cat, stem = p.get("category") or "", p.get("stem") or ""
    provider = "openrouter" if p.get("provider") == "openrouter" else "codex"
    spec = {"dir": p["dir"], "c": p["c"], "size": float(p["size"]), "task": p.get("task") or "light", "text": p.get("text") or "",
            "color": "concept" if p.get("color") == "concept" else "model"}

    def run(task):
        cfg, d, c = _draft(cat, stem)
        lines = []
        say = _logger(task, lines)
        r = MI.codex_closeup(c, stem, cfg, d, spec, log=say, provider=provider)
        return {"category": cat, "stem": stem, "codex": r}
    return Task("improve_codex", f"{'OpenRouter' if provider == 'openrouter' else 'ChatGPT'} · {stem}", run, gpu=False,
                meta={"category": cat, "stem": stem})


def align(cat: str, stem: str, view: str) -> dict:
    cfg, d, c = _draft(cat, stem)
    return MI.align(c, stem, cfg, d, view)


def pins(cat: str, stem: str, view: str, pin_list: list, marks=None, brush=None) -> dict:
    """the view's free pins, (when given) its landmarks' picture points {name: [x, y]} and a skin's brush strokes"""
    cfg, _, c = _draft(cat, stem)
    MI.set_pins(c, stem, cfg, view, pin_list)
    if marks is not None:
        MI.set_marks(c, stem, cfg, view, marks)
    if brush is not None:
        MI.set_brush(c, stem, cfg, view, brush)
    return status(cat, stem)


def mark3d(cat: str, stem: str, view: str, name: str, x: float, y: float, mirror: bool) -> dict:
    """a landmark's model point moved in one view -> that view's editor data again"""
    cfg, d, c = _draft(cat, stem)
    return MI.set_mark3d(c, stem, cfg, d, view, name, float(x), float(y), bool(mirror))


def picture(cat: str, stem: str, view: str, path) -> dict:
    cfg, _, c = _draft(cat, stem)
    MI.set_picture(c, stem, cfg, view, path)
    return status(cat, stem)


def codex_accept(cat: str, stem: str, view: str, accept: bool) -> dict:
    cfg, _, c = _draft(cat, stem)
    MI.codex_accept(c, stem, cfg, view, accept)
    return status(cat, stem)


def ai_frames(cat: str, stem: str) -> dict:
    """the ready frames for «AI on this view» by the body's parts (model_improve.ai_frames)"""
    cfg, d, c = _draft(cat, stem)
    return {"frames": MI.ai_frames(c, stem, cfg, d)}


def codex_colour(cat: str, stem: str, view: str, colour: str) -> dict:
    """an AI close-up's colour: as the AI gave it, or on the model's broad colour (model_improve.codex_colour)"""
    cfg, _, c = _draft(cat, stem)
    MI.codex_colour(c, stem, cfg, view, colour)
    return status(cat, stem)


def fingers_save(cat: str, stem: str, fingers: dict) -> dict:
    """the gaps between the fingers marked on the model (FingerCut) and their options"""
    cfg, _, c = _draft(cat, stem)
    MI.save_fingers(c, stem, cfg, fingers)
    return status(cat, stem)


def fingers_task(p: dict) -> Task:
    """the fingers cut apart by the marks (model_improve.cut_fingers): Blender's cut, the walls painted"""
    cat, stem = p.get("category") or "", p.get("stem") or ""

    def run(task):
        cfg, d, c = _draft(cat, stem)
        _keep_original(cat, cfg, d, c, stem)
        lines = []
        say = _logger(task, lines)
        r = MI.cut_fingers(c, stem, cfg, d, log=say)
        from i18n import t as _t
        lines.append(_t("web.imp_fg_done", r["cuts"], r["seconds"]))
        task.set_lines(lines)
        return {"category": cat, "stem": stem, "fingers": r}
    return Task("improve_fingers", f"{stem}", run, gpu=False, meta={"category": cat, "stem": stem})


def fingers_restore(cat: str, stem: str) -> dict:
    cfg, d, c = _draft(cat, stem)
    _keep_original(cat, cfg, d, c, stem)
    ok = MI.restore_fingers(c, stem, cfg, d)
    return {"ok": ok, **status(cat, stem)}


def holes(cat: str, stem: str) -> dict:
    """«Заделать дыры»: small holes in the model closed by their own edge (glb_fix.fill_holes: no vertex added, the
    texture's colour round each, the edges of loose flakes left) - in the model's GLB and in the bases «Improve» works
    from (before.glb, before_uncut.glb: a later run keeps them closed). A released character is kept first (its
    «Вернуть как было»), a draft's own file once as before_holes.glb; a skeleton built on it is then built again
    (the panel says so)."""
    import glb_fix
    cfg, d, c = _draft(cat, stem)
    _keep_original(cat, cfg, d, c, stem)
    glb = d / f"{stem}.glb"
    idir = MI.improve_dir(cfg, c, stem)
    if not _released(cat) and not (idir / "before_holes.glb").exists():
        idir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(glb, idir / "before_holes.glb")
    n = tris = wound = 0
    fl0 = {}
    for f in [glb] + [p for p in (idir / "before.glb", idir / "before_uncut.glb") if p.exists()]:
        tmp = f.with_name(f.stem + ".mending.tmp")
        fl = {}   # (the loose scraps lying on the hair taken out too: glb_fix.fill_holes «flakes»)
        h, k = glb_fix.fill_holes(f, tmp, max_edges=80, max_extent=0.05, flakes=fl)   # (a tear in Tripo's hair: up to 64 edges)
        if (h or fl.get("faces")) and tmp.exists():
            tmp.replace(f)
        tmp.unlink(missing_ok=True)
        # the faces turned inside out (the floor seen through a whole surface) put back, their normals with them, and
        # their patchwork colour painted over from the faces round them (one textured piece: the faces' numbers match)
        turned = []
        w = glb_fix.fix_winding(f, faces=turned)
        if w:
            glb_fix.fix_normals(f, mode="off", angle=90)
            if len(turned) == 1:
                try:
                    if MI.recolor_faces(f, tmp, turned[0]) and tmp.exists():
                        tmp.replace(f)
                except Exception:  # noqa: BLE001 - the faces stay turned back with their own colour
                    pass
                tmp.unlink(missing_ok=True)
        if f == glb:
            n, tris, fl0, wound = h, k, fl, w
    if (n or fl0.get("faces") or wound) and not _released(cat) and (d / f"{stem}_icon.png").exists():
        try:
            T.render_previews(glb, idir, d / f"{stem}_icon.png", cfg)
        except Exception:  # noqa: BLE001 - the icon is not the point
            pass
    return {"ok": True, "holes": n, "tris": tris, "flakes": fl0.get("pieces", 0), "turned": wound, **status(cat, stem)}


def undo(cat: str, stem: str) -> dict:
    cfg, d, c = _draft(cat, stem)
    _keep_original(cat, cfg, d, c, stem)
    ok = MI.undo(c, stem, cfg, d)
    return {"ok": ok, **status(cat, stem)}
