"""«Character» in the web UI: the current character's overview, its skeleton (UniRig / by landmarks, seams, body
parts, the pose and the fist, the bones and weights), weight repair and the Godot fitting room - all through the
app's own functions (sf3d_ui, landmarks, landmarks_ui, creatures, rwt_pipeline).

The three.js editors (landmark_editor.html, skeleton_view.html) are served as pages of their own with the shell's
look (adapters/forge.*); they write their markup into «the parent page's hidden field», which the shell keeps."""
import json
from datetime import datetime
from pathlib import Path

import sf3d_tool as T
import sf3d_ui as UI
import landmarks as LM
import landmarks_ui as LMU
import creatures as CR
import rescale_character as RS
from i18n import t as _t

from pages import inject


def _when(p: Path) -> str:
    return datetime.fromtimestamp(p.stat().st_mtime).strftime("%d.%m.%Y %H:%M")


def overview(value: str) -> dict | None:
    """What the character has, for the overview's cards: its files, the skeleton (which, bones, face), the clips, the
    pieces worn, the model the tools take."""
    f = UI._char_files(value)
    if not f:
        return None
    d: Path = f["dir"]
    rig = None
    for key in ("landmark", "auto"):
        p = f.get(key)
        if p:
            s = LM.rig_summary(p)
            rig = {"kind": key, "file": p.name, "when": _when(p), "bones": s.get("bones", 0), "mouth": s.get("mouth"),
                   "retopo": bool(s.get("retopo")), "eyes": bool(s.get("eyes")), "fingers": s.get("fingers"),
                   "face_edits": p.with_name(LM._stem(p) + "_face_edits.json").exists()}
            break
    speech, worn = UI._char_counts(f)
    clips = {}
    for suffix, key in (("_anim.glb", "procedural"), ("_fbx.glb", "mixamo")):
        p = d / f"{f['name']}{suffix}"
        if p.exists():
            n = None
            try:
                meta = json.loads(p.with_name(p.name + ".json").read_text(encoding="utf-8"))
                n = len(meta) if isinstance(meta, list) else len(meta.get("clips") or meta) if isinstance(meta, dict) else None
            except (OSError, ValueError):
                pass
            clips[key] = {"file": p.name, "when": _when(p), "count": n}
    hair = [x.name for x in (d / "clothes").glob("*.glb") if x.stem.split("_")[0] in ("hair", "beard", "brows", "lashes")
            and not x.name.endswith(".src.glb")] if (d / "clothes").is_dir() else []
    files = sorted((x for x in d.iterdir() if x.is_file()), key=lambda x: x.name)
    tall = height_of(d)
    return {"height": tall, "unit_factor": unit_factor(tall), "id": value, "name": f["name"], "dir": d.as_posix(),
            "source": f["source"].as_posix() if f["source"] else None,
            "rigged": f["rigged"].as_posix() if f["rigged"] else None,
            "parts": f["parts"].as_posix() if f["parts"] else None,
            "rig": rig, "speech": speech, "worn": worn, "clips": clips, "hair": sorted(hair),
            "wardrobe": (Path(T.load_config()["work_dir"]) / "wardrobe").is_dir(),
            "files": [{"name": x.name, "when": _when(x), "kb": round(x.stat().st_size / 1024)} for x in files]}


def height_of(folder) -> float | None:
    """The model's height in metres as its file says (rescale_character's measure), None when it cannot be read."""
    try:
        ref = RS.model_of(Path(folder))
        return round(RS.height(ref), 4) if ref else None
    except (OSError, ValueError, KeyError):
        return None


def unit_factor(h: float | None) -> float | None:
    """A character's or a creature's height that cannot be in metres (above 4 m, below 0.1 m: a model made in
    centimetres or millimetres read as metres) -> the factor that brings it to a figure's height (0.3-3 m), else
    None: a giant of 6 or 20 m is a giant, not centimetres."""
    if h is None or h <= 0 or 0.1 <= h <= 4:
        return None
    for f in ((0.01, 0.001) if h > 4 else (100, 1000)):
        if 0.3 <= h * f <= 3:
            return f
    return None


def add(path: str) -> dict:
    src = Path(path)
    if UI.WF.is_piece_file(src):
        return {"ok": False, "log": _t("ui.char_add_piece", src.name)}
    value = UI._add_model(str(src))
    out = {"ok": bool(value), "id": value, "log": value or ""}
    if value:   # (a model in centimetres is not rescaled unasked: the page says so, Overview's «Height» does it)
        f = UI._char_files(value)
        h = height_of(f["dir"]) if f else None
        out.update(height=h, unit_factor=unit_factor(h))
    return out


def rescale(value: str, to_height: float | None = None, active=(), factor: float | None = None) -> dict:
    """The whole character (model, skeleton, clips, pieces, masks, markup) made to_height metres tall - or scaled by
    factor (0.01: a model made in centimetres) - (rescale_character), the folder copied first to
    <work_dir>/backup_rescale/. Not while a task works on it. A creature too (its passport is scaled with it)."""
    f = UI._char_files(value)
    if not f:
        return {"ok": False, "log": _t("web.char_none")}
    if any((getattr(t, "meta", None) or {}).get("char") == value for t in active):
        return {"ok": False, "log": _t("web.ov_h_busy")}
    try:
        factor = float(factor) if factor else None
        to_height = None if factor else float(to_height)
    except (TypeError, ValueError):
        return {"ok": False, "log": _t("web.ov_h_bad")}
    if (factor and not 0.005 <= factor <= 200) or (to_height is not None and not 0.05 <= to_height <= 100):
        return {"ok": False, "log": _t("web.ov_h_bad")}
    lines = []
    try:
        r = RS.rescale(f["dir"], factor=factor, to_height=to_height, backup_root=Path(T.load_config()["work_dir"]) / "backup_rescale",
                       log=lines.append)
    except (OSError, ValueError) as e:
        return {"ok": False, "log": _t("web.ov_h_failed", str(e))}
    return {"ok": True, "was": r["was"], "now": r["now"], "backup": r["backup"],
            "log": _t("web.ov_h_done", f"{r['was']:.2f}", f"{r['now']:.2f}", r["files"], r["backup"] or "-")}


def delete(value: str, active=()) -> dict:
    """The character with every trace, into the Recycle Bin (web/remove.py; the page asks through /api/models/remove)."""
    import remove as RM
    r = RM.remove([{"id": value, "draft": False}], active)
    return {"ok": r["ok"], "log": _t("web.char_deleted", value) if r["ok"] else r["log"] or _t("web.char_not_deleted", value)}


# ------------------------------------------------------------------ generator jobs of the app's handlers, as tasks
def gen_job(gen_fn, *args):
    """A task's function from a handler generator yielding (log text, model path or None, ...)."""
    def run(task):
        last = None
        gen = gen_fn(*args)
        try:
            for out in gen:
                text, model = out[0], (out[1] if len(out) > 1 else None)
                task.set_lines(str(text or "").split("\n"))
                if model:
                    last = model
                    task.result = {"model": str(model)}
        finally:
            gen.close()
        return {"model": str(last) if last else None}
    return run


def naming_label(key: str) -> str:
    return next((k for k, v in UI.RIG_NAMINGS.items() if v == key), next(iter(UI.RIG_NAMINGS)))


def rig_task(value, naming="mixamo", tries=3):
    return gen_job(UI.rig_run, None, value, naming_label(naming), int(tries))


def seams_task(value):
    return gen_job(UI.seam_run, None, value)


def split_task(value):
    return gen_job(UI.split_run, None, value)


# ------------------------------------------------------------------ skeleton by landmarks
def options() -> dict:
    cfg = T.load_config()
    opt = LMU._options(cfg)
    return {"naming": opt.get("naming", "mixamo"), "weld": opt.get("weld", True),
            "mouth": opt.get("mouth") if opt.get("mouth") in ("plate", "cut", "none") else "cut",
            "eyes": opt.get("eyes", True), "eye_colour": opt.get("eye_colour", True),
            "face_topo": bool(opt.get("face_topo", False)), "face_smooth": opt.get("face_smooth", 2), "kit": opt.get("kit", ""),
            "kits": [{"value": v, "label": lab} for lab, v in LMU._kit_choices(cfg, opt.get("kit", ""))]}


def save_options(o: dict) -> dict:
    cfg = T.load_config()
    keep = {k: o[k] for k in ("naming", "weld", "mouth", "eyes", "eye_colour", "face_topo", "face_smooth", "kit") if k in o}
    new = {**LMU._options(cfg), **keep}
    (Path(cfg["work_dir"]) / LMU.OPTIONS_FILE).write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
    return options()


def source(value: str) -> Path | None:
    return LM.source_path(None, value, T.load_config()["export_dir"])


def landmarks_page(value: str, mode: str = "markup", markup: str = "") -> str:
    """markup: the markup editor on the character's source (the unsaved markup kept by the shell, else the saved
    one); pose: the same after a build, on the fresh skeleton; view: the pose check of any skeleton (the fist)."""
    cfg = T.load_config()
    if mode == "view":
        rigged = (UI._char_files(value) or {}).get("rigged")
        if not rigged or not LM.is_rig(rigged):
            raise ValueError(_t("lm.rig_pose_needs_a_skeleton"))
        page = LM.editor_page(rigged, LM.rig_state(rigged), rigged, mode="view", target=LM.TARGET_ID + "_pose")
    else:
        src = source(value)
        if not src or not src.exists():
            raise ValueError(_t("lm.first_choose_a_model_in_block_1"))
        final, saved = LM.output_paths(src, cfg["export_dir"])
        if mode == "pose" and final.exists() and saved.exists():
            page = LM.editor_page(src, json.loads(saved.read_text(encoding="utf-8")), final, mode="pose")
        else:
            page = LM.editor_page(src, LM.initial_state(src, cfg["export_dir"], markup), final,
                                  eyes=LM.editor_eyes(cfg, (options().get("kit") or "").strip()))
    return inject(page)


def landmark_build_task(value: str, markup: str, o: dict):
    def run(task):
        cfg = T.load_config()
        src = source(value)
        if not src or not src.exists():
            raise ValueError(_t("lm.choose_a_model_first"))
        marks = LM.parse(markup)
        bad = LM.markup_mismatch(src, marks)   # the editor was open on another model
        if bad:
            raise ValueError(bad)
        lines, res = [], None
        for step in LM.build(src, marks, o.get("naming") or "mixamo", cfg, bool(o.get("weld", True)), o.get("mouth") or "cut",
                             bool(o.get("eyes", True)), (o.get("kit") or "").strip(), bool(o.get("face_topo")),
                             int(o.get("face_smooth", 2)), bool(o.get("eye_colour", True))):
            if isinstance(step, dict):
                res = {"model": str(step["glb"]), "landmarks": str(step["landmarks"]), "shots": [str(x) for x in step.get("images") or []]}
                task.result = res
            else:
                lines.append(str(step))
                task.set_lines(lines)
        return res
    return run


def keep_fist(value: str, markup: str) -> bool:
    src = source(value)
    return bool(src and src.exists() and LM.keep_fist(src, T.load_config()["export_dir"], markup))


def keep_rig_fist(value: str, markup: str) -> str:
    rigged = (UI._char_files(value) or {}).get("rigged")
    if rigged and LM.keep_rig_fist(Path(rigged), markup):
        return _t("lm.rig_pose_fist_kept", LM.rig_meta(Path(rigged)).name)
    return ""


def fist_sources() -> dict:
    """The pictures and videos of a hand to take the fist from (hand_pose.SOURCE_DIR, the same folder as FreeMoCap's
    videos)."""
    import hand_pose as HP
    return {"files": HP.sources(), "folder": str(HP.SOURCE_DIR)}


def fist_capture_task(value: str, files: list, knuckles: bool = True):
    """«Fist from a video»: MediaPipe Hands on the pictures / videos of one held pose (several sides pooled) ->
    the character's fistPose (the remembered fist the editor's «Fist» and the fitting room's grip use); the fist it
    had is kept one step back."""
    def run(task):
        import hand_pose as HP
        rigged = (UI._char_files(value) or {}).get("rigged")
        if not rigged or not LM.is_rig(rigged):
            raise ValueError(_t("lm.rig_pose_needs_a_skeleton"))
        work = Path(T.load_config()["work_dir"]) / "hand_pose" / Path(rigged).stem
        work.mkdir(parents=True, exist_ok=True)
        task.set_lines([_t("web.fistcap_running", len(files))])
        cap = HP.capture(files, work / "capture.json", "R", work / "overlay")
        pose = HP.fist_from_capture(rigged, cap, "LR", 1.0 if knuckles else 0.0)
        pose.pop("_thumb_miss", None)
        meta = HP.write_fist(rigged, pose)
        ang = cap.get("angles", {})
        log = _t("web.fistcap_done", cap.get("frames", 0), cap.get("frames_found", 0), meta.name)
        task.set_lines([log, "  ".join(f"{k}: {'/'.join(str(round(a)) for a in v)}" for k, v in ang.items())])
        return {"markup": str(meta), "angles": ang, "log": log,
                "overlays": sorted(str(p) for p in (work / "overlay").glob("*.png"))}
    return run


def fist_undo(value: str) -> bool:
    import hand_pose as HP
    rigged = (UI._char_files(value) or {}).get("rigged")
    return bool(rigged and HP.undo_fist(rigged))


def finger_weights_task(value: str):
    """«Перевесить пальцы»: a built skeleton's finger skin by phalanx (finger_weights.py), the markup's skeleton or the
    auto-rigger's, in place; the model as it was kept first in <name>_backup/ (the newest copy is what «Вернуть
    прежние веса» puts back)."""
    def run(task):
        import shutil
        import finger_weights as FW
        rigged = (UI._char_files(value) or {}).get("rigged")
        if not rigged or not LM.is_rig(rigged):
            raise ValueError(_t("lm.rig_pose_needs_a_skeleton"))
        rigged = Path(rigged)
        tmp = rigged.with_name(rigged.stem + ".fingers.tmp")
        try:
            rep = FW.reweight(rigged, tmp)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        if not rep:
            tmp.unlink(missing_ok=True)
            raise ValueError(_t("lm.finger_weights_none"))
        bak = rigged.parent / f"{LM._stem(rigged)}_backup"
        bak.mkdir(exist_ok=True)
        keep = bak / f"{rigged.stem}.fingers_{datetime.now():%Y%m%d_%H%M%S}.glb"
        shutil.copy2(rigged, keep)
        tmp.replace(rigged)
        sides = [k for k in rep if k in ("L", "R")]
        lines = [_t("lm.finger_weights_done", len(sides), rep.get("vertices", 0)), _t("lm.finger_weights_kept", keep.name)]
        for sd in sides:
            lines.append(sd + ": " + ", ".join(f"{f} {v['vertices']}" for f, v in rep[sd].items()))
        task.set_lines(lines)
        return {"log": "\n".join(lines), "model": rigged.as_posix(), "backup": keep.as_posix()}
    return run


def finger_weights_undo(value: str) -> dict:
    """The newest copy «Перевесить пальцы» kept, put back (and taken out of the backup folder)."""
    import shutil
    rigged = (UI._char_files(value) or {}).get("rigged")
    if not rigged:
        return {"ok": False, "log": _t("lm.rig_pose_needs_a_skeleton")}
    rigged = Path(rigged)
    bak = rigged.parent / f"{LM._stem(rigged)}_backup"
    kept = sorted(bak.glob(f"{rigged.stem}.fingers_*.glb")) if bak.is_dir() else []
    if not kept:
        return {"ok": False, "log": _t("lm.finger_weights_no_backup")}
    shutil.copy2(kept[-1], rigged)
    kept[-1].unlink()
    return {"ok": True, "log": _t("lm.finger_weights_undone", kept[-1].name), "model": rigged.as_posix()}


def bones_page(value: str) -> str:
    rigged = (UI._char_files(value) or {}).get("rigged")
    if not rigged or not LM.is_rig(rigged):
        raise ValueError(_t("lm.rig_pose_needs_a_skeleton"))
    return inject(CR.viewer_page(Path(rigged), title=LM._stem(Path(rigged))))


# ------------------------------------------------------------------ weights, the fitting room
def weights_task(value: str, mesh="", group="", strength=1.0, size=1.0):
    from rwt_strings import TEXT as S

    def run(task):
        rigged = (UI._char_files(value) or {}).get("rigged")
        if not rigged:
            raise ValueError(S["missing"])
        from rwt_pipeline import run as rwt
        lines, res = [S["start"]], None
        task.set_lines(lines)
        for step, info in rwt(str(rigged), T.load_config(), mesh or "", group or "", float(strength), float(size)):
            if step == "done":
                out = Path(info["glb"]).parent
                lines.append(S["done"])
                res = {"model": (out / "model.glb").as_posix(), "files": [(out / n).as_posix() for n in ("model.glb", "review.blend", "report.json")]}
                task.result = res
            else:
                lines.append(S[{"extract": "extract", "solve": "apply", "apply": "apply"}[step]])
            task.set_lines(lines)
        return res
    return run


def wardrobe_task(value: str):
    def run(task):
        rigged = (UI._char_files(value) or {}).get("rigged")
        if not rigged:
            raise ValueError(_t("lm.rig_pose_needs_a_skeleton"))
        log = LM.wear(T.load_config(), json.dumps({"id": 0, "action": "wardrobe", "rigged": Path(rigged).as_posix()}))
        task.set_lines(str(log or "").splitlines())
        return {"log": log}
    return run


# ------------------------------------------------------------------ «Equipment → Workshop»: a finished piece, a whole set
def wear_ids() -> tuple:
    """The armour mode's hidden field and button (its request), and the field its markup state goes to (unused)."""
    return LM.WEAR_ID + "_tab", LM.WEAR_GO + "_tab", LM.TARGET_ID + "_wear"


def wear_page(value: str) -> str:
    """«Броня»: the markup editor's armour mode on the current character - a finished GLB piece placed and put on."""
    rigged = (UI._char_files(value) or {}).get("rigged")
    if not rigged or not LM.is_rig(rigged):
        raise ValueError(_t("lm.wear_needs_landmarks"))
    ids = wear_ids()
    return inject(LM.editor_page(Path(rigged), LM.rig_state(Path(rigged)), Path(rigged), mode="wear", wear_ids=ids[:2], target=ids[2]))


def wear_task(text: str):
    def run(task):
        log = LM.wear(T.load_config(), text)
        task.set_lines(str(log or "").splitlines())
        return {"log": log}
    return run


def outfit_scan(model: str) -> dict:
    import outfit as OF
    out = UI.outfit_scan(model)
    note, pics, names, set_name, dds = out[0], out[1], out[2], out[3], out[4:]
    segs = [{"name": n, "slot": d.get("value"), "title": d.get("label", n)} for n, d in zip(names or [], dds) if isinstance(d, dict)]
    return {"log": note, "pics": [{"path": str(p[0]), "caption": str(p[1])} for p in pics or []], "segs": segs,
            "set_name": set_name, "slots": list(OF.SLOTS)}


def outfit_task(value: str, model: str, set_name: str, names: list, slots: list):
    def run(task):
        parts = (UI._char_files(value) or {}).get("parts")
        if not parts:
            raise ValueError(_t("ui.choose_the_body_to_dress_a_parts_glb"))
        res = None
        gen = UI.outfit_run(model, str(parts), set_name, names, *slots)
        try:
            for out in gen:
                if isinstance(out, tuple) and len(out) == 3 and isinstance(out[0], str):
                    task.set_lines(out[0].split("\n"))
                    res = {"model": out[1] if isinstance(out[1], str) else None,
                           "pics": [{"path": str(p[0]), "caption": str(p[1])} for p in out[2] or []]}
                    task.result = res
        finally:
            gen.close()
        return res
    return run
