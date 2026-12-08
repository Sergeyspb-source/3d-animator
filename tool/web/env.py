"""«Environment» (surfaces, effects, dungeons, destructibles), «Models → Reference» and «Models → Model materials» in
the web UI: the app's own handlers (they give back a log and a gallery of pictures), called with the labels
their tabs used; long ones as tasks of the shared queue."""
import json
import types
from pathlib import Path

import sf3d_tool as T
import sf3d_ui as UI
import model_import as MI
from i18n import t as _t

# choices by id, their text keys (as the former Gradio tabs' labels)
PROVIDERS = [("codex", "ui.chatgpt_subscription_through_codex"), ("openrouter", "ui.openrouter_with_a_key_nano_banana")]
REF_CATS = [("item", "ui.item_weapon"), ("armor", "ui.armor_piece"), ("prop", "ui.environment_object"), ("building", "ui.building"),
            ("vegetation", "ui.plant_tree_bush_grass"), ("character_t", "web.ref_character_t"), ("character", "ui.character_a_pose"),
            ("creature", "ui.creature_monster")]
FX = [("explosion", "ui.explosion_once"), ("smoke", "ui.smoke_once"), ("fire", "ui.fire_loop"), ("magic", "ui.magic_flash_once"),
      ("spark", "ui.spark_ember_one_frame")]
VIEWS = [("back", "ui.back"), ("left", "ui.left"), ("right", "ui.right")]


def _label(table: dict, value):
    return next(k for k, v in table.items() if v == value)


def options() -> dict:
    cfg = T.load_config()
    import refgen as RF   # noqa: F811
    ready = {"codex": bool(RF.codex_exe()), "openrouter": bool(cfg.get("openrouter_key"))}   # (whether each can work now)
    model = {"openrouter": cfg.get("openrouter_image_model", "google/gemini-2.5-flash-image")}
    return {"spent": RF.spent(model["openrouter"]), "providers": [{"id": i, "key": k, "ok": ready[i], "model": model.get(i)} for i, k in PROVIDERS], "ref_cats": [{"id": i, "key": k} for i, k in REF_CATS],
            "fx": [{"id": i, "key": k} for i, k in FX], "views": [{"id": i, "key": k} for i, k in VIEWS],
            "materials": UI._mat_folders(), "kit_sample": UI._kit_sample(), "assets": list(MI.export_assets()),
            "mat_assets": UI._mat_assets(), "mat_choices": [{"id": k, "label": lab} for lab, k in UI.MAT_CHOICES],
            "has_key": bool(cfg.get("openrouter_key")), "style": dict(zip(("text", "refs"), UI.ref_style_load()))}


def _pics(g) -> list:
    out = []
    for p in g or []:
        if isinstance(p, (list, tuple)):
            out.append({"path": str(p[0]), "caption": str(p[1]) if len(p) > 1 and p[1] is not None else ""})
        elif isinstance(p, str):
            out.append({"path": p, "caption": ""})
    return out


def gallery_job(fn, *args, extra=None):
    """A task's function from a handler giving (log, gallery, ...) once or as a generator."""
    def run(task):
        res = {"pics": []}
        out = fn(*args)
        steps = out if isinstance(out, types.GeneratorType) else [out]
        try:
            for o in steps:
                task.set_lines(str(o[0] or "").split("\n"))
                if len(o) > 1 and isinstance(o[1], (list, tuple)):
                    res["pics"] = _pics(o[1])
                if extra:
                    res.update(extra(o))
                task.result = res
        finally:
            if isinstance(out, types.GeneratorType):
                out.close()
        return res
    return run


# ------------------------------------------------------------------ the jobs
def surface_task(p):
    return gallery_job(UI.surface_run, _label(UI.REF_PROVIDERS, p.get("provider") or "codex"), p.get("desc") or "",
                       p.get("own") or None, float(p.get("tile", 4)), float(p.get("strength", 1)), int(p.get("size", 1024)), p.get("name") or "")


def fx_flip_task(p):
    return gallery_job(UI.fx_flip_run, _label(UI.FX_KINDS, p.get("kind") or "explosion"), p.get("color") or "#ffffff",
                       int(p.get("grid", 8)), int(p.get("size", 128)), int(p.get("seed", 1)), float(p.get("speed", 1)), p.get("name") or "")


def fx_sprite_task(p):
    return gallery_job(UI.fx_sprite_run, _label(UI.REF_PROVIDERS, p.get("provider") or "codex"), p.get("desc") or "", p.get("name") or "")


def fx_scenes_task(_p):
    return gallery_job(UI.fx_build_scenes)


def kit_build_task(p):
    wall = p.get("wall") or "proc"
    return gallery_job(UI.kit_build, float(p.get("cell", 4)), float(p.get("height", 3)), int(p.get("seed", 1)),
                       UI.KIT_PROC if wall == "proc" else wall, p.get("floor"), p.get("wood"))


def kit_scene_task(p):
    return gallery_job(UI.kit_scene, p.get("plan") or UI._kit_sample(), bool(p.get("ceilings", True)))


def destr_task(p):
    # (the model's file itself: an id names one file - web/model_import.py - which «category/name» did not always do)
    src = MI.resolve(p.get("asset") or "")
    return gallery_job(UI.destr_run, str(src) if src else None, None if src else p.get("asset"), int(p.get("chunks", 14)), int(p.get("seed", 1)),
                       bool(p.get("auto", True)), p.get("color") or "#6b4a2e", float(p.get("mass", 20)),
                       float(p.get("health", 20)), float(p.get("burst", 3.5)), p.get("name") or "")


def asset_model(asset: str) -> str | None:
    """The model of «category/name»: the file its post-processing record writes (a draft too), else - not released
    yet: the record's final in export is not there - the record's own source (what «Analyse» groups, the thumbnail
    shows; the 3D view stayed empty on work/hunyuan/item/leather_boot), else the export's."""
    _work, d = UI._mat_params(asset)
    if d and d.get("final"):
        m = UI._mat_model(d)
        if m.exists() and m.suffix.lower() == ".glb":
            return str(m)
    src = MI.resolve(asset)   # (an export id: its own file; «category/name» of a nested piece found too)
    return str(src) if src else UI.preview_pick(None, asset)


# ------------------------------------------------------------------ reference pictures
def ref_task(p):
    """The front variants; with «views» and one variant, the back / left / right views of it right after (beside it)."""
    prov, cat = _label(UI.REF_PROVIDERS, p.get("provider") or "codex"), _label(UI.REF_CATEGORIES, p.get("cat") or "prop")
    want = [_t(k) for i, k in VIEWS if i in (p.get("views") or [])]
    subject = p.get("subject") or None
    if not want or int(p.get("n", 1)) != 1:
        return gallery_job(UI.ref_generate, prov, p.get("obj") or "", cat, int(p.get("n", 1)), p.get("style_text") or "",
                           p.get("style_files") or None, subject)

    def both():
        log, front = "", None
        for o in UI.ref_generate(prov, p.get("obj") or "", cat, 1, p.get("style_text") or "", p.get("style_files") or None,
                                 subject):
            log = o[0]
            front = o[2][0] if len(o) > 2 and o[2] else None
            yield o[0], o[1], {"front": front} if front else {}
        if not front:
            return
        for o in UI.ref_views(prov, front, p.get("obj") or "", cat, p.get("style_text") or "", p.get("style_files") or None, want):
            yield log + "\n" + o[0], o[1], o[2]
    return gallery_job(both, extra=lambda o: {"views": o[2] if len(o) > 2 and isinstance(o[2], dict) else {}})


def ref_own(p) -> dict:
    """The user's own picture taken as the front view as it is: copied into work/refgen/<name>/ (where its views go)."""
    import shutil
    import time
    src = Path(p["path"])
    folder = Path(T.load_config()["work_dir"]) / "refgen" / T.slug((p.get("obj") or "").strip() or src.stem)[:40]
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"front_own_{int(time.time())}{src.suffix.lower() or '.png'}"
    shutil.copy2(src, out)
    return {"ok": True, "front": str(out)}


def ref_delete(path: str) -> dict:
    """A picture made in Reference into the Recycle Bin (only those under work/refgen)."""
    import remove as RM
    p = Path(path).resolve()
    root = (Path(T.load_config()["work_dir"]) / "refgen").resolve()
    if root not in p.parents or not p.is_file():
        return {"ok": False, "log": _t("web.ref_del_not_here")}
    try:
        RM.to_bin([p])
    except OSError as e:
        return {"ok": False, "log": str(e)}
    return {"ok": True, "log": _t("web.ref_deleted", p.name)}


def ref_spent() -> dict:
    """OpenRouter: what the pictures cost here (counted since it began) and the key's own total at OpenRouter."""
    import refgen as RF
    cfg = T.load_config()
    model = cfg.get("openrouter_image_model", "google/gemini-2.5-flash-image")
    out = {"model": model, "here": RF.spent(model), "key": None, "key_error": None}
    if cfg.get("openrouter_key"):
        try:
            out["key"] = RF.key_usage(cfg["openrouter_key"])
        except Exception as e:  # noqa: BLE001
            out["key_error"] = str(e)[:200]
    return out


def ref_views_task(p):
    want = [_t(k) for i, k in VIEWS if i in (p.get("want") or [])]
    return gallery_job(UI.ref_views, _label(UI.REF_PROVIDERS, p.get("provider") or "codex"), p.get("front"), p.get("obj") or "",
                       _label(UI.REF_CATEGORIES, p.get("cat") or "prop"), p.get("style_text") or "", p.get("style_files") or None,
                       want, extra=lambda o: {"views": o[2] if len(o) > 2 and isinstance(o[2], dict) else {}})


def ref_describe(p) -> dict:
    text, note = UI.ref_describe(_label(UI.REF_PROVIDERS, p.get("provider") or "codex"), p.get("files") or None)
    return {"text": text if isinstance(text, str) else None, "log": note}


def ref_style_save(p) -> dict:
    return {"log": UI.ref_style_save(p.get("text") or "", p.get("files") or None)}


def ref_to_generator(cat: str) -> str:
    return UI.REF_TO_GEN.get(cat, "prop")


# ------------------------------------------------------------------ model materials (PBR by colour groups)
def mat_analyze(asset: str) -> dict:
    out = UI.mat_analyze(asset)
    img, note, groups = out[0], out[1], out[2:]
    path = None
    if img is not None:
        from PIL import Image
        import numpy as np
        d = Path(T.load_config()["work_dir"]) / "web_tmp"
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"mat_overlay_{T.slug(asset)}.png"
        (img if hasattr(img, "save") else Image.fromarray(np.asarray(img))).save(path)
    labels = None   # (each texel's group + 1 in the red channel, 0 where no UV: the page tints the model's texture by it)
    if img is not None and UI.MAT_LAST.get("asset") == asset:
        import numpy as np
        from PIL import Image
        lab = np.where(UI.MAT_LAST["mask"], UI.MAT_LAST["labels"] + 1, 0).astype(np.uint8)
        labels = Path(T.load_config()["work_dir"]) / "web_tmp" / f"mat_labels_{T.slug(asset)}.png"
        Image.fromarray(lab, "L").save(labels)
    pal = ["#e6194b", "#3cb44b", "#ffe119", "#0082c8", "#f58230", "#911eb4", "#46f0f0", "#f032e6"]   # (materials.overlay's, in its order)
    gs = [{"value": g.get("value"), "label": g.get("label", ""), "color": pal[i % len(pal)]}
          for i, g in enumerate(x for x in groups if isinstance(x, dict) and x.get("visible"))]
    return {"overlay": path.as_posix() if path else None, "log": note, "groups": gs,
            "labels": labels.as_posix() if labels else None}


def mat_apply_task(asset: str, values: list):
    def run(task):
        status, final, previews = UI.mat_apply(asset, *values)
        task.set_lines(str(status or "").split("\n"))
        return {"model": final, "pics": _pics(previews)}
    return run
