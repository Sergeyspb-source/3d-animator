"""Reference pictures for 3D generation: a style card, prompt assembly and two image providers.

Providers:
  codex       the user's ChatGPT subscription through the official Codex CLI (`codex exec`, its image tool);
              no API key, uses the plan's limits, about 2 minutes per picture,
  openrouter  OpenRouter chat completions with an image-output model (e.g. Google's Nano Banana), by API key.
The style card (work_dir/refgen/style.json) holds a style text and reference pictures; every request is
"style + object + technical requirements for 3D", so pictures of different objects share one look.
"""
import base64
import json
import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path
from i18n import t as _t

CATEGORY_RULES = {
    "item": "a single game item or weapon, fully visible, centred, seen from the front, slightly from above",
    "prop": "a single prop object, fully visible, centred, seen straight from the front at eye level",
    "armor": "a single piece of armour or clothing on its own, not worn by anyone (a helmet, a cuirass, a vest, a "
             "bracer, a boot), fully visible, centred, seen straight from the front, hollow inside where a body goes",
    "building": "a single building, fully visible including the roof and the base, seen from the front, "
                "slightly from above, no surrounding terrain",
    "vegetation": "a single plant standing on its own (a tree, a bush or a tuft of grass), fully visible from the "
                  "roots to the top of the crown, seen from the front at eye level, leaves in clear dense clumps",
    "surface": "a seamless tileable texture of the surface seen exactly from above (orthographic top view), "
               "filling the whole square frame edge to edge, the same density everywhere, no perspective, no "
               "horizon, no single big object, no border, no vignette",
    "character": "a single character standing in a relaxed A-pose (arms slightly away from the body, legs apart), "
                 "full body from head to feet, seen straight from the front, neutral face",
    "character_t": "a single character standing in a T-pose: arms stretched straight out to the sides at shoulder "
                   "height, horizontal, palms facing down, fingers together, legs straight and slightly apart, feet "
                   "flat; full body from head to feet, seen straight from the front as an orthographic view (no "
                   "perspective), neutral face, looking ahead",
    "creature": "a single creature standing on all its legs in a neutral pose, full body, seen from the side "
                "slightly in front, mouth slightly open (20-30 degrees) showing the teeth",
}
TECH = ("Requirements for turning the picture into a 3D model: one object only, nothing else in the picture, "
        "plain light grey background, soft even lighting without strong shadows or reflections, no ground plane, "
        "no text, no watermark, no frame.")
SURFACE_TECH = ("Requirements for a game texture: square picture, soft uniform top lighting with no cast shadows from "
                "one side and no bright highlights, the pattern continues across the left/right and top/bottom "
                "edges so the picture tiles without a seam, no text, no watermark.")
VIEW_RULES = {
    "front": "",
    "back": "Show exactly the same object from behind (rotated 180 degrees), same scale, pose and lighting.",
    "left": "Show exactly the same object from its left side (rotated 90 degrees), same scale, pose and lighting.",
    "right": "Show exactly the same object from its right side (rotated 90 degrees), same scale, pose and lighting.",
}
ORTHO = ("An orthographic view (no perspective, the camera at the middle of the height), the object exactly as tall in "
         "the frame and standing at the same height as in the front view, so the views line up like a model sheet.")


def codex_exe():
    for name in ("codex.cmd", "codex"):
        p = shutil.which(name)
        if p:
            return p
    p = Path(os.environ.get("APPDATA", "")) / "npm" / "codex.cmd"
    return str(p) if p.exists() else None


# ------------------------------------------------------------------ style card
def style_path(work_dir):
    p = Path(work_dir) / "refgen"
    p.mkdir(parents=True, exist_ok=True)
    return p / "style.json"


def load_style(work_dir):
    p = style_path(work_dir)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    return {"text": "", "refs": []}


def save_style(work_dir, text, refs):
    folder = style_path(work_dir).parent / "style_refs"
    folder.mkdir(exist_ok=True)
    kept = []
    for r in refs or []:
        r = Path(r)
        if not r.exists():
            continue
        dst = folder / r.name
        if r.resolve() != dst.resolve():
            shutil.copy2(r, dst)
        kept.append(str(dst))
    data = {"text": text or "", "refs": kept}
    style_path(work_dir).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data


# A side view on its own, from the front picture alone (the style card and the front's framing rules left out: they
# pulled the side views back towards the front, a three-quarter turn). Left / right as in model_improve: the
# character's own left side, it faces the left edge of the picture.
VIEW_SIDE = {"back": "from directly behind (a back view: the camera looks straight at its back, the face is not seen)",
             "left": "from its own left side: a strict side profile at exactly 90 degrees, the character faces the "
                     "left edge of the picture, only its left side is seen, the far arm hidden behind the body",
             "right": "from its own right side: a strict side profile at exactly 90 degrees, the character faces the "
                      "right edge of the picture, only its right side is seen, the far arm hidden behind the body"}
# The pose said again for a view (a side view left alone lowered a T-pose's arms: seen from the side they point at
# the camera and away, and the models «tidied» them down)
VIEW_POSE = {
    "character_t": {
        "back": "It stands in the same T-pose as in the reference: both arms stretched straight out to the sides at "
                "shoulder height, horizontal, legs straight and slightly apart. The arms are NOT lowered.",
        "side": "It stands in the same T-pose as in the reference: both arms stretched straight out sideways at "
                "shoulder height. Seen from the side, the near arm points straight at the camera - a short, strongly "
                "foreshortened arm at shoulder height with the hand towards the viewer - and the far arm points away, "
                "hidden behind the body. The arms are NOT lowered and do NOT hang along the body.",
        "hands": "The hands exactly as in the reference: open and flat, the fingers straight and together, the palms "
                 "facing down, the thumb as there. Do not bend the fingers, do not make a fist, do not turn the wrists.",
        "hands_side": " Seen from the side the near hand is seen end-on: the flat hand pointing at the camera, "
                      "fingertips towards the viewer.",
    },
    "character": {
        "back": "It stands in the same relaxed A-pose as in the reference: the arms slightly away from the body, legs "
                "apart.",
        "side": "It stands in the same relaxed A-pose as in the reference: the arms slightly away from the body, "
                "angled down, legs apart.",
        "hands": "The hands and fingers exactly as in the reference: the same finger positions, no fist, the wrists "
                 "not turned.",
    },
}
VIEW_PROMPT = ("Depict the {what} from the attached reference picture, but seen {side}, in an orthographic projection: "
               "no perspective, the camera at mid-height, not a three-quarter view, not turned towards the viewer. "
               "{pose}"
               "Do not add any lighting - the texture should be unlit, the same flat colours as the reference - and do "
               "not alter the pose, the proportions or the details, nor add any new ones. Do not change the scale: "
               "the figure exactly as big in the frame as in the reference, the top of the head and the soles of the "
               "feet at the same heights, no zooming in or out. One figure only, no turnaround or model sheet, plain "
               "light grey background.{frame}")


def build_prompt(obj, category, style_text, view="front", has_style_refs=False, has_front=False, has_subject=False,
                 frame=None):
    """has_subject: the first attached picture shows the subject (the user's own picture): redrawn by these rules.
    A view other than the front: VIEW_PROMPT alone (the front picture is the reference)."""
    if view != "front":
        what = (f"character ({obj.strip()})" if category in ("character", "character_t", "creature") else f"object ({obj.strip()})") \
            if obj and obj.strip() and not obj.startswith("the object in") else \
            ("character" if category in ("character", "character_t", "creature") else "object")
        size = (f" Keep exactly the aspect ratio and size of the reference picture ({frame[0]}x{frame[1]} pixels), the "
                "figure as tall in the frame and standing at the same height." if frame else "")
        vp = VIEW_POSE.get(category, {})
        pose = " ".join(x for x in (vp.get("back" if view == "back" else "side", ""),
                                    vp.get("hands", "") + (vp.get("hands_side", "") if view != "back" else "")) if x)
        return VIEW_PROMPT.format(what=what, side=VIEW_SIDE[view], frame=size, pose=pose + " " if pose else "")
    parts = []
    if has_subject:
        parts.append("The first attached picture shows the subject: keep its design, colours, materials, proportions "
                     "and details exactly, but draw it anew following the framing and the requirements below"
                     + ("; the other attached pictures are only style references." if has_style_refs else "."))
    if style_text:
        parts.append(f"Art style: {style_text.strip()}")
    if has_style_refs:
        parts.append("Match the art style, materials, colours and level of detail of the attached style "
                     "reference pictures exactly; do not copy their objects.")
    parts.append(f"Subject: {obj.strip()}.")
    parts.append("Framing: " + CATEGORY_RULES.get(category, CATEGORY_RULES["prop"]) + ".")
    if view != "front":
        parts.append(VIEW_RULES[view] + " " + ORTHO + (" The first attached picture is the front view of this object."
                                                         if has_front else ""))
        parts.append("Draw this one view only: a single figure, never two figures, no turnaround or model sheet with "
                     "several views side by side."
                     + (f" Keep exactly the aspect ratio and size of the front picture ({frame[0]}x{frame[1]} pixels, "
                        f"{'portrait' if frame[1] > frame[0] else 'landscape' if frame[0] > frame[1] else 'square'}), "
                        "the figure as tall in the frame as there." if frame else ""))
    parts.append(SURFACE_TECH if category == "surface" else TECH)
    return "\n".join(parts)


# ------------------------------------------------------------------ providers
def _codex_run(prompt, images, out_dir, timeout=900):
    exe = codex_exe()
    if not exe:
        raise RuntimeError(_t("ref.codex_cli_not_found_install_it_and"))
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    last = out_dir / f"_codex_{int(time.time() * 1000)}.txt"
    cmd = [exe, "exec", "--skip-git-repo-check", "--ephemeral", "--sandbox", "workspace-write", "-C", str(out_dir),
           "-o", str(last)]
    for im in images:
        cmd += ["--image", str(im)]
    cmd.append("-")  # the prompt comes on stdin: --image would swallow it otherwise
    r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    text = last.read_text(encoding="utf-8", errors="replace").strip() if last.exists() else ""
    last.unlink(missing_ok=True)
    if r.returncode != 0 and not text:
        tail = (r.stderr or r.stdout)[-400:]
        if "login" in tail.lower() or "auth" in tail.lower():
            raise RuntimeError(_t("ref.codex_is_not_signed_in_run_codex") + tail)
        raise RuntimeError(_t("ref.codex_ended_with_an_error") + tail)
    return text


def codex_image(prompt, images, out_png, timeout=900):
    out_png = Path(out_png)
    full = (f"Generate ONE image with your image generation tool and save it as the PNG file \"{out_png}\". "
            "Do not write or run any other code and do not change any other files. "
            "When done, reply with the full path of the saved file only.\n\n" + prompt)
    _codex_run(full, images, out_png.parent, timeout)
    if not out_png.exists() or out_png.stat().st_size < 1000:
        raise RuntimeError(_t("ref.codex_did_not_save_a_picture_the"))
    return out_png


def codex_describe(images, timeout=600, out_dir=None):
    prompt = ("Describe the visual art style of the attached pictures so that an image generator can reproduce it "
              "for completely different objects. Cover: rendering style (painted, stylised 3D, realistic), "
              "palette and saturation, materials and how they are worn, proportions and shape language, "
              "level of detail, lighting. Do not describe what the objects are. Answer with one paragraph in "
              "English, at most 90 words, no lists, no preface. Do not create or change any files.")
    return _codex_run(prompt, images, out_dir or Path(os.environ.get("TEMP", ".")) / "sf3d_refgen", timeout)


OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


RATIOS = ("1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9")


def nearest_ratio(w, h) -> str:
    """The image models' aspect ratio nearest to w:h (OpenRouter image_config.aspect_ratio)."""
    import math
    return min(RATIOS, key=lambda r: abs(math.log((int(r.split(":")[0]) / int(r.split(":")[1])) / (w / h))))


def _figure_box(im, tol=24):
    """The figure's box (x0, y0, x1, y1) in a picture on a plain background: the pixels differing from the corners'
    colour by more than tol; None when there is no figure."""
    import numpy as np
    a = np.asarray(im.convert("RGB"), dtype=np.int16)
    h, w = a.shape[:2]
    corners = np.array([a[2, 2], a[2, w - 3], a[h - 3, 2], a[h - 3, w - 3]])
    bg = np.median(corners, axis=0)
    diff = np.abs(a - bg).max(axis=2) > tol
    rows, cols = np.where(diff.any(axis=1))[0], np.where(diff.any(axis=0))[0]
    if len(rows) < h * 0.05 or len(cols) < 2:
        return None
    return int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1


def match_scale(view_png, front_png) -> bool:
    """The view's figure made as tall as the front's and stood on the same line, centred where the front's is
    (the models drift in scale between views; Hunyuan wants them alike) -> True when it moved."""
    from PIL import Image
    fr = Image.open(front_png).convert("RGB")
    vw = Image.open(view_png).convert("RGB")
    fb, vb = _figure_box(fr), _figure_box(vw)
    if not fb or not vb or vw.size != fr.size:
        return False
    fh, vh = fb[3] - fb[1], vb[3] - vb[1]
    k = fh / vh
    if abs(k - 1) < 0.02 and abs(fb[3] - vb[3]) < 0.01 * fr.height:
        return False
    bg = tuple(int(sum(c) / 4) for c in zip(*(vw.getpixel(p) for p in ((2, 2), (vw.width - 3, 2), (2, vw.height - 3),
                                                                         (vw.width - 3, vw.height - 3)))))
    fig = vw.crop(vb).resize((max(1, round((vb[2] - vb[0]) * k)), fh), Image.LANCZOS)
    out = Image.new("RGB", fr.size, bg)
    cx = (fb[0] + fb[2]) / 2   # (the front's middle: the views share one axis)
    out.paste(fig, (round(cx - fig.width / 2), fb[3] - fig.height))
    out.save(view_png)
    return True


def fit_frame(png, size):
    """A picture made in another shape put into the front's: padded with its own corner colour (never cropped) to
    the front's aspect ratio, then scaled to its size -> True when it changed."""
    from PIL import Image
    im = Image.open(png).convert("RGB")
    W, H = size
    if abs(im.width / im.height - W / H) < 0.02 and im.size == (W, H):
        return False
    bg = tuple(int(sum(c) / 4) for c in zip(*(im.getpixel(p) for p in ((0, 0), (im.width - 1, 0), (0, im.height - 1),
                                                                         (im.width - 1, im.height - 1)))))
    if im.width / im.height > W / H:   # (too wide: rows above and below)
        nh = round(im.width * H / W)
        canvas = Image.new("RGB", (im.width, nh), bg)
        canvas.paste(im, (0, (nh - im.height) // 2))
    else:
        nw = round(im.height * W / H)
        canvas = Image.new("RGB", (nw, im.height), bg)
        canvas.paste(im, ((nw - im.width) // 2, 0))
    canvas.resize((W, H), Image.LANCZOS).save(png)
    return True


# ------------------------------------------------------------------ OpenRouter's catalogue (what each model takes and gives)
# Its plain list (/api/v1/models) leaves out the models that give pictures only (Seedream, FLUX, GPT Image, Recraft...);
# they come with ?output_modalities=image, and want modalities ["image"] in the request.
CATALOGUE_URLS = ("https://openrouter.ai/api/v1/models", "https://openrouter.ai/api/v1/models?output_modalities=image")


def fetch_catalogue(timeout=20) -> list:
    """Both lists merged by id (raises the urllib errors as they come); remembered in work_dir/refgen/or_models.json."""
    seen = {}
    for url in CATALOGUE_URLS:
        req = urllib.request.Request(url, headers={"User-Agent": "sf3d-toolkit"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            for m in json.loads(r.read().decode("utf-8")).get("data") or []:
                if m.get("id"):
                    seen.setdefault(m["id"], m)
    data = list(seen.values())
    try:
        import sf3d_tool as T
        p = Path(T.load_config()["work_dir"]) / "refgen" / "or_models.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({m["id"]: {"in": (m.get("architecture") or {}).get("input_modalities") or [],
                                           "out": (m.get("architecture") or {}).get("output_modalities") or []}
                                 for m in data}), encoding="utf-8")
    except (OSError, KeyError):
        pass
    return data


def model_io(model) -> dict | None:
    """{in, out} of a model from the remembered catalogue (fetched once when there is none yet); None: unknown."""
    try:
        import sf3d_tool as T
        p = Path(T.load_config()["work_dir"]) / "refgen" / "or_models.json"
        if not p.exists():
            fetch_catalogue()
        return json.loads(p.read_text(encoding="utf-8")).get(model)
    except Exception:  # noqa: BLE001  (no catalogue: the request finds out by itself)
        return None


def _or_call(key, model, prompt, images, want_image, timeout=300, aspect=None):
    io = model_io(model) if want_image else None
    if io and images and "image" not in io["in"]:
        raise RuntimeError(_t("ref.model_takes_no_pictures", model))
    content = [{"type": "text", "text": prompt}]
    for im in images:
        b = base64.b64encode(Path(im).read_bytes()).decode()
        ext = Path(im).suffix.lower().lstrip(".") or "png"
        mime = "jpeg" if ext in ("jpg", "jpeg") else ext
        content.append({"type": "image_url", "image_url": {"url": f"data:image/{mime};base64,{b}"}})
    body = {"model": model, "messages": [{"role": "user", "content": content}], "usage": {"include": True}}
    if want_image:   # (a model that gives pictures only wants just "image")
        body["modalities"] = ["image"] if io and "text" not in io["out"] else ["image", "text"]
        if aspect:   # (Gemini's image models honour it; others ignore it)
            body["image_config"] = {"aspect_ratio": aspect}
    def send():
        req = urllib.request.Request(OPENROUTER_URL, data=json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                              "X-Title": "SF3D game assets"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    try:
        try:
            data = send()
        except urllib.error.HTTPError as e:   # (a model not in the catalogue yet that gives pictures only: once more so)
            text = e.read().decode(errors="replace")
            if want_image and io is None and e.code in (400, 404) and "modalit" in text.lower():
                body["modalities"] = ["image"]
                data = send()
            else:
                raise RuntimeError(_t("ref.openrouter_answered", e.code, text[:300])) from e
    except urllib.error.HTTPError as e:
        raise RuntimeError(_t("ref.openrouter_answered", e.code, e.read().decode(errors='replace')[:300])) from e
    if "error" in data:
        raise RuntimeError(f"OpenRouter: {data['error']}")
    spend(model, (data.get("usage") or {}).get("cost"), "image" if want_image else "text")
    return data["choices"][0]["message"]


# ------------------------------------------------------------------ what OpenRouter cost (its own count, in dollars)
def _ledger() -> Path:
    import sf3d_tool as T
    return Path(T.load_config()["work_dir"]) / "refgen" / "spent.json"


def spend(model, cost, kind):
    """One request's cost (OpenRouter's usage.cost, dollars; None: not given) added to work_dir/refgen/spent.json."""
    try:
        p = _ledger()
        rows = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
        rows.append({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": model, "kind": kind,
                     "cost": float(cost) if isinstance(cost, (int, float)) else None})
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(rows, ensure_ascii=False, indent=0), encoding="utf-8")
    except (OSError, ValueError):
        pass


def spent(model=None) -> dict:
    """What the requests cost since the count began: {total, n, model_total, model_n, last, since}."""
    try:
        p = _ledger()
        rows = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    except (OSError, ValueError):
        rows = []
    mine = [r for r in rows if r.get("model") == model] if model else rows
    cost = lambda rs: round(sum(r.get("cost") or 0 for r in rs), 6)
    return {"total": cost(rows), "n": len(rows), "model_total": cost(mine), "model_n": len(mine),
            "last": (mine[-1].get("cost") if mine else None), "since": rows[0]["t"] if rows else None}


def key_usage(key, timeout=15) -> dict:
    """The key's own account at OpenRouter (GET /api/v1/key): {usage: dollars spent with it, limit, limit_remaining}."""
    req = urllib.request.Request("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read().decode("utf-8")).get("data") or {}
    return {k: d.get(k) for k in ("usage", "limit", "limit_remaining", "usage_daily", "usage_monthly")}


def openrouter_image(key, model, prompt, images, out_png, aspect=None):
    if not key:
        raise RuntimeError(_t("ref.no_openrouter_key_set_menu_options"))
    msg = _or_call(key, model, prompt, images, True, aspect=aspect)
    for im in msg.get("images") or []:
        url = (im.get("image_url") or {}).get("url", "")
        if url.startswith("data:"):
            Path(out_png).write_bytes(base64.b64decode(url.split(",", 1)[1]))
            return Path(out_png)
    raise RuntimeError(_t("ref.model_returned_no_picture_answer", model, str(msg.get('content'))[:200]))


def openrouter_describe(key, model, images):
    prompt = ("Describe the visual art style of the attached pictures so that an image generator can reproduce it "
              "for different objects: rendering style, palette, materials and wear, shape language, detail, "
              "lighting. Do not describe the objects. One English paragraph, at most 90 words.")
    msg = _or_call(key, model, prompt, images, False)
    return (msg.get("content") or "").strip()
