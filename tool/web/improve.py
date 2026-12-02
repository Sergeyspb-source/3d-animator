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
    return s


def _logger(task, lines):
    names = {"A": "web.imp_log_project", "D": "web.imp_log_relief", "C/D": "web.imp_log_blender",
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
    opts = {k: p.get(k) for k in ("project", "mirror", "sharp", "delight", "sym", "relief", "face", "seam", "level", "unshade", "uv") if k in p}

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


def undo(cat: str, stem: str) -> dict:
    cfg, d, c = _draft(cat, stem)
    _keep_original(cat, cfg, d, c, stem)
    ok = MI.undo(c, stem, cfg, d)
    return {"ok": ok, **status(cat, stem)}
