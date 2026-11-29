"""«Models → Improve»: a draft made closer to its pictures before release (the work itself: tool/model_improve.py).

The step's panel reads status(); «Improve» and «Draw the sides (ChatGPT)» run as queued tasks (gpu=False: the CPU and
Blender's CPU bake, Codex in the cloud - they still wait their turn so two heavy jobs never share the laptop); the pins
editor reads align() (the picture, the model drawn from the fitted camera) and saves pins(); pictures and Codex
candidates are switched per view. The draft's own GLB is replaced in place (Check / Release see it as it is), the
generator's file kept in work_dir/improve/<category>/<name>/before.glb for «Undo»."""
import time
from pathlib import Path

import model_improve as MI
import sf3d_tool as T
from models import drafts_root
from tasks import Task

VIEW_KEY = {"front": "web.imp_front", "back": "web.imp_back", "left": "web.imp_left", "right": "web.imp_right", "top": "web.imp_top",
            "head_front": "web.imp_head_front", "head_left": "web.imp_head_left", "head_right": "web.imp_head_right",
            "head_back": "web.imp_head_back"}


def _draft(cat: str, stem: str):
    cfg = T.load_config()
    d = drafts_root(cfg) / cat / stem
    if not (d / f"{stem}.glb").exists():
        raise FileNotFoundError(f"no draft {cat}/{stem}")
    return cfg, d


def status(cat: str, stem: str) -> dict:
    cfg, d = _draft(cat, stem)
    return MI.status(cat, stem, cfg, d)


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
        cfg, d = _draft(cat, stem)
        lines = []
        say = _logger(task, lines)
        r = MI.run(cat, stem, cfg, d, opts, log=say)
        from i18n import t as _t
        lines.append(_t("web.imp_done", r["seconds"]["total"]))
        task.set_lines(lines)
        return {"category": cat, "stem": stem, "improved": r}
    return Task("improve", f"{stem}", run, gpu=False, meta={"category": cat, "stem": stem})


def brush3d_get(cat: str, stem: str) -> dict:
    """the strokes painted on the model (3D)"""
    cfg, _ = _draft(cat, stem)
    st = MI.load_state(MI.improve_dir(cfg, cat, stem))
    return {"strokes": st.get("brush3d") or []}


def brush3d_set(cat: str, stem: str, strokes: list) -> dict:
    cfg, _ = _draft(cat, stem)
    MI.set_brush3d(cat, stem, cfg, strokes)
    return status(cat, stem)


def brush3d_drop_head(cat: str, stem: str) -> dict:
    """the strokes on the head put aside (an AI's close-up of the head painting it instead)"""
    cfg, _ = _draft(cat, stem)
    MI.drop_head_strokes(cat, stem, cfg)
    return status(cat, stem)


SKINS = ("skin_head", "skin_ears", "skin_torso", "skin_arms", "skin_legs")


def skin_export(cat: str, stem: str, view: str) -> dict:
    """a skin for an AI to paint: the picture with its holes magenta, the holes' mask, the relief (paths)"""
    cfg, d = _draft(cat, stem)
    return MI.skin_export(cat, stem, cfg, d, view) if view in SKINS else {"ok": False}


def skin_ai(cat: str, stem: str, view: str, path) -> dict:
    """an AI's painted skin taken in its holes (path), or dropped (None) -> the skin's editor data again"""
    cfg, d = _draft(cat, stem)
    if view not in SKINS:
        return {"ok": False}
    if path and not (MI.improve_dir(cfg, cat, stem) / f"{view}_holes.png").exists():
        MI.skin_export(cat, stem, cfg, d, view)
    r = MI.skin_ai_accept(cat, stem, cfg, view, path)
    a = MI.align(cat, stem, cfg, d, view)
    a["accepted"] = r
    return a


def skin_ai_task(p: dict) -> Task:
    """the skin's holes painted by ChatGPT (Codex) - a task, not on the GPU"""
    cat, stem, view = p.get("category") or "", p.get("stem") or "", p.get("view") or ""
    provider = "openrouter" if p.get("provider") == "openrouter" else "codex"

    def run(task):
        cfg, d = _draft(cat, stem)
        lines = []
        say = _logger(task, lines)
        r = MI.skin_ai_codex(cat, stem, cfg, d, view, log=say, provider=provider)
        return {"category": cat, "stem": stem, "view": view, "skin_ai": r}
    return Task("improve_skin_ai", f"{'OpenRouter' if provider == 'openrouter' else 'ChatGPT'} · {stem} · {view}", run, gpu=False,
                meta={"category": cat, "stem": stem, "view": view})


def codex_task(p: dict) -> Task:
    cat, stem = p.get("category") or "", p.get("stem") or ""
    views = [v for v in (p.get("views") or []) if v in MI.VIEWS]
    provider = "openrouter" if p.get("provider") == "openrouter" else "codex"
    colour = "model" if p.get("color") == "model" else "concept"   # (the head: the concept's colours unless asked)

    def run(task):
        cfg, d = _draft(cat, stem)
        lines = []
        say = _logger(task, lines)
        sides = [v for v in views if v not in MI.HEAD_VIEWS]
        heads = [v for v in views if v in MI.HEAD_VIEWS]   # (the head close up: its own render, prompt and cut)
        r = MI.codex_sides(cat, stem, cfg, d, sides, log=say, provider=provider) if sides else {}
        if heads:
            r.update(MI.codex_head(cat, stem, cfg, d, heads, log=say, provider=provider, colour=colour))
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
        cfg, d = _draft(cat, stem)
        lines = []
        say = _logger(task, lines)
        r = MI.codex_closeup(cat, stem, cfg, d, spec, log=say, provider=provider)
        return {"category": cat, "stem": stem, "codex": r}
    return Task("improve_codex", f"{'OpenRouter' if provider == 'openrouter' else 'ChatGPT'} · {stem}", run, gpu=False,
                meta={"category": cat, "stem": stem})


def align(cat: str, stem: str, view: str) -> dict:
    cfg, d = _draft(cat, stem)
    return MI.align(cat, stem, cfg, d, view)


def pins(cat: str, stem: str, view: str, pin_list: list, marks=None, brush=None) -> dict:
    """the view's free pins, (when given) its landmarks' picture points {name: [x, y]} and a skin's brush strokes"""
    cfg, _ = _draft(cat, stem)
    MI.set_pins(cat, stem, cfg, view, pin_list)
    if marks is not None:
        MI.set_marks(cat, stem, cfg, view, marks)
    if brush is not None:
        MI.set_brush(cat, stem, cfg, view, brush)
    return status(cat, stem)


def mark3d(cat: str, stem: str, view: str, name: str, x: float, y: float, mirror: bool) -> dict:
    """a landmark's model point moved in one view -> that view's editor data again"""
    cfg, d = _draft(cat, stem)
    return MI.set_mark3d(cat, stem, cfg, d, view, name, float(x), float(y), bool(mirror))


def picture(cat: str, stem: str, view: str, path) -> dict:
    cfg, _ = _draft(cat, stem)
    MI.set_picture(cat, stem, cfg, view, path)
    return status(cat, stem)


def codex_accept(cat: str, stem: str, view: str, accept: bool) -> dict:
    cfg, _ = _draft(cat, stem)
    MI.codex_accept(cat, stem, cfg, view, accept)
    return status(cat, stem)


def ai_frames(cat: str, stem: str) -> dict:
    """the ready frames for «AI on this view» by the body's parts (model_improve.ai_frames)"""
    cfg, d = _draft(cat, stem)
    return {"frames": MI.ai_frames(cat, stem, cfg, d)}


def codex_colour(cat: str, stem: str, view: str, colour: str) -> dict:
    """an AI close-up's colour: as the AI gave it, or on the model's broad colour (model_improve.codex_colour)"""
    cfg, _ = _draft(cat, stem)
    MI.codex_colour(cat, stem, cfg, view, colour)
    return status(cat, stem)


def fingers_save(cat: str, stem: str, fingers: dict) -> dict:
    """the gaps between the fingers marked on the model (FingerCut) and their options"""
    cfg, _ = _draft(cat, stem)
    MI.save_fingers(cat, stem, cfg, fingers)
    return status(cat, stem)


def fingers_task(p: dict) -> Task:
    """the fingers cut apart by the marks (model_improve.cut_fingers): Blender's cut, the walls painted"""
    cat, stem = p.get("category") or "", p.get("stem") or ""

    def run(task):
        cfg, d = _draft(cat, stem)
        lines = []
        say = _logger(task, lines)
        r = MI.cut_fingers(cat, stem, cfg, d, log=say)
        from i18n import t as _t
        lines.append(_t("web.imp_fg_done", r["cuts"], r["seconds"]))
        task.set_lines(lines)
        return {"category": cat, "stem": stem, "fingers": r}
    return Task("improve_fingers", f"{stem}", run, gpu=False, meta={"category": cat, "stem": stem})


def fingers_restore(cat: str, stem: str) -> dict:
    cfg, d = _draft(cat, stem)
    ok = MI.restore_fingers(cat, stem, cfg, d)
    return {"ok": ok, **status(cat, stem)}


def undo(cat: str, stem: str) -> dict:
    cfg, d = _draft(cat, stem)
    ok = MI.undo(cat, stem, cfg, d)
    return {"ok": ok, **status(cat, stem)}
