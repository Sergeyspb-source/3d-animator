"""Material recognition for albedo textures: roughness + metallic maps for glTF / Godot.

Pipeline (all on the UV atlas, so it works for any model):
  1. mask the texels that are really used (UV islands),
  2. cut the atlas into small pieces of one look (SLIC) and group the pieces into K groups by their colour relative to
     their lightness - near-black, grey and coloured pieces apart, so a small grey toe cap or buckle gets a group of
     its own instead of sharing one with the brown leather of the same lightness,
  3. zero-shot CLIP (laion ViT-B/32, already in the local HF cache) names each group from a few
     texture patches ("wood", "metal", "stone", ...), or a colour heuristic if CLIP is unavailable; the asset's name
     («leather_boot») and the group's colour (brown or near-black is not bare steel) weigh in,
  4. each group gets a roughness / metallic value; boundaries are soft, with a little albedo-driven detail.

The result is a glTF metallicRoughness image: G = roughness, B = metallic (R = 1, unused occlusion).
"""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw
from i18n import t as _t

# key: (russian label, [CLIP prompts], roughness, metallic)
MATERIALS = {
    "wood":        (_t("mat.wood"), ["a photo of wood planks", "a close-up of wood grain", "a wooden beam",
                               "a hand-painted game texture of wooden planks", "stylized dark wood texture"], 0.75, 0.0),
    "metal":       (_t("mat.metal_steel_iron"), ["a photo of steel metal", "a close-up of brushed iron", "a metal blade",
                                               "a hand-painted game texture of steel", "a shiny grey metal plate"], 0.40, 1.0),
    "dark_metal":  (_t("mat.dark_rusty_metal"), ["a photo of rusty iron", "a close-up of corroded dark metal",
                                             "a hand-painted game texture of rusty metal"], 0.60, 0.85),
    "gold":        (_t("mat.gold_brass_bronze"), ["a photo of polished brass", "a photo of gold metal", "bronze metal"], 0.30, 1.0),
    "stone":       (_t("mat.stone"), ["a photo of rough stone", "a stone wall", "a close-up of cobblestone",
                               "a hand-painted game texture of stone bricks"], 0.90, 0.0),
    "thatch":      (_t("mat.straw_reed"), ["a photo of thatch roof", "dry straw", "a close-up of reeds",
                                         "a hand-painted game texture of a thatched roof"], 0.95, 0.0),
    "plaster":     (_t("mat.plaster_clay"), ["a photo of a plaster wall", "a close-up of clay", "a whitewashed wall",
                                          "a hand-painted game texture of beige plaster"], 0.90, 0.0),
    "fabric":      (_t("mat.fabric"), ["a photo of woven cloth", "a close-up of fabric", "a canvas banner", "burlap",
                              "a hand-painted game texture of cloth"], 0.92, 0.0),
    "leather":     (_t("mat.leather_material"), ["a photo of leather", "a close-up of brown leather",
                                        "a hand-painted game texture of leather"], 0.60, 0.0),
    "skin":        (_t("mat.skin_human_creature"), ["a photo of human skin", "a close-up of skin"], 0.55, 0.0),
    "glass":       (_t("mat.glass"), ["a photo of clear glass", "a glass window"], 0.12, 0.0),
    "wax_plastic": (_t("mat.wax_plastic"), ["a photo of smooth wax", "a close-up of plastic", "a candle"], 0.50, 0.0),
    "light":       (_t("mat.light_fire_glowing"), ["a glowing lantern flame", "a lit window at night"], 0.50, 0.0),
    "other":       (_t("fbx.other"), ["a photo of an object"], 0.80, 0.0),
}
KEYS = list(MATERIALS)
# which materials make sense for each asset category (CLIP picks only among these)
CANDIDATES = {
    "building":  ["wood", "stone", "thatch", "plaster", "metal", "glass", "fabric"],
    "prop":      ["wood", "metal", "stone", "fabric", "leather", "plaster", "glass", "wax_plastic"],
    "item":      ["wood", "metal", "gold", "stone", "fabric", "leather", "glass", "wax_plastic"],
    "character": ["skin", "leather", "fabric", "metal", "gold", "wood", "stone"],
}
# Prior knowledge (added to CLIP's logits): big colour groups of a building are rarely metal, and so on.
# The user can always change the result in the material editor.
PRIOR = {
    "building": {"wood": 3.0, "thatch": 1.5, "stone": 1.5, "plaster": 1.0, "metal": -4.0, "glass": -4.0, "fabric": -3.0},
    "prop":     {"wood": 1.0, "plaster": -1.0, "glass": -3.0, "wax_plastic": -2.0},
    "item":     {"wood": 1.0, "glass": -4.0, "wax_plastic": -4.0},   # (metal: by the name and the colour)
    "character": {"skin": 2.0, "gold": -2.0},
}
_clip = {}


def _uv_mask(uv, faces, W, H):
    img = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(img)
    for tri in uv[faces]:
        d.polygon([(float(u) * (W - 1), (1 - float(v)) * (H - 1)) for u, v in tri], fill=255)
    return np.asarray(img) > 0


def _kmeans(x, k, iters=14, seed=0, w=None):
    rng = np.random.default_rng(seed)
    w = np.ones(len(x)) if w is None else np.asarray(w, np.float64)
    p0 = w / w.sum()
    centers = [x[rng.choice(len(x), p=p0)]]
    for _ in range(k - 1):  # k-means++ init (weighted)
        d2 = np.min(((x[:, None, :] - np.array(centers)[None]) ** 2).sum(-1), axis=1) * w
        centers.append(x[rng.choice(len(x), p=d2 / d2.sum())] if d2.sum() > 0 else x[rng.choice(len(x), p=p0)])
    c = np.array(centers)
    for _ in range(iters):
        lab = ((x[:, None, :] - c[None]) ** 2).sum(-1).argmin(1)
        for j in range(k):
            sel = lab == j
            if sel.any():
                c[j] = (x[sel] * w[sel, None]).sum(0) / w[sel].sum()
    return c


SEG_TEXELS, SEG_COMPACT = 400, 10.0


def _segments(lab, mask):
    """Pieces of the atlas of one look (~20x20 texels, cut along colour edges): a group is made of whole pieces, so a
    highlight or a scratch on leather goes with the leather around it, not with the steel of the same colour."""
    from skimage.segmentation import slic
    H, W = mask.shape
    f = max(1, int(np.ceil(max(H, W) / 1024)))
    small_lab, small_mask = lab[::f, ::f], mask[::f, ::f]
    n = int(np.clip(small_mask.sum() / SEG_TEXELS, 100, 6000))
    seg = slic(small_lab, n_segments=n, compactness=SEG_COMPACT, mask=small_mask, channel_axis=-1,
               convert2lab=False, start_label=1, enforce_connectivity=True)
    if f > 1:
        seg = np.repeat(np.repeat(seg, f, 0), f, 1)[:H, :W]
    return np.where(mask, seg, 0)


FEAT_L, FEAT_C, FEAT_K = 0.8, 2.5, 12.0
DARK_L, GREY_REL, MIN_SHARE = 10.0, 0.15, 0.015
GREY_MIN_L = 22.0   # (a grey piece darker than this is dark leather or cloth in shade more often than steel)


def _rel(lab_mean):
    """Colour relative to lightness: ~0.1 grey steel, 0.2-0.4 brown leather or wood."""
    L, a, b = lab_mean[..., 0], lab_mean[..., 1], lab_mean[..., 2]
    return np.hypot(a, b) / (L + FEAT_K)


def _group_centers(sf, sl, area, k, seed):
    """k group centres for the pieces: near-black pieces (shadow, the inside) get one group, grey ones (steel, stone,
    ash) and coloured ones the rest by their area, each kind at least one if it covers 1.5 % - so a small grey buckle
    is not swallowed by a big brown boot of the same lightness."""
    kind = np.where(sl[:, 0] < DARK_L, 0, np.where((_rel(sl) < GREY_REL) & (sl[:, 0] >= GREY_MIN_L), 1, 2))
    share = np.array([area[kind == i].sum() for i in range(3)]) / max(area.sum(), 1)
    n = np.array([int(s >= MIN_SHARE) for s in share])
    n[0] = min(n[0], 1)
    free = k - n.sum()
    while free > 0:   # the rest to the grey and coloured kinds, by area per group
        cand = [i for i in (1, 2) if share[i] > 0 and n[i] < (kind == i).sum()]
        if not cand:
            break
        i = max(cand, key=lambda i: share[i] / (n[i] + 1))
        n[i] += 1
        free -= 1
    cs, ck = [], []
    for i in range(3):
        sel = (kind == i) & (area > 0)
        if n[i] and sel.any():
            c = _kmeans(sf[sel], int(min(n[i], sel.sum())), seed=seed, w=area[sel])
            cs.append(c)
            ck += [i] * len(c)
    if not cs:
        c = _kmeans(sf[area > 0], k, seed=seed, w=area[area > 0])
        return c, np.argmin(((sf[:, None] - c[None]) ** 2).sum(-1), 1)
    c, ck = np.concatenate(cs), np.array(ck)
    d = ((sf[:, None] - c[None]) ** 2).sum(-1)
    d_kind = np.where(ck[None] == kind[:, None], d, np.inf)   # a piece goes to a group of its own kind if there is one
    d = np.where(np.isfinite(d_kind).any(1)[:, None], d_kind, d)
    return c, d.argmin(1)


def _features(lab):
    # A material is one paint in light and shade: its colour relative to its lightness stays while the lightness
    # wanders, so groups are cut by that (grey steel apart from brown leather of the same lightness), the lightness
    # itself counts less.
    s = FEAT_C / (lab[..., 0] + FEAT_K)
    return np.stack([lab[..., 0] / 100.0 * FEAT_L, lab[..., 1] * s, lab[..., 2] * s], axis=-1)


def _load_clip():
    if "model" not in _clip:
        import open_clip
        import torch

        model, _, pre = open_clip.create_model_and_transforms("hf-hub:laion/CLIP-ViT-B-32-laion2B-s34B-b79K")
        tok = open_clip.get_tokenizer("hf-hub:laion/CLIP-ViT-B-32-laion2B-s34B-b79K")
        model.eval()
        rows = []
        with torch.no_grad():
            for k in KEYS:  # several phrasings per material, averaged
                t = model.encode_text(tok(MATERIALS[k][1]))
                t = t / t.norm(dim=-1, keepdim=True)
                t = t.mean(0)
                rows.append(t / t.norm())
        _clip.update(model=model, pre=pre, text=torch.stack(rows))
    return _clip


def _exposure(img: Image.Image) -> Image.Image:
    """Bring a patch to a mid brightness so dark albedo (dark wood) is readable to CLIP."""
    a = np.asarray(img).astype(np.float32) / 255.0
    lum = a.mean()
    gain = np.clip(0.45 / max(lum, 1e-3), 0.6, 4.0)
    a = np.clip(a * gain, 0, 1)
    lo, hi = np.percentile(a, 2), np.percentile(a, 98)  # stretch contrast a little
    if hi - lo > 0.02:
        a = np.clip((a - lo) / (hi - lo), 0, 1)
    return Image.fromarray((a * 255).astype(np.uint8))


def _heuristic(rgb_mean, lab_mean, chroma):
    """Fallback when CLIP is not available."""
    L, a, b = lab_mean
    hue_warm = a > 3 and b > 8
    if chroma < 8 and L > 55:
        return "metal"
    if chroma < 8:
        return "stone"
    if hue_warm and L < 45:
        return "wood"
    if hue_warm:
        return "thatch" if b > 25 else "plaster"
    return "other"


NAME_W, GREY_BOOST = 2.0, 3.0          # (CLIP logits are ~100 x cosine: a few units decide)
REL_LO, REL_W = 0.20, 4.0              # (a warm tint baked into steel is allowed up to ~0.2)
SHARE_LO, SHARE_HI = 0.12, 0.25        # (a grey part up to 12 % of the texture is a fitting; from 25 % the body)
NAME_HINTS = {   # words of the asset's name -> the material it is mostly made of (stems; English and Russian)
    "leather": ["leather", "boot", "shoe", "glove", "belt", "strap", "vest", "bag", "pouch", "saddle", "quiver",
                "кож", "сапог", "ботин", "ремен", "ремн", "перчат", "сумк", "колчан"],
    "wood": ["wood", "barrel", "crate", "plank", "table", "chair", "bench", "door", "log", "cart", "bow", "staff",
             "дерев", "бочк", "ящик", "стол", "стул", "скамь", "дверь", "телег", "лук", "посох"],
    "metal": ["iron", "steel", "metal", "sword", "blade", "axe", "dagger", "helm", "plate", "cuisse", "pauldron",
              "gauntlet", "greave", "armor", "armour", "chain", "anvil",
              "желез", "стал", "метал", "меч", "клинок", "топор", "кинжал", "шлем", "латы", "доспех", "наковальн"],
    "stone": ["stone", "rock", "statue", "ruin", "obelisk", "column", "pillar", "камен", "камн", "стату", "руин",
              "колонн"],
    "fabric": ["cloth", "robe", "cape", "cloak", "banner", "shirt", "tunic", "rag", "ткан", "плащ", "рубах", "мантия",
               "знам", "тряп"],
    "gold": ["gold", "brass", "bronze", "золот", "латун", "бронз"],
}


def name_prior(name) -> dict:
    """The asset's own name says what it is mostly made of: «leather_boot» is leather, «iron_cuisse» is metal."""
    import re
    words = [w for w in re.split(r"[^a-zа-яё]+", (name or "").lower()) if w]
    return {key: NAME_W for key, stems in NAME_HINTS.items() if any(w.startswith(s) for w in words for s in stems)}


def colour_prior(st, category=None) -> dict:
    """What the group's colour rules out: steel and iron are grey and not dark (a brown or a near-black group is not
    bare metal), gold and brass are a light warm yellow. On a thing worn or carried a light grey group is most likely
    its metal (a boot's toe cap and buckles, a sword's blade) - not on a building or a prop (stone, ash, plaster)."""
    L = float(st["lab"][0])
    rel = float(_rel(np.asarray(st["lab"], np.float64)))
    ramp = lambda v, lo, hi: float(np.clip((v - lo) / (hi - lo), 0.0, 1.0))  # noqa: E731
    metal = -REL_W * ramp(rel, REL_LO, REL_LO + 0.12) - 3.0 * ramp(-L, -20.0, -8.0)
    if category in ("item", "character", "prop"):
        metal += (GREY_BOOST * ramp(-rel, -GREY_REL, -GREY_REL + 0.06) * ramp(L, 12.0, 24.0)
                  * ramp(-float(st["share"]), -SHARE_HI, -SHARE_LO))   # (grey as a part: all-grey is a statue's)
    return {"metal": metal, "gold": -4.0 * ramp(-rel, -0.30, -0.18) - 3.0 * ramp(-L, -40.0, -25.0)}


def suggest(patches_per_cluster, stats, use_clip=True, candidates=None, prior=None, category=None):
    """-> list of (material key, confidence) per cluster, restricted to `candidates` if given."""
    out = []
    allowed = [KEYS.index(c) for c in (candidates or KEYS)]
    clip = None
    if use_clip:
        try:
            clip = _load_clip()
        except Exception:  # noqa: BLE001  (missing weights, no internet, ...)
            clip = None
    for patches, st in zip(patches_per_cluster, stats):
        if clip is not None and patches:
            import torch

            pr = dict(prior or {})
            for key, v in colour_prior(st, category).items():
                pr[key] = pr.get(key, 0.0) + v
            bias = torch.tensor([pr.get(KEYS[i], 0.0) for i in allowed], dtype=torch.float32)
            with torch.no_grad():
                x = torch.stack([clip["pre"](_exposure(p)) for p in patches])
                f = clip["model"].encode_image(x)
                f = f / f.norm(dim=-1, keepdim=True)
                sim = 100.0 * f @ clip["text"][allowed].T + bias
                probs = sim.softmax(-1).mean(0)
            i = int(probs.argmax())
            out.append((KEYS[allowed[i]], float(probs[i])))
        else:
            out.append((_heuristic(st["rgb"], st["lab"], st["chroma"]), 0.0))
    return out


def analyze(tex: Image.Image, uv, faces, k=6, use_clip=True, seed=0, category=None, name=None):
    """Group the used texels of the albedo atlas into k colour clusters and name them. `name` (the asset's) only
    sways the names, never the groups - so the groups seen in the window are the ones a map is written for."""
    from skimage import color

    rgb = np.asarray(tex.convert("RGB"))
    H, W = rgb.shape[:2]
    mask = _uv_mask(uv, faces, W, H)
    lab = color.rgb2lab(rgb / 255.0)
    feat = _features(lab)
    rng = np.random.default_rng(seed)
    seg = _segments(lab, mask)
    ns = int(seg.max()) + 1
    area = np.bincount(seg.ravel(), minlength=ns).astype(np.float64)
    sf = np.stack([np.bincount(seg.ravel(), weights=feat[..., i].ravel(), minlength=ns) for i in range(3)], -1)
    sf = sf / np.maximum(area, 1)[:, None]
    sl = np.stack([np.bincount(seg.ravel(), weights=lab[..., i].ravel(), minlength=ns) for i in range(3)], -1)
    sl = sl / np.maximum(area, 1)[:, None]
    centers, seg_label = _group_centers(sf, sl, area * (np.arange(ns) > 0), k, seed)
    # label every texel by its colour (chunked to keep memory low), then the pieces' texels by the piece
    flat = feat.reshape(-1, 3)
    labels = np.empty(len(flat), dtype=np.int16)
    for i in range(0, len(flat), 500_000):
        labels[i:i + 500_000] = ((flat[i:i + 500_000, None, :] - centers[None]) ** 2).sum(-1).argmin(1)
    labels = labels.reshape(H, W)
    labels = np.where(seg > 0, seg_label.astype(np.int16)[seg], labels)
    k = len(centers)
    # drop empty clusters, order by area (largest first) so the numbering is stable and meaningful
    counts = np.array([(labels[mask] == j).sum() for j in range(k)])
    order = [j for j in np.argsort(-counts) if counts[j] > 0.002 * mask.sum()]
    remap = np.full(k, -1)
    for new, old in enumerate(order):
        remap[old] = new
    labels = np.where(remap[labels] >= 0, remap[labels], 0)
    centers = centers[order]
    n = len(order)

    stats, patches = [], []
    P = 48
    for j in range(n):
        sel = (labels == j) & mask
        m = lab[sel].mean(0)
        r = rgb[sel].mean(0)
        stats.append(dict(share=float(sel.sum() / mask.sum()), rgb=r, lab=m, chroma=float(np.hypot(m[1], m[2]))))
        # patches that are mostly this cluster
        ys, xs = np.where(sel)
        cand = rng.choice(len(ys), min(len(ys), 600), replace=False)
        got = []
        # big clean patches first; thin fragments of the atlas only give small / mixed ones
        for size, need in ((48, 0.75), (32, 0.65), (20, 0.55)):
            for ci in cand:
                y, x = ys[ci], xs[ci]
                y0, x0 = min(max(y - size // 2, 0), H - size), min(max(x - size // 2, 0), W - size)
                if sel[y0:y0 + size, x0:x0 + size].mean() >= need:
                    got.append(Image.fromarray(rgb[y0:y0 + size, x0:x0 + size]).resize((224, 224), Image.BICUBIC))
                if len(got) >= 6:
                    break
            if len(got) >= 3:
                break
        patches.append(got)
    prior = dict(PRIOR.get(category) or {})
    for key, v in name_prior(name).items():
        prior[key] = prior.get(key, 0.0) + v
    sugg = suggest(patches, stats, use_clip, CANDIDATES.get(category), prior, category)
    return dict(labels=labels, mask=mask, centers=centers, lab=lab, stats=stats, suggestions=sugg,
                size=(W, H), k=n)


def build_maps(analysis, assignment, softness=0.02):
    """glTF metallicRoughness image from per-cluster material keys (len == analysis['k'])."""
    labels, mask, lab = analysis["labels"], analysis["mask"], analysis["lab"]
    H, W = labels.shape
    rough_c = np.array([MATERIALS[a][2] for a in assignment], dtype=np.float32)
    metal_c = np.array([MATERIALS[a][3] for a in assignment], dtype=np.float32)
    # soft boundaries: blur the one-hot cluster masks a little so roughness/metal transition smoothly
    from scipy.ndimage import gaussian_filter

    sigma = max(1.0, softness * min(W, H) / 4)
    rough = np.zeros((H, W), np.float32)
    metal = np.zeros((H, W), np.float32)
    wsum = np.zeros((H, W), np.float32) + 1e-6
    for j in range(len(assignment)):
        w = gaussian_filter((labels == j).astype(np.float32), sigma)
        rough += w * rough_c[j]
        metal += w * metal_c[j]
        wsum += w
    rough /= wsum
    metal /= wsum
    # texels outside the UV islands copy their nearest used neighbour, so mip-mapping never
    # blends a bogus default value into the edges of an island
    from scipy.ndimage import distance_transform_edt

    iy, ix = distance_transform_edt(~mask, return_distances=False, return_indices=True)
    rough, metal = rough[iy, ix], metal[iy, ix]
    # a little detail from the albedo itself: darker texels (cracks, grime) read slightly rougher
    L = lab[..., 0]
    local = gaussian_filter(L, 6)
    rough = np.clip(rough + 0.0025 * (local - L), 0.04, 1.0)
    out = np.zeros((H, W, 3), np.uint8)
    out[..., 0] = 255
    out[..., 1] = (rough * 255 + 0.5).astype(np.uint8)
    out[..., 2] = (np.clip(metal, 0, 1) * 255 + 0.5).astype(np.uint8)
    return Image.fromarray(out)


def overlay(tex: Image.Image, analysis, size=512):
    """Atlas with each cluster tinted + numbered legend (for the GUI)."""
    pal = [(230, 25, 75), (60, 180, 75), (255, 225, 25), (0, 130, 200), (245, 130, 48), (145, 30, 180),
           (70, 240, 240), (240, 50, 230)]
    rgb = np.asarray(tex.convert("RGB")).astype(float)
    lab, mask = analysis["labels"], analysis["mask"]
    col = np.zeros_like(rgb)
    for j in range(analysis["k"]):
        col[lab == j] = pal[j % len(pal)]
    out = np.where(mask[..., None], 0.35 * rgb + 0.65 * col, 40.0)
    img = Image.fromarray(out.astype(np.uint8)).resize((size, size), Image.NEAREST)
    d = ImageDraw.Draw(img)
    for j in range(analysis["k"]):
        d.rectangle([6, 6 + j * 22, 22, 22 + j * 22], fill=pal[j % len(pal)])
        d.text((28, 8 + j * 22), f"{j + 1}", fill=(255, 255, 255))
    return img
