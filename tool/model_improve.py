"""Model improvement - the «Improve» step of the Models chain: a draft made closer to its pictures before release.

What it does to a draft (work/web_drafts/export/<category>/<name>/<name>.glb; the generator's file is kept as
work_dir/improve/<category>/<name>/before.glb and every run starts from it again):
  A  texture from the pictures: each concept view (front / back / left / right, the left one mirrored when there is no
     right) fitted onto the model's silhouette and projected into the model's OWN unwrap - each texel from the picture
     that faces it best (weights^sharp, the front first) and sees it (z-buffer); what no picture shows keeps the
     model's texture, its colour moved by the projected-minus-own difference spread over the mesh. Hand fitting: pins
     per view (the picture's point -> where it belongs on the model), a smooth warp that lands every pin exactly.
  E  missing sides drawn by ChatGPT through Codex (refgen.codex_image): the model rendered from that side, repainted to
     the concept; the user accepts each picture, then it counts as a view for A.
  C  symmetry (characters): one half of the mesh and its texture mirrored onto the other (Blender's Symmetrize), the
     half whose front silhouette matches the concept better.
  D  relief: a dense mesh - Direct3D-V3's «shape detail» of the draft (direct3d_engine.py, any engine) or Hunyuan's
     own one before the 50K simplification (hy_pipeline's shape_raw.ply) - baked into a
     tangent-space normal map of the draft's unwrap.
  then the vertex normals again over welded positions (sf3d_tool.welded_normals: Blender's export splits them).
Measured on the goblin / knight / shield (work/model_improve/REPORT.md): A 36-153 s, C 4 s, D 3-30 s on the CPU, no GPU;
E 1-5 min per side (the user's ChatGPT plan). Blender steps: blender_improve.py.

Views (glTF: +Y up, the model faces +Z, its own left is +X):
  front d=+Z (image right = +X), back d=-Z (right = -X), left d=+X (right = -Z), right d=-X (right = +Z)
"""
import hashlib
import io
import json
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image
import sf3d_paths as _P  # noqa: E402

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import tex_pad  # noqa: E402

# (top: the camera looks down, the picture's up the model's back, its right the model's left - as from the front)
VIEWS = {"front": (0, 0, 1), "back": (0, 0, -1), "left": (1, 0, 0), "right": (-1, 0, 0), "top": (0, 1, 0),
         # (the head close up, repainted by an AI from the model's own render: its camera known exactly, it paints the
         # head only and over the others - codex_head)
         "head_front": (0, 0, 1), "head_left": (1, 0, 0), "head_right": (-1, 0, 0), "head_back": (0, 0, -1)}
ORDER = ["front", "left", "right", "back", "top", "head_front", "head_left", "head_right", "head_back"]
HEAD_VIEWS = ("head_front", "head_left", "head_right", "head_back")


def is_closeup(v) -> bool:
    """a close-up drawn from the model itself and repainted by an AI: the head's (head_*) or one the user framed in
    the brush on the model (cu*, its direction kept in the state: closeups) - its camera known, it paints over"""
    return v in HEAD_VIEWS or str(v).startswith("cu")
UP = np.array([0.0, 1.0, 0.0])
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ------------------------------------------------------------------ geometry, rasteriser, fitting, blending
def view_axes(name_or_d):
    d = np.asarray(VIEWS[name_or_d] if isinstance(name_or_d, str) else name_or_d, float)
    d = d / np.linalg.norm(d)
    up_ref = UP if abs(float(d @ UP)) < 0.99 else np.array([0.0, 0.0, -1.0])   # (from above: the back is up)
    right = np.cross(-d, up_ref)
    right /= np.linalg.norm(right)
    up = np.cross(right, -d)
    return d, right, up


def read_glb(path):
    b = Path(path).read_bytes()
    j, bin0 = tex_pad.read_glb(b)
    return j, bin0


def load(path):
    """-> dict V (n,3) world, F (m,3), UV (n,2) glTF, tex (H,W,3) uint8 base colour, mr (H,W,3) or None, j, bin, img ids"""
    j, bin0 = read_glb(path)
    # node transforms (generators' GLBs: one mesh node, identity or a plain TRS)
    mats = {}

    def node_m(i, parent=np.eye(4)):
        n = j["nodes"][i]
        m = np.eye(4)
        if "matrix" in n:
            m = np.array(n["matrix"], float).reshape(4, 4).T
        else:
            t = np.array(n.get("translation", [0, 0, 0]), float)
            q = n.get("rotation", [0, 0, 0, 1])
            s = np.array(n.get("scale", [1, 1, 1]), float)
            x, y, z, w = q
            R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                          [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                          [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
            m[:3, :3] = R * s
            m[:3, 3] = t
        m = parent @ m
        if "mesh" in n:
            mats.setdefault(n["mesh"], m)
        for c in n.get("children", []):
            node_m(c, m)

    for r in j["scenes"][j.get("scene", 0)]["nodes"]:
        node_m(r)
    Vs, Fs, UVs, prim_mat = [], [], [], None
    off = 0
    for mi, mesh in enumerate(j["meshes"]):
        M = mats.get(mi, np.eye(4))
        for p in mesh["primitives"]:
            a = p["attributes"]
            if "TEXCOORD_0" not in a:
                continue
            v = tex_pad._accessor(j, bin0, a["POSITION"]).astype(np.float64)
            v = v @ M[:3, :3].T + M[:3, 3]
            uv = tex_pad._accessor(j, bin0, a["TEXCOORD_0"]).astype(np.float64)
            f = tex_pad._accessor(j, bin0, p["indices"]).reshape(-1, 3).astype(np.int64)
            Vs.append(v); UVs.append(uv); Fs.append(f + off); off += len(v)
            prim_mat = p.get("material", prim_mat)
    mat = j["materials"][prim_mat]
    pbr = mat.get("pbrMetallicRoughness", {})

    def img_of(tref):
        if not tref:
            return None, None
        tx = j["textures"][tref["index"]]
        src = tx.get("source", (tx.get("extensions") or {}).get("EXT_texture_webp", {}).get("source"))
        bv = j["bufferViews"][j["images"][src]["bufferView"]]
        data = bin0[bv.get("byteOffset", 0): bv.get("byteOffset", 0) + bv["byteLength"]]
        return src, np.asarray(Image.open(io.BytesIO(data)).convert("RGB"))

    bi, tex = img_of(pbr.get("baseColorTexture"))
    mi_, mr = img_of(pbr.get("metallicRoughnessTexture"))
    return {"V": np.concatenate(Vs), "F": np.concatenate(Fs), "UV": np.concatenate(UVs), "tex": tex, "mr": mr,
            "j": j, "bin": bin0, "base_img": bi, "mr_img": mi_, "path": str(path)}


def save_images(src_glb, out_glb, images, patch=None):
    """images: {image index: PIL image} -> the GLB with those pictures swapped (PNG), all else byte for byte;
    patch(j): the JSON changed too (a material's factors)"""
    raw = Path(src_glb).read_bytes()
    j, bin_ = tex_pad.read_glb(raw)
    if patch:
        patch(j)
    new = {}
    for i, im in images.items():
        buf = io.BytesIO()
        im.save(buf, "PNG", optimize=False, compress_level=6)
        new[j["images"][i]["bufferView"]] = buf.getvalue()
        j["images"][i]["mimeType"] = "image/png"
    out = bytearray()
    for vi, bv in enumerate(j["bufferViews"]):
        data = new.get(vi)
        if data is None:
            s = bv.get("byteOffset", 0)
            data = bin_[s: s + bv["byteLength"]]
        while len(out) % 4:
            out.append(0)
        bv["byteOffset"] = len(out); bv["byteLength"] = len(data); bv["buffer"] = 0
        out += data
    while len(out) % 4:
        out.append(0)
    j["buffers"] = [{"byteLength": len(out)}]
    jb = json.dumps(j, separators=(",", ":"), ensure_ascii=False).encode()
    jb += b" " * (-len(jb) % 4)
    body = struct.pack("<II", len(jb), 0x4E4F534A) + jb + struct.pack("<II", len(out), 0x004E4942) + bytes(out)
    Path(out_glb).write_bytes(struct.pack("<III", 0x46546C67, 2, 12 + len(body)) + body)


def weld(V, tol=1e-6):
    """-> (rep (n,) index of each vertex's welded representative id 0..k-1, k)"""
    q = np.round(V / tol).astype(np.int64)
    _, inv = np.unique(q, axis=0, return_inverse=True)
    return inv.ravel(), int(inv.max()) + 1


def smooth_normals(V, F):
    """area-weighted normals over positions welded (UV seams split vertices; the normal must not)"""
    rep, k = weld(V, 1e-5)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    acc = np.zeros((k, 3))
    for c in range(3):
        np.add.at(acc, rep[F[:, c]], fn)
    acc /= np.maximum(np.linalg.norm(acc, axis=1, keepdims=True), 1e-12)
    return acc[rep]


def raster(P2, F, W, H, z=None, chunk=4_000_000, grow=0.0):
    """Triangles in pixel coords (x right, y down; pixel i's centre at i + .5).
    grow > 0 (UV islands): also the pixels within `grow` px of a triangle (barycentrics clamped), drawn first so the
    exact ones win - an island's border texels get its own colour, not the padding's mix of the islands round it.
    -> fid (H,W) int32 (-1 empty), bary (H,W,3) float32, zbuf (H,W) (with z: the largest z wins, else -inf)."""
    if grow > 0 and z is None:
        f1, b1, _ = raster(P2, F, W, H, None, chunk, grow=-grow)
        f2, b2, _ = raster(P2, F, W, H, None, chunk, 0.0)
        hit = f2 >= 0
        f1[hit] = f2[hit]
        b1[hit] = b2[hit]
        return f1, b1, np.full((H, W), -np.inf)
    g = -grow if grow < 0 else 0.0   # (the inner call's way of asking for the grown pass)
    T = P2[F]
    lo = np.ceil(T.min(1) - 0.5 - g).astype(np.int64)
    hi = np.floor(T.max(1) - 0.5 + g).astype(np.int64)
    lo = np.maximum(lo, 0)
    hi[:, 0] = np.minimum(hi[:, 0], W - 1)
    hi[:, 1] = np.minimum(hi[:, 1], H - 1)
    size = hi - lo + 1
    ok = (size > 0).all(1)
    fid = np.full(H * W, -1, np.int32)
    bary = np.zeros((H * W, 3), np.float32)
    zb = np.full(H * W, -np.inf, np.float64)
    # buckets by the bounding box size (rounded up to powers of two)
    bw = np.where(ok, 1 << np.ceil(np.log2(np.maximum(size[:, 0], 1))).astype(np.int64), 0)
    bh = np.where(ok, 1 << np.ceil(np.log2(np.maximum(size[:, 1], 1))).astype(np.int64), 0)
    keys = bw * 100000 + bh
    for key in np.unique(keys[ok]):
        sel = np.nonzero(ok & (keys == key))[0]
        sw, sh = int(key // 100000), int(key % 100000)
        gx, gy = np.meshgrid(np.arange(sw), np.arange(sh))
        gx, gy = gx.ravel(), gy.ravel()
        step = max(1, chunk // (sw * sh))
        for s0 in range(0, len(sel), step):
            ids = sel[s0:s0 + step]
            px = lo[ids, 0][:, None] + gx[None]
            py = lo[ids, 1][:, None] + gy[None]
            inb = (px <= hi[ids, 0][:, None]) & (py <= hi[ids, 1][:, None])
            a, b, c = T[ids, 0], T[ids, 1], T[ids, 2]
            v0 = b - a; v1 = c - a
            d = v0[:, 0] * v1[:, 1] - v1[:, 0] * v0[:, 1]
            good = np.abs(d) > 1e-12
            d = np.where(good, d, 1.0)
            cx = px + 0.5 - a[:, 0:1]
            cy = py + 0.5 - a[:, 1:2]
            l1 = (cx * v1[:, 1:2] - v1[:, 0:1] * cy) / d[:, None]
            l2 = (v0[:, 0:1] * cy - cx * v0[:, 1:2]) / d[:, None]
            l0 = 1 - l1 - l2
            if g > 0:   # within g px of each edge: l_i * (the height over edge i) >= -g
                e0 = np.linalg.norm(c - b, axis=1); e1 = np.linalg.norm(c - a, axis=1); e2 = np.linalg.norm(b - a, axis=1)
                ad = np.abs(d)
                h0 = (ad / np.maximum(e0, 1e-9))[:, None]; h1 = (ad / np.maximum(e1, 1e-9))[:, None]; h2 = (ad / np.maximum(e2, 1e-9))[:, None]
                m = inb & good[:, None] & (l0 * h0 >= -g) & (l1 * h1 >= -g) & (l2 * h2 >= -g)
            else:
                e = -1e-4
                m = inb & good[:, None] & (l0 >= e) & (l1 >= e) & (l2 >= e)
            if not m.any():
                continue
            r, cidx = np.nonzero(m)
            pix = py[r, cidx] * W + px[r, cidx]
            bb = np.stack([l0[r, cidx], l1[r, cidx], l2[r, cidx]], 1)
            if g > 0:
                bb = np.clip(bb, 0, None)
                bb /= np.maximum(bb.sum(1, keepdims=True), 1e-9)
            tri = ids[r]
            if z is None:
                fid[pix] = tri
                bary[pix] = bb
            else:
                zz = (bb * z[F[tri]]).sum(1)
                # keep the largest z per pixel against what is there already
                order = np.lexsort((-zz, pix))
                pix, zz, tri, bb = pix[order], zz[order], tri[order], bb[order]
                first = np.ones(len(pix), bool)
                first[1:] = pix[1:] != pix[:-1]
                pix, zz, tri, bb = pix[first], zz[first], tri[first], bb[first]
                win = zz > zb[pix]
                pix, zz, tri, bb = pix[win], zz[win], tri[win], bb[win]
                zb[pix] = zz
                fid[pix] = tri
                bary[pix] = bb
    return fid.reshape(H, W), bary.reshape(H, W, 3), zb.reshape(H, W)


def texels(M, W=None, H=None):
    """the texture's texels on the surface: idx (K,) flat texel index, pos (K,3), nrm (K,3), fid, bary"""
    H = H or M["tex"].shape[0]
    W = W or M["tex"].shape[1]
    P2 = np.stack([M["UV"][:, 0] * W, M["UV"][:, 1] * H], 1)
    fid, bary, _ = raster(P2, M["F"], W, H, grow=1.5)
    idx = np.nonzero(fid.ravel() >= 0)[0]
    f = fid.ravel()[idx]
    b = bary.reshape(-1, 3)[idx].astype(np.float64)
    tri = M["F"][f]
    pos = (M["V"][tri] * b[..., None]).sum(1)
    N = M.get("N")
    if N is None:
        N = M["N"] = smooth_normals(M["V"], M["F"])
    nrm = (N[tri] * b[..., None]).sum(1)
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
    return {"idx": idx, "pos": pos, "nrm": nrm, "fid": f, "bary": b, "W": W, "H": H}


def project_pts(P, view, cam):
    """cam: (s, tx, ty) pixels per unit and the image position of the world origin -> (n,2) pixels, depth (n,)"""
    d, r, u = view_axes(view)
    s, tx, ty = cam
    return np.stack([P @ r * s + tx, -(P @ u) * s + ty], 1), P @ d


def silhouette(M, view, cam, W, H):
    P2, z = project_pts(M["V"], view, cam)
    fid, bary, zb = raster(P2, M["F"], W, H, z=z)
    return zb


def pic_alpha(path):
    im = Image.open(path)
    a = np.asarray(im.convert("RGBA")).astype(np.float32)
    if im.mode != "RGBA":   # no alpha: the background is near white/flat - cut by distance to the corner colour
        corner = np.median(np.concatenate([a[:8, :8, :3].reshape(-1, 3), a[:8, -8:, :3].reshape(-1, 3)]), 0)
        dist = np.linalg.norm(a[..., :3] - corner, axis=2)
        a[..., 3] = np.clip((dist - 12) * 20, 0, 255)
    return a[..., :3].astype(np.uint8), a[..., 3] / 255.0


def main_mask(alpha):
    """the picture's object: its biggest piece (stray specks and a shadow's crumbs dropped)"""
    from scipy.ndimage import label
    m = alpha > 0.5
    lab_, n = label(m)
    if n > 1:
        sizes = np.bincount(lab_.ravel())
        sizes[0] = 0
        keep = sizes >= 0.02 * sizes.max()
        m = keep[lab_]
    return m


def lowpoly(M, faces=6000):
    import fast_simplification
    v, f = fast_simplification.simplify(M["V"].astype(np.float32), M["F"].astype(np.int32),
                                        target_reduction=max(0.0, 1 - faces / len(M["F"])))
    return {"V": v.astype(np.float64), "F": f.astype(np.int64)}


def fit_view(M, view, alpha, iters=160, scale_hint=None):
    """the model's silhouette fitted onto the picture's alpha: scale and shift (IoU, Nelder-Mead at a quarter size on a
    6K-face copy). Starts from the bounding boxes' match and, given scale_hint (the front view's scale: the views of one
    set are drawn at one scale), from that scale too; the better IoU wins."""
    from scipy.optimize import minimize
    H, W = alpha.shape
    mask = main_mask(alpha)
    ys, xs = np.nonzero(mask)
    d, r, u = view_axes(view)
    LP = M.get("_lp") or M.setdefault("_lp", lowpoly(M))
    pr, pu = M["V"] @ r, M["V"] @ u
    k = 4
    small = mask[::k, ::k]
    Hs, Ws = small.shape
    starts = []
    s_bb = (ys.max() - ys.min() + 1) / (pu.max() - pu.min())
    for s0 in [s_bb] + ([scale_hint] if scale_hint else []):
        tx0 = (xs.min() + xs.max() + 1) / 2 - s0 * (pr.min() + pr.max()) / 2
        ty0 = ys.max() + 1 + s0 * pu.min()   # feet on the picture's bottom
        starts.append((s0, tx0, ty0))
        starts.append((s0, tx0, ys.min() + s0 * pu.max()))   # head on its top
    best = None
    for s0, tx0, ty0 in starts:
        def iou(x):
            s, tx, ty = s0 * np.exp(x[0]), tx0 + x[1], ty0 + x[2]
            zb = silhouette(LP, view, (s / k, tx / k, ty / k), Ws, Hs)
            sil = np.isfinite(zb)
            return -(sil & small).sum() / max((sil | small).sum(), 1)
        res = minimize(iou, [0, 0, 0], method="Nelder-Mead",
                       options={"xatol": 0.2, "fatol": 1e-4, "maxiter": iters,
                                "initial_simplex": [[0, 0, 0], [0.03, 0, 0], [0, 12, 0], [0, 0, 12]]})
        if best is None or res.fun < best[0]:
            best = (res.fun, (s0 * np.exp(res.x[0]), tx0 + res.x[1], ty0 + res.x[2]))
    cam = best[1]
    zb = silhouette(M, view, cam, W, H)
    sil = np.isfinite(zb)
    return cam, float((sil & mask).sum() / max((sil | mask).sum(), 1)), zb


def smoothstep(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def sample(img, xy):
    """bilinear (n,2) pixel coords (pixel centres at i + .5) of (H,W,C) float"""
    from scipy.ndimage import map_coordinates
    x = xy[:, 0] - 0.5
    y = xy[:, 1] - 0.5
    if img.ndim == 2:
        return map_coordinates(img, [y, x], order=1, mode="nearest")
    return np.stack([map_coordinates(img[..., c], [y, x], order=1, mode="nearest") for c in range(img.shape[2])], 1)


def view_weights(Tx, view, cam, zb, alpha, c0=0.1, c1=0.55, edge_px=4.0, eps=0.004):
    """per texel: how much this picture should paint it (facing x visible x inside the picture's cut, off its edge)"""
    from scipy.ndimage import distance_transform_edt
    H, W = zb.shape
    d, r, u = view_axes(view)
    xy, dep = project_pts(Tx["pos"], view, cam)
    c = Tx["nrm"] @ d
    face = smoothstep(c0, c1, c)
    ix = np.clip(np.floor(xy[:, 0]).astype(int), 0, W - 1)
    iy = np.clip(np.floor(xy[:, 1]).astype(int), 0, H - 1)
    from scipy.ndimage import minimum_filter
    zmin = minimum_filter(np.where(np.isfinite(zb), zb, -1e9), size=3)
    zref = np.where(np.isfinite(zb), zb, -1e9)[iy, ix]
    px = 1.0 / cam[0]
    slope = 1.5 * px * np.sqrt(np.clip(1 - c * c, 0, 1)) / np.maximum(c, 0.1)
    vis = (dep >= np.minimum(zref, zmin[iy, ix]) - eps - slope) & (zref > -1e8)
    inside = distance_transform_edt(alpha > 0.5)
    edge = np.clip((sample(inside.astype(np.float32), xy) - 1.0) / edge_px, 0, 1)
    # off the occluding contours (a chin over the neck, an arm over the side): depth jumps in the z-buffer, the
    # weight grows over occl_px pixels away from them on both sides - no hard line where the view stops seeing
    zf = np.where(np.isfinite(zb), zb, -1e9)
    gx = np.abs(np.diff(zf, axis=1, append=zf[:, -1:])); gy = np.abs(np.diff(zf, axis=0, append=zf[-1:]))
    jump = (np.maximum(gx, gy) > 0.02) & np.isfinite(zb)
    occl_px = max(edge_px * 2, 6.0)
    dj = distance_transform_edt(~jump).astype(np.float32)
    soft = np.clip(sample(dj, xy) / occl_px, 0, 1)
    w = face * vis * edge * soft
    return w, xy


def lab(rgb_u8):
    from skimage import color
    return color.rgb2lab(np.asarray(rgb_u8, np.float64).reshape(-1, 1, 3) / 255.0).reshape(-1, 3)


def rgb(lab_):
    from skimage import color
    return (np.clip(color.lab2rgb(lab_.reshape(-1, 1, 3)), 0, 1).reshape(-1, 3) * 255 + 0.5).astype(np.uint8)


def vertex_field(M, Tx, val, w, thresh=0.2):
    """per-texel values gathered onto welded vertices (bary x w) -> (vals (k,C), known (k,), tri (K,3) welded ids)"""
    rep, k = weld(M["V"], 1e-5)
    tri = rep[M["F"]][Tx["fid"]]
    C = val.shape[1]
    acc = np.zeros((k, C)); ws = np.zeros(k)
    for c in range(3):
        wt = Tx["bary"][:, c] * w
        np.add.at(acc, tri[:, c], val * wt[:, None])
        np.add.at(ws, tri[:, c], wt)
    known = ws > thresh
    return np.where(known[:, None], acc / np.maximum(ws, 1e-9)[:, None], 0), known, tri


def laplace_extend(M, vals, known):
    """unknown welded vertices solved from their neighbours (graph Laplace, the known held)"""
    import scipy.sparse as sp
    from scipy.sparse.linalg import spsolve
    rep, k = weld(M["V"], 1e-5)
    Fw = rep[M["F"]]
    e = np.concatenate([Fw[:, [0, 1]], Fw[:, [1, 2]], Fw[:, [2, 0]]])
    e = np.concatenate([e, e[:, ::-1]])
    A = sp.coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(k, k)).tocsr()
    A.data[:] = 1
    deg = np.asarray(A.sum(1)).ravel()
    unk = np.nonzero(~known)[0]
    out = vals.copy()
    if len(unk) and known.any():
        kn = np.nonzero(known)[0]
        L = (sp.diags(deg) - A).tocsr()
        Luu = L[unk][:, unk].tocsc() + sp.eye(len(unk)) * 1e-9
        Luk = L[unk][:, kn]
        for c in range(vals.shape[1]):
            out[unk, c] = spsolve(Luu, -Luk @ vals[kn, c])
    return out


def grow_fill(img, mask, steps=8):
    """the islands grown outward `steps` pixels with their own border colours (each new pixel the mean of its covered
    8 neighbours), then pull-push for the rest: a mip level's average at a seam reads the islands' own colours"""
    from scipy.ndimage import convolve
    a = img.astype(np.float32).copy()
    m = mask.copy()
    k = np.ones((3, 3), np.float32)
    for _ in range(steps):
        wsum = convolve(m.astype(np.float32), k, mode="constant")
        new = (~m) & (wsum > 0)
        if not new.any():
            break
        for c in range(a.shape[2]):
            s = convolve(a[..., c] * m, k, mode="constant")
            a[..., c] = np.where(new, s / np.maximum(wsum, 1e-9), a[..., c])
        m = m | new
    return tex_pad.pad_fill(a.clip(0, 255).astype(img.dtype), m)


def graph_dist(M, sources):
    """distance over the mesh's edges (welded) from the source welded vertices -> (k,)"""
    import scipy.sparse as sp
    from scipy.sparse.csgraph import dijkstra
    rep, k = weld(M["V"], 1e-5)
    Fw = rep[M["F"]]
    P = np.zeros((k, 3)); P[rep] = M["V"]
    e = np.concatenate([Fw[:, [0, 1]], Fw[:, [1, 2]], Fw[:, [2, 0]]])
    ln = np.linalg.norm(P[e[:, 0]] - P[e[:, 1]], axis=1) + 1e-9
    G = sp.coo_matrix((ln, (e[:, 0], e[:, 1])), shape=(k, k)).tocsr()
    src = np.nonzero(sources)[0]
    if not len(src):
        return np.full(k, np.inf)
    G2 = sp.vstack([sp.hstack([G, sp.csr_matrix((k, 1))]), sp.csr_matrix((np.full(len(src), 1e-9), (np.zeros(len(src), int), src)), shape=(1, k + 1))]).tocsr()
    d = dijkstra(G2, directed=False, indices=k)
    return d[:k]


def fill_hybrid(M, Tx, proj, own, a, detail=0.7, near=0.02, far=0.08):
    """unseen texels: near the seen part (a chin's underside, an armpit) the seen colours spread over them (Laplace)
    + the own fine detail; far from it (a back no picture shows) the own texture kept, its colour moved by the
    seen-minus-own difference spread the same way. Distance over the mesh, in model units (height ~1)."""
    w = (a > 0.5).astype(float) * a
    pv, known, tri = vertex_field(M, Tx, proj, w)
    dv, _, _ = vertex_field(M, Tx, proj - own, w)
    ov, _, _ = vertex_field(M, Tx, own, np.ones(len(own)), thresh=1e-6)
    pv = laplace_extend(M, pv, known)
    dv = laplace_extend(M, dv, known)
    dist = graph_dist(M, known)
    t = smoothstep(near, far, dist)
    b = Tx["bary"][..., None]
    lap = (pv[tri] * b).sum(1) + detail * (own - (ov[tri] * b).sum(1))
    off = own + (dv[tri] * b).sum(1)
    tt = (t[tri] * Tx["bary"]).sum(1)[:, None]
    return lap * (1 - tt) + off * tt


def pin_field(pins, sigma_min=12.0, sigma_max=160.0):
    """Hand fitting: pins [(sx, sy, dx, dy), ...] in the picture's pixels - the picture's point (sx, sy) is to land on
    the model at (dx, dy). -> D(q): for model points q (n,2) the picture point to read = q + D(q). Gaussian radial
    basis on the destinations (each pin's reach ~ 0.7 x the distance to its nearest neighbour, clamped), solved so every
    pin lands exactly; far from all pins nothing moves. A pin with s == d holds its place."""
    P = np.asarray(pins, float).reshape(-1, 4)
    if not len(P):
        return lambda q: np.zeros_like(q)
    dst, disp = P[:, 2:4], P[:, 0:2] - P[:, 2:4]
    n = len(P)
    if n > 1:
        dd = np.linalg.norm(dst[:, None] - dst[None], axis=2) + np.eye(n) * 1e9
        sig = np.clip(0.7 * dd.min(1), sigma_min, sigma_max)
    else:
        sig = np.array([sigma_max * 0.6])
    sig = np.maximum(sig, np.maximum(np.linalg.norm(disp, axis=1) * 1.2, sigma_min))   # (a long move needs room)
    Phi = np.exp(-(np.linalg.norm(dst[:, None] - dst[None], axis=2) ** 2) / (2 * sig[None] ** 2))
    alpha = np.linalg.solve(Phi + np.eye(n) * 1e-6, disp)

    def D(q):
        q = np.asarray(q, float)
        out = np.zeros_like(q)
        for k in range(n):
            out += alpha[k] * np.exp(-((q - dst[k]) ** 2).sum(1) / (2 * sig[k] ** 2))[:, None]
        return out
    return D


def delight(rgb, alpha, strength=0.6, sigma_frac=0.02, groups=5, soft=10.0):
    """the picture's painted light taken out: within each colour of it, the lightness minus (strength x) its own blurred
    lightness around that colour's mean (blur inside that colour, sigma = sigma_frac x the picture's height); colour
    (a, b) kept. The colours: the object's pixels' Lab a, b in `groups` (k-means) - a shadow darkens a colour, it does
    not turn it into another - each pixel belonging to them softly (by its distance to each, `soft` units of a, b; the
    shares smoothed over a few pixels): dark hair stays dark, light skin light, only the shading on each goes, and no
    edge where a cheek's tone turns into the chin's (the whole picture's mean once made dark hair pale and bright skin
    dull)"""
    from scipy.cluster.vq import kmeans2
    from scipy.ndimage import gaussian_filter
    from skimage import color
    if strength <= 0:
        return rgb
    lab_ = color.rgb2lab(rgb.astype(np.float64) / 255.0)
    obj = alpha > 0.5
    s = sigma_frac * rgb.shape[0]
    L = lab_[..., 0]
    ab = lab_[..., 1:][obj]
    if len(ab) < groups * 50:
        return rgb
    rng = np.random.default_rng(0)
    cent, _ = kmeans2(ab[rng.choice(len(ab), min(len(ab), 20000), replace=False)], groups, minit="++", seed=0)
    d2 = ((lab_[..., None, 1:] - cent[None, None]) ** 2).sum(-1)   # (H, W, k)
    w = np.exp(-(d2 - d2.min(-1, keepdims=True)) / (2 * soft ** 2)) * obj[..., None]
    w = np.stack([gaussian_filter(w[..., k], 2.0) for k in range(len(cent))], -1)
    w /= np.maximum(w.sum(-1, keepdims=True), 1e-9)
    w *= obj[..., None]
    corr = np.zeros_like(L)
    for k in range(len(cent)):
        wk = w[..., k]
        tot = wk.sum()
        if tot < 50:
            continue
        blur = gaussian_filter(L * wk, s) / np.maximum(gaussian_filter(wk, s), 1e-6)
        corr += wk * (blur - (L * wk).sum() / tot)
    lab_[..., 0] = np.clip(L - strength * corr * obj, 0, 100)
    return (np.clip(color.lab2rgb(lab_), 0, 1) * 255 + 0.5).astype(np.uint8)


def smooth_on_mesh(M, Tx, val, iters=40):
    """per-texel values averaged onto welded vertices, smoothed over the mesh (iters x neighbour mean), back to texels:
    a blur that never crosses into other UV islands"""
    import scipy.sparse as sp
    vv, known, tri = vertex_field(M, Tx, val, np.ones(len(val)), thresh=1e-6)
    rep, k = weld(M["V"], 1e-5)
    Fw = rep[M["F"]]
    e = np.concatenate([Fw[:, [0, 1]], Fw[:, [1, 2]], Fw[:, [2, 0]]])
    e = np.concatenate([e, e[:, ::-1]])
    A = sp.coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(k, k)).tocsr()
    A.data[:] = 1
    P = sp.diags(1 / np.maximum(np.asarray(A.sum(1)).ravel(), 1)) @ A
    for _ in range(iters):
        vv = 0.5 * vv + 0.5 * (P @ vv)
    return (vv[tri] * Tx["bary"][..., None]).sum(1)


def smooth_weighted(M, Tx, val, w, radius):
    """per-texel values blurred over the mesh where w says they are known (numerator and weight blurred alike), over
    about radius x the model's height: a view's colour's slow part. Texels with no known value near: their own."""
    import scipy.sparse as sp
    rep, k = weld(M["V"], 1e-5)
    tri = rep[M["F"]][Tx["fid"]]
    C = val.shape[1]
    acc = np.zeros((k, C)); ws = np.zeros(k)
    for c in range(3):
        wt = Tx["bary"][:, c] * w
        np.add.at(acc, tri[:, c], val * wt[:, None])
        np.add.at(ws, tri[:, c], wt)
    key = ("_smooth_P", k)
    if M.get(key) is None:
        Fw = rep[M["F"]]
        e = np.concatenate([Fw[:, [0, 1]], Fw[:, [1, 2]], Fw[:, [2, 0]]])
        V = M["V"]
        Vw = np.zeros((k, 3)); np.add.at(Vw, rep, V); Vw /= np.maximum(np.bincount(rep, minlength=k), 1)[:, None]
        edge = float(np.median(np.linalg.norm(Vw[e[:, 0]] - Vw[e[:, 1]], axis=1)))
        e = np.concatenate([e, e[:, ::-1]])
        A = sp.coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(k, k)).tocsr()
        A.data[:] = 1
        M[key] = (sp.diags(1 / np.maximum(np.asarray(A.sum(1)).ravel(), 1)) @ A, max(edge, 1e-9))
    P, edge = M[key]
    r = radius * float(np.ptp(M["V"][:, 1]))
    iters = int(np.clip(4 * (r / edge) ** 2, 4, 400))   # (a lazy neighbour mean spreads about edge x sqrt(iters / 4))
    for _ in range(iters):
        acc = 0.5 * acc + 0.5 * (P @ acc)
        ws = 0.5 * ws + 0.5 * (P @ ws)
    vv = acc / np.maximum(ws, 1e-9)[:, None]
    low = (vv[tri] * Tx["bary"][..., None]).sum(1)
    known = (ws[tri] * Tx["bary"]).sum(1) > 1e-6
    return np.where(known[:, None], low, val)


# ------------------------------------------------------------------ G: vertex normals after a Blender export
def set_normals(src_glb, out_glb):
    """the GLB with its NORMAL data replaced in place by normals averaged over welded positions (sf3d_tool.welded_normals;
    Blender's glTF export splits them along the UV seams again - blotchy faces). Returns the vertices written."""
    import sf3d_tool as T
    raw = Path(src_glb).read_bytes()
    j, bin_ = tex_pad.read_glb(raw)
    b2 = bytearray(bin_)
    done = 0
    for mesh in j.get("meshes", []):
        for p in mesh["primitives"]:
            a = p["attributes"]
            if "NORMAL" not in a or "indices" not in p or p.get("mode", 4) != 4:
                continue
            acc = j["accessors"][a["NORMAL"]]
            if acc.get("componentType") != 5126:
                continue
            v = tex_pad._accessor(j, bin_, a["POSITION"]).astype(np.float64)
            f = tex_pad._accessor(j, bin_, p["indices"]).reshape(-1, 3).astype(np.int64)
            old = tex_pad._accessor(j, bin_, a["NORMAL"]).astype(np.float64)
            N = T.welded_normals(v, f, fallback=old).astype(np.float32)
            bv = j["bufferViews"][acc["bufferView"]]
            start = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
            stride = bv.get("byteStride", 0) or 12
            if stride == 12:
                b2[start:start + 12 * len(N)] = N.tobytes()
            else:
                for k in range(len(N)):
                    b2[start + k * stride:start + k * stride + 12] = N[k].tobytes()
            done += len(N)
    jb = json.dumps(j, separators=(",", ":"), ensure_ascii=False).encode()
    jb += b" " * (-len(jb) % 4)
    b2 = bytes(b2) + b"\0" * (-len(b2) % 4)
    body = struct.pack("<II", len(jb), 0x4E4F534A) + jb + struct.pack("<II", len(b2), 0x004E4942) + b2
    Path(out_glb).write_bytes(struct.pack("<III", 0x46546C67, 2, 12 + len(body)) + body)
    return done


# ------------------------------------------------------------------ A: the pictures projected
def project(glb, out, pics, mirror=False, res=None, c0=0.1, c1=0.55, sharp=4.0, prio=None, delight_k=0.0, pins=None,
            cams=None, mr_smooth=True, detail=0.7, log=None, skin_warp=None, brush=None, face=None, seam=0.06, ai=None,
            brush3d=None, level=True, fields=None, ear_fids=None,
            seam_pow=2.0, keep_fids=None):
    """pics: {view: path or ("flip", path)}; cams: {view: (s, tx, ty)} already fitted (else fitted here);
    pins: {view: [(sx, sy, dx, dy), ...]}; keep_fids: faces no picture paints (the fingers' cut walls, a slot narrower
    than the visibility's tolerance: the finger in front would print on them) - they take the colours round them.
    -> info {views: {view: {iou, cam, ...}}, seconds, coverage}"""
    say = log or (lambda *_: None)
    prio = {"front": 1.0, "back": 0.85, "left": 0.6, "right": 0.6, "top": 0.55, **{v: 1.4 for v in HEAD_VIEWS},
            **{v: 1.4 for v in pics if is_closeup(v)}, **(prio or {})}
    T = {}
    t0 = time.time()
    M = load(glb)
    if M["tex"] is None:
        raise RuntimeError("the model has no colour texture to paint")
    H0, W0 = M["tex"].shape[:2]
    R = res or max(W0, 2048)
    Tx = texels(M, R, R)
    T["texels"] = round(time.time() - t0, 1)
    pos0, nrm0 = Tx["pos"], Tx["nrm"]
    if skin_warp:   # (pins on the skins: each texel reads the pictures where its skin point was dragged from)
        if skin_warp.get("head"):
            moved = skin_move(pos0, nrm0, *skin_warp["head"])
            if moved is not None:
                Tx["pos"], Tx["nrm"] = moved
        if skin_warp.get("ears"):   # (an ear's texels from their own place, over what the head's pins did)
            moved = ears_move(pos0, nrm0, Tx["fid"], *skin_warp["ears"])
            if moved is not None:
                on, P2, N2 = moved
                Tx["pos"] = Tx["pos"].copy(); Tx["nrm"] = Tx["nrm"].copy()
                Tx["pos"][on], Tx["nrm"][on] = P2, N2
        for bw in skin_warp.get("body") or []:   # (the torso, the arms, the legs: each part's texels by its face)
            moved = body_move(pos0, nrm0, Tx["fid"], *bw)
            if moved is not None:
                on, P2, N2 = moved
                Tx["pos"] = Tx["pos"].copy(); Tx["nrm"] = Tx["nrm"].copy()
                Tx["pos"][on], Tx["nrm"][on] = P2, N2
    only = brush_apply(Tx, pos0, nrm0, brush, M) if brush else None   # (the strokes painted on the skins)
    if brush3d:   # (and those painted on the model itself: over them)
        only = brush3d_apply(pos0, brush3d, only)
    pics = dict(pics)
    if mirror and "left" in pics and "right" not in pics:
        pics["right"] = ("flip", pics["left"])
    if mirror and "right" in pics and "left" not in pics:
        pics["left"] = ("flip", pics["right"])
    views = [v for v in ORDER if v in pics] + sorted(v for v in pics if v not in ORDER)   # (close-ups last)
    acc_c = np.zeros((len(Tx["idx"]), 3)); acc_w = np.zeros(len(Tx["idx"]))
    per_view = []
    feat = None   # (how much each texel is a feature the face field moved: the other views leave it to the front)
    is_ear = None
    info = {"views": {}, "sharp": sharp, "delight": delight_k}
    hint = None
    for v in views:
        t = time.time()
        src = pics[v]
        flip = isinstance(src, tuple)
        rgb_, a = pic_alpha(src[1] if flip else src)
        if flip:
            rgb_, a = rgb_[:, ::-1].copy(), a[:, ::-1].copy()
        if delight_k > 0:
            rgb_ = delight(rgb_, a, delight_k)
        if cams and cams.get(v):
            cam = tuple(cams[v]); iou = None
            zb = silhouette(M, v, cam, a.shape[1], a.shape[0])
        else:
            say(f"fit {v}")
            cam, iou, zb = fit_view(M, v, a, scale_hint=hint)
        hint = hint or cam[0]
        w, xy = view_weights(Tx, v, cam, zb, a, c0=c0, c1=c1)
        if keep_fids is not None and len(keep_fids) == len(M["F"]):
            w = np.where(keep_fids[Tx["fid"]], 0.0, w)
        if only is not None:   # («only this picture» painted: the other views do not paint there)
            w = np.where((only[0] < 0) | (only[0] == VCODE.get(v, -2)), w, w * (1 - only[1]))
        vp = (pins or {}).get(v)
        if flip and not vp and (pins or {}).get("left" if v == "right" else "right"):
            Wp = a.shape[1]   # the mirrored side: the other side's pins mirrored with its picture
            vp = [(Wp - sx, sy, Wp - dx, dy) for sx, sy, dx, dy in pins["left" if v == "right" else "right"]]
        ffv = (fields or {}).get(v)
        if ffv is None and v == "front" and face is not None:
            ffv = [face]
        if ffv:   # (the face fitted by its points, the ears moved whole, then the pins over them)
            if v == "front":   # (even where the front sees it badly - a nose wing's side: the skin round fills it)
                feat = field_at(ffv, xy, "R")
            xy = reads(xy, ffv, vp)
            w = w * smoothstep(0.3, 0.9, sample(a.astype(np.float32), xy))   # (moved onto the background: not painted)
            for f_ in ffv:   # (the picture's ear paints the model's ear only: no ear printed on the head round it)
                em = f_.get("ear_mask") if isinstance(f_, dict) else None
                if em is not None and ear_fids is not None:
                    if is_ear is None:
                        is_ear = np.isin(Tx["fid"], ear_fids)
                    ix = np.clip((xy[:, 0] / 4).astype(int), 0, em.shape[1] - 1)
                    iy = np.clip((xy[:, 1] / 4).astype(int), 0, em.shape[0] - 1)
                    w = w * np.where(is_ear, 1.0, 1.0 - em[iy, ix])
                    if f_.get("ear_off"):   # (the model's ear seen edge on here: the other views paint it)
                        w = np.where(is_ear, 0.0, w)
        elif vp:
            xy = xy + pin_field(vp)(xy)
        if feat is not None and v != "front" and not is_closeup(v):   # (a close-up: drawn from the model itself)
            w = w * (1 - feat)
        pre = sample(rgb_.astype(np.float32) * a[..., None], xy)   # (premultiplied: the background never mixes in)
        col = lab((pre / np.maximum(sample(a.astype(np.float32), xy), 1e-3)[:, None]).clip(0, 255))
        shift = [0, 0, 0]
        if acc_w.max() > 0:   # pulled to the colours already laid where they overlap
            ov = (w > 0.3) & (acc_w > 0.3)
            if ov.sum() > 200:
                shift = (acc_c[ov] / acc_w[ov, None] - col[ov]).mean(0)
                col = col + shift
        acc_c += col * w[:, None]; acc_w += w
        per_view.append((v, w, col))
        info["views"][v] = {"iou": None if iou is None else round(iou, 3), "cam": [round(float(x), 3) for x in cam],
                            "flip": flip, "pins": len(vp or []), "seconds": round(time.time() - t, 1)}
    if not per_view:
        if only is None:
            raise RuntimeError("no pictures")
        return _brush_only(glb, out, M, Tx, R, W0, H0, pos0, nrm0, only, info, T, t0)
    t = time.time()
    if level and len(per_view) > 1:   # (the pictures' light evened out where they meet)
        info["level"] = seam_level(M, Tx, per_view)
        T["level"] = round(time.time() - t, 1)
        t = time.time()
    # each texel mostly from its best view: an even mix of two pictures whose features sit a little apart doubles them
    ws = np.stack([(prio.get(v, 1.0) * w) ** sharp for v, w, _ in per_view])
    cols = np.stack([c for _, _, c in per_view])
    if seam > 0 and len(per_view) > 1:
        # two bands: the colour's slow part (tone, shade) mixed softly over a band about seam x the model's height
        # wide, so the pictures' shades meet without a line; its detail (pores, brows, lids) from the best view
        # sharply, so nothing doubles
        lows = np.stack([smooth_weighted(M, Tx, c, w, seam) for _, w, c in per_view])
        wl = np.stack([(prio.get(v, 1.0) * w) ** seam_pow for v, w, _ in per_view])   # (a grazing view adds little)
        low = np.einsum("vn,vnc->nc", wl, lows) / np.maximum(wl.sum(0), 1e-12)[:, None]
        high = np.einsum("vn,vnc->nc", ws, cols - lows) / np.maximum(ws.sum(0), 1e-12)[:, None]
        proj = low + high
        info["seam"] = seam
    else:
        proj = np.einsum("vn,vnc->nc", ws, cols) / np.maximum(ws.sum(0), 1e-12)[:, None]
    a_ = np.clip(acc_w, 0, 1)
    uvpix = np.stack([(Tx["idx"] % R + 0.5) * W0 / R, (Tx["idx"] // R + 0.5) * H0 / R], 1)
    own = lab(sample(M["tex"].astype(np.float32), uvpix).clip(0, 255))
    own2 = fill_hybrid(M, Tx, proj, own, a_, detail=detail)
    final = proj * a_[:, None] + own2 * (1 - a_[:, None])
    if ai:   # (a skin painted by an AI where no picture sees: its fine detail on the tone round it - no seam in tone)
        n = len(final)
        lowF = None
        for view_, sp_, faces_, rgba_ in ai:
            ids, q = skin_coords(view_, sp_, faces_, pos0, nrm0, Tx["fid"], M)
            if not len(ids):
                continue
            m = sample(rgba_[..., 3].astype(np.float32), q) / 255
            sel = m > 0.002
            if not sel.any():
                continue
            mm = np.zeros(n); mm[ids[sel]] = m[sel]
            ca = np.zeros((n, 3)); ca[ids[sel]] = lab(sample(rgba_[..., :3].astype(np.float32), q[sel]).clip(0, 255))
            if lowF is None:
                lowF = smooth_weighted(M, Tx, final, np.ones(n), 0.015)
            hi = ca - smooth_weighted(M, Tx, ca, mm, 0.015)
            on = mm > 0
            final[on] = final[on] * (1 - mm[on, None]) + (lowF[on] + hi[on]) * mm[on, None]
            info.setdefault("ai", []).append(view_)
    if only is not None and len(only) > 5 and only[5]:   # (the stamp: the skin there copied as it is)
        final = clone_apply(final, pos0, nrm0, only[5])
        info["clone"] = int(sum(len(c[0]) for c in only[5]))
    if only is not None and len(only) > 4 and (only[4] > 0).any():   # (after the stamp: a stamp's tone fitted to the
        final = blend_membrane(M, Tx, final, only[4])                 # skin round it, «blend» over a stamped patch)
        info["blend"] = int((only[4] > 0).sum())
    if only is not None and (only[3] > 0).any():   # («tone from here»: that colour, the skin's own pattern kept on it)
        final = tone_apply(M, Tx, final, only[2], only[3])
        info["tone"] = int((only[3] > 0).sum())
    # the unwrap's stretched faces (a seam's sliver at the crown over the arm's island): their texels keep the texture's
    # own colour - painted by their place on the model, the stamp at the crown painted the arm (the user, 2026-12-10)
    st_ = _stretched(M, R)[Tx["fid"]]
    if st_.any():
        final[st_] = own[st_]
        info["stretched_texels"] = int(st_.sum())
    img = np.zeros((R * R, 3), np.uint8)
    img[Tx["idx"]] = rgb(final)
    mask = np.zeros(R * R, bool); mask[Tx["idx"]] = True
    filled = grow_fill(img.reshape(R, R, 3), mask.reshape(R, R))
    images = {M["base_img"]: Image.fromarray(filled)}
    if M["mr"] is not None and mr_smooth:
        # the generator's metal/roughness map follows ITS painted features (TRELLIS: glossy wet eyes where it drew
        # them): where the pictures paint, those local spots are smoothed away over the mesh, material zones kept
        Hm, Wm = M["mr"].shape[:2]
        mrv = sample(M["mr"].astype(np.float32), np.stack([(Tx["idx"] % R + 0.5) * Wm / R, (Tx["idx"] // R + 0.5) * Hm / R], 1))
        mr2 = mrv * (1 - a_[:, None]) + smooth_on_mesh(M, Tx, mrv, iters=60) * a_[:, None]
        mimg = np.zeros((R * R, 3), np.uint8); mimg[Tx["idx"]] = mr2.clip(0, 255).astype(np.uint8)
        images[M["mr_img"]] = Image.fromarray(grow_fill(mimg.reshape(R, R, 3), mask.reshape(R, R)))
    T["blend"] = round(time.time() - t, 1)
    save_images(glb, out, images)
    T["total"] = round(time.time() - t0, 1)
    info["seconds"] = T
    info["coverage"] = round(float((a_ > 0.5).mean()), 3)
    return info


def matte(glb, out, k: float) -> dict:
    """«Матовый материал» (0..1): what an image-to-3D generator lays over its colour - and what made a ready goblin
    look cheaply textured under light while its colour alone, unlit, looked right (the user, 2026-12-10): its normal
    map (a relief it made up: a lumpy face) weakened, its roughness map's glossy islands (wet, plastic spots on the
    cheeks) drawn to an even matte, the non-metal parts' metalness taken out (a buckle, a blade stay metal), and the
    colour's darkening factor (0.8) back to 1. k = 1: the normal map at a fifth, the roughness all at its matte level."""
    k = float(min(1.0, max(0.0, k)))
    M = load(glb)
    info = {"k": k}
    images = {}
    if M["mr"] is not None and M["mr_img"] is not None:
        mr = M["mr"].astype(np.float32)
        r, m = mr[..., 1], mr[..., 2]
        metal = m > 128
        target = max(float(np.median(r[~metal])) if (~metal).any() else 190.0, 0.75 * 255)
        mr[..., 1] = np.where(metal, r, r + (target - r) * k)
        mr[..., 2] = np.where(metal, m, m * (1 - k))
        images[M["mr_img"]] = Image.fromarray(mr.clip(0, 255).astype(np.uint8))
        info.update(rough_from=round(float(r[~metal].mean()) / 255, 3), rough_to=round(target / 255, 3),
                    metal_share=round(float(metal.mean()), 4))

    def patch(j):
        for mat in j.get("materials", []):
            pbr = mat.setdefault("pbrMetallicRoughness", {})
            f = pbr.get("baseColorFactor")
            if f:
                pbr["baseColorFactor"] = [x + (1 - x) * k for x in f[:3]] + list(f[3:])
            if "normalTexture" in mat:
                mat["normalTexture"]["scale"] = round(float(mat["normalTexture"].get("scale", 1.0)) * (1 - 0.8 * k), 3)
                info["normal_scale"] = mat["normalTexture"]["scale"]
    save_images(glb, out, images, patch=patch)
    return info


def _stretched(M, R):
    """the faces a generator's unwrap stretches across the atlas (a seam's sliver: a few mm on the model, a third of
    the texture wide): their texels lie over other islands - painting them paints those"""
    F, V, UV = M["F"], M["V"], M["UV"]
    p2 = np.stack([UV[:, 0] * R, UV[:, 1] * R], 1)[F]
    a_uv = 0.5 * np.abs(np.cross(p2[:, 1] - p2[:, 0], p2[:, 2] - p2[:, 0]))
    a_3d = 0.5 * np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1)
    ok = a_3d > 0
    dens = np.median(a_uv[ok] / a_3d[ok]) if ok.any() else 0.0
    return (a_uv > 20 * dens * np.maximum(a_3d, 1e-12)) | (a_uv > 2e-3 * R * R)


def recolor_faces(glb, out, fids, k=24) -> int:
    """These faces' colour from the faces round them: each of their texels the mean of the nearest other texels on the
    model (by 3D distance, those facing about the same way - not the scalp under the hair), 1/d² weighted. For the
    faces «Заделать дыры» turned back: Tripo painted them as a patchwork (they were inside out), and the user would
    have a hole «залит цветом окружающих треугольников» (2026-12-10). Returns the texels painted (0: nothing written)."""
    from scipy.spatial import cKDTree
    M = load(glb)
    if M["tex"] is None or not len(fids):
        return 0
    H0, W0 = M["tex"].shape[:2]
    Tx = texels(M, W0, H0)
    bad = np.zeros(len(M["F"]), bool)
    bad[np.asarray(fids, int)] = True
    bad_t = bad[Tx["fid"]]
    keep = ~bad_t & ~_stretched(M, W0)[Tx["fid"]]
    sel = np.nonzero(bad_t & ~_stretched(M, W0)[Tx["fid"]])[0]
    if not len(sel) or not keep.any():
        return 0
    tex = M["tex"][..., :3].astype(np.float32).reshape(-1, 3)
    gi = np.nonzero(keep)[0]
    tree = cKDTree(Tx["pos"][gi])
    d, j = tree.query(Tx["pos"][sel], k=k)
    g = gi[j]
    face = np.einsum("nkc,nc->nk", Tx["nrm"][g], Tx["nrm"][sel]) > 0.3   # (the same side of the hair, not the scalp)
    w = face / np.maximum(d, 1e-5) ** 2
    w[w.sum(1) == 0] = 1.0 / np.maximum(d[w.sum(1) == 0], 1e-5) ** 2   # (none facing so: the nearest anyway)
    col = np.einsum("nk,nkc->nc", w, tex[Tx["idx"][g]]) / w.sum(1, keepdims=True)
    img = tex.copy()
    img[Tx["idx"][sel]] = col
    save_images(glb, out, {M["base_img"]: Image.fromarray(img.reshape(H0, W0, 3).clip(0, 255).astype(np.uint8))})
    return int(len(sel))


def _brush_only(glb, out, M, Tx, R, W0, H0, pos0, nrm0, only, info, T, t0):
    """the strokes painted on the model with no picture to project (a ready character has none): its own texture
    with the stamp, «blend» and «tone from here» laid on it, the texels nothing painted kept as they were. «Применить»
    skipped the strokes when there was no picture (the user, 2026-12-10: «покрасил волосы сзади нажал применить но
    ничего не поменялось»)."""
    t = time.time()
    uvpix = np.stack([(Tx["idx"] % R + 0.5) * W0 / R, (Tx["idx"] // R + 0.5) * H0 / R], 1)
    own = lab(sample(M["tex"].astype(np.float32), uvpix).clip(0, 255))
    final = own.copy()
    if len(only) > 5 and only[5]:
        final = clone_apply(final, pos0, nrm0, only[5])
        info["clone"] = int(sum(len(c[0]) for c in only[5]))
    if len(only) > 4 and (only[4] > 0).any():
        final = blend_membrane(M, Tx, final, only[4])
        info["blend"] = int((only[4] > 0).sum())
    if (only[3] > 0).any():
        final = tone_apply(M, Tx, final, only[2], only[3])
        info["tone"] = int((only[3] > 0).sum())
    changed = np.abs(final - own).max(1) > 1e-4
    # a generator's unwrap has a few faces stretched across the whole atlas (a seam's sliver: a few mm on the model,
    # a third of the texture wide); their texels lie over other islands and the tone of the back of the head was
    # spread in wedges over the dress and the face. Those faces keep the texture under them as it is.
    stretched = _stretched(M, R)
    changed &= ~stretched[Tx["fid"]]
    info["stretched_faces"] = int(stretched.sum())
    base = Image.fromarray(M["tex"][..., :3].astype(np.uint8))
    img = np.asarray(base if (W0, H0) == (R, R) else base.resize((R, R), Image.LANCZOS)).reshape(R * R, 3).copy()
    img[Tx["idx"][changed]] = rgb(final[changed])
    save_images(glb, out, {M["base_img"]: Image.fromarray(img.reshape(R, R, 3))})
    T["blend"] = round(time.time() - t, 1)
    T["total"] = round(time.time() - t0, 1)
    info.update(seconds=T, coverage=0.0, brush_only=True, painted=int(changed.sum()))
    return info


# ------------------------------------------------------------------ the pins editor's picture of the model
def shade_render(M, view, cam, W, H):
    """the model from that view as the fitted camera sees it, grey and lit from the front-top (RGBA, clear background):
    what the pins are laid on"""
    P2, z = project_pts(M["V"], view, cam)
    fid, bary, zb = raster(P2, M["F"], W, H, z=z)
    ok = fid >= 0
    N = M.get("N")
    if N is None:
        N = M["N"] = smooth_normals(M["V"], M["F"])
    n = (N[M["F"][fid[ok]]] * bary[ok][..., None]).sum(1)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    d, r, u = view_axes(view)
    L = d + 0.7 * u + 0.35 * r
    L /= np.linalg.norm(L)
    sh = 0.22 + 0.78 * np.clip(n @ L, 0, 1) ** 0.9
    out = np.zeros((H, W, 4), np.uint8)
    g = (sh * 225).clip(0, 255).astype(np.uint8)
    out[ok, 0] = g; out[ok, 1] = g; out[ok, 2] = (g * 1.03).clip(0, 255).astype(np.uint8); out[ok, 3] = 255
    return Image.fromarray(out, "RGBA")


def relief_lines(h, scale, size, facing=None, min_facing=0.35):
    """the model's relief as lines, to see over the picture where the nose, the lips, the eye sockets are: h (H, W) the
    surface's height in model units (along the radius on a skin, towards the camera in a view; NaN off the model),
    scale = pixels per model unit, size = the model's height. Its detail (h minus h smoothed over 1.5 % of the model's
    height) drawn as height lines every 0.25 %: orange where it stands out (a nose, lips, brows, an ear's rim), blue
    where it sinks (eye sockets, nostrils, the mouth's line); white: steps in the surface (an ear's edge over the head)
    and the model's edge. Each line with a dark rim. Only the first 4 lines of a bump (an ear standing far out would be
    a solid blot of them), none where the surface turns away from the way h is measured (facing < min_facing: the
    top of the head on its skin; in a view 0.65 - a limb's sides curve away there and every limb got a blue rim).
    -> RGBA image"""
    from scipy.ndimage import binary_dilation, gaussian_filter
    ok = np.isfinite(h)
    H, W = h.shape
    img = np.zeros((H, W, 4), np.uint8)
    if not ok.any():
        return Image.fromarray(img, "RGBA")
    h0 = np.where(ok, h, 0.0)
    okf = ok.astype(np.float64)

    def blur(sig):   # (inside the model only: normalised by the blurred mask)
        return gaussian_filter(h0, sig) / np.maximum(gaussian_filter(okf, sig), 1e-6)
    hs = blur(max(1.0, 0.0006 * size * scale))
    det = hs - blur(max(4.0, 0.015 * size * scale))
    step = 0.0025 * size
    lev = np.floor(det / step).astype(np.int64)
    lev[~ok] = 0
    fine = ok if facing is None else ok & (np.nan_to_num(facing, nan=0.0) > min_facing)
    iso = np.zeros((H, W), bool)
    weak = np.zeros((H, W), bool)
    for a, b in (((slice(None), slice(1, None)), (slice(None), slice(None, -1))),
                 ((slice(1, None), slice(None)), (slice(None, -1), slice(None)))):
        lo, hi = np.minimum(lev[a], lev[b]), np.maximum(lev[a], lev[b])
        # (not the zero line, -1 | 0: it wanders over every flat patch; not past the 4th line out or in; the first
        # line out and in drawn faint: on a broad gentle swell it wanders too)
        ch = (lo != hi) & fine[a] & fine[b] & ~((lo == -1) & (hi == 0)) & (hi <= 4) & (lo >= -5)
        first = ((lo == 0) & (hi == 1)) | ((lo == -2) & (hi == -1))
        iso[b] |= ch & ~first
        weak[b] |= ch & first
    # steps: neighbours far apart in height; the model's edge
    gy, gx = np.gradient(np.where(ok, hs, np.nan))
    # (a step: more than 0.4 % of the model's height between neighbours, and steeper than 80 degrees - in a view the
    # sides turning away from the camera are steep without any step)
    jump = np.nan_to_num(np.hypot(gx, gy), nan=0.0) > max(0.004 * size, 6.0 / scale)
    edge = ok & binary_dilation(~ok, iterations=1)
    white = jump | edge
    wk = binary_dilation(weak, iterations=1)
    img[wk & (det > 0)] = (255, 170, 60, 110)
    img[wk & (det <= 0)] = (80, 210, 255, 110)
    core = binary_dilation(iso | white, iterations=1)
    rim = binary_dilation(core, iterations=1) & ~core
    img[rim] = (20, 24, 30, 150)
    up = core & (det > 0)
    img[up] = (255, 170, 60, 235)
    img[core & ~up] = (80, 210, 255, 235)
    img[binary_dilation(white, iterations=1)] = (250, 250, 250, 220)
    return Image.fromarray(img, "RGBA")


def skin_height(view, xyz, prm, nrm):
    """a skin's surface height for relief_lines: along the cylinder's radius (the head, the torso, an arm, a leg), along
    the panel's facing side (an ear) -> (h, pixels per model unit, facing = the normal along that way)"""
    ok = np.isfinite(xyz[..., 0])
    h = np.full(ok.shape, np.nan)
    fc = np.zeros(ok.shape)
    Hh, Ww = ok.shape
    yy, xx = np.mgrid[0:Hh, 0:Ww] + 0.5

    def radial(m, R, a=None):
        if a is not None:
            R = R - (R @ a)[:, None] * a
        r = np.linalg.norm(R, axis=1)
        h[m] = r
        fc[m] = (nrm[m] * R).sum(1) / np.maximum(r, 1e-9)
    if view == "skin_head":
        R = xyz[ok].astype(np.float64) - [prm["cx"], 0.0, prm["cz"]]
        R[:, 1] = 0
        radial(ok, R)
        return h, prm["scale"], fc
    if view == "skin_ears":
        P = prm["P"]
        for e in prm["ears"].values():
            c, Nn = np.asarray(e["c"]), np.asarray(e["N"])
            for side, sgn in (("front", 1.0), ("back", -1.0)):
                x0 = e["cx"][side] - P / 2
                m = ok & (xx >= x0) & (xx < x0 + P)
                h[m] = sgn * ((xyz[m] - c) @ Nn)
                fc[m] = sgn * (nrm[m] @ Nn)
        return h, float(np.mean([e["sc"] for e in prm["ears"].values()])), fc
    for p in prm["parts"].values():
        x0, y0, x1, y1 = p["rect"]
        m = ok & (xx >= x0) & (xx < x1) & (yy >= y0) & (yy < y1)
        O, a = np.asarray(p["O"], float), np.asarray(p["a"], float)
        radial(m, xyz[m].astype(np.float64) - O, a)
    return h, float(np.mean([p["s"] for p in prm["parts"].values()])), fc


def view_lines(M, view, cam, W, H):
    """relief_lines for a picture's view: the height towards the fitted camera"""
    P2, z = project_pts(M["V"], view, cam)
    fid, bary, zb = raster(P2, M["F"], W, H, z=z)
    ok = fid >= 0
    h = np.where(ok, zb, np.nan)
    N = M.get("N")
    if N is None:
        N = M["N"] = smooth_normals(M["V"], M["F"])
    fc = np.zeros((H, W))
    n = (N[M["F"][fid[ok]]] * bary[ok][..., None]).sum(1)
    fc[ok] = (n @ view_axes(view)[0]) / np.maximum(np.linalg.norm(n, axis=1), 1e-9)
    return relief_lines(h, cam[0], float(np.ptp(M["V"][:, 1])), fc, min_facing=0.65)


# ------------------------------------------------------------------ C: which half to keep
def picture_asymmetry(M, path, cam):
    """how much the front picture differs from itself mirrored about the model's middle line: the share of the
    object's pixels whose colour (Lab, blurred 3 px so a pixel's shift does not count) differs from their mirrored
    mate's by more than 12 - a one-shoulder rag, patches of different colours, a bag at one side. Measured: plain
    goblins 0.07 and 0.14, a goblin in asymmetric rags 0.38"""
    from scipy.ndimage import gaussian_filter
    rgb, a = pic_alpha(path)
    H, W = a.shape
    xm = cam[1] + cam[0] * (M["V"][:, 0].max() + M["V"][:, 0].min()) / 2
    L = lab(rgb.reshape(-1, 3).astype(np.float32)).reshape(H, W, 3)
    L = np.stack([gaussian_filter(L[..., c], 3) for c in range(3)], -1)
    xr = np.round(2 * xm - np.arange(W)).astype(int)
    ok = (xr >= 0) & (xr < W)
    m = a > 0.5
    Lm = np.zeros_like(L)
    mm = np.zeros_like(m)
    Lm[:, ok] = L[:, xr[ok]]
    mm[:, ok] = m[:, xr[ok]]
    both = m & mm
    if not both.any():
        return 0.0
    return round(float((np.linalg.norm(L - Lm, axis=2)[both] > 12).mean()), 3)


ASYM_SKIP = 0.25   # («auto» symmetry: a front picture more asymmetric than this keeps both halves as they are)


def pick_half(M, alpha, cam):
    """the half (pos = the model's own left, +X / neg) whose front silhouette matches the concept better"""
    zb = silhouette(M, "front", cam, alpha.shape[1], alpha.shape[0])
    sil = np.isfinite(zb)
    mask = main_mask(alpha)
    xm = int(round(cam[1] + cam[0] * (M["V"][:, 0].max() + M["V"][:, 0].min()) / 2))
    res = {}
    for name, sl in (("neg", np.s_[:, :xm]), ("pos", np.s_[:, xm:])):   # front: image right = the model's +X
        s, m = sil[sl], mask[sl]
        res[name] = round(float((s & m).sum() / max((s | m).sum(), 1)), 4)
    return max(res, key=res.get), res


# ------------------------------------------------------------------ D: the dense mesh ready for the bake
def prepare_high(raw_mesh, shape_glb, final_glb, out_ply, zup=False):
    """the generator's dense mesh moved where the draft is (Hunyuan: shape.glb -> the draft by their boxes: one scale,
    the centres), crumbs (< 300 faces) and pieces outside the draft's box dropped -> PLY"""
    import trimesh
    m = trimesh.load(str(raw_mesh), force="mesh", process=False)
    comps = trimesh.graph.connected_component_labels(m.face_adjacency, node_count=len(m.faces))
    cnt = np.bincount(comps)
    m.update_faces(cnt[comps] >= 300)
    m.remove_unreferenced_vertices()
    v = np.asarray(m.vertices, float)
    if zup:
        v = np.stack([v[:, 0], v[:, 2], -v[:, 1]], 1)
    A = np.asarray(trimesh.load(str(shape_glb), force="mesh", process=False).vertices, float)
    B = load(final_glb)["V"]
    s = (B[:, 1].max() - B[:, 1].min()) / (A[:, 1].max() - A[:, 1].min())
    t = (B.max(0) + B.min(0)) / 2 - s * (A.max(0) + A.min(0)) / 2
    v = v * s + t
    lo, hi = B.min(0), B.max(0)
    pad = 0.02 * (hi - lo).max()
    mm = trimesh.Trimesh(v, m.faces, process=False)
    comps = trimesh.graph.connected_component_labels(mm.face_adjacency, node_count=len(mm.faces))
    fc = v[mm.faces].mean(1)
    inside = np.array([bool(((fc[comps == c].mean(0) > lo - pad) & (fc[comps == c].mean(0) < hi + pad)).all())
                       for c in range(comps.max() + 1)])
    mm.update_faces(inside[comps])
    mm.remove_unreferenced_vertices()
    mm.export(str(out_ply))
    return {"faces": int(len(mm.faces)), "scale": round(float(s), 5)}


# ------------------------------------------------------------------ the draft, its pictures, its state
def improve_root(cfg) -> Path:
    """work_dir/improve - or the web's own root for a released model (web/improve.py: «improve_root» in cfg, so a
    character in export and a draft of its name never share a state)"""
    return Path(cfg.get("improve_root") or Path(cfg["work_dir"]) / "improve")


def improve_dir(cfg, cat, stem) -> Path:
    d = improve_root(cfg) / cat / stem
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_state(d: Path) -> dict:
    p = d / "state.json"
    if p.exists():
        try:
            st = json.loads(p.read_text(encoding="utf-8"))
            for name, c in (st.get("codex") or {}).items():   # (the user's close-ups: their directions known)
                if name.startswith("cu") and c.get("dir"):
                    VIEWS.setdefault(name, tuple(c["dir"]))
            return st
        except Exception:  # noqa: BLE001
            pass
    return {"pictures": {}, "pins": {}, "cams": {}, "codex": {}, "options": {}}


def save_state(d: Path, st: dict):
    (d / "state.json").write_text(json.dumps(st, indent=1, ensure_ascii=False), encoding="utf-8")


def source_pictures(info: dict) -> dict:
    """the pictures the draft was made from, by view: Hunyuan's prepared views (cut, RGBA), TRELLIS's cut picture
    (raw_cutout.png), SF3D's input.png; else the source file itself as the front"""
    src = Path(info.get("source") or "")
    out = {}
    if src.is_dir():
        for v in VIEWS:
            for name in (f"view_{v}.png", f"source_{v}.png"):
                if (src / name).exists():
                    out[v] = str(src / name)
                    break
    elif src.is_file():
        for name in ("raw_cutout.png", "input.png"):
            if (src.parent / name).exists():
                out["front"] = str(src.parent / name)
                break
        out.setdefault("front", str(src))
    return out


def engine_of(info: dict) -> str:
    e = str(info.get("engine") or "")
    return ("hunyuan" if e.startswith("hunyuan") else "trellis" if e.startswith("trellis")
            else e if e in ("pixal3d", "tripo") else "sf3d")   # (only «hunyuan» changes what Improve does)


def raw_mesh_of(info: dict):
    """the dense mesh the relief (D) is baked from and the shape it was made over (its box puts it on the draft):
    Direct3D-V3's «shape detail» (direct3d_engine.py: info["detail"], any engine's draft) first, then Hunyuan's own
    (hy_pipeline keeps shape_raw.ply since 2026-11-27) and its simplified shape.glb"""
    det = info.get("detail") or {}
    if det.get("raw") and det.get("shape") and Path(det["raw"]).exists() and Path(det["shape"]).exists():
        return Path(det["raw"]), Path(det["shape"])
    src = Path(info.get("source") or "")
    if src.is_dir() and (src / "shape_raw.ply").exists() and (src / "shape.glb").exists():
        return src / "shape_raw.ply", src / "shape.glb"
    return None


def pictures(st: dict, info: dict) -> dict:
    """{view: {"path", "kind": concept | codex | upload}}: the draft's own pictures, then the user's (uploaded, Codex
    accepted) over them; a picture the user removed stays out ("off")"""
    out = {v: {"path": p, "kind": "concept"} for v, p in source_pictures(info).items()}
    for v, x in (st.get("pictures") or {}).items():
        if x.get("kind") == "off":
            out.pop(v, None)
        elif x.get("path") and Path(x["path"]).exists():
            out[v] = {"path": x["path"], "kind": x.get("kind", "upload")}
    return out


def defaults(info: dict, pics: dict, has_raw: bool) -> dict:
    cat = info.get("category") or ""
    char = cat in ("character", "creature")
    return {"project": True, "mirror": cat == "character", "sharp": 4.0, "delight": 0.0, "face": char,
            "sym": "auto" if cat == "character" else "off", "relief": bool(has_raw), "seam": 0.06, "level": True,
            "unshade": 0.0, "uv": False, "matte": 0.0,
            "codex_missing": [v for v in VIEWS if v not in pics and not is_closeup(v) and not (v == "right" and "left" in pics and char)
                              and not (v == "left" and "right" in pics and char)] if char else []}


def _pic_key(glb: Path, pic: str) -> str:
    p = Path(pic)
    return f"{glb.stat().st_mtime_ns}|{p}|{p.stat().st_mtime_ns if p.exists() else 0}"


def fitted(d: Path, st: dict, base: Path, view: str, pic: str, M=None, flip=False):
    """the view's camera fitted on the picture, cached by the base model's and the picture's times"""
    hc = (st.get("codex") or {}).get(view) or {}
    if is_closeup(view) and hc.get("cam"):   # (a close-up: its camera is the render's own)
        return tuple(hc["cam"]), 1.0, M
    key = _pic_key(base, pic) + ("|flip" if flip else "")
    c = (st.get("cams") or {}).get(view)
    if c and c.get("key") == key:
        return tuple(c["cam"]), c.get("iou"), M
    M = M or load(base)
    rgb_, a = pic_alpha(pic)
    if flip:
        a = a[:, ::-1].copy()
    hint = next((x["cam"][0] for x in (st.get("cams") or {}).values() if x.get("cam")), None)
    cam, iou, _ = fit_view(M, view, a, scale_hint=hint)
    st.setdefault("cams", {})[view] = {"key": key, "cam": [float(x) for x in cam], "iou": round(iou, 4)}
    save_state(d, st)
    return tuple(cam), iou, M


# ------------------------------------------------------------------ the face fitted by its points (characters)
# A generator's front picture and its mesh disagree on the face by a few millimetres: the mouth painted on the upper lip,
# the nose above the mesh's nose (seen from the side: a grey «moustache», a second mouth line). The same face model
# (MediaPipe Face Landmarker, 478 points; tool/facemark_detect.py in its own environment) finds the face on the picture
# and on the model drawn grey by the same camera: the two point sets say where each feature has to go. Each feature -
# an eye with its lids, a brow, the nose, the lips - moves as one rigid piece (a shift, a turn within 3 degrees, one
# scale within 15 %, the nose's and the lips' within 6 %; a brow moves with its eye), so its shape stays the picture's;
# the skin between them takes the rest (a membrane:
# Laplace, fixed on the features, on the face's outline points, and at rest 1.55 face radii round). The result is a
# displacement field over the front picture, read before the pins. Where it moved a feature, the side pictures do not
# paint (their own nose or brow is not where the mesh's is: it would double again).
FACE_FEAT = {
    "eye_R": [33, 7, 163, 144, 145, 153, 154, 155, 133, 173, 157, 158, 159, 160, 161, 246],
    "eye_L": [263, 249, 390, 373, 374, 380, 381, 382, 362, 398, 384, 385, 386, 387, 388, 466],
    "brow_R": [46, 53, 52, 65, 55, 70, 63, 105, 66, 107],
    "brow_L": [276, 283, 282, 295, 285, 300, 293, 334, 296, 336],
    "nose": [1, 2, 98, 327, 4, 5, 195, 197, 6, 168, 129, 358, 49, 279, 64, 294, 240, 460, 97, 326, 19, 94],
    "lips": [61, 146, 91, 181, 84, 17, 314, 405, 321, 375, 291, 409, 270, 269, 267, 0, 37, 39, 40, 185],
    "oval": [10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379, 378, 400, 377, 152, 148, 176, 149,
             150, 136, 172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109],
}
FACE_VERSION = 7   # (the field's recipe: a change makes the cached fields old)


def facemark_paths(cfg):
    py = Path(cfg.get("facemark_python") or _P.get("facemark_python"))
    task = Path(cfg.get("facemark_model") or _P.get("facemark_model"))
    return (py, task) if py.exists() and task.exists() else None


def face_points(cfg, images):
    """{image: (478, 3) points or None}, by tool/facemark_detect.py in the face model's environment"""
    paths = facemark_paths(cfg)
    if not paths:
        return None
    py, task = paths
    out = Path(images[0]).with_suffix(".points.json")
    r = subprocess.run([str(py), str(ROOT / "facemark_detect.py"), str(task), str(out), *map(str, images)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
                       creationflags=NO_WINDOW)
    if not out.exists():
        raise RuntimeError("face points: " + (r.stdout + r.stderr)[-400:])
    got = json.loads(out.read_text(encoding="utf-8"))
    return {k: (np.asarray(v, float) if v else None) for k, v in got.items()}


def _similarity(src, dst, smax=0.15, rmax=3.0, shift_only=False):
    """dst ~ s R src + t (Umeyama), the scale within 1 +- smax, the turn within rmax degrees -> (s, R, t)"""
    ms, md = src.mean(0), dst.mean(0)
    if shift_only:
        return 1.0, np.eye(2), md - ms
    S, D = src - ms, dst - md
    U, sig, Vt = np.linalg.svd(D.T @ S)
    R = U @ Vt
    if np.linalg.det(R) < 0:
        U[:, -1] *= -1
        R = U @ Vt
    ang = np.clip(np.arctan2(R[1, 0], R[0, 0]), -np.radians(rmax), np.radians(rmax))
    R = np.array([[np.cos(ang), -np.sin(ang)], [np.sin(ang), np.cos(ang)]])
    s = float(np.clip(sig.sum() / max((S ** 2).sum(), 1e-9), 1 - smax, 1 + smax))
    return s, R, md - s * (R @ ms)


def face_field(A, B, W, H, step=2):
    """A: the picture's face points, B: the model's (picture pixels) -> {"grid": [x0, y0, step, nx, ny], "D": (ny, nx, 2)
    the picture point to read minus the model point, "R": (ny, nx) how much a cell is a moved feature (soft),
    "features": {name: scale, turn, shift}}"""
    import scipy.sparse as sps
    from matplotlib.path import Path as MPath
    from scipy.ndimage import gaussian_filter
    from scipy.sparse.linalg import spsolve
    from scipy.spatial import ConvexHull, cKDTree
    ov = B[FACE_FEAT["oval"]]
    c = ov.mean(0)
    rad = float(np.linalg.norm(ov - c, axis=1).max())
    x0, y0 = int(max(0, c[0] - 1.7 * rad)), int(max(0, c[1] - 1.7 * rad))
    x1, y1 = int(min(W, c[0] + 1.7 * rad)), int(min(H, c[1] + 1.7 * rad))
    GX, GY = np.meshgrid(np.arange(x0, x1, step) + 0.5, np.arange(y0, y1, step) + 0.5)
    ny, nx = GX.shape
    Q = np.stack([GX.ravel(), GY.ravel()], 1)
    fixed = np.linalg.norm(Q - c, axis=1) > 1.55 * rad
    val = np.zeros((len(Q), 2))
    reg = np.zeros(len(Q))
    info = {}
    eyes = {}
    for f in ("eye_R", "eye_L", "nose", "lips", "brow_R", "brow_L"):   # (eyes first: a brow's region leaves them be)
        ids = FACE_FEAT[f]
        pts = B[ids]
        if f.startswith("brow"):   # (a brow on the grey model is the face model's guess - no relief to see: it keeps
            # its place over its eye, moved as that eye's middle moves)
            s, R, t = eyes[f[-1]]
            m_ = pts.mean(0)
            s, R, t = 1.0, np.eye(2), (s * (R @ m_) + t) - m_
        else:
            # (model -> picture; the nose and the lips scale little: a nostril pushed out onto the wing shows)
            s, R, t = _similarity(pts, A[ids], smax=0.06 if f in ("nose", "lips") else 0.15)
            if f.startswith("eye"):
                eyes[f[-1]] = (s, R, t)
        m0 = pts.mean(0)
        size = float(np.ptp(pts, axis=0).max())
        hull = m0 + (pts - m0) * 1.15
        inside = MPath(hull[ConvexHull(hull).vertices]).contains_points(Q)
        if f.startswith("eye"):   # (the lids, the lashes, the whole iris: an oval round the opening)
            inside |= (((Q - m0) / np.array([0.75 * size, 0.6 * size])) ** 2).sum(1) < 1
        else:   # (a band round the points: a brow's thickness, the nose's wings, the lips' edge)
            inside |= cKDTree(pts).query(Q, k=1)[0] < {"brow_R": 0.16, "brow_L": 0.16, "nose": 0.12, "lips": 0.14}[f] * size
        inside &= ~fixed
        val[inside] = (s * (R @ Q[inside].T)).T + t - Q[inside]
        fixed |= inside
        reg[inside] = 1.0
        info[f] = {"scale": round(s, 3), "turn": round(float(np.degrees(np.arctan2(R[1, 0], R[0, 0]))), 1),
                   "shift": [round(float(x), 1) for x in (A[ids] - B[ids]).mean(0)]}
    for i in FACE_FEAT["oval"]:   # (the face's outline: each point onto its own)
        j = int(np.argmin(np.linalg.norm(Q - B[i], axis=1)))
        if not fixed[j]:
            fixed[j] = True
            val[j] = A[i] - B[i]
    idx = np.arange(len(Q)).reshape(ny, nx)
    free = np.nonzero(~fixed)[0]
    pos = -np.ones(len(Q), np.int64)
    pos[free] = np.arange(len(free))
    rows, cols, data = [], [], []
    rhs = np.zeros((len(free), 2))
    fy, fx = np.divmod(free, nx)
    r_ = np.arange(len(free))
    for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
        ny_, nx_ = fy + dy, fx + dx
        ok = (ny_ >= 0) & (ny_ < ny) & (nx_ >= 0) & (nx_ < nx)
        nb = np.where(ok, idx[np.clip(ny_, 0, ny - 1), np.clip(nx_, 0, nx - 1)], 0)
        rows.append(r_[ok]); cols.append(r_[ok]); data.append(np.ones(int(ok.sum())))
        nf = ok & ~fixed[nb]
        rows.append(r_[nf]); cols.append(pos[nb[nf]]); data.append(-np.ones(int(nf.sum())))
        fxd = ok & fixed[nb]
        np.add.at(rhs, r_[fxd], val[nb[fxd]])
    L = sps.csr_matrix((np.concatenate(data), (np.concatenate(rows), np.concatenate(cols))), shape=(len(free), len(free)))
    val[free] = np.stack([spsolve(L, rhs[:, 0]), spsolve(L, rhs[:, 1])], 1)
    # (the features' regions grown by an eighth of the face and softened: a side picture's own nostril or brow end,
    # off the mesh's by a few millimetres, falls inside too; the sides fade in beyond - wider, a seam by shade shows)
    Rm = gaussian_filter(reg.reshape(ny, nx), max(2.0, 0.12 * rad / step))
    return {"grid": [x0, y0, step, nx, ny], "D": val.reshape(ny, nx, 2).astype(np.float32),
            "R": np.clip(Rm * 2.5, 0, 1).astype(np.float32), "features": info}


def field_at(ff, q, what="D"):
    """the face field's displacement ("D", (n, 2)) or feature strength ("R", (n,)) at picture points q; 0 off its grid.
    ff may be a list of fields (the face's and the ears'): their displacements add up, the strength is the largest."""
    from scipy.ndimage import map_coordinates
    if isinstance(ff, (list, tuple)):
        parts = [field_at(f, q, what) for f in ff]
        return np.sum(parts, 0) if what == "D" else np.max(parts, 0)
    x0, y0, st, nx, ny = ff["grid"]
    q = np.asarray(q, float)
    gx, gy = (q[:, 0] - x0) / st - 0.5, (q[:, 1] - y0) / st - 0.5
    inb = (gx >= 0) & (gx <= nx - 1) & (gy >= 0) & (gy <= ny - 1)
    if what == "D":
        out = np.zeros((len(q), 2))
        for k in range(2):
            out[inb, k] = map_coordinates(ff["D"][..., k], [gy[inb], gx[inb]], order=1)
        return out
    out = np.zeros(len(q))
    out[inb] = map_coordinates(ff["R"], [gy[inb], gx[inb]], order=1)
    return out


def reads(q, ff, pins):
    """the front picture's points read for model points q (as its fitted camera draws them): q + F(q) + D(q); the
    pins' picture points have the face field taken out first, so each pin still lands exactly"""
    q = np.asarray(q, float)
    out = q if ff is None else q + field_at(ff, q)
    if pins:
        P = np.asarray(pins, float).reshape(-1, 4).copy()
        if ff is not None:
            P[:, 0:2] -= field_at(ff, P[:, 2:4])
        out = out + pin_field([tuple(p) for p in P])(q)
    return out


def face_fit(d: Path, st: dict, base: Path, pic: str, cam, cfg, M=None):
    """the front picture's face field for base.glb (cached by the camera's key), or None: no face model installed, no
    face found on the picture or on the model. st["face"] keeps what was found."""
    key = f"{(st.get('cams') or {}).get('front', {}).get('key')}|v{FACE_VERSION}"
    fc = st.get("face") or {}
    npz = d / "face_field.npz"
    if fc.get("key") == key:
        if not fc.get("found") or not npz.exists():
            return None
        z = np.load(npz)
        return {"grid": [int(x) for x in z["grid"]], "D": z["D"], "R": z["R"],
                "features": fc.get("features")}
    if not facemark_paths(cfg):
        return None
    M = M or load(base)
    rgb, a = pic_alpha(pic)
    H, W = a.shape
    keep, _ = head_faces(M)
    hv = M["V"][np.unique(M["F"][keep])]
    hv = hv[np.abs(hv[:, 0]) < 0.6 * np.abs(hv[:, 0]).max()]   # (the ears left out of the box)
    xy, _ = project_pts(hv, "front", cam)
    (bx0, by0), (bx1, by1) = xy.min(0), xy.max(0)
    cx, cy, s = (bx0 + bx1) / 2, (by0 + by1) / 2, max(bx1 - bx0, by1 - by0) * 0.75
    box = (int(cx - s), int(cy - s), int(cx + s), int(cy + s))
    k = 640 / (box[2] - box[0])
    grey = np.full((H, W, 3), 128, np.float32)
    pi = (rgb.astype(np.float32) * a[..., None] + grey * (1 - a[..., None])).clip(0, 255).astype(np.uint8)
    ren = np.asarray(shade_render(M, "front", cam, W, H)).astype(np.float32)
    ri = (ren[..., :3] * (ren[..., 3:] / 255) + grey * (1 - ren[..., 3:] / 255)).clip(0, 255).astype(np.uint8)
    paths = [d / "face_pic.png", d / "face_model.png"]
    for img, p in zip((pi, ri), paths):
        Image.fromarray(img).crop(box).resize((640, 640), Image.LANCZOS).save(p)
    got = face_points(cfg, paths)
    pa, pb = (got or {}).get(str(paths[0])), (got or {}).get(str(paths[1]))
    st = load_state(d)
    if pa is None or pb is None:
        st["face"] = {"key": key, "found": False, "on_picture": pa is not None, "on_model": pb is not None}
        save_state(d, st)
        return None
    A = pa[:, :2] / k + box[:2]
    B = pb[:, :2] / k + box[:2]
    ff = face_field(A, B, W, H)
    np.savez_compressed(npz, grid=np.asarray(ff["grid"]), D=ff["D"], R=ff["R"])
    fm3 = {}   # (the face model's eyes, nose tip and chin on the model: landmarks' first guesses)
    for n, q in (("eye_R", B[FACE_FEAT["eye_R"]].mean(0)), ("eye_L", B[FACE_FEAT["eye_L"]].mean(0)), ("nose_tip_C", B[1]),
                 ("chin_C", B[152])):
        p3 = unproject(M, "front", cam, float(q[0]), float(q[1]), W, H)
        if p3 is not None:
            fm3[n] = [round(float(x), 5) for x in p3]
    st["face"] = {"key": key, "found": True, "features": ff["features"], "marks3d": fm3}
    save_state(d, st)
    return ff


def ear_field(M, view, cam, W, H, ears, m3, pic_marks, base_ff=None, step=3):
    """A view's ears moved whole: for each ear whose landmarks (tip, hole, base) are set on this picture, the model's
    ear drawn by the view's camera goes by one similarity (shift, turn within 25 degrees, scale within 25 %; one mark:
    a shift) onto the picture's ear; the skin round it stretches (a membrane, at rest 1.2 ear sizes away). Over base_ff
    (the face's field) so that the sum is exactly the ear's move. -> a field (grid, D, R = 0) with "ear_mask": where the
    picture's ears are (H/4 x W/4, the model's ear moved onto the picture, grown a little) - those pixels paint only the
    model's ears - or None"""
    import scipy.sparse as sps
    from scipy.ndimage import binary_dilation, distance_transform_edt
    from scipy.sparse.linalg import spsolve
    P2, z = project_pts(M["V"], view, cam)
    pieces = []
    mask = np.zeros(((H + 3) // 4, (W + 3) // 4), np.float32)   # (how much a pixel is the picture's ear: 0..1)
    info = {}
    for s_, fids in (ears or {}).items():
        names = [f"{p_}_{s_}" for p_ in EAR_MARKS]
        pairs = [(mark_model_2d(m3[n], view, cam), pic_marks[n]) for n in names
                 if n in m3 and n in pic_marks and mark_in_view(n, view)]
        if not pairs or not len(fids):
            continue
        Bm = np.asarray([a_ for a_, _ in pairs], float)
        Ap = np.asarray([b_ for _, b_ in pairs], float)
        vid = np.unique(M["F"][fids])
        if len(pairs) >= 2:
            sc, R, t = _similarity(Bm, Ap, smax=0.25, rmax=25.0)
            # the model's ear seen another way than the picture's (a side view of ears that stick out: the model's
            # edge on, the picture's flat): no move fits - the ear is left where it is (the other views paint it) and
            # the picture's ear, a band along its landmarks, paints no head
            sf = _similarity(Bm, Ap, smax=50.0, rmax=180.0)[0]
            res = float(np.linalg.norm((sc * (R @ Bm.T)).T + t - Ap, axis=1).mean())
            spread = float(np.linalg.norm(Ap - Ap.mean(0), axis=1).max())
            if not (0.6 <= sf <= 1.6) or res > 0.5 * max(spread, 8.0):
                fl = _ear_pic_mask([pic_marks[n] for n in names if n in pic_marks and mark_in_view(n, view)], W, H)
                if fl is not None:
                    mask = np.maximum(mask, fl[0])
                    info[s_] = {"flat": True, "band": fl[1], "fit": round(res, 1), "free_scale": round(float(sf), 2)}
                continue
        else:
            sc, R, t = 1.0, np.eye(2), Ap[0] - Bm[0]
        size = float(np.ptp(P2[vid], axis=0).max())
        pieces.append({"side": s_, "s": sc, "R": R, "t": t, "fids": fids, "size": max(size, 4.0),
                       "lo": P2[vid].min(0), "hi": P2[vid].max(0)})
    if not pieces:
        if not (mask > 0).any():
            return None
        return {"grid": [0, 0, max(W, H), 2, 2], "D": np.zeros((2, 2, 2), np.float32), "R": np.zeros((2, 2), np.float32),
                "ear_mask": mask, "ear_off": True, "ears": info}
    lo = np.min([p_["lo"] - 1.3 * p_["size"] for p_ in pieces], 0)
    hi = np.max([p_["hi"] + 1.3 * p_["size"] for p_ in pieces], 0)
    x0, y0 = int(max(0, lo[0])), int(max(0, lo[1]))
    x1, y1 = int(min(W, hi[0])), int(min(H, hi[1]))
    nx, ny = max(2, (x1 - x0) // step), max(2, (y1 - y0) // step)
    Q2 = (P2 - [x0, y0]) / step
    foot = np.zeros((ny, nx), bool)
    val = np.zeros((ny, nx, 2))
    near = np.full((ny, nx), np.inf)
    GX, GY = np.meshgrid(np.arange(nx) * step + x0 + step / 2, np.arange(ny) * step + y0 + step / 2)
    Q = np.stack([GX.ravel(), GY.ravel()], 1)
    base_d = field_at(base_ff, Q).reshape(ny, nx, 2) if base_ff is not None else np.zeros((ny, nx, 2))
    for p_ in pieces:
        fid, _, _ = raster(Q2, M["F"][p_["fids"]], nx, ny, z=z, grow=0.0)
        f = binary_dilation(fid >= 0, iterations=2)
        tq = (p_["s"] * (p_["R"] @ Q.T)).T + p_["t"]
        v_ = (tq - Q).reshape(ny, nx, 2) - base_d
        val[f] = v_[f]
        foot |= f
        dist = distance_transform_edt(~f) * step / p_["size"]
        near = np.minimum(near, dist)
        # where the picture's ear is: the model's ear moved by its similarity, drawn at a quarter
        Pm = ((p_["s"] * (p_["R"] @ P2.T)).T + p_["t"]) / 4
        fm, _, _ = raster(Pm, M["F"][p_["fids"]], mask.shape[1], mask.shape[0])
        mask = np.maximum(mask, binary_dilation(fm >= 0, iterations=2).astype(np.float32))
        info[p_["side"]] = {"scale": round(float(p_["s"]), 3), "turn": round(float(np.degrees(np.arctan2(p_["R"][1, 0], p_["R"][0, 0]))), 1),
                            "shift": [round(float(x), 1) for x in p_["t"]]}
    fixed = foot | (near > 1.2)
    if base_ff is not None:   # (the face's features stay where the face's field puts them: the ears' move stretches
        # only the skin between - else it spreads over the whole face and the face slides with the ears)
        feat = field_at(base_ff, Q, "R").reshape(ny, nx) > 0.02
        feat = binary_dilation(feat, iterations=max(1, int(round(6 / step)))) & ~foot
        fixed |= feat
        val[feat] = 0.0
    fl = fixed.ravel()
    vv = val.reshape(-1, 2)
    idx = np.arange(nx * ny).reshape(ny, nx)
    free = np.nonzero(~fl)[0]
    if len(free):
        pos = -np.ones(nx * ny, np.int64)
        pos[free] = np.arange(len(free))
        rows, cols, data = [], [], []
        rhs = np.zeros((len(free), 2))
        fy, fx = np.divmod(free, nx)
        r_ = np.arange(len(free))
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            ny_, nx_ = fy + dy, fx + dx
            ok = (ny_ >= 0) & (ny_ < ny) & (nx_ >= 0) & (nx_ < nx)
            nb = np.where(ok, idx[np.clip(ny_, 0, ny - 1), np.clip(nx_, 0, nx - 1)], 0)
            rows.append(r_[ok]); cols.append(r_[ok]); data.append(np.ones(int(ok.sum())))
            nf = ok & ~fl[nb]
            rows.append(r_[nf]); cols.append(pos[nb[nf]]); data.append(-np.ones(int(nf.sum())))
            fxd = ok & fl[nb]
            np.add.at(rhs, r_[fxd], vv[nb[fxd]])
        Lm = sps.csr_matrix((np.concatenate(data), (np.concatenate(rows), np.concatenate(cols))), shape=(len(free), len(free)))
        vv[free] = np.stack([spsolve(Lm, rhs[:, 0]), spsolve(Lm, rhs[:, 1])], 1)
    return {"grid": [x0, y0, step, nx, ny], "D": vv.reshape(ny, nx, 2).astype(np.float32),
            "R": np.zeros((ny, nx), np.float32), "ear_mask": mask, "ears": info,
            "ear_off": any(x.get("flat") for x in info.values())}


def _ear_pic_mask(pics_, W, H):
    """where a picture's ear is when the model's ear is seen another way in that view: a band along the picture's ear
    landmarks (tip -> hole -> base), 0.35 of the ear's length wide each way, its edge soft (full to 0.75 of that,
    nothing past 1.25: no line where the picture stops painting) - it follows the landmarks the user set, so what it
    covers is plain -> (mask H/4 x W/4 float 0..1, the band's half width in px) or None"""
    A = np.asarray(pics_, float)
    if len(A) < 2:
        return None
    ln = float(max(np.linalg.norm(A[0] - A[-1]), np.linalg.norm(A - A.mean(0), axis=1).max() * 2, 8.0))
    rad = 0.35 * ln
    hq = ((H + 3) // 4, (W + 3) // 4)
    GX, GY = np.meshgrid(np.arange(hq[1]) * 4 + 2.0, np.arange(hq[0]) * 4 + 2.0)
    Q = np.stack([GX.ravel(), GY.ravel()], 1)
    dist = np.full(len(Q), np.inf)
    for p0, p1 in zip(A[:-1], A[1:]):
        e = p1 - p0
        tt = np.clip(((Q - p0) @ e) / max(float(e @ e), 1e-9), 0, 1)
        dist = np.minimum(dist, np.linalg.norm(Q - (p0 + tt[:, None] * e), axis=1))
    m = np.clip((1.25 * rad - dist) / (0.5 * rad), 0, 1).reshape(hq).astype(np.float32)
    return (m, round(rad, 1)) if (m > 0).any() else None


def view_marks(st: dict, v: str, pics: dict, mirror: bool, sizes: dict) -> dict:
    """a view's landmarks set on its picture {name: [x, y]}; a mirrored side takes the other side's, mirrored"""
    if v in pics:
        return dict((st.get("marks") or {}).get(v) or {})
    o = "left" if v == "right" else "right"
    if mirror and v in ("left", "right") and o in pics and o in sizes:
        Wp = sizes[o][0]
        return {mirror_name(n): [Wp - q[0], q[1]] for n, q in ((st.get("marks") or {}).get(o) or {}).items()}
    return {}


def view_fields(d, st, base, info, cat, cfg, pics, cams, M=None, mirror=False):
    """every view's field: the front's face (when «Face by its points» is on) and each view's rigid ears (when its ear
    landmarks are set) -> ({view: list of fields}, the ears' face ids or None)"""
    out = {}
    face = _face_on(d, st, base, info, cat, cfg, pics, cams, M)
    if face is not None:
        out["front"] = [face]
    c = info.get("category") or cat
    if c not in ("character", "creature") or not (st.get("options") or {}).get("ears_rigid", True):
        return out, None
    st = load_state(d)
    m3 = st.get("marks3d") or {}
    if not any(n.startswith(EAR_MARKS) for n in m3):
        return out, None
    M = M or load(base)
    try:
        ep = ears_state(d, st, base, M)
    except Exception:  # noqa: BLE001  (no ears found: nothing to move)
        ep = None
    if not ep:
        return out, None
    faces = ep[1]
    sizes = {v: Image.open(x["path"]).size for v, x in pics.items()}
    for v in ORDER:
        if v not in cams:
            continue
        pm = view_marks(st, v, pics, mirror, sizes)
        if not any(n.startswith(EAR_MARKS) for n in pm):
            continue
        W, H = sizes.get(v) or sizes.get("left" if v == "right" else "right")
        ef = ear_field(M, v, cams[v], W, H, faces, m3, pm, base_ff=(out.get(v) or [None])[0])
        if ef is not None:
            out.setdefault(v, []).append(ef)
    ear_fids = np.concatenate([f for f in faces.values()]) if faces else None
    return out, ear_fids


def _face_on(d, st, base, info, cat, cfg, pics, cams, M=None):
    """the face field when the step's «Face by its points» is on (a character's, a front picture, the face model
    installed), else None"""
    c = info.get("category") or cat
    if c not in ("character", "creature") or "front" not in pics or "front" not in cams:
        return None
    if not (st.get("options") or {}).get("face", True):
        return None
    try:
        return face_fit(d, st, base, pics["front"]["path"], cams["front"], cfg, M)
    except Exception:  # noqa: BLE001  (shown as not found)
        return None


def face_for_editor(ff, k=4):
    """the face field for the pins editor: every k-th cell (the editor interpolates), offsets to 0.1 px; a list of
    fields (the face's and the ears') resampled onto one grid over them all"""
    if ff is None:
        return None
    if isinstance(ff, (list, tuple)):
        ff = [f for f in ff if np.any(f["D"])]   # (an ear found but not moved: nothing to show)
        if not ff:
            return None
        if len(ff) == 1:
            return face_for_editor(ff[0], k)
        boxes = [(f["grid"][0], f["grid"][1], f["grid"][0] + f["grid"][2] * f["grid"][3], f["grid"][1] + f["grid"][2] * f["grid"][4])
                 for f in ff]
        x0, y0 = min(b_[0] for b_ in boxes), min(b_[1] for b_ in boxes)
        x1, y1 = max(b_[2] for b_ in boxes), max(b_[3] for b_ in boxes)
        st_ = 2 * k
        GX, GY = np.meshgrid(np.arange(x0, x1, st_) + st_ / 2, np.arange(y0, y1, st_) + st_ / 2)
        D = field_at(ff, np.stack([GX.ravel(), GY.ravel()], 1)).reshape(GX.shape[0], GX.shape[1], 2)
        return {"x0": int(x0), "y0": int(y0), "step": st_, "k": 1, "nx": int(D.shape[1]), "ny": int(D.shape[0]),
                "d": [round(float(v), 1) for v in D.ravel()]}
    x0, y0, st, nx, ny = ff["grid"]
    D = ff["D"][::k, ::k]
    return {"x0": x0, "y0": y0, "step": st, "k": k, "nx": int(D.shape[1]), "ny": int(D.shape[0]),
            "d": [round(float(v), 1) for v in D.ravel()]}


def blender(cfg, args, timeout=900):
    exe = cfg.get("blender_exe")
    if not exe or not Path(exe).exists():
        raise RuntimeError("blender_exe in config.json is not set or not found")
    r = subprocess.run([exe, "-b", "--factory-startup", "-P", str(ROOT / "blender_improve.py"), "--", *map(str, args)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                       creationflags=NO_WINDOW)
    line = next((x for x in r.stdout.splitlines() if x.startswith("IMPROVE_OK")), None)
    if not line:
        raise RuntimeError((r.stdout + r.stderr)[-600:])
    return json.loads(line[len("IMPROVE_OK"):])


def run(cat: str, stem: str, cfg: dict, draft_dir: Path, opts: dict, log=None) -> dict:
    """The whole step on a draft: from before.glb (the generator's file, kept on the first run) -> A -> D, C (one
    Blender run) -> normals -> the draft's GLB, icon and its JSON's "improved". opts: project, mirror, sharp, delight,
    sym (off|auto|pos|neg), relief."""
    say = log or (lambda *_: None)
    t0 = time.time()
    glb = Path(draft_dir) / f"{stem}.glb"
    info_p = Path(draft_dir) / f"{stem}.json"
    info = json.loads(info_p.read_text(encoding="utf-8")) if info_p.exists() else {}
    info.pop("improved", None)
    d = improve_dir(cfg, cat, stem)
    base = d / "before.glb"
    if not base.exists():
        shutil.copy2(glb, base)
    st = load_state(d)
    pics = pictures(st, info)
    steps, secs = [], {}
    cur = base
    if opts.get("project", True) and pics:
        say("A")
        cams, M = {}, None
        for v, x in pics.items():
            cam, iou, M = fitted(d, st, base, v, x["path"], M)
            cams[v] = cam
        if opts.get("mirror") and "left" in pics and "right" not in pics:
            cams["right"], _, M = fitted(d, st, base, "right", pics["left"]["path"], M, flip=True)
        if opts.get("mirror") and "right" in pics and "left" not in pics:
            cams["left"], _, M = fitted(d, st, base, "left", pics["right"]["path"], M, flip=True)
        if opts.get("mirror"):   # (an AI close-up of one hand / foot laid on the other too, where that has none)
            for v, (path_m, cam_m) in mirrored_closeups(d, st, base, pics).items():
                pics[v] = {"path": path_m, "kind": "codex"}
                cams[v] = cam_m
                say(f"mirrored close-up {v}")
        t = time.time()
        _marks3d(st, base, M, info.get("category") or cat)
        face = None
        if opts.get("face") and "front" in pics and (info.get("category") or cat) in ("character", "creature"):
            say("face")
            try:
                face = face_fit(d, st, base, pics["front"]["path"], cams["front"], cfg, M)
            except Exception as e:  # noqa: BLE001  (no face fit: the projection goes on as before)
                say(f"face: {e}")
            st["face"] = load_state(d).get("face")
        _marks3d(st, base, M, info.get("category") or cat)   # (the face's own landmarks, now found)
        save_state(d, st)
        sizes = {v: Image.open(x["path"]).size for v, x in pics.items()}
        fields, ear_fids = view_fields(d, {**st, "options": {**(st.get("options") or {}), **opts}}, base, info, cat, cfg,
                                       pics, cams, M, bool(opts.get("mirror")))
        a_info = project(base, d / "step_a.glb", {v: x["path"] for v, x in pics.items()}, mirror=bool(opts.get("mirror")),
                         sharp=float(opts.get("sharp", 4.0)), delight_k=float(opts.get("delight", 0.0)),
                         seam=float(opts.get("seam", 0.06)), level=bool(opts.get("level", True)),
                         pins=view_pins(st, cams, {v: x["path"] for v, x in pics.items()}, bool(opts.get("mirror")), sizes,
                                        fields),
                         cams=cams, skin_warp=skin_warp_of(d, st, base), brush=brush_of(d, st, base, M), fields=fields,
                         ear_fids=ear_fids, ai=skin_ai_of(d, st, base, M), brush3d=st.get("brush3d") or None,
                         keep_fids=finger_wall_fids(d, M or load(base)))
        a_info["face"] = bool(face)
        a_info["ears"] = {v: [f_.get("ears") for f_ in fs if isinstance(f_, dict) and f_.get("ears")] for v, fs in fields.items()}
        a_info["marks"] = sum(len(v) for v in (st.get("marks") or {}).values())
        secs["project"] = round(time.time() - t, 1)
        steps.append("project")
        cur = d / "step_a.glb"
    elif st.get("brush3d"):   # (no picture: the strokes painted on the model alone - _brush_only)
        say("brush")
        t = time.time()
        a_info = project(base, d / "step_a.glb", {}, brush3d=st["brush3d"], log=say)
        secs["brush"] = round(time.time() - t, 1)
        steps.append("brush")
        cur = d / "step_a.glb"
    k_un = float(opts.get("unshade", 0.0) or 0.0)
    un_info = None
    if k_un > 0:   # (the light baked into the texture taken out: the game's light gives its own)
        say("unshade")
        t = time.time()
        un_info = unshade_glb(cur, d / "step_u.glb", strength=k_un, log=say)
        cur = d / "step_u.glb"
        secs["unshade"] = round(time.time() - t, 1)
        steps.append("unshade")
    bl = []
    if opts.get("relief") and raw_mesh_of(info):
        say("D")
        raw, shape = raw_mesh_of(info)
        t = time.time()
        prepare_high(raw, shape, base, d / "high.ply")
        secs["relief_prep"] = round(time.time() - t, 1)
        bl += ["bake=" + str(d / "high.ply")]
        steps.append("relief")
    side = opts.get("sym") or "off"
    if side != "off":
        if side == "auto":
            front = pics.get("front")
            if front:
                cam, _, _ = fitted(d, st, base, "front", front["path"])
                Mb = load(base)
                asym = picture_asymmetry(Mb, front["path"], cam)
                if asym > ASYM_SKIP:   # (an asymmetric outfit: mirroring a half would copy one side's rag, patch,
                    side = "off"       #  knot onto the other)
                    say(f"sym: off - the front picture is asymmetric ({round(asym * 100)} % of it differs from its mirror)")
                    steps.append(f"sym:off(asym {round(asym * 100)}%)")
                else:
                    side, _scores = pick_half(Mb, pic_alpha(front["path"])[1], cam)
            else:
                side = "pos"
    if side != "off":
        bl += ["sym=" + side]
        steps.append("sym:" + side)
    if bl:
        say("C/D")
        t = time.time()
        res = blender(cfg, [cur, d / "step_b.glb", *bl])
        secs["blender"] = round(time.time() - t, 1)
        cur = d / "step_b.glb"
    if opts.get("uv") and (info.get("category") or cat) in ("character", "creature"):
        say("uv")
        t = time.time()
        uv_info = clean_uv(cfg, d, st, base, cur, d / "step_uv.glb", log=say)
        if uv_info:
            cur = d / "step_uv.glb"
            steps.append(f"uv:{uv_info['mode']}")
        else:
            say("uv: the body's parts were not found (not a T / A-posed character) - the unwrap stays as it is")
        secs["uv"] = round(time.time() - t, 1)
    m_info = None
    k_m = float(opts.get("matte", 0.0) or 0.0)
    if k_m > 0:   # (the generator's normal map, glossy islands and darkening taken down: matte())
        say("matte")
        t = time.time()
        m_info = matte(cur, d / "step_m.glb", k_m)
        cur = d / "step_m.glb"
        secs["matte"] = round(time.time() - t, 1)
        steps.append("matte")
    t = time.time()
    set_normals(cur, glb)
    secs["normals"] = round(time.time() - t, 1)
    try:
        import sf3d_tool as T
        T.render_previews(glb, d, Path(draft_dir) / f"{stem}_icon.png", cfg)
    except Exception as e:  # noqa: BLE001  (an icon is not worth failing the step)
        say(f"icon: {e}")
    secs["total"] = round(time.time() - t0, 1)
    summary = {"steps": steps, "seconds": secs, "views": {v: x["kind"] for v, x in pics.items()}, "unshade": un_info,
               "when": time.strftime("%Y-%m-%d %H:%M")}
    if opts.get("project", True) and pics:
        summary["fit"] = {v: (st.get("cams") or {}).get(v, {}).get("iou") for v in a_info["views"]}
    elif "brush" in steps:
        summary["painted"] = a_info.get("painted", 0)
    if m_info:
        summary["matte"] = m_info
    info["improved"] = summary
    info_p.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    st = load_state(d)   # (afresh: pins or strokes saved while the step ran are not written over)
    st["options"] = opts
    save_state(d, st)
    return summary


# ------------------------------------------------------------------ F: a clear unwrap by the body's parts
# A generator's unwrap is an atlas of 1300-1500 small pieces (TRELLIS.2, Hunyuan: 10 biggest = 14-19 % of the faces) -
# nothing a person or an image AI can read. Cut instead by the body (body_cut, the ears, the landmarks), each part
# halved where it shows least - the head, the torso, the arms and the legs into a front and a back, the hands into the
# back and the palm, the feet into the top and the sole -, then Blender unwraps each piece (angle based), evens their
# scales, packs them and bakes the textures across (colour, metal/roughness, the normal map re-encoded for the new
# tangents): ~25 big pieces plus a generator's stray scraps.
UV_PARTS = ["head", "torso", "arm_L", "arm_R", "leg_L", "leg_R", "ear_L", "ear_R", "hand_L", "hand_R", "foot_L", "foot_R",
            "cloth", "cloth_inner"]


def uv_parts(M, m3, ear_fids=None):
    """per face: part code (UV_PARTS) x 2 + half -> (n,) int, or None when the body is not found (not a T / A-posed
    character)"""
    bc = body_cut(M, m3)
    if bc is None:
        return None
    V, F = M["V"], M["F"]
    C = V[F].mean(1)
    h = float(np.ptp(V[:, 1]))
    lab = bc["labels"].astype(np.int64)   # (0 head, 1 torso, 2 arm L, 3 arm R, 4 leg L, 5 leg R)
    part = lab.copy()
    J = bc["joints"]
    for s, i in (("L", 0), ("R", 1)):
        if ear_fids is not None and s in ear_fids and len(ear_fids[s]):
            part[np.asarray(ear_fids[s])] = 6 + i
    half = np.zeros(len(F), np.int64)
    zh = np.array([0.0, 0.0, 1.0]); yh = np.array([0.0, 1.0, 0.0])
    # the head: front / back about its own middle
    hd = part == 0
    if hd.any():
        hz = V[np.unique(F[hd])][:, 2]
        half[hd] = (C[hd, 2] < (hz.min() + hz.max()) / 2).astype(np.int64)
    to = part == 1
    half[to] = (C[to, 2] < J["torso"]["cz"]).astype(np.int64)
    for s, i in (("L", 0), ("R", 1)):
        g = J["arms"][s]
        sel = part == 2 + i
        if sel.any():
            R = C[sel] - g["O"]
            tt = R @ g["a"]
            te = float((np.asarray(m3[f"elbow_{s}"], float) - g["O"]) @ g["a"])
            tw = te + 0.58 * (g["L"] - te)   # (the wrist: an elbow-to-fingertip's 58 %)
            hand = tt > tw
            nf = _unit(zh - (zh @ g["a"]) * g["a"])
            nu = _unit(yh - (yh @ g["a"]) * g["a"])
            idx = np.nonzero(sel)[0]
            part[idx[hand]] = 8 + i
            half[idx[~hand]] = ((R[~hand] @ nf) < 0).astype(np.int64)      # (an arm: front / back)
            half[idx[hand]] = ((R[hand] @ nu) < 0).astype(np.int64)        # (a hand: its back / the palm)
        g = J["legs"][s]
        sel = part == 4 + i
        if sel.any():
            idx = np.nonzero(sel)[0]
            foot = C[sel, 1] < g["A"][1] + 0.01 * h
            nrm = np.cross(V[F[idx, 1]] - V[F[idx, 0]], V[F[idx, 2]] - V[F[idx, 0]])
            nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
            part[idx[foot]] = 10 + i
            R = C[sel] - g["O"]
            radial = R - (R @ g["a"])[:, None] * g["a"]
            rr = np.linalg.norm(radial, axis=1)
            # (what hangs well off the leg - a skirt, a long shirt's tail - is cloth, not the leg: its own pieces, the
            # side facing out and the side facing the leg apart, so the layers do not fold onto each other)
            cloth = ~foot & (rr > 1.9 * g["r"])
            inner = (nrm * radial).sum(1) < 0
            part[idx[cloth]] = np.where(inner[cloth], 13, 12)
            nf = _unit(zh - (zh @ g["a"]) * g["a"])
            leg = ~foot & ~cloth
            half[idx[leg]] = ((R[leg] @ nf) < 0).astype(np.int64)          # (a leg: front / back)
            half[idx[cloth]] = (C[idx[cloth], 2] < J["torso"]["cz"]).astype(np.int64)   # (cloth: front / back)
            half[idx[foot]] = (nrm[foot, 1] < -0.6).astype(np.int64)       # (a foot: the top / the sole)
    return part * 2 + half


def clean_uv_args(d: Path, st: dict, base: Path, M=None):
    """the pieces for Blender (blender_improve.py uv=): each face's centre and its piece, found on the draft's own mesh
    (Blender takes each face's piece by the nearest centre: the symmetrized half too) -> the npz, or None"""
    M = M or load(base)
    st = st if st.get("marks3d") else load_state(d)
    m3 = dict(guess_marks3d(M))
    m3.update(st.get("marks3d") or {})
    ears = None
    try:
        ep = ears_state(d, st, base, M)
        ears = ep[1] if ep else None
    except Exception:  # noqa: BLE001  (no ears found: they stay with the head)
        ears = None
    lab = uv_parts(M, m3, ears)
    if lab is None:
        return None
    npz = d / "uv_parts.npz"
    np.savez(npz, centres=M["V"][M["F"]].mean(1).astype(np.float32), labels=lab.astype(np.int32))
    return npz


def _uv_looks(M, n=8, S=400):
    """the model drawn unlit with its texture from n sides round it -> [(image, covered)]"""
    V, F = M["V"], M["F"]
    out = []
    for ang in np.arange(n) * 360.0 / n:
        a = np.radians(ang)
        R = np.array([[np.cos(a), 0, np.sin(a)], [0, 1, 0], [-np.sin(a), 0, np.cos(a)]])
        Vr = V @ R.T
        sc = 0.95 * S / max(np.ptp(Vr[:, 0]), np.ptp(Vr[:, 1]))
        cx, cy = (Vr[:, 0].min() + Vr[:, 0].max()) / 2, (Vr[:, 1].min() + Vr[:, 1].max()) / 2
        P2 = np.stack([S / 2 + (Vr[:, 0] - cx) * sc, S / 2 - (Vr[:, 1] - cy) * sc], 1)
        fid, bary, _ = raster(P2, F, S, S, z=Vr[:, 2])
        ok = fid >= 0
        uv = (M["UV"][F[fid[ok]]] * bary[ok][..., None].astype(np.float64)).sum(1)
        H0, W0 = M["tex"].shape[:2]
        img = np.zeros((S, S, 3), np.float32)
        img[ok] = sample(M["tex"].astype(np.float32), np.stack([uv[:, 0] * W0, uv[:, 1] * H0], 1))
        out.append((img, ok))
    return out


def clean_uv(cfg, d: Path, st: dict, base: Path, src: Path, out: Path, log=None):
    """F: the clear unwrap of src -> out. Plain first (the pieces cut only between the body's parts); when the model
    then looks off against its old unwrap from 8 sides (over 1 % of its pixels by more than 25 levels: something hanging
    over a part - a skirt over the legs - was squeezed), again with the squeezed runs and the folds cut off into pieces
    of their own; the better one kept -> {"mode": plain | refined, "off", "seconds"} or None (no body found)"""
    say = log or (lambda m: None)
    npz = clean_uv_args(d, st, base)
    if npz is None:
        return None
    looks = _uv_looks(load(src))
    best = None
    for mode in ("0", "1"):
        tmp = d / f"step_uv{mode}.glb"
        res = blender(cfg, [src, tmp, f"uv={npz}", f"uvrefine={mode}"])
        new = _uv_looks(load(tmp))
        off = float(np.mean([(np.abs(ia - ib).mean(2)[oa & ob] > 25).mean() for (ia, oa), (ib, ob) in zip(looks, new)]))
        say(f"uv {'plain' if mode == '0' else 'refined'}: {round(off * 100, 2)} % of the model looks off")
        if best is None or off < best[0]:
            best = (off, mode, tmp, res)
        if off < 0.01:
            break
    shutil.copy2(best[2], out)
    return {"mode": "plain" if best[1] == "0" else "refined", "off": round(best[0], 4), "blender": best[3].get("uv")}


def undo(cat: str, stem: str, cfg: dict, draft_dir: Path) -> bool:
    d = improve_dir(cfg, cat, stem)
    base = d / "before.glb"
    if not base.exists():
        return False
    glb = Path(draft_dir) / f"{stem}.glb"
    shutil.copy2(base, glb)
    st = load_state(d)   # (the strokes on the model go too - kept aside in the state, not lost)
    if st.get("brush3d"):
        st["brush3d_undone"] = st["brush3d"]
        st["brush3d"] = []
        save_state(d, st)
    info_p = Path(draft_dir) / f"{stem}.json"
    if info_p.exists():
        info = json.loads(info_p.read_text(encoding="utf-8"))
        info.pop("improved", None)
        info_p.write_text(json.dumps(info, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        import sf3d_tool as T
        T.render_previews(glb, d, Path(draft_dir) / f"{stem}_icon.png", cfg)
    except Exception:  # noqa: BLE001
        pass
    return True


# ------------------------------------------------------------------ G: the fingers cut apart (characters)
# A local generator's T-posed hand is a mitten: the fingers one lump, their gaps only painted on - an AI repainting it
# draws fingers the shape does not have, a rig's finger bones drag the webbing with them. The user marks each gap twice
# (model_improve's state["fingers"]: on the back of the hand and on the palm, from the fingertips to the web, a few
# points each - the screen's FingerCut): between the two lines a thin slab (gap wide, through the hand and past the
# fingertips) is taken out in Blender (blender_improve.py fingers=), the new side walls unwrapped into the atlas's empty
# places and painted with the skin round them (finger_walls_fill). The model before any cut stays as before_uncut.glb:
# each cut is made anew from it, «restore» puts it back.

def _resample(P, n):
    P = np.asarray(P, float)
    if len(P) == 1:
        return np.repeat(P, n, 0)
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))]
    t = np.linspace(0, s[-1], n)
    return np.stack([np.interp(t, s, P[:, k]) for k in range(3)], 1)


def finger_order(P, centre):
    """a gap's points from the fingertips in: the farthest from the body's middle first (a T- or A-posed hand)"""
    P = np.asarray(P, float).reshape(-1, 3)
    return P[np.argsort(-np.linalg.norm(P - np.asarray(centre, float), axis=1))]


def finger_cutter(cuts, gap, centre, n=12):
    """the slabs taken out between the fingers: along each gap's middle line (the two lines' mean, from the fingertips
    to the web) a box gap wide, reaching past the back and the palm by a quarter of the gap's length and past the
    fingertips by a third of it -> V (k,3), F (m,4) quads, frames (cuts,4,3) [start, along, through the hand (palm to
    back), across], mids (cuts,n,3) - all glTF"""
    V, F, frames, mids = [], [], [], []
    for cut in cuts:
        T = _resample(finger_order(cut["top"], centre), n)
        B = _resample(finger_order(cut["bottom"], centre), n)
        mid = (T + B) / 2
        L = float(np.linalg.norm(np.diff(mid, axis=0), axis=1).sum()) or 1e-3
        g = np.gradient(mid, axis=0)
        g /= np.maximum(np.linalg.norm(g, axis=1, keepdims=True), 1e-12)
        th = T - B
        h = np.linalg.norm(th, axis=1)
        v = th / np.maximum(h, 1e-12)[:, None]
        v -= (v * g).sum(1, keepdims=True) * g
        v /= np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-12)
        a = np.cross(g, v)
        ext = max(L / 3, 3 * gap)
        mid = np.vstack([mid[:1] - g[:1] * ext, mid])
        g, v, a, h = np.vstack([g[:1], g]), np.vstack([v[:1], v]), np.vstack([a[:1], a]), np.r_[h[:1], h]
        Hh = h / 2 + L / 4
        o = len(V) and sum(len(x) for x in V)
        sec = np.stack([mid + v * Hh[:, None] + a * gap / 2, mid + v * Hh[:, None] - a * gap / 2,
                        mid - v * Hh[:, None] - a * gap / 2, mid - v * Hh[:, None] + a * gap / 2], 1)   # (n+1, 4, 3)
        V.append(sec.reshape(-1, 3))
        k = len(sec)
        for i in range(k - 1):
            for c in range(4):
                c2 = (c + 1) % 4
                F.append([o + 4 * i + c, o + 4 * (i + 1) + c, o + 4 * (i + 1) + c2, o + 4 * i + c2])
        F.append([o + 3, o + 2, o + 1, o + 0])
        F.append([o + 4 * (k - 1) + 0, o + 4 * (k - 1) + 1, o + 4 * (k - 1) + 2, o + 4 * (k - 1) + 3])
        gg = mid[-1] - mid[1]
        gg /= max(np.linalg.norm(gg), 1e-12)
        vv = v[1:].mean(0)
        vv -= vv.dot(gg) * gg
        vv /= max(np.linalg.norm(vv), 1e-12)
        frames.append([mid[1], gg, vv, np.cross(gg, vv)])
        mids.append(mid[1:])
    return np.concatenate(V), np.asarray(F, np.int64), np.asarray(frames, float), np.asarray(mids, float)


FINGER_JOINTS = ((0.42, 0.06), (0.72, 0.05))   # (the knuckles along a finger from the web: place, how much wider)


def finger_rounds(cuts, gap, centre, V, n=24) -> dict:
    """what the rounding needs to find the fingers after the cut, per hand (the gaps grouped by the body's side): its
    frame - O (the webs' middle), e (web -> tips), a (across the fingers), v (palm -> back) -, s_cut (past the farthest
    web: there the slots part every finger from the next), the band the fingers lie in (across: from a finger's width
    past the first gap to past the last; through: the marks' thickness and more) and a finger's usual width. The
    fingers themselves are found in Blender as the pieces of the surface past s_cut (blender_improve.py): each one's
    axis and thickness from its own points - the rounding only evens out a finger that is there, it guesses none.
    All glTF -> arrays (rh_*) for blender_improve.py"""
    V = np.asarray(V, float)
    lines = []
    for cut in cuts:
        T = _resample(finger_order(cut["top"], centre), n)[::-1]
        B = _resample(finger_order(cut["bottom"], centre), n)[::-1]   # (web -> tip)
        lines.append(((T + B) / 2, np.linalg.norm(T - B, axis=1), T - B))
    groups = []
    for ln in lines:   # (a hand: the gaps whose middles lie within a fifth of the body's height of each other)
        m = ln[0].mean(0)
        for g in groups:
            if np.linalg.norm(g[0][0].mean(0) - m) < 0.2 * float(np.ptp(V[:, 1])):
                g.append(ln)
                break
        else:
            groups.append([ln])
    rows = []
    for g in groups:
        e = np.mean([(mid[-1] - mid[0]) / max(np.linalg.norm(mid[-1] - mid[0]), 1e-9) for mid, _, _ in g], 0)
        e /= np.linalg.norm(e)
        v = np.mean([tv.mean(0) / max(np.linalg.norm(tv.mean(0)), 1e-9) for _, _, tv in g], 0)
        v -= v.dot(e) * e
        v /= np.linalg.norm(v)
        a = np.cross(v, e)
        O = np.mean([mid[0] for mid, _, _ in g], 0)
        loc = [np.stack([(mid - O) @ e, (mid - O) @ a, (mid - O) @ v], -1) for mid, _, _ in g]
        s_cut = max(q[0, 0] for q in loc) + gap
        xs = sorted(float(q[:, 1].mean()) for q in loc)
        wbar = float(np.median(np.diff(xs))) - gap if len(xs) > 1 else float(np.median(np.concatenate([th for _, th, _ in g]))) * 0.8
        thick = float(np.median(np.concatenate([th for _, th, _ in g])))
        ym = float(np.mean([q[:, 2].mean() for q in loc]))
        rows.append([*O, *e, *a, *v, s_cut, xs[0] - 1.6 * wbar, xs[-1] + 1.6 * wbar, ym - 1.5 * thick, ym + 1.5 * thick, wbar])
    return {"rh": np.asarray(rows, float).reshape(-1, 18)}


def finger_cuts_of(st: dict, M) -> tuple:
    """the cuts as the state keeps them, each with two points a side at least, and with «mirrored» their mates across
    x = 0 (none where the user marked that gap there too) -> (cuts, the gap in the model's units, the body's middle)"""
    fg = st.get("fingers") or {}
    V = M["V"]
    height = float(np.ptp(V[:, 1])) or 1.0
    centre = (V.min(0) + V.max(0)) / 2
    cuts = [{"top": [list(p[:3]) for p in c["top"]], "bottom": [list(p[:3]) for p in c["bottom"]]}
            for c in fg.get("cuts") or [] if len(c.get("top") or []) >= 2 and len(c.get("bottom") or []) >= 2]
    if fg.get("sym", True):
        mid_of = lambda c: (np.asarray(c["top"], float).mean(0) + np.asarray(c["bottom"], float).mean(0)) / 2  # noqa: E731
        have = [mid_of(c) for c in cuts]
        fits = {}   # (one fit a hand: the marked hand's side)
        for c in list(cuts):
            m = {"top": [[-p[0], p[1], p[2]] for p in c["top"]], "bottom": [[-p[0], p[1], p[2]] for p in c["bottom"]]}
            if all(np.linalg.norm(mid_of(m) - h) > 0.02 * height for h in have):
                side = mid_of(c)[0] > centre[0]
                if side not in fits:
                    fits[side] = mirror_fit(V, [x for k in cuts if (mid_of(k)[0] > centre[0]) == side for x in (*k["top"], *k["bottom"])], height)
                R, t = fits[side]
                cuts.append({k: [list(np.asarray(p) @ R.T + t) for p in m[k]] for k in ("top", "bottom")})
    return cuts, float(fg.get("gap", 0.0012)) * height, centre


# ---- the fingers as tubes (the screen's FingerCut, state["fingers"]["tubes"]): each finger a tube from its tip to its
# base, a radius at each end (the sphere scaled as the eyes' are). Between two fingers next to each other (marked one
# after the other on a hand: thumb, index... little) everything round and between their tubes is cut out - from the
# tips to the line of the bases, through the hand's thickness between them - but the tubes themselves: the slot ends at
# the web, each finger is rounded to its own tube on the side facing its neighbour by the cut itself. Made of convex
# pieces the exact Boolean takes well (blender_improve.py): per gap the hull of its two tubes (the bases' halves towards
# the tips only) and of the room between their facing sides through the hand's thickness, less each tube. The rest of the cut (the walls' unwrap and paint, the evening out) reads the same middle
# lines and frames as the marked gaps gave: they are made from the tubes.

def _fib_dirs(n=96):
    i = np.arange(n) + 0.5
    phi = np.arccos(1 - 2 * i / n)
    th = np.pi * (1 + 5 ** 0.5) * i
    return np.stack([np.cos(th) * np.sin(phi), np.sin(th) * np.sin(phi), np.cos(phi)], 1)


JOINTS = (0.45, 0.75)   # (a finger's two knuckles from its base: where the joints' spheres go unless moved)
JOINTS_THUMB = (0.5,)   # (a thumb: a phalanx fewer - its one joint between its two; its third bone is in the palm)


def tube_axis(tb):
    b, t = np.asarray(tb["base"][:3], float), np.asarray(tb["tip"][:3], float)
    d = t - b
    return b, t, d / max(float(np.linalg.norm(d)), 1e-9), float(tb["rb"]), float(tb["rt"])


def tube_chain(tb) -> list:
    """a finger's tube as its nodes from the base to the tip - [(point, radius)]: the base, the joints (the screen's
    spheres on the knuckles: two, a thumb's one - where the user put them, else on the axis at JOINTS / JOINTS_THUMB, a
    little thicker) and the tip"""
    b, t, _, rb, rt = tube_axis(tb)
    fr = JOINTS_THUMB if tb.get("thumb") else JOINTS
    js = tb.get("joints") or []
    rj = tb.get("rj") or []
    if len(js) != len(fr):   # (joints of another count - the finger was another before: on the axis again)
        js, rj = [], []
    nodes = [(b, rb)]
    for k, f in enumerate(fr):
        p_ = np.asarray(js[k][:3], float) if k < len(js) and js[k] else b + (t - b) * f
        r_ = float(rj[k]) if k < len(rj) and rj[k] else (rb + (rt - rb) * f) * 1.08
        nodes.append((p_, r_))
    nodes.append((t, rt))
    return nodes


def tube_points(tb, dirs, half_base=False, k=1.0):
    b, t, d, rb, rt = tube_axis(tb)
    rb, rt = rb * k, rt * k
    base = b + rb * dirs
    if half_base:   # (the base's half towards the tip and its ring: nothing behind the base is cut)
        base = np.vstack([base[(dirs @ d) >= 0], b + rb * (dirs - np.outer(dirs @ d, d))[np.abs(dirs @ d) < 0.25]])
    return np.vstack([base, t + rt * dirs])


def tubes_of(st: dict, M) -> tuple:
    """the tubes as the state keeps them (with «mirrored» their mates on the other hand: the marks mirrored across
    x = 0 and fitted to that hand - mirror_fit - where the user marked none there), grouped by hand in the order they
    were marked -> ([[tube, ...] per hand], the body's height, its middle)"""
    fg = st.get("fingers") or {}
    V = M["V"]
    height = float(np.ptp(V[:, 1])) or 1.0
    centre = (V.min(0) + V.max(0)) / 2
    tubes = [{"base": [float(x) for x in tb["base"][:3]], "tip": [float(x) for x in tb["tip"][:3]],
              "rb": float(tb.get("rb") or 0.006 * height), "rt": float(tb.get("rt") or 0.005 * height),
              "joints": [[float(x) for x in j[:3]] for j in tb.get("joints") or [] if j], "rj": [float(x) for x in tb.get("rj") or []],
              "thumb": bool(tb.get("thumb"))}
             for tb in fg.get("tubes") or [] if tb.get("base") and tb.get("tip")]
    side = lambda tb: (np.asarray(tb["base"]) + np.asarray(tb["tip"]))[0] / 2 > centre[0]  # noqa: E731
    hands = {}
    for tb in tubes:
        hands.setdefault(side(tb), []).append(tb)
    for hd in hands.values():   # (a hand's first finger is its thumb - marked so, or so taken for marks made before)
        if not any(tb.get("thumb") for tb in hd):
            hd[0]["thumb"] = True
    if fg.get("sym", True):
        for sd in list(hands):
            if (not sd) in hands:
                continue   # (that hand is marked by hand)
            pts = [p for tb in hands[sd] for p in (tb["base"], tb["tip"])]
            R, t = mirror_fit(V, pts, height)
            mir = lambda p: list(np.asarray([-p[0], p[1], p[2]]) @ R.T + t)  # noqa: E731
            hands[not sd] = [{**tb, "base": mir(tb["base"]), "tip": mir(tb["tip"]), "joints": [mir(j) for j in tb["joints"]]}
                             for tb in hands[sd]]
    return [hands[k] for k in sorted(hands)], height, centre


def cut_volume(pieces, voxel):
    """one hand's cut as one closed surface, from a grid (voxel apart) of signed distances. A piece: (its hull's
    points, the planes it is kept ahead of, its two tubes' segments) - per pair of fingers, with that pair's own radii:
    inside its hull (the largest of the planes' n.x + d), ahead of both bases (a ramp: the slot's end deeper on the back
    of the hand, a web toward the palm), less its tubes (each segment a capsule whose radius goes from one node's to
    the next); the pieces joined - min over them of max(hull, -tubes) - and its zero level (marching cubes) -> V, F
    (outwards). Made so, not by Blender joining and taking away dozens of touching pieces: that came out inside out or
    open, and the cut left a wedge, rags, or no hand at all"""
    from scipy.spatial import ConvexHull
    from skimage.measure import marching_cubes
    lo = np.min([P.min(0) for P, _, _ in pieces], 0) - 3 * voxel
    hi = np.max([P.max(0) for P, _, _ in pieces], 0) + 3 * voxel
    shape = np.ceil((hi - lo) / voxel).astype(int) + 1
    axes = [lo[i] + np.arange(shape[i]) * voxel for i in range(3)]
    U = np.full(shape, np.inf, np.float32)
    for P, ahead, segs in pieces:   # (each piece on its own box of the grid)
        E = ConvexHull(P).equations
        a0 = np.maximum(((P.min(0) - lo) / voxel).astype(int) - 2, 0)
        a1 = np.minimum(((P.max(0) - lo) / voxel).astype(int) + 3, shape)
        X, Y, Z = np.meshgrid(*[axes[i][a0[i]:a1[i]] for i in range(3)], indexing="ij")
        G = np.stack([X, Y, Z], -1).reshape(-1, 3)
        d = np.full(len(G), -np.inf, np.float32)
        for row in E:   # (n.x + d for each plane, the largest: <= 0 inside)
            np.maximum(d, G @ row[:3] + row[3], out=d)
        T = np.full(len(G), np.inf, np.float32)
        for p0, p1, r0, r1 in segs:
            ab = p1 - p0
            L2 = float(ab @ ab) or 1e-12
            t = np.clip((G - p0) @ ab / L2, 0, 1)
            dd = np.linalg.norm(G - (p0 + t[:, None] * ab), axis=1) - (r0 + (r1 - r0) * t)
            np.minimum(T, dd.astype(np.float32), out=T)
        for q, nq, ramp in ahead:   # (nothing behind a finger's base: it is where the finger starts)
            extra = 0.0
            if ramp is not None:   # (the web: a saddle - the slot reaches the base only at the fingers' backs, the
                # web rising fast from there into the hand, furthest out by the palm; along each finger's side a little
                # further still, so its edge is a U between the two fingers, not a straight cut across)
                vv, top, thick, wp, wf, sf = ramp
                t = np.clip((top - G @ vv) / thick, 0, 1)
                extra = wp * (1 - (1 - t) ** 2) + wf * np.exp(-np.maximum(T, 0) / sf)
            np.maximum(d, (q @ nq + extra - G @ nq).astype(np.float32), out=d)
        c = np.maximum(d, -T)
        sub = U[a0[0]:a1[0], a0[1]:a1[1], a0[2]:a1[2]]
        np.minimum(sub, c.reshape(sub.shape), out=sub)
    C = U
    C[~np.isfinite(C)] = voxel * 10
    C[0, :, :] = C[-1, :, :] = C[:, 0, :] = C[:, -1, :] = C[:, :, 0] = C[:, :, -1] = voxel * 10   # (closed at the box)
    if (C < 0).sum() == 0:
        return None
    V, F, _, _ = marching_cubes(C, 0.0, spacing=(voxel, voxel, voxel))
    V = V + lo
    F = F.astype(np.int64)
    vol = float(np.einsum("ij,ij->i", V[F[:, 0]], np.cross(V[F[:, 1]], V[F[:, 2]])).sum()) / 6
    if vol < 0:
        F = F[:, ::-1]
    return V, F


def tube_cutter(hands, height, n=12, gap_min=None) -> dict:
    """what the exact Boolean takes out, per hand one piece: the slots' pieces (role 0: per pair of fingers next to each
    other, per segment of their tubes - base, joint, joint, tip - the hull of the two segments' facing halves and of the
    room between them through the hand) joined, less each finger's whole tube (role 1: chain_mesh) - so no cut runs over
    walls an earlier one made (two pieces taking away the same tube: the second one's faces lay on the first one's
    walls, and the exact Boolean threw the whole body away). -> {piece_V, piece_F, piece_of (per face), piece_role,
    piece_gap (the hand), cuts: [{top, bottom}] (glTF)}. Through the hand: the normal of the hand's plane (all its
    nodes) - a pair's own one tilted with a thumb 36 degrees off the index"""
    dirs = _fib_dirs()
    Vs, Fs, of, role, gapi, fing, cuts = [], [], [], [], [], [], []
    off, k, fid = 0, 0, 0
    gap_min = 0.0012 * height if gap_min is None else gap_min

    def add(V, F, ro, g, fi=-1):
        nonlocal off, k
        Vs.append(V)
        Fs.append(F + off)
        of.extend([k] * len(F))
        role.append(ro)
        gapi.append(g)
        fing.append(fi)
        off += len(V)
        k += 1

    knP, knR, knF, knK, knUp = [], [], [], [], []
    for hi, hand in enumerate(hands):
        chains = [[list(x) for x in tube_chain(tb)] for tb in hand]
        if len(chains) < 2:
            continue
        allp = np.array([p_ for ch in chains for p_, _ in ch])
        w_, U = np.linalg.eigh(np.cov((allp - allp.mean(0)).T))
        v = U[:, 0] * (1 if U[1, 0] >= 0 else -1)   # (up is the back of the hand: a T-pose's palms face down)
        for ch in chains:   # (for the knuckles - blender_improve: each finger's nodes, base 0, joint 1, tip 2)
            for j, (p_, r_) in enumerate(ch):
                knP.append(np.asarray(p_, float))
                knR.append(float(r_))
                knF.append(len(knUp))
                knK.append(0 if j == 0 else 2 if j == len(ch) - 1 else 1)
            knUp.append(v)
        pieces = []
        def at(ch, fs):
            """a chain resampled at fractions of its length along it (the points and radii between nodes)"""
            P_ = np.array([p_ for p_, _ in ch], float)
            R_ = np.array([r_ for _, r_ in ch], float)
            cum = np.r_[0, np.cumsum(np.linalg.norm(np.diff(P_, axis=0), axis=1))]
            u = cum / max(cum[-1], 1e-12)
            return [[np.array([np.interp(f, u, P_[:, k]) for k in range(3)]), float(np.interp(f, u, R_))] for f in fs]

        def fracs(ch):
            P_ = np.array([p_ for p_, _ in ch], float)
            cum = np.r_[0, np.cumsum(np.linalg.norm(np.diff(P_, axis=0), axis=1))]
            return cum / max(cum[-1], 1e-12)

        for pi, (A0, B0) in enumerate(zip(chains, chains[1:])):
            L1 = float(np.mean([np.linalg.norm(np.asarray(ch[1][0]) - np.asarray(ch[0][0])) for ch in (A0, B0)]))   # (the first phalanx)
            if len(A0) != len(B0):   # (a thumb's chain beside an index's: both at the places of either's nodes)
                fs = np.unique(np.round(np.r_[fracs(A0), fracs(B0)], 4))
                A0, B0 = at(A0, fs), at(B0, fs)
            # this pair's own radii, node by node: two tubes that overlap made thinner (the slot gap_min wide at
            # least); a tube thinner than half the room to its neighbour made wider up to it (1.5 times at most) - a
            # finger's tube short of its edge let the slot run over the finger's own back and cut a strip off it
            A, B = [list(x) for x in A0], [list(x) for x in B0]
            for j in range(len(A)):
                half = (float(np.linalg.norm(A[j][0] - B[j][0])) - gap_min) / 2
                if half <= 0:
                    continue
                if A[j][1] + B[j][1] > 2 * half:
                    f = 2 * half / (A[j][1] + B[j][1])
                    A[j][1], B[j][1] = A[j][1] * f, B[j][1] * f
                A[j][1] = max(A[j][1], min(half, 1.5 * A[j][1]))
                B[j][1] = max(B[j][1], min(half, 1.5 * B[j][1]))
            r = max(x[1] for x in A + B)
            # the web (by the first phalanx's length: a person's reaches about half of it on the back of the hand,
            # nearly all of it by the palm): its saddle from the fingers' backs at the bases, its U along their sides
            top = max(float(A[0][0] @ v) + A[0][1], float(B[0][0] @ v) + B[0][1])
            rb = (A[0][1] + B[0][1]) / 2
            ramp = (v, top, 2.0 * rb, 0.8 * L1, 0.3 * L1, 0.3 * rb)
            # (its tubes: the pair's two with these radii, every other finger of the hand as marked - a piece never cuts
            # into a third finger it reaches)
            others = [ch for k_, ch in enumerate(chains) if k_ not in (pi, pi + 1)]
            segs = [(np.asarray(ch[j][0], float), np.asarray(ch[j + 1][0], float), float(ch[j][1]), float(ch[j + 1][1]))
                    for ch in [A, B] + others for j in range(len(ch) - 1)]
            last = len(A) - 2
            for j in range(len(A) - 1):
                sa = {"base": A[j][0], "tip": A[j + 1][0], "rb": A[j][1], "rt": A[j + 1][1]}
                sb = {"base": B[j][0], "tip": B[j + 1][0], "rb": B[j][1], "rt": B[j + 1][1]}
                bA, tA, dA, rbA, rtA = tube_axis(sa)
                bB, tB, dB, rbB, rtB = tube_axis(sb)
                d = dA + dB
                d /= max(np.linalg.norm(d), 1e-9)
                a = ((bB + tB) - (bA + tA)) / 2
                a -= a.dot(d) * d
                a /= max(np.linalg.norm(a), 1e-9)
                # (the two segments' facing halves, a little inside the tubes - each piece by its own few hundredths, so
                # no two pieces' faces lie on each other - and, through the hand's thickness, only the room between
                # their facing sides: what joins the fingers over and under the slot goes, a finger's back and palm stay)
                kk = 0.97 - 0.004 * pi - 0.0013 * j
                PA, PB = tube_points(sa, dirs, j == 0, kk), tube_points(sb, dirs, j == 0, kk)
                # (of each tube only the third facing the other: the slot's side - its back and palm kept with their
                # own skin; the whole facing half pared them, the cut's plain walls over half a finger and the old
                # skin's edge in rags where it met the tube at a glancing angle)
                PA = PA[((PA - (bA + tA) / 2) @ a) > 0.45 * max(rbA, rtA)]
                PB = PB[((PB - (bB + tB) / 2) @ a) < -0.45 * max(rbB, rtB)]
                inner = np.array([bA + a * rbA * kk, tA + a * rtA * kk, bB - a * rbB * kk, tB - a * rtB * kk])
                P = np.vstack([PA, PB, inner + v * 1.6 * r, inner - v * 1.6 * r])
                if j == last:   # (past the tips too)
                    P = np.vstack([P, np.vstack([tA + rtA * dirs, tB + rtB * dirs]) + d * 0.6 * max(rtA, rtB)])
                # (the slot only ahead of both fingers' bases - the base's sphere marks where a finger starts: between a
                # thumb and an index whose bases lie 3 cm apart the slot ran across the palm and cut a pocket in it)
                ahead = []
                for ch in (A, B):
                    d0 = np.asarray(ch[1][0], float) - np.asarray(ch[0][0], float)
                    ahead.append((np.asarray(ch[0][0], float), d0 / max(np.linalg.norm(d0), 1e-12), ramp))
                pieces.append((P, ahead, segs))
            mids = np.array([(pa + pb) / 2 for (pa, _), (pb, _) in zip(A, B)])[::-1]   # (from the tips in)
            mid = _resample(mids, n)
            h = float(np.mean([x[1] for x in A + B]))
            cuts.append({"top": (mid + v * h).tolist(), "bottom": (mid - v * h).tolist()})
        # (0.4 mm a voxel on a figure a metre tall: at 0.6 the slot's rim came out in teeth)
        vm = cut_volume(pieces, max(0.0004 * height, 1e-5)) if pieces else None
        if vm is not None:
            add(*vm, 0, hi)
    if not Vs:
        return {}
    return {"piece_V": np.concatenate(Vs), "piece_F": np.concatenate(Fs), "piece_of": np.asarray(of, np.int64),
            "piece_role": np.asarray(role, np.int64), "piece_gap": np.asarray(gapi, np.int64),
            "piece_finger": np.asarray(fing, np.int64), "cuts": cuts,
            "kn_P": np.asarray(knP, float).reshape(-1, 3), "kn_R": np.asarray(knR, float), "kn_f": np.asarray(knF, np.int64),
            "kn_k": np.asarray(knK, np.int64), "kn_up": np.asarray(knUp, float).reshape(-1, 3)}


def mirror_fit(V, pts, height, rounds=40):
    """(R, t) laying the mirror image of one hand onto the other: the model's points round the marks (pts) mirrored
    across x = 0, then fitted rigidly to the model there (ICP, the nearest 70 % of the pairs a round). A generated
    character's hands are seldom mirror images (one turned a few degrees, its fingers spread another way): marks only
    mirrored missed the other hand's gaps by millimetres - a sliver cut off a finger, the web left whole (the right hand
    of hero_goblin_undercloth). No better fit than the plain mirror: the plain mirror (identity)."""
    from scipy.spatial import cKDTree
    P = np.asarray(pts, float)[:, :3]
    c = P.mean(0)
    r = max(float(np.linalg.norm(P - c, axis=1).max()) * 1.6, 0.035 * height)
    src = V[np.linalg.norm(V - c, axis=1) < r] * [-1, 1, 1]
    cm = c * [-1, 1, 1]
    dst = V[np.linalg.norm(V - cm, axis=1) < r * 1.5]
    eye = (np.eye(3), np.zeros(3))
    if len(src) < 50 or len(dst) < 50:
        return eye
    tree = cKDTree(dst)

    def err(R, t):
        d, _ = tree.query(src @ R.T + t)
        return float(np.sort(d)[: int(len(d) * 0.7)].mean())
    R, t = eye
    e0 = err(R, t)
    for _ in range(rounds):
        X = src @ R.T + t
        d, j = tree.query(X)
        keep = d <= np.quantile(d, 0.7)
        A, B = X[keep], dst[j[keep]]
        a, b = A.mean(0), B.mean(0)
        U, _, Wt = np.linalg.svd((A - a).T @ (B - b))
        D = np.diag([1, 1, np.sign(np.linalg.det(Wt.T @ U.T))])
        dR = Wt.T @ D @ U.T
        R, t = dR @ R, dR @ (t - a) + b
    return (R, t) if err(R, t) < e0 else eye


def finger_walls_fill(glb: Path, walls_npy: Path, out: Path, cutter_npz: Path = None, shade: float = 1.0) -> dict:
    """the cut's new walls painted with the skin round them: per texel the colour of the surface nearest it (its 48
    nearest texels off the walls, weighted by distance - the back's and the palm's edges meeting in the middle), with
    the skin's own pattern laid in - the fine part of a square of the atlas piece next to the wall (its jumps pressed),
    laid on the wall by the wall's own plane (the gap's frame from finger_cutter: one patch over the whole wall,
    mirrored over itself where the wall is longer, so the pieces the wall was unwrapped in do not show); 2 pixels round
    each wall piece filled the same (mip levels); the metal / roughness picture the nearest's, a normal map flat there"""
    from scipy.ndimage import binary_dilation, distance_transform_edt, gaussian_filter, label
    from scipy.spatial import cKDTree
    M = load(glb)
    C = np.load(walls_npy).reshape(-1, 3)
    F, V = M["F"], M["V"]
    wall = np.zeros(len(F), bool)
    if len(C):
        dist, j = cKDTree(V[F].mean(1)).query(C)
        wall[j[dist < 1e-4 * float(np.ptp(V, axis=0).max())]] = True
    if not wall.any():
        shutil.copy2(glb, out)
        return {"walls": 0}
    H, W = M["tex"].shape[:2]
    Tx = texels(M)
    wt = wall[Tx["fid"]]
    covered = np.zeros(H * W, bool)
    covered[Tx["idx"]] = True
    wmask = np.zeros(H * W, bool)
    wmask[Tx["idx"][wt]] = True
    wmask = wmask.reshape(H, W)
    rest = np.zeros(H * W, bool)
    rest[Tx["idx"][~wt]] = True
    rest = rest.reshape(H, W) & ~wmask
    tex = M["tex"].astype(np.float32)
    flat = tex.reshape(-1, 3)
    # the colour of the surface round each wall texel (only the hands' neighbourhood in the tree)
    wp = Tx["pos"][wt]
    pad = 0.05 * float(np.ptp(V[:, 1]))
    sel = (~wt) & np.all(Tx["pos"] > wp.min(0) - pad, 1) & np.all(Tx["pos"] < wp.max(0) + pad, 1)
    sp, sidx = Tx["pos"][sel], Tx["idx"][sel]
    tree = cKDTree(sp)
    dd, ii = tree.query(wp, k=min(48, len(sp)))
    w = np.exp(-2 * (dd / np.maximum(dd[:, -1:], 1e-9)) ** 2)
    broad = (flat[sidx[ii]] * w[..., None]).sum(1) / w.sum(1, keepdims=True)
    col = broad.copy()
    wy, wx = np.divmod(Tx["idx"][wt], W)
    pieces = 0
    if cutter_npz is not None and Path(cutter_npz).exists():
        z = np.load(cutter_npz)
        frames, mids = z["frames"], z["mids"]
        # the skin's pattern: the texture's fine part (its blur taken off inside the covered texels, jumps pressed)
        cov2 = rest.astype(np.float32)
        blur = np.stack([gaussian_filter(tex[..., c] * cov2, 2.5) for c in range(3)], -1) / np.maximum(gaussian_filter(cov2, 2.5), 1e-6)[..., None]
        fine = 20 * np.tanh((tex - blur) / 20) * rest[..., None]
        # (the texture's own density: pixels per unit)
        T3, P3 = M["UV"][F[~wall]] * [W, H], V[F[~wall]]
        a3 = 0.5 * np.linalg.norm(np.cross(P3[:, 1] - P3[:, 0], P3[:, 2] - P3[:, 0]), axis=1)
        au = 0.5 * np.abs((T3[:, 1, 0] - T3[:, 0, 0]) * (T3[:, 2, 1] - T3[:, 0, 1]) - (T3[:, 2, 0] - T3[:, 0, 0]) * (T3[:, 1, 1] - T3[:, 0, 1]))
        okd = (a3 > 0) & (au > 0)
        D = float(np.median(np.sqrt(au[okd] / a3[okd])))
        fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
        fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
        nf = fn[Tx["fid"][wt]]
        K, n = mids.shape[:2]
        _, mi = cKDTree(mids.reshape(-1, 3)).query(wp)
        kk = mi // n
        dn = (nf * frames[kk, 3]).sum(1)
        side = np.where(dn > 0.5, 0, np.where(dn < -0.5, 1, 2))
        lab_r, _ = label(rest)
        _, near_i = tree.query(wp, k=1)

        def bounce(x, m):   # (mirrored over and over: no seam where the patch repeats)
            x = np.mod(np.round(x).astype(int), 2 * m)
            return np.where(x < m, x, 2 * m - 1 - x)
        for k in range(K):
            # (the wall's colour from the back's edge to the palm's: the nearest surface on each side of the gap's
            # middle line, mixed by how far each is - no step where the two meet halfway)
            onk = kk == k
            _, g_, v_, n_ = frames[k]
            near_k = np.linalg.norm(sp[:, None, :] - mids[k][None, ::3, :], axis=2).min(1) < 0.6 * np.linalg.norm(mids[k][-1] - mids[k][0]) + pad / 5
            spk, sik = sp[near_k], sidx[near_k]
            _, mk = cKDTree(mids[k]).query(spk)
            up = ((spk - mids[k][mk]) @ v_) > 0
            if up.sum() >= 8 and (~up).sum() >= 8:
                cs = []
                for half in (up, ~up):
                    th = cKDTree(spk[half])
                    d_h, i_h = th.query(wp[onk], k=16)
                    w_h = np.exp(-2 * (d_h / np.maximum(d_h[:, -1:], 1e-9)) ** 2)
                    cs.append(((flat[sik[half][i_h]] * w_h[..., None]).sum(1) / w_h.sum(1, keepdims=True), d_h[:, 0]))
                (c_up, d_up), (c_dn, d_dn) = cs
                tt = (d_dn / np.maximum(d_up + d_dn, 1e-9))[:, None]
                col[onk] = tt * c_up + (1 - tt) * c_dn
            for s in (0, 1, 2):
                on = (kk == k) & (side == s)
                if not on.any():
                    continue
                a_, b_ = (g_, v_) if s < 2 else (n_, v_)
                pu, pv = wp[on] @ a_ * D, wp[on] @ b_ * D
                a_idx = sidx[near_i[on]]   # (the atlas piece next to this wall: where its nearest texels lie)
                piece = np.bincount(lab_r.ravel()[a_idx]).argmax()
                if piece == 0:
                    continue
                inside = distance_transform_edt(lab_r == piece)
                ay, ax = np.divmod(a_idx, W)
                sy0, sx0 = int(np.median(ay)), int(np.median(ax))
                yy, xx = np.mgrid[max(0, sy0 - 48): min(H, sy0 + 49), max(0, sx0 - 48): min(W, sx0 + 49)]
                room = inside[yy, xx] - 0.15 * np.hypot(yy - sy0, xx - sx0)   # (a deep square, near the wall)
                j_ = np.argmax(room)
                cy, cx, r = int(yy.ravel()[j_]), int(xx.ravel()[j_]), int(min(inside[yy, xx].ravel()[j_] / 1.42, 24))
                if r < 3:
                    continue
                py = cy - r + bounce(pv - pv.min(), 2 * r)
                px = cx - r + bounce(pu - pu.min(), 2 * r)
                col[on] += fine[np.clip(py, 0, H - 1), np.clip(px, 0, W - 1)]
                pieces += 1
    nw = pieces
    out_img = tex.copy()
    # (shade < 1: the walls a little darker than the skin round them - a slot between fingers is in their shadow; at the
    # skin's own brightness the slot's narrow upper wall read as a pale strip along each finger); the darkening comes in
    # over the first few millimetres off the skin, so the wall's ragged edge on it does not show as a line of teeth
    ramp = 0.004 * float(np.ptp(V[:, 1]))
    x_ = np.clip(dd[:, 0] / max(ramp, 1e-9), 0, 1)
    sh = 1 - (1 - shade) * x_ * x_ * (3 - 2 * x_)
    out_img[wy, wx] = col * sh[:, None]
    # (round the walls: the same colours a few pixels out, where nothing else lies)
    ring = binary_dilation(wmask, iterations=2) & ~covered.reshape(H, W) & ~wmask
    _, (iy, ix) = distance_transform_edt(~wmask, return_indices=True)
    out_img[ring] = out_img[iy[ring], ix[ring]]
    images = {M["base_img"]: Image.fromarray(out_img.clip(0, 255).astype(np.uint8))}
    if M.get("mr") is not None and M.get("mr_img") is not None and M["mr_img"] != M["base_img"]:
        mr = M["mr"].astype(np.float32).copy()
        mflat = M["mr"].astype(np.float32).reshape(-1, 3)
        mr[wy, wx] = (mflat[sidx[ii]] * w[..., None]).sum(1) / w.sum(1, keepdims=True)
        mr[ring] = mr[iy[ring], ix[ring]]
        images[M["mr_img"]] = Image.fromarray(mr.clip(0, 255).astype(np.uint8))
    mat = M["j"]["materials"][next((p.get("material", 0) for m in M["j"]["meshes"] for p in m["primitives"]), 0)]
    nref = mat.get("normalTexture")
    if nref:
        tx = M["j"]["textures"][nref["index"]]
        ni = tx.get("source", (tx.get("extensions") or {}).get("EXT_texture_webp", {}).get("source"))
        if ni is not None and ni not in images:
            bv = M["j"]["bufferViews"][M["j"]["images"][ni]["bufferView"]]
            data = M["bin"][bv.get("byteOffset", 0): bv.get("byteOffset", 0) + bv["byteLength"]]
            nm = np.asarray(Image.open(io.BytesIO(data)).convert("RGB")).copy()
            if nm.shape[:2] == (H, W):
                nm[wy, wx] = (128, 128, 255)
                nm[ring] = (128, 128, 255)
                images[ni] = Image.fromarray(nm)
    save_images(glb, out, images)
    return {"walls": int(wall.sum()), "texels": int(wt.sum()), "pieces": int(nw)}


def finger_wall_fids(d: Path, M) -> "np.ndarray | None":
    """the base's faces that are the fingers' cut walls (while the base is cut) -> bool per face, or None"""
    from scipy.spatial import cKDTree
    wn = d / "fingers_walls.npy"
    if not (d / "before_uncut.glb").exists() or not wn.exists():
        return None
    C = np.load(wn).reshape(-1, 3)
    if not len(C):
        return None
    F, V = M["F"], M["V"]
    dist, j = cKDTree(V[F].mean(1)).query(C)
    out = np.zeros(len(F), bool)
    out[j[dist < 1e-4 * float(np.ptp(V, axis=0).max())]] = True
    return out if out.any() else None


def cut_fingers(cat: str, stem: str, cfg: dict, draft_dir: Path, log=None) -> dict:
    """the gaps marked (state["fingers"]) cut out of the model made before any cut (before_uncut.glb, kept on the
    first cut) -> before.glb, the base every step works on; the draft's own GLB too while it is not improved (an
    improved one: «Improve» again)"""
    say = log or (lambda *_: None)
    glb = Path(draft_dir) / f"{stem}.glb"
    d = improve_dir(cfg, cat, stem)
    base = d / "before.glb"
    if not base.exists():
        shutil.copy2(glb, base)
    uncut = d / "before_uncut.glb"
    if not uncut.exists():
        shutil.copy2(base, uncut)
    st = load_state(d)
    M0 = load(uncut)
    tubes = {}
    if (st.get("fingers") or {}).get("tubes"):   # (the fingers as tubes: the gaps between them made from those)
        hands, height, centre = tubes_of(st, M0)
        tubes = tube_cutter(hands, height, gap_min=float((st.get("fingers") or {}).get("gap", 0.0012)) * height)
        cuts, gap = tubes.pop("cuts", []), 0.0012 * height
        if not cuts:
            raise RuntimeError("no two fingers next to each other: mark at least two tubes on a hand")
    else:
        cuts, gap, centre = finger_cuts_of(st, M0)
        if not cuts:
            raise RuntimeError("no gap with two points on the back and two on the palm")
    t = time.time()
    V, F, frames, mids = finger_cutter(cuts, gap, centre)
    rounds = finger_rounds(cuts, gap, centre, M0["V"]) if (st.get("fingers") or {}).get("round", True) else {}
    if not rounds:   # (the knuckles are part of evening the fingers out)
        tubes = {k: x for k, x in tubes.items() if not k.startswith("kn_")}
    npz = d / "fingers_cutter.npz"
    np.savez(npz, V=V, F=F, frames=frames, mids=mids, **rounds, **tubes)
    say("fingers")
    res = blender(cfg, [uncut, d / "fingers_raw.glb", f"fingers={npz}", f"walls={d / 'fingers_walls.npy'}"])
    say("fingers fill")
    fill = finger_walls_fill(d / "fingers_raw.glb", d / "fingers_walls.npy", d / "fingers.glb", npz, shade=0.82 if tubes else 1.0)
    shutil.copy2(d / "fingers.glb", base)
    info_p = Path(draft_dir) / f"{stem}.json"
    info = json.loads(info_p.read_text(encoding="utf-8")) if info_p.exists() else {}
    draft = not info.get("improved")
    if draft:   # (not improved yet: the draft is the model as it came - now cut)
        shutil.copy2(base, glb)
        try:
            import sf3d_tool as T
            T.render_previews(glb, d, Path(draft_dir) / f"{stem}_icon.png", cfg)
        except Exception:  # noqa: BLE001
            pass
    st = load_state(d)
    st.setdefault("fingers", {})["applied"] = {"cuts": len(cuts), "when": time.strftime("%Y-%m-%d %H:%M"),
                                               "blender": res.get("fingers"), "fill": fill}
    save_state(d, st)
    return {"cuts": len(cuts), "draft_updated": draft, "seconds": round(time.time() - t, 1), "blender": res.get("fingers"), "fill": fill}


def cut_piece_fingers(glb_in: Path, cuts: list, gap: float, centre, out: Path, cfg: dict) -> dict:
    """A glove's fused fingers cut apart (the armour editor's glove markup gives the gaps: between two fingers, from
    the middle of their tips to the web): the same slabs, Boolean and walls' fill as «Разделить пальцы», on a piece's
    file, no rounding. Its working files beside out -> {cuts, blender, fill}"""
    d = Path(out).parent
    V, F, frames, mids = finger_cutter(cuts, gap, centre)
    npz = d / "fingers_cutter.npz"
    np.savez(npz, V=V, F=F, frames=frames, mids=mids)
    res = blender(cfg, [glb_in, d / "fingers_raw.glb", f"fingers={npz}", f"walls={d / 'fingers_walls.npy'}"])
    fill = finger_walls_fill(d / "fingers_raw.glb", d / "fingers_walls.npy", Path(out), npz)
    return {"cuts": len(cuts), "blender": res.get("fingers"), "fill": fill}


def restore_fingers(cat: str, stem: str, cfg: dict, draft_dir: Path) -> bool:
    """the model as before any cut back as the base (and as the draft while it is not improved); the marks kept"""
    d = improve_dir(cfg, cat, stem)
    uncut = d / "before_uncut.glb"
    if not uncut.exists():
        return False
    shutil.copy2(uncut, d / "before.glb")
    uncut.unlink()
    info_p = Path(draft_dir) / f"{stem}.json"
    info = json.loads(info_p.read_text(encoding="utf-8")) if info_p.exists() else {}
    if not info.get("improved"):
        glb = Path(draft_dir) / f"{stem}.glb"
        shutil.copy2(d / "before.glb", glb)
        try:
            import sf3d_tool as T
            T.render_previews(glb, d, Path(draft_dir) / f"{stem}_icon.png", cfg)
        except Exception:  # noqa: BLE001
            pass
    st = load_state(d)
    (st.get("fingers") or {}).pop("applied", None)
    save_state(d, st)
    return True


def save_fingers(cat: str, stem: str, cfg: dict, fingers: dict) -> dict:
    """the gaps' marks and the options as the screen sends them (a point: x, y, z and its surface's normal)"""
    d = improve_dir(cfg, cat, stem)
    st = load_state(d)
    old = st.get("fingers") or {}
    clean = [{"top": [[float(x) for x in p[:6]] for p in c.get("top") or []],
              "bottom": [[float(x) for x in p[:6]] for p in c.get("bottom") or []]} for c in fingers.get("cuts") or []]
    tubes = [{"base": [float(x) for x in tb["base"][:6]], "tip": [float(x) for x in tb["tip"][:6]],
              "rb": float(tb.get("rb") or 0), "rt": float(tb.get("rt") or 0), "fit": bool(tb.get("fit", True)),
              "joints": [[float(x) for x in j[:6]] for j in tb.get("joints") or [] if j], "rj": [float(x) for x in tb.get("rj") or []],
              "jfit": bool(tb.get("jfit", True)), "thumb": bool(tb.get("thumb"))}
             for tb in fingers.get("tubes") or [] if tb.get("base") and tb.get("tip")]   # (the fingers as tubes; fit: radii by the app)
    st["fingers"] = {**old, "cuts": clean, "tubes": tubes, "gap": float(fingers.get("gap", old.get("gap", 0.0012))),
                     "sym": bool(fingers.get("sym", old.get("sym", True))), "round": bool(fingers.get("round", old.get("round", True)))}
    save_state(d, st)
    return st["fingers"]


# ------------------------------------------------------------------ E: the missing sides through Codex
CODEX_SIDE = {"back": "from behind (the camera looks at its back)",
              "left": "from its own left side (a side view, the character faces the left edge of the picture)",
              "right": "from its own right side (a side view, the character faces the right edge of the picture)",
              "top": "from straight above (the camera looks down at the top of its head and shoulders; its face is at the "
                     "bottom of the picture)",
              "front": "from the front"}
CODEX_PROMPT = ("The FIRST attached picture is a render of a 3D game model, seen {side}. The SECOND attached picture "
                "is the original concept art of the same object, seen from the front.\n"
                "Repaint the first picture so the colours, skin, clothes, materials and small details match the concept "
                "art exactly (the same object, now seen {side}). Keep the first picture's silhouette, pose, proportions, "
                "camera angle, framing and picture size exactly as they are: every outline stays where it is, nothing "
                "added outside the object, nothing cut away. Soft even studio lighting like the concept art, plain flat "
                "light grey background, no ground shadow, no text.")


def codex_sides(cat: str, stem: str, cfg: dict, draft_dir: Path, views: list, log=None, opts=None,
                provider: str = "codex") -> dict:
    """the model (its pictures projected first, so the render already carries the concept's colours) rendered from each
    missing side, then repainted by an AI -> state["codex"][view] = {path, accepted: False} for the user to judge.
    provider: "codex" (ChatGPT through Codex, the subscription) or "openrouter" (the key's picture model; its answer
    put back into the render's frame, so the outlines stay where they are)"""
    import refgen as RF
    say = log or (lambda *_: None)
    glb = Path(draft_dir) / f"{stem}.glb"
    info_p = Path(draft_dir) / f"{stem}.json"
    info = json.loads(info_p.read_text(encoding="utf-8")) if info_p.exists() else {}
    d = improve_dir(cfg, cat, stem)
    base = d / "before.glb"
    if not base.exists():
        shutil.copy2(glb, base)
    st = load_state(d)
    pics = pictures(st, info)
    front = (pics.get("front") or {}).get("path")
    if not front:
        raise RuntimeError("no front picture")
    src = base
    if pics:
        say("A (for the render)")
        cams = {}
        M = None
        for v, x in pics.items():
            cams[v], _, M = fitted(d, st, base, v, x["path"], M)
        _marks3d(st, base, M, info.get("category") or cat)
        sizes = {v: Image.open(x["path"]).size for v, x in pics.items()}
        project(base, d / "codex_base.glb", {v: x["path"] for v, x in pics.items()}, cams=cams,
                pins=view_pins(st, cams, {v: x["path"] for v, x in pics.items()}, False, sizes), skin_warp=skin_warp_of(d, st, base),
                brush=brush_of(d, st, base, M), ai=skin_ai_of(d, st, base, M), brush3d=st.get("brush3d") or None,
                keep_fids=finger_wall_fids(d, M or load(base)))
        src = d / "codex_base.glb"
    fw, fh = Image.open(front).size
    w = 864
    h = int(round(w * fh / fw))
    blender(cfg, [src, d / "codex_src", f"render={','.join(views)}", f"w={w}", f"h={h}"])
    out = {}
    for v in views:
        t = time.time()
        say(f"Codex {v}")
        png = d / f"codex_{v}.png"
        try:
            prompt, srcs = CODEX_PROMPT.format(side=CODEX_SIDE[v]), [d / f"codex_src_{v}.png", front]
            if provider == "openrouter":
                RF.openrouter_image(cfg.get("openrouter_key", ""), cfg.get("openrouter_image_model", "google/gemini-2.5-flash-image"),
                                    prompt, srcs, png, aspect=RF.nearest_ratio(w, h))
                RF.fit_frame(png, Image.open(srcs[0]).size)   # (the render's own size: the outlines must stay on it)
            else:
                RF.codex_image(prompt, srcs, png, timeout=900)
            st.setdefault("codex", {})[v] = {"path": str(png), "render": str(d / f"codex_src_{v}.png"), "accepted": False,
                                             "seconds": round(time.time() - t, 1), "provider": provider}
            out[v] = {"ok": True, "seconds": round(time.time() - t, 1)}
        except Exception as e:  # noqa: BLE001
            out[v] = {"ok": False, "error": str(e)[-300:]}
        save_state(d, st)
    return out


HEAD_SIDE = {"head_front": "from the front", "head_left": "from its own left side (the face looks to the left edge)",
             "head_right": "from its own right side (the face looks to the right edge)", "head_back": "from behind"}
HEAD_PROMPT = ("The FIRST attached picture is a close-up render of a 3D game character's head, seen {side}. The SECOND "
               "attached picture is the character's concept art, its head seen from the front. The THIRD attached "
               "picture is the first one's shape alone, plain grey, the same camera: paint each feature only where that "
               "shape has it (a brow, an eye, a nostril the render's colours carry where the shape has none: plain skin "
               "there).\n"
               "Repaint the first picture so the head matches the concept art exactly: the skin and its colour, the "
               "eyes with their lids and lashes, the brows, the nose, the lips, the ears, the hair - crisp, clean and "
               "natural where the render has them smudged, doubled or blotchy. Keep the first picture's silhouette, "
               "every outline, the camera, the framing and the picture size exactly as they are, and every feature "
               "where the render has it: do not move, resize or redraw the shape of the eyes, the nose, the mouth or "
               "the ears, paint them in place. Even flat light: no shadows, no highlights, no rim light. The "
               "background stays plain flat light grey. No text.")


def head_keep(M):
    """the head's faces without T-posed arms that reach above the neck's line (the body's cut; the plain level cut
    when the landmarks are not found)"""
    try:
        bc = body_cut(M, guess_marks3d(M))
    except Exception:  # noqa: BLE001
        bc = None
    if bc is not None:
        return bc["labels"] == 0
    return head_faces(M)[0]


def head_frame(M):
    """the head's box (with the ears) -> its middle (glTF) and the square side that holds it from any side round it"""
    keep = head_keep(M)
    hv = M["V"][np.unique(M["F"][keep])]
    lo, hi = hv.min(0), hv.max(0)
    c = (lo + hi) / 2
    size = float(max(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2])) * 1.12
    return c, size


def head_cam(view, c, size, W):
    """the close-up's camera (s, tx, ty) for project_pts: the head's middle at the picture's middle"""
    d, r, u = view_axes(view)
    s = W / size
    return (s, W / 2 - s * float(c @ r), W / 2 + s * float(c @ u))


def codex_head(cat: str, stem: str, cfg: dict, draft_dir: Path, views: list, log=None, provider: str = "codex",
               colour: str = "concept") -> dict:
    """the head close up from each side asked - the draft as it is now, rendered square (its camera known), repainted
    by an AI after the front picture's head -> state["codex"][head_*] = {path, render, cam, accepted: False}"""
    import refgen as RF
    say = log or (lambda *_: None)
    glb = Path(draft_dir) / f"{stem}.glb"
    info_p = Path(draft_dir) / f"{stem}.json"
    info = json.loads(info_p.read_text(encoding="utf-8")) if info_p.exists() else {}
    d = improve_dir(cfg, cat, stem)
    base = d / "before.glb"
    if not base.exists():
        shutil.copy2(glb, base)
    st = load_state(d)
    pics = pictures(st, info)
    front = (pics.get("front") or {}).get("path")
    if not front:
        raise RuntimeError("no front picture")
    Mb = load(base)
    c, size = head_frame(Mb)
    W = 1024
    st["head_frame"] = {"c": [float(x) for x in c], "size": float(size)}
    save_state(d, st)
    # (the head drawn from the pictures alone - the brush's strokes left out, so the AI paints the head, not them)
    say("A (for the render)")
    cams = {}
    for v, x in pics.items():
        cams[v], _, Mb = fitted(d, st, base, v, x["path"], Mb)
    _marks3d(st, base, Mb, info.get("category") or cat)
    sizes = {v: Image.open(x["path"]).size for v, x in pics.items()}
    fields, ear_fids = view_fields(d, st, base, info, cat, cfg, pics, cams, Mb, (info.get("category") or cat) == "character")
    clean = d / "codex_head_base.glb"
    project(base, clean, {v: x["path"] for v, x in pics.items()}, cams=cams, mirror=(info.get("category") or cat) == "character",
            pins=view_pins(st, cams, {v: x["path"] for v, x in pics.items()}, True, sizes, fields), fields=fields, ear_fids=ear_fids,
            skin_warp=skin_warp_of(d, st, base), keep_fids=finger_wall_fids(d, Mb))
    # (the concept's head: the front picture cut round the model's head as the front camera draws it)
    camf, _, _ = fitted(d, st, base, "front", front, Mb)
    (px, py), = project_pts(np.asarray([c]), "front", camf)[0]
    half = size * camf[0] * 0.6
    im = Image.open(front).convert("RGB")
    ref = d / "codex_head_ref.png"
    im.crop((int(px - half), int(py - half), int(px + half), int(py + half))).save(ref)
    cb = (float(c[0]), float(c[1]), float(c[2]))
    blender(cfg, [clean, d / "codex_head", f"render={','.join(views)}", f"w={W}", f"h={W}",
                  f"frame={cb[0]},{cb[1]},{cb[2]},{size}", "shape=1"])
    Mclean = load(clean)
    out = {}
    for v in views:
        t = time.time()
        say(f"Codex {v}")
        png = d / f"codex_{v}.png"
        try:
            prompt, srcs = HEAD_PROMPT.format(side=HEAD_SIDE[v]), [d / f"codex_head_{v}.png", ref, d / f"codex_head_{v}_shape.png"]
            if provider == "openrouter":
                RF.openrouter_image(cfg.get("openrouter_key", ""), cfg.get("openrouter_image_model", "google/gemini-2.5-flash-image"),
                                    prompt, srcs, png, aspect="1:1")
                RF.fit_frame(png, (W, W))
            else:
                RF.codex_image(prompt, srcs, png, timeout=900)
                RF.fit_frame(png, (W, W))
            if colour == "model":   # (the AI's detail on the model's own colour)
                unlit, cov = unlit_view(Mclean, v, head_cam(v, c, size, W), W)
                keep_model_colour(png, unlit, cov)
            st.setdefault("codex", {})[v] = {"path": str(png), "render": str(d / f"codex_head_{v}.png"), "accepted": False, "color": colour,
                                             "seconds": round(time.time() - t, 1), "provider": provider,
                                             "cam": [float(x) for x in head_cam(v, c, size, W)]}
            out[v] = {"ok": True, "seconds": round(time.time() - t, 1)}
        except Exception as e:  # noqa: BLE001
            out[v] = {"ok": False, "error": str(e)[-300:]}
        save_state(d, st)
    return out


CU_TASKS = {
    "toes": ("Repaint the foot and the toes: each toe clearly apart, natural skin creases, a neat toenail on each toe's "
             "upper side that the camera sees - none on the sole or the toes' pads - and the concept art's skin "
             "pattern. "),
    "fingers": ("Repaint the hands and the fingers: each finger clearly apart, natural skin creases at the knuckles, "
                "a neat fingernail (the nail plate with its cuticle) on the end of every finger's and the thumb's upper "
                "side that the camera sees - the model has no nails of its own, paint them there; none on a palm, on "
                "the fingers' pads, on the back of the hand or halfway along a finger - and the concept art's skin "
                "pattern. "),
    "light": ("Repaint the skin so pale, white or bleached patches take the colour and the pattern of the skin round "
              "them (the concept art's skin tone); nothing else changes. "),
    "dark": ("Lighten the dark, shadowed patches of skin (under the chin, in the armpits, in the creases) to the "
             "brightness and the colour of the skin round them, keeping the skin's pattern; nothing else changes. "),
}
CU_PROMPT = ("The FIRST attached picture is a close-up render of a part of a 3D game character, seen {side}. The SECOND "
             "attached picture is the same part on the character's concept art. The THIRD attached picture is the "
             "first one's shape alone, plain grey, the same camera.\n{task}Keep the first picture's silhouette, every "
             "outline, the camera, the framing and the picture size exactly as they are. The THIRD picture shows where "
             "the surface really is (a fingertip, the back of a hand, a palm, a brow ridge): the render's colours may "
             "carry mistakes - a fingernail on the back of a hand, on a palm or halfway along a finger, a doubled brow, "
             "an eye or a nostril where the shape has none - paint plain skin there. "
             "Even flat light: no shadows, no highlights. The background stays plain flat grey. No text.")
# (a model with no pictures of its own - one taken from export, a kit's part: no concept art to show, the render alone)
CU_PROMPT_OWN = ("The FIRST attached picture is a close-up render of a part of a 3D game character, seen {side}, with its "
                 "own texture. The SECOND attached picture is the first one's shape alone, plain grey, the same camera.\n"
                 "{task}Keep the first picture's silhouette, every outline, the camera, the framing and the picture size "
                 "exactly as they are, and its colours and materials (the same skin, cloth or leather, only better). "
                 "The SECOND picture shows where the surface really is (a fingertip, the back of a hand, a palm, a brow "
                 "ridge): the render's colours may carry mistakes - a fingernail on the back of a hand, on a palm or "
                 "halfway along a finger, a doubled brow, an eye or a nostril where the shape has none - paint plain "
                 "skin there. Even flat light: no shadows, no highlights. The background stays plain flat grey. No text.")


def view_side(d) -> str:
    """where a close-up looks from, in words, for an AI (the character upright, facing +Z, T-posed: the palms face
    down - from below a hand shows its palm and its fingers' pads, the nails are on the other side)"""
    d = np.asarray(d, float) / max(float(np.linalg.norm(d)), 1e-9)
    parts = []
    if d[1] < -0.35:
        parts.append("from below (the camera under it: a T-posed hand shows its palm and the fingers' pads here, "
                     "with no fingernails - the nails are on the fingers' upper side; under the chin, the armpits)")
    elif d[1] > 0.35:
        parts.append("from above (a T-posed hand shows its back here: a fingernail on each fingertip)")
    if d[2] > 0.35:
        parts.append("from the character's front")
    elif d[2] < -0.35:
        parts.append("from behind the character")
    if d[0] > 0.35:
        parts.append("from the character's own left side")
    elif d[0] < -0.35:
        parts.append("from the character's own right side")
    return ", ".join(parts) or "from the front"


def view_frame(d_, c, size, W):
    """a close-up framed by the user: its direction d (towards the camera), its middle c, the side size -> (its axes
    as view_axes makes them, the camera (s, tx, ty))"""
    d, r, u = view_axes(tuple(d_))
    s = W / size
    c = np.asarray(c, float)
    return (d, r, u), (s, W / 2 - s * float(c @ r), W / 2 + s * float(c @ u))


def unlit_view(M, view, cam, W):
    """the model drawn with its texture alone (no light) by a close-up's camera -> (rgb float (W, W, 3), covered)"""
    P2, z = project_pts(M["V"], view, cam)
    fid, bary, _ = raster(P2, M["F"], W, W, z=z)
    ok = fid >= 0
    uv = (M["UV"][M["F"][fid[ok]]] * bary[ok][..., None].astype(np.float64)).sum(1)
    H0, W0 = M["tex"].shape[:2]
    img = np.zeros((W, W, 3), np.float32)
    img[ok] = sample(M["tex"].astype(np.float32), np.stack([uv[:, 0] * W0, uv[:, 1] * H0], 1))
    return img, ok


def keep_model_colour(png: Path, unlit, covered):
    """an AI's close-up on the model's own colour: inside the model's outline its broad colour (Lab; a median over
    about 1/18 of the side, then smoothed - small things such as a stray nail on the model do not come back, the
    background does not bleed in) replaced by the model's unlit one - only the AI's detail (nails, creases, pores) is
    kept, so a close-up sits in the colour of everything round it. The AI's own picture kept as <png>_raw.png"""
    from scipy.ndimage import distance_transform_edt, gaussian_filter, median_filter, zoom
    im = Image.open(png).convert("RGB")
    im.save(png.with_name(png.stem + "_raw.png"))
    a = np.asarray(im).astype(np.float32)
    W = a.shape[0]
    k = 8
    _, (iy, ix) = distance_transform_edt(~covered, return_indices=True)

    def low(x):
        x = x[iy, ix]   # (outside the outline: the nearest colour inside)
        n = W // k
        s = x[:n * k, :n * k].reshape(n, k, n, k, 3).mean((1, 3))
        s = gaussian_filter(median_filter(s, size=(7, 7, 1)), (1.5, 1.5, 0))
        return zoom(s, (W / n, W / n, 1), order=1)[:W, :W]
    La = lab(a.reshape(-1, 3)).reshape(a.shape)
    Lm = lab(unlit.reshape(-1, 3).clip(0, 255)).reshape(a.shape)
    out = La - low(La) + low(Lm)
    res = a.copy()
    res[covered] = rgb(out[covered].reshape(-1, 3)).reshape(-1, 3)
    Image.fromarray(res.clip(0, 255).astype(np.uint8)).save(png)


def ref_cut(d: Path, st: dict, base: Path, front: str, c, size, M, out: Path, dview=None) -> str:
    """the concept's front picture cut round a place (its middle c, a side of size in the model's units) as the front
    camera draws it; the whole picture when the place is not on it or looked at from behind"""
    camf, _, _ = fitted(d, st, base, "front", front, M)
    (px, py), = project_pts(np.asarray([c], float), "front", camf)[0]
    half = size * camf[0] * 0.6
    im = Image.open(front).convert("RGB")
    W, H = im.size
    if dview is not None and float(np.asarray(dview, float)[2]) < -0.35 or not (0 <= px < W and 0 <= py < H):
        return front
    a = np.asarray(im)
    bg = tuple(int(x) for x in np.median(np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]]), 0))
    x0, y0, side = int(px - half), int(py - half), int(2 * half)
    cut = Image.new("RGB", (side, side), bg)   # (past the picture's edge: its own background, not black)
    cut.paste(im.crop((max(x0, 0), max(y0, 0), min(x0 + side, W), min(y0 + side, H))), (max(-x0, 0), max(-y0, 0)))
    im = cut
    if im.width < 768:   # (a small place on the picture: enlarged, so the AI sees its pattern)
        im = im.resize((768, 768), Image.LANCZOS)
    im.save(out)
    return str(out)


AI_FRAME_LOOKS = {   # (a part, how it is looked at in a T-pose -> the view's direction towards the camera, the task)
    "hand": (("top", (0.0, 1.0, 0.25), "fingers"), ("bottom", (0.0, -1.0, 0.25), "fingers")),
    "foot": (("top", (0.0, 1.0, 0.45), "toes"), ("bottom", (0.0, -1.0, 0.15), "toes")),
}


def ai_frames(cat: str, stem: str, cfg: dict, draft_dir: Path) -> list:
    """the ready frames for «AI on this view» on a T / A-posed character, found by the body's parts (uv_parts): each
    hand from above (its back: the nails) and from below (the palm), each foot from above and its sole, each armpit
    from below, under the chin - its middle, its direction (towards the camera), its side: the whole part inside the
    frame's middle circle (what the AI's answer paints). -> [{id, part, side, look, dir, c, size, task}], or [] when
    the body is not found"""
    d = improve_dir(cfg, cat, stem)
    base = d / "before.glb"
    if not base.exists():
        base = Path(draft_dir) / f"{stem}.glb"
    M = load(base)
    st = load_state(d)
    m3 = dict(guess_marks3d(M))
    m3.update(st.get("marks3d") or {})
    try:
        lab = uv_parts(M, m3, None)
        bc = body_cut(M, m3)
    except Exception:  # noqa: BLE001
        return []
    if lab is None or bc is None:
        return []
    part = lab // 2
    V, F = M["V"], M["F"]
    h = float(np.ptp(V[:, 1]))
    out = []

    def frame(fid, look, dv, task, P, c=None, fill=0.78):
        dv = np.asarray(dv, float) / np.linalg.norm(dv)
        _, r, u = view_axes(tuple(dv))
        c = (P.min(0) + P.max(0)) / 2 if c is None else np.asarray(c, float)
        ext = 2 * max(float(np.abs((P - c) @ r).max()), float(np.abs((P - c) @ u).max()))
        size = ext / fill   # (the part inside the circle of 0.42 of the side round the middle: some room round it)
        out.append({"id": fid, "look": look, "dir": [float(x) for x in dv], "c": [float(x) for x in c],
                    "size": float(size), "task": task})
    for s, i in (("R", 1), ("L", 0)):
        for name, code in (("hand", 8), ("foot", 10)):
            sel = part == code + i
            if sel.sum() < 10:
                continue
            P = V[np.unique(F[sel])]
            for look, dv, task in AI_FRAME_LOOKS[name]:
                frame(f"{name}_{s}_{look}", look, dv, task, P)
                out[-1].update(part=name, side=s)
        g = bc["joints"]["arms"][s]   # (the armpit: below the shoulder's joint, a little in towards the body)
        O, a, r = np.asarray(g["O"], float), np.asarray(g["a"], float), float(g["r"])
        c = O - np.array([0.0, 1.2 * r, 0.0]) - 0.6 * r * a
        P = V[np.linalg.norm(V - c, axis=1) < 2.2 * r]
        if len(P) > 10:
            frame(f"armpit_{s}", "bottom", (0.0, -1.0, 0.3), "light", P, c=c, fill=0.9)
            out[-1].update(part="armpit", side=s)
    hd = part == 0   # (under the chin: the head's lowest front point, from below and in front; the head's height
    if hd.any():     #  sets the frame - its width would count the ears)
        P = V[np.unique(F[hd])]
        front = P[P[:, 2] > np.median(P[:, 2])]
        chin = front[np.argmin(front[:, 1])]
        hh = float(np.ptp(P[:, 1]))
        c = chin + np.array([0.0, -0.03 * hh, -0.18 * hh])
        frame("chin", "bottom", (0.0, -0.75, 0.66), "light", V[np.linalg.norm(V - c, axis=1) < 0.25 * hh], c=c, fill=0.9)
        out[-1].update(part="chin", side="")
    return out


def codex_closeup(cat: str, stem: str, cfg: dict, draft_dir: Path, spec: dict, log=None, provider: str = "codex") -> dict:
    """a close-up the user framed in the brush on the model (spec: dir, c, size; task: fingers | light | dark |
    custom, text): the pictures projected anew without the brush's strokes, rendered square from there, repainted by
    an AI -> state["codex"][cu<n>] = {path, render, cam, dir, task, accepted: False}"""
    import refgen as RF
    say = log or (lambda *_: None)
    glb = Path(draft_dir) / f"{stem}.glb"
    info_p = Path(draft_dir) / f"{stem}.json"
    info = json.loads(info_p.read_text(encoding="utf-8")) if info_p.exists() else {}
    d = improve_dir(cfg, cat, stem)
    base = d / "before.glb"
    if not base.exists():
        shutil.copy2(glb, base)
    st = load_state(d)
    pics = {v: x for v, x in pictures(st, info).items() if not str(v).startswith("cu")}
    front = (pics.get("front") or {}).get("path")   # (none: a model with no pictures - its own texture is rendered)
    W = 1024
    (dv, r, u), cam = view_frame(spec["dir"], spec["c"], float(spec["size"]), W)
    name = f"cu{int(time.time() * 1000) % 10 ** 9}"
    VIEWS[name] = tuple(float(x) for x in dv)
    Mb = load(base)
    clean = d / "codex_cu_base.glb"
    if pics:
        say("A (for the render)")
        cams = {}
        for v, x in pics.items():
            cams[v], _, Mb = fitted(d, st, base, v, x["path"], Mb)
        _marks3d(st, base, Mb, info.get("category") or cat)
        sizes = {v: Image.open(x["path"]).size for v, x in pics.items()}
        char = (info.get("category") or cat) == "character"
        fields, ear_fids = view_fields(d, st, base, info, cat, cfg, pics, cams, Mb, char)
        project(base, clean, {v: x["path"] for v, x in pics.items()}, cams=cams, mirror=char,
                pins=view_pins(st, cams, {v: x["path"] for v, x in pics.items()}, True, sizes, fields), fields=fields, ear_fids=ear_fids,
                skin_warp=skin_warp_of(d, st, base), keep_fids=finger_wall_fids(d, Mb))
    else:
        shutil.copy2(base, clean)
    c = np.asarray(spec["c"], float)
    free = ",".join(f"{x:.6f}" for x in (*dv, *r, *u, *c, float(spec["size"])))
    blender(cfg, [clean, d / f"codex_{name}_src", "render=free", f"w={W}", f"h={W}", f"free={free}", "shape=1"])
    src = d / f"codex_{name}_src_free.png"
    shape = d / f"codex_{name}_src_free_shape.png"
    task = spec.get("task") or "light"
    text = CU_TASKS.get(task) or (str(spec.get("text") or "").strip()[:600] + " ")
    png = d / f"codex_{name}.png"
    t0 = time.time()
    say(f"Codex {name}")
    if front:
        ref = ref_cut(d, st, base, front, c, float(spec["size"]), Mb, d / f"codex_{name}_ref.png", dv)
        prompt, srcs = CU_PROMPT.format(task=text, side=view_side(dv)), [src, ref, shape]
    else:
        text = text.replace("the concept art's", "the render's own").replace("the concept art", "the render")
        prompt, srcs = CU_PROMPT_OWN.format(task=text, side=view_side(dv)), [src, shape]
    if provider == "openrouter":
        RF.openrouter_image(cfg.get("openrouter_key", ""), cfg.get("openrouter_image_model", "google/gemini-2.5-flash-image"),
                            prompt, srcs, png, aspect="1:1")
    else:
        RF.codex_image(prompt, srcs, png, timeout=900)
    RF.fit_frame(png, (W, W))
    colour = spec.get("color") or "model"
    if colour == "model":   # (the AI's detail on the model's own colour: no patch of another shade)
        unlit, cov = unlit_view(load(clean), name, cam, W)
        keep_model_colour(png, unlit, cov)
    st = load_state(d)
    st.setdefault("codex", {})[name] = {"path": str(png), "render": str(src), "accepted": False, "provider": provider, "color": colour,
                                        "seconds": round(time.time() - t0, 1), "cam": [float(x) for x in cam],
                                        "dir": [float(x) for x in dv], "task": task, "text": spec.get("text") or ""}
    save_state(d, st)
    return {name: {"ok": True, "seconds": round(time.time() - t0, 1)}}


def mirrored_closeups(d: Path, st: dict, base: Path, pics: dict) -> dict:
    """the accepted close-ups (cu*) laid on the other side as well, mirrored across x = 0 - one hand's nails on both
    hands -, each only where the other side has no close-up of its own (one looking the mirrored way at the mirrored
    place). Mirrored: the picture flipped left to right, the camera (s, W - tx, ty), the direction's x turned - the
    view's own axes turn the same way (view_axes), so the flipped picture is what that camera sees.
    -> {name: (its cut picture, its camera)}"""
    cx = {v: c for v, c in ((v, (st.get("codex") or {}).get(v)) for v in pics)
          if str(v).startswith("cu") and not str(v).endswith("m") and c and c.get("cam") and c.get("dir")}

    def centre(c, W):   # (the frame's middle on its own plane)
        s, tx, ty = c["cam"]
        _, r, u = view_axes(tuple(c["dir"]))
        return r * (W / 2 - tx) / s + u * (ty - W / 2) / s
    out = {}
    for v, c in cx.items():
        src = Path(c["path"])
        if not src.exists():
            continue
        im = Image.open(src).convert("RGB")
        W = im.size[0]
        s, tx, ty = c["cam"]
        dm = np.asarray(c["dir"], float) * [-1, 1, 1]
        cm = centre(c, W) * [-1, 1, 1]
        if any(np.asarray(e["dir"], float) @ dm > 0.95 and np.linalg.norm(centre(e, W) - cm) < 0.25 * W / s
               for w, e in cx.items() if w != v):
            continue
        name = f"{v}m"
        VIEWS[name] = tuple(float(x) for x in dm)
        flipped = d / f"codex_{name}.png"
        im.transpose(Image.FLIP_LEFT_RIGHT).save(flipped)
        cam_m = (float(s), float(W - tx), float(ty))
        out[name] = (str(closeup_picture(d, base, name, str(flipped), cam_m)), cam_m)
    return out


def closeup_picture(d: Path, base: Path, view: str, src: str, cam) -> Path:
    """an accepted close-up as the projection takes it: RGBA, seen only on the model's faces in the frame's middle
    (a circle of 0.42 of its side round the middle: what the user aimed at) that face the camera"""
    from scipy.ndimage import binary_dilation
    M = load(base)
    rgb, a = pic_alpha(src)
    H, W = a.shape
    P2, z = project_pts(M["V"], view, cam)
    fid, _, _ = raster(P2, M["F"], W, H, z=z)
    cen = P2[M["F"]].mean(1)
    nrm = np.cross(M["V"][M["F"][:, 1]] - M["V"][M["F"][:, 0]], M["V"][M["F"][:, 2]] - M["V"][M["F"][:, 0]])
    facing = (nrm @ view_axes(view)[0]) > 0
    near = np.linalg.norm(cen - [W / 2, H / 2], axis=1) < 0.42 * W
    ok = near & facing
    m = (fid >= 0) & ok[np.maximum(fid, 0)]
    m = binary_dilation(m, iterations=2)
    out = d / f"pic_{view}.png"
    Image.fromarray(np.dstack([rgb, (np.minimum(a, m) * 255).astype(np.uint8)]), "RGBA").save(out)
    return out


def head_strokes(st: dict):
    """the strokes on the model with a point inside the head's box (st["head_frame"], codex_head) -> their indices"""
    hf = st.get("head_frame")
    if not hf:
        return []
    c, half = np.asarray(hf["c"], float), hf["size"] / 2
    return [i for i, s in enumerate(st.get("brush3d") or [])
            if any(np.all(np.abs(np.asarray(p[:3], float) - c) <= half) for p in s.get("pts") or [])]


def drop_head_strokes(cat: str, stem: str, cfg: dict) -> dict:
    """the strokes on the head put aside (st["brush3d_head_off"], not lost): with an AI's close-up of the head
    accepted they would only paint over it again"""
    d = improve_dir(cfg, cat, stem)
    st = load_state(d)
    idx = set(head_strokes(st))
    b = st.get("brush3d") or []
    if idx:
        st["brush3d_head_off"] = (st.get("brush3d_head_off") or []) + [s for i, s in enumerate(b) if i in idx]
        st["brush3d"] = [s for i, s in enumerate(b) if i not in idx]
        save_state(d, st)
    return {"dropped": len(idx)}


def head_picture(d: Path, base: Path, view: str, src: str, cam) -> Path:
    """an accepted head close-up as the projection takes it: RGBA, seen only where the model's head is (its faces
    drawn by the close-up's camera, a little grown) and the picture is not its plain background"""
    from scipy.ndimage import binary_dilation
    M = load(base)
    rgb, a = pic_alpha(src)
    H, W = a.shape
    keep = head_keep(M)
    P2, z = project_pts(M["V"], view, cam)
    fid, _, _ = raster(P2, M["F"], W, H, z=z)
    head = np.zeros(len(M["F"]), bool)
    head[keep] = True
    m = (fid >= 0) & head[np.maximum(fid, 0)]
    m = binary_dilation(m, iterations=2)
    out = d / f"pic_{view}.png"
    Image.fromarray(np.dstack([rgb, (np.minimum(a, m) * 255).astype(np.uint8)]), "RGBA").save(out)
    return out


def codex_colour(cat: str, stem: str, cfg: dict, view: str, colour: str) -> dict:
    """an AI close-up's colour switched without asking the AI again: «concept» - its own answer as it came
    (<png>_raw.png); «model» - that answer's detail on the model's broad colour (keep_model_colour, from the clean
    projection the close-up was rendered from). An accepted one is cut again"""
    d = improve_dir(cfg, cat, stem)
    st = load_state(d)
    c = (st.get("codex") or {}).get(view)
    if not c or not is_closeup(view):
        return st
    png = Path(c["path"])
    raw = png.with_name(png.stem + "_raw.png")
    if not raw.exists():   # (made before the colour was kept: the picture is the AI's own)
        shutil.copy2(png, raw)
    shutil.copy2(raw, png)
    if colour == "model":
        base = d / ("codex_head_base.glb" if view in HEAD_VIEWS else "codex_cu_base.glb")
        if c.get("dir"):
            VIEWS[view] = tuple(float(x) for x in c["dir"])
        W = Image.open(raw).size[0]
        unlit, cov = unlit_view(load(base), view, tuple(c["cam"]), W)
        keep_model_colour(png, unlit, cov)
    c["color"] = "model" if colour == "model" else "concept"
    save_state(d, st)
    if c.get("accepted"):
        return codex_accept(cat, stem, cfg, view, True)
    return st


def codex_accept(cat: str, stem: str, cfg: dict, view: str, accept: bool) -> dict:
    d = improve_dir(cfg, cat, stem)
    st = load_state(d)
    c = (st.get("codex") or {}).get(view)
    if not c:
        return st
    c["accepted"] = bool(accept)
    if accept and view in HEAD_VIEWS and c.get("cam"):   # (the head only: cut by the model's head)
        path = head_picture(d, d / "before.glb", view, c["path"], c["cam"])
        st.setdefault("pictures", {})[view] = {"path": str(path), "kind": "codex"}
    elif accept and str(view).startswith("cu") and c.get("cam"):   # (a framed close-up: the frame's middle only)
        path = closeup_picture(d, d / "before.glb", view, c["path"], c["cam"])
        st.setdefault("pictures", {})[view] = {"path": str(path), "kind": "codex"}
    elif accept:
        st.setdefault("pictures", {})[view] = {"path": c["path"], "kind": "codex"}
    else:   # (thrown away: out of the list and its picture gone; a picture taken from it before goes too)
        if (st.get("pictures") or {}).get(view, {}).get("kind") == "codex":
            st["pictures"].pop(view)
        st["codex"].pop(view, None)
        for k in ("path", "render"):
            p = Path(c.get(k) or "")
            if p.is_file() and d.resolve() in p.resolve().parents:
                p.unlink(missing_ok=True)
    save_state(d, st)
    return st


def set_picture(cat: str, stem: str, cfg: dict, view: str, path) -> dict:
    """the user's own picture for a view (path), or None to drop the view ("off"). view «rt»: the picture «Текстура по
    картинке» (trellis2.c) takes its colour from, apart from the projected ones - one given there for the colour variants
    was projected too by «Применить» and laid the picture's parting as a pale stripe over the hair (the user, 2026-12-10)"""
    d = improve_dir(cfg, cat, stem)
    st = load_state(d)
    if view == "rt":
        if path:
            dst = d / f"pic_rt{Path(path).suffix.lower() or '.png'}"
            shutil.copy2(path, dst)
            st["rt_picture"] = str(dst)
        else:
            st.pop("rt_picture", None)
        save_state(d, st)
        return st
    if path:
        dst = d / f"pic_{view}{Path(path).suffix.lower() or '.png'}"
        shutil.copy2(path, dst)
        st.setdefault("pictures", {})[view] = {"path": str(dst), "kind": "upload"}
        st.get("pins", {}).pop(view, None)
    else:
        st.setdefault("pictures", {})[view] = {"kind": "off"}
    save_state(d, st)
    return st


def set_pins(cat: str, stem: str, cfg: dict, view: str, pins: list) -> dict:
    d = improve_dir(cfg, cat, stem)
    st = load_state(d)
    st.setdefault("pins", {})[view] = [[round(float(x), 2) for x in p[:4]] for p in pins or []]
    save_state(d, st)
    return st


# ------------------------------------------------------------------ the head's skin laid flat (pins on the skin)
# A cylinder round the head's vertical axis, as in face cloning from front and side photos: the face in the middle, the
# sides and the ears to the left and right, the back of the head at the edges. Every skin pixel keeps its 3D point, so a
# pin on the skin (this feature of the pictures belongs there on the head) moves where on the surface a texel reads
# its colour; the pictures stay projected with their real foreshortening. Same scale both ways at the head's mean radius.
def head_faces(M):
    V = M["V"]
    y0, y1 = V[:, 1].min(), V[:, 1].max()
    m3 = guess_marks3d(M)
    hands = [m3[k][1] for k in ("hand_L", "hand_R") if k in m3]
    arm_y = float(np.mean(hands)) if hands else y0 + 0.75 * (y1 - y0)
    neck = arm_y + 0.04 * (y1 - y0)
    return (V[M["F"]][:, :, 1] > neck).all(1), neck


def skin_params(M, keep, width=2048):
    hv = M["V"][np.unique(M["F"][keep])]
    cz = float(np.median(hv[:, 2]))
    ylo, yhi = float(hv[:, 1].min()), float(hv[:, 1].max())
    r = float(np.median(np.hypot(hv[:, 0], hv[:, 2] - cz)))
    s = width / (2 * np.pi * r)
    return {"cx": 0.0, "cz": cz, "ylo": ylo, "yhi": yhi, "scale": s, "W": int(width), "H": int(np.ceil((yhi - ylo) * s)) + 4}


def skin_xy(P, sp):
    th = np.arctan2(P[:, 0] - sp["cx"], P[:, 2] - sp["cz"])   # (0 = the front, +: the model's left)
    return np.stack([(th / (2 * np.pi) + 0.5) * sp["W"], (sp["yhi"] - P[:, 1]) * sp["scale"] + 2], 1)


def skin_build(M, keep, sp):
    """every skin pixel: the outermost surface point along its radius (an ear covers the head behind it), its normal"""
    W, H = sp["W"], sp["H"]
    V = M["V"]
    P2 = skin_xy(V, sp)
    rho = np.hypot(V[:, 0] - sp["cx"], V[:, 2] - sp["cz"])
    kidx = np.nonzero(keep)[0]
    tx = P2[:, 0][M["F"][kidx]]
    wrap = (tx.max(1) - tx.min(1)) > W / 2   # (triangles across the back seam: drawn on both edges)
    Qw = P2.copy(); Qw[Qw[:, 0] < W / 2, 0] += W
    Qw2 = Qw.copy(); Qw2[:, 0] -= W
    fid_all = np.full((H, W), -1, np.int64); bary_all = np.zeros((H, W, 3), np.float32); zall = np.full((H, W), -np.inf)
    for grp, Q in ((kidx[~wrap], P2), (kidx[wrap], Qw), (kidx[wrap], Qw2)):
        if not len(grp):
            continue
        fid, bary, zb = raster(Q, M["F"][grp], W, H, z=rho)
        sel = (fid >= 0) & (zb > zall)
        fid_all[sel] = grp[fid[sel]]; bary_all[sel] = bary[sel]; zall[sel] = zb[sel]
    ok = fid_all >= 0
    tri = M["F"][fid_all[ok]]
    b = bary_all[ok].astype(np.float64)
    xyz = np.full((H, W, 3), np.nan, np.float32)
    xyz[ok] = (V[tri] * b[..., None]).sum(1)
    N = M.get("N")
    if N is None:
        N = M["N"] = smooth_normals(V, M["F"])
    n = (N[tri] * b[..., None]).sum(1)
    nrm = np.zeros((H, W, 3), np.float32)
    nrm[ok] = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    return xyz, nrm


def skin_guide(xyz, nrm, sp):
    """the head's relief on the skin: lit along the radius and from above"""
    ok = np.isfinite(xyz[..., 0])
    rad = np.zeros_like(nrm)
    rad[..., 0] = np.nan_to_num(xyz[..., 0] - sp["cx"]); rad[..., 2] = np.nan_to_num(xyz[..., 2] - sp["cz"])
    rad /= np.maximum(np.linalg.norm(rad, axis=2, keepdims=True), 1e-9)
    L = rad * 0.8 + np.array([0, 0.45, 0])
    L /= np.maximum(np.linalg.norm(L, axis=2, keepdims=True), 1e-9)
    g = 0.25 + 0.55 * np.clip((nrm * L).sum(2), 0, 1) + 0.2 * np.clip((nrm * rad).sum(2), 0, 1)
    img = np.zeros((sp["H"], sp["W"], 4), np.uint8)
    v = (g * 235).clip(0, 255).astype(np.uint8)
    img[ok, 0] = v[ok]; img[ok, 1] = v[ok]; img[ok, 2] = (v[ok] * 1.03).clip(0, 255).astype(np.uint8); img[ok, 3] = 255
    return Image.fromarray(img, "RGBA")


def skin_pictures(M, xyz, nrm, sp, pics, cams, pins, sharp=4.0, prio=None, brush=None, wrap=False, face=None, fields=None,
                  ear_pts=None,
                  layers=None):
    """the pictures as the projection lays them, drawn on the skin (with the picture pins and landmarks): what the skin
    pins then move. brush: this skin's (only, clone) masks (brush_masks), shown as the projection will take them.
    layers: a dict filled with each view's own layer {view: (H, W, 4) uint8: its colour, its weight as alpha} - the
    pins editor mixes them with the strokes as they are painted."""
    prio = {"front": 1.0, "back": 0.85, "left": 0.6, "right": 0.6, "top": 0.55, **{v: 1.4 for v in HEAD_VIEWS},
            **{v: 1.4 for v in pics if is_closeup(v)}, **(prio or {})}
    ok = np.isfinite(xyz[..., 0])
    P = xyz[ok].astype(np.float64); Nn = nrm[ok].astype(np.float64)
    only_k = None
    if brush is not None:
        om, sm, cm = brush
        only_k = (om[ok], sm[ok])
        cl = np.isfinite(cm[ok][:, 0])
        if cl.any():   # (the stamp: those pixels show the surface the stamp takes)
            yy, xx = np.nonzero(ok)
            q = np.stack([xx[cl] + 0.5, yy[cl] + 0.5], 1) + cm[ok][cl]
            if wrap:
                q[:, 0] = np.mod(q[:, 0], sp["W"])
            Pn, Nb = _skin_at(xyz, nrm, q, (0, 0, sp["W"], sp["H"]))
            good = np.isfinite(Pn).all(1)
            idx = np.nonzero(cl)[0][good]
            P[idx], Nn[idx] = Pn[good], Nb[good]
    acc = np.zeros((len(P), 3)); ws = np.zeros(len(P)); cover = np.zeros(len(P))
    feat = None
    is_ear = None
    for v in sorted(pics, key=lambda x: ORDER.index(x) if x in ORDER else len(ORDER)):   # (the front first)
        pic = pics[v]
        if v not in cams:
            continue
        rgb_, a = pic_alpha(pic[1] if isinstance(pic, tuple) else pic)
        if isinstance(pic, tuple):
            rgb_, a = rgb_[:, ::-1].copy(), a[:, ::-1].copy()
        cam = cams[v]
        zb = silhouette(M, v, cam, a.shape[1], a.shape[0])
        Tx = {"pos": P, "nrm": Nn}
        w, xy = view_weights(Tx, v, cam, zb, a)
        if only_k is not None:
            w = np.where((only_k[0] < 0) | (only_k[0] == VCODE.get(v, -2)), w, w * (1 - only_k[1]))
        ffv = (fields or {}).get(v)
        if ffv is None and v == "front" and face is not None:
            ffv = [face]
        if ffv:   # (as project(): the face fitted by its points, the ears moved whole, the pins over them)
            if v == "front":
                feat = field_at(ffv, xy, "R")
            xy = reads(xy, ffv, (pins or {}).get(v))
            w = w * smoothstep(0.3, 0.9, sample(a.astype(np.float32), xy))
            for f_ in ffv:   # (a picture's ear paints the model's ear only)
                em = f_.get("ear_mask") if isinstance(f_, dict) else None
                if em is not None and ear_pts is not None and len(ear_pts):
                    if is_ear is None:
                        from scipy.spatial import cKDTree
                        is_ear = cKDTree(ear_pts).query(P, k=1)[0] < 0.004 * float(np.ptp(M["V"][:, 1]))
                    ix = np.clip((xy[:, 0] / 4).astype(int), 0, em.shape[1] - 1)
                    iy = np.clip((xy[:, 1] / 4).astype(int), 0, em.shape[0] - 1)
                    w = w * np.where(is_ear, 1.0, 1.0 - em[iy, ix])
                    if f_.get("ear_off"):
                        w = np.where(is_ear, 0.0, w)
        elif (pins or {}).get(v):
            xy = xy + pin_field(pins[v])(xy)
        if feat is not None and v != "front" and not is_closeup(v):   # (a close-up: drawn from the model itself)
            w = w * (1 - feat)
        pre = sample(rgb_.astype(np.float32) * a[..., None], xy)
        col = pre / np.maximum(sample(a.astype(np.float32), xy), 1e-3)[:, None]
        k = (prio.get(v, 1.0) * w) ** sharp
        acc += col * k[:, None]; ws += k; cover = np.maximum(cover, w)
        if layers is not None:
            L = np.zeros((sp["H"], sp["W"], 4), np.uint8)
            L[ok] = np.concatenate([col.clip(0, 255), (np.clip(w, 0, 1) * 255)[:, None]], 1).astype(np.uint8)
            layers[v] = L
    img = np.zeros((sp["H"], sp["W"], 4), np.uint8)
    col = acc / np.maximum(ws, 1e-12)[:, None]
    rgba = np.concatenate([col.clip(0, 255), (np.clip(cover * 1.5, 0, 1) * 255)[:, None]], 1).astype(np.uint8)
    img[ok] = rgba
    return Image.fromarray(img, "RGBA")


def skin_move(pos, nrm, sp, xyz, xnrm, pins):
    """texels on the head: their skin point q read from the skin point q + D(q) (the pins' warp) - its 3D point and
    normal from the skin maps; texels off the head or landing off the skin keep theirs"""
    if not pins:
        return None
    from scipy.ndimage import map_coordinates
    q = skin_xy(pos, sp)
    on = (pos[:, 1] >= sp["ylo"]) & (q[:, 1] >= 0) & (q[:, 1] < sp["H"])
    if not on.any():
        return None
    qq = q[on] + pin_field(pins)(q[on])
    moved = np.linalg.norm(qq - q[on], axis=1) > 0.05

    def at(qs):
        xs = np.mod(qs[:, 0] - 0.5, sp["W"]); ys = np.clip(qs[:, 1] - 0.5, 0, sp["H"] - 1)
        return (np.stack([map_coordinates(xyz[..., c], [ys, xs], order=0, mode="nearest") for c in range(3)], 1),
                np.stack([map_coordinates(xnrm[..., c], [ys, xs], order=0, mode="nearest") for c in range(3)], 1))
    Pa, Na = at(q[on])
    Pb, Nb = at(qq)
    good = moved & np.isfinite(Pa).all(1) & np.isfinite(Pb).all(1)
    pos2, nrm2 = pos.copy(), nrm.copy()
    idx = np.nonzero(on)[0][good]
    # (moved by the skin's own move: a layer under the outermost one - behind an ear, an ear's back - keeps its depth
    # instead of jumping onto the outer surface)
    pos2[idx] += Pb[good] - Pa[good]
    n2 = nrm2[idx] + Nb[good] - Na[good]
    nrm2[idx] = n2 / np.maximum(np.linalg.norm(n2, axis=1, keepdims=True), 1e-9)
    return pos2, nrm2


def skin_state(d: Path, st: dict, base: Path, M=None, width=2048):
    """the head skin's parameters and maps for base.glb, built once (cached by the model's time)"""
    key = str(base.stat().st_mtime_ns)
    sk = (st.get("skin") or {}).get("head")
    if sk and sk.get("key") == key and (d / "skin_head_xyz.npy").exists():
        return sk["params"], np.load(d / "skin_head_xyz.npy"), np.load(d / "skin_head_nrm.npy"), M
    M = M or load(base)
    keep, _ = head_faces(M)
    sp = skin_params(M, keep, width)
    xyz, nrm = skin_build(M, keep, sp)
    np.save(d / "skin_head_xyz.npy", xyz); np.save(d / "skin_head_nrm.npy", nrm)
    skin_guide(xyz, nrm, sp).save(d / "skin_head_guide.png")
    st.setdefault("skin", {})["head"] = {"key": key, "params": sp}
    save_state(d, st)
    return sp, xyz, nrm, M


def skin_warp_of(d: Path, st: dict, base: Path):
    """for project(): {"head": (params, xyz, nrm, pins), "ears": (params, faces, xyz, nrm, pins)} for the skins that
    have pins, else None"""
    out = {}
    pins = (st.get("pins") or {}).get("skin_head")
    if pins:
        sp, xyz, nrm, _ = skin_state(d, st, base)
        out["head"] = (sp, xyz, nrm, [tuple(p) for p in pins])
    pins = (st.get("pins") or {}).get("skin_ears")
    if pins:
        ep = ears_state(d, st, base)
        if ep:
            prm, faces, xyz, nrm, _ = ep
            out["ears"] = (prm, faces, xyz, nrm, [tuple(p) for p in pins])
    for view in BODY_SKINS:
        pins = (st.get("pins") or {}).get(view)
        if pins:
            bp = body_state(d, st, base, view)
            if bp:
                prm, faces, xyz, nrm, _ = bp
                out.setdefault("body", []).append((prm, faces, xyz, nrm, [tuple(p) for p in pins]))
    return out or None


# ------------------------------------------------------------------ the ears laid flat, each with its back
# The head's cylinder sees an ear from outside only; its back is behind it. Here each ear is cut off the head (what
# lies farther out along the radius than the skull under it, joined to the ear tip) and laid on its own plane (the
# ear's flattest direction, facing front): the side facing front and the back side drawn as seen through it, so both
# panels have the same outline - [left back | left front || right front | right back], the right ear mirrored.
def skull_fit(xyz, sp):
    """the skull as an ellipsoid (axis-aligned, centred on the model's middle left-right) fitted to the head's outer
    skin above its lower third; the ears, the nose and the chin stick out of it and are left out by a robust loss"""
    from scipy.optimize import least_squares
    ok = np.isfinite(xyz[..., 0])
    P = xyz[ok].astype(np.float64)
    P = P[P[:, 1] > sp["ylo"] + 0.3 * (sp["yhi"] - sp["ylo"])]
    if len(P) > 30000:
        P = P[np.random.default_rng(0).choice(len(P), 30000, replace=False)]
    r0 = float(np.median(np.linalg.norm(P - [0, np.median(P[:, 1]), sp["cz"]], axis=1)))

    def res(x):
        a, b, c, cy, cz = x
        return np.sqrt((P[:, 0] / a) ** 2 + ((P[:, 1] - cy) / b) ** 2 + ((P[:, 2] - cz) / c) ** 2) - 1

    x0 = [r0, r0, r0, float(np.median(P[:, 1])), sp["cz"]]
    fit = least_squares(res, x0, loss="cauchy", f_scale=0.02)
    a, b, c, cy, cz = fit.x
    return {"a": abs(a), "b": abs(b), "c": abs(c), "cy": cy, "cz": cz}


def ear_faces(M, keep, sk, m3, margin=0.06):
    """{"L"/"R": face ids of that ear}: the head's faces standing out of the skull ellipsoid by more than the margin on
    that side, the piece of them that holds the ear tip"""
    import scipy.sparse as sp_
    from scipy.sparse.csgraph import connected_components
    V, F = M["V"], M["F"]
    e = np.sqrt((V[:, 0] / sk["a"]) ** 2 + ((V[:, 1] - sk["cy"]) / sk["b"]) ** 2 + ((V[:, 2] - sk["cz"]) / sk["c"]) ** 2)
    rep, k = weld(V, 1e-5)
    out, bases = {}, {}
    for s, sg in (("L", 1.0), ("R", -1.0)):
        T = m3.get(f"ear_tip_{s}")
        if T is None:
            continue
        T = np.asarray(T)
        # the ear's base: the tip drawn back onto the skull ellipsoid along its radius; the ear = near the base-tip line
        C = np.array([0.0, sk["cy"], sk["cz"]])
        et = np.sqrt((T[0] / sk["a"]) ** 2 + ((T[1] - sk["cy"]) / sk["b"]) ** 2 + ((T[2] - sk["cz"]) / sk["c"]) ** 2)
        B = C + (T - C) / max(et, 1e-6)
        ln = max(float(np.linalg.norm(T - B)), 1e-4)
        ax = (T - B) / ln
        # (a cheek or a jaw standing out of the skull ellipsoid stays out: not much behind the base, not far from it)
        near_ear = (np.linalg.norm(V - B, axis=1) < 1.25 * ln) & ((V - B) @ ax > -0.3 * ln)
        bases[s] = B.tolist()
        stand = (e > 1 + margin) & (sg * V[:, 0] > 0.35 * sk["a"]) & near_ear
        cand = np.nonzero(keep & stand[F].all(1))[0]
        if len(cand) < 20:
            continue
        Fc = rep[F[cand]]
        rows = np.repeat(np.arange(len(cand)), 3)
        A = sp_.coo_matrix((np.ones(len(rows)), (rows, Fc.ravel())), shape=(len(cand), k)).tocsr()
        n, lab = connected_components(A @ A.T, directed=False)
        near = np.argmin(np.linalg.norm(V[F[cand]].mean(1) - T, axis=1))
        out[s] = cand[lab == lab[near]]
    return out, bases


def ears_build(M, ears, width=2048, tips=None, bases=None):
    """the ear panels: per ear its frame (the flattest direction N facing front, e1 toward the tip), the front side
    (faces with n.N > 0, the nearest along N) and the back side (the rest, the nearest along -N) drawn into their
    panels with one scale per ear -> (params, xyz, nrm)"""
    V, F = M["V"], M["F"]
    N_ = M.get("N")
    if N_ is None:
        N_ = M["N"] = smooth_normals(V, F)
    P = width // 4
    W, H = 4 * P, P
    xyz = np.full((H, W, 3), np.nan, np.float32); nrm = np.zeros((H, W, 3), np.float32)
    zall = np.full((H, W), -np.inf)
    prm = {"W": W, "H": H, "P": P, "ears": {}}
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    for s, fids in ears.items():
        vid = np.unique(F[fids])
        Pv = V[vid]
        c = Pv.mean(0)
        _, _, vt = np.linalg.svd(Pv - c, full_matrices=False)
        Nn = vt[2] if vt[2][2] >= 0 else -vt[2]
        tip = np.asarray((tips or {}).get(s)) if (tips or {}).get(s) is not None else Pv[np.argmax(np.linalg.norm(Pv - c, axis=1))]
        root = np.asarray((bases or {}).get(s)) if (bases or {}).get(s) is not None else c
        e1 = (tip - root) - np.dot(tip - root, Nn) * Nn
        e1 /= max(np.linalg.norm(e1), 1e-9)
        e2 = (1 if s == "L" else -1) * np.cross(Nn, e1)
        u, v = (Pv - c) @ e1, (Pv - c) @ e2
        u0, v0 = (u.max() + u.min()) / 2, (v.max() + v.min()) / 2
        sc = 0.9 * P / max(u.max() - u.min(), v.max() - v.min(), 1e-6)
        dirx = -1.0 if s == "L" else 1.0
        cxs = {"back": P * 0.5, "front": P * 1.5} if s == "L" else {"front": P * 2.5, "back": P * 3.5}
        prm["ears"][s] = {"c": c.tolist(), "e1": e1.tolist(), "e2": e2.tolist(), "N": Nn.tolist(), "u0": float(u0), "v0": float(v0),
                          "sc": float(sc), "dir": dirx, "cx": cxs}
        front = (fn[fids] @ Nn) > 0
        for side, sel, sgn in (("front", fids[front], 1.0), ("back", fids[~front], -1.0)):
            if not len(sel):
                continue
            Q = np.zeros((len(V), 2))
            Q[:, 0] = cxs[side] + dirx * (((V - c) @ e1) - u0) * sc
            Q[:, 1] = H / 2 - (((V - c) @ e2) - v0) * sc
            fid, bary, zb = raster(Q, F[sel], W, H, z=sgn * (V @ Nn))
            ok = (fid >= 0) & (zb > zall)
            if not ok.any():
                continue
            tri = F[sel[fid[ok]]]
            b = bary[ok].astype(np.float64)
            xyz[ok] = (V[tri] * b[..., None]).sum(1)
            n = (N_[tri] * b[..., None]).sum(1)
            nrm[ok] = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
            zall[ok] = zb[ok]
    return prm, xyz, nrm


def ears_coords(pos, nrm, fid, prm, faces):
    """texels on an ear -> (mask, their panel coordinates): which ear by the face, which side by the normal"""
    on = np.zeros(len(pos), bool)
    q = np.zeros((len(pos), 2))
    for s, e in prm["ears"].items():
        fs = faces.get(s)
        if fs is None or not len(fs):
            continue
        m = np.isin(fid, fs)
        if not m.any():
            continue
        c, e1, e2, Nn = (np.asarray(e[k]) for k in ("c", "e1", "e2", "N"))
        P = pos[m]
        side = np.where(nrm[m] @ Nn > 0, e["cx"]["front"], e["cx"]["back"])
        q[m, 0] = side + e["dir"] * (((P - c) @ e1) - e["u0"]) * e["sc"]
        q[m, 1] = prm["H"] / 2 - (((P - c) @ e2) - e["v0"]) * e["sc"]
        on |= m
    return on, q


def ears_move(pos, nrm, fid, prm, faces, xyz, xnrm, pins):
    """an ear's texels read from where the ear pins dragged them (as skin_move, on the ear panels)"""
    if not pins:
        return None
    from scipy.ndimage import map_coordinates
    on, q = ears_coords(pos, nrm, fid, prm, faces)
    if not on.any():
        return None
    qq = q[on] + pin_field(pins)(q[on])
    xs = np.clip(qq[:, 0] - 0.5, 0, prm["W"] - 1); ys = np.clip(qq[:, 1] - 0.5, 0, prm["H"] - 1)
    Pn = np.stack([map_coordinates(xyz[..., c], [ys, xs], order=0, mode="nearest") for c in range(3)], 1)
    Nn = np.stack([map_coordinates(xnrm[..., c], [ys, xs], order=0, mode="nearest") for c in range(3)], 1)
    good = np.isfinite(Pn).all(1)
    idx = np.nonzero(on)[0]
    P2, N2 = pos[idx].copy(), nrm[idx].copy()
    P2[good], N2[good] = Pn[good], Nn[good]
    return idx, P2, N2


def ears_guide(xyz, nrm, prm):
    """the ears' relief on their panels: lit along the panel's own normal (N in front, -N behind) and from above"""
    ok = np.isfinite(xyz[..., 0])
    L = np.zeros_like(nrm)
    P = prm["P"]
    for s, e in prm["ears"].items():
        Nn = np.asarray(e["N"])
        for side, sgn in (("front", 1.0), ("back", -1.0)):
            x0 = int(e["cx"][side] - P / 2)
            L[:, x0:x0 + P] = sgn * Nn * 0.8 + np.array([0, 0.45, 0])
    L /= np.maximum(np.linalg.norm(L, axis=2, keepdims=True), 1e-9)
    g = 0.25 + 0.75 * np.clip((nrm * L).sum(2), 0, 1)
    img = np.zeros((prm["H"], prm["W"], 4), np.uint8)
    v = (g * 235).clip(0, 255).astype(np.uint8)
    img[ok, 0] = v[ok]; img[ok, 1] = v[ok]; img[ok, 2] = (v[ok] * 1.03).clip(0, 255).astype(np.uint8); img[ok, 3] = 255
    return Image.fromarray(img, "RGBA")


def ears_state(d: Path, st: dict, base: Path, M=None, width=2048):
    """the ear panels for base.glb, built once (cached by the model's time); None when no ear was found"""
    key = str(base.stat().st_mtime_ns)
    ek = (st.get("skin") or {}).get("ears")
    if ek and ek.get("key") == key and (d / "skin_ears_xyz.npy").exists():
        faces = {s: np.load(d / f"skin_ears_faces_{s}.npy") for s in ek["params"]["ears"]}
        return ek["params"], faces, np.load(d / "skin_ears_xyz.npy"), np.load(d / "skin_ears_nrm.npy"), M
    sp, hxyz, _, M = skin_state(d, st, base, M)
    M = M or load(base)
    keep, _ = head_faces(M)
    m3 = st.get("marks3d") or guess_marks3d(M)
    faces, bases = ear_faces(M, keep, skull_fit(hxyz, sp), m3)
    if not faces:
        return None
    prm, xyz, nrm = ears_build(M, faces, width, tips={s_: m3.get(f"ear_tip_{s_}") for s_ in faces}, bases=bases)
    np.save(d / "skin_ears_xyz.npy", xyz); np.save(d / "skin_ears_nrm.npy", nrm)
    for s_, f_ in faces.items():
        np.save(d / f"skin_ears_faces_{s_}.npy", f_)
    ears_guide(xyz, nrm, prm).save(d / "skin_ears_guide.png")
    st = load_state(d)
    st.setdefault("skin", {})["ears"] = {"key": key, "params": prm}
    save_state(d, st)
    return prm, faces, xyz, nrm, M


# ------------------------------------------------------------------ the body laid flat: the torso, the arms, the legs
# Each part is a cylinder round its own axis (the torso: vertical, as the head; an arm: shoulder -> fingertip; a leg:
# crotch -> sole), its surface drawn outermost along the radius, one scale both ways at the part's mean radius. The
# layouts keep the front picture's look and make mirrored pins work (x -> W - x swaps the sides):
#   skin_torso  the front in the middle, the back at the edges (as the head's skin)
#   skin_arms   [right arm | left arm]: the shoulders meet in the middle, the hands at the edges; an arm's front along the
#               middle row, its top above, its underside below, its back at the top and bottom edges
#   skin_legs   [right leg | left leg]: each one's front in its middle, the hip at the top, the foot at the bottom
# The cut follows the landmarks (hands, elbows, knees - moved by hand in the «Landmarks» mode they cut again): a face is
# an arm's when it lies nearer that arm's axis (in the arm's radii) than the torso's axis (in the torso's half-width /
# half-depth) or its leg's axis (in the leg's radii), the piece holding the hand; below the crotch the rest are legs.
BODY_SKINS = ("skin_torso", "skin_arms", "skin_legs")
BODY_MARKS = ("hand_L", "hand_R", "elbow_L", "elbow_R", "knee_L", "knee_R")


def _unit(v):
    v = np.asarray(v, float)
    return v / max(float(np.linalg.norm(v)), 1e-12)


def _seg_dist(P, A, a, L):
    """distance of points P from the segment A -> A + a L (a unit)"""
    t = np.clip((P - A) @ a, 0, L)
    return np.linalg.norm(P - A - t[:, None] * a, axis=1)


def body_cut(M, m3):
    """{"labels": per face 0 head, 1 torso, 2 arm L, 3 arm R, 4 leg L, 5 leg R; "joints": the axes found} for a T / A-
    posed character facing +Z, or None when the hand / elbow / knee landmarks are missing"""
    import scipy.sparse as sp_
    from scipy.sparse.csgraph import connected_components
    if not all(k in m3 for k in BODY_MARKS):
        return None
    V, F = M["V"], M["F"]
    ymin, ymax = float(V[:, 1].min()), float(V[:, 1].max())
    h = ymax - ymin
    head, neck = head_faces(M)
    J = {k: np.asarray(m3[k], float) for k in BODY_MARKS}
    C = V[F].mean(1)
    # the arms: the shoulder joint = the elbow + 0.9 x (elbow - hand); the radius at the elbow; the fingertip = the
    # farthest point along the axis near it
    arms = {}
    for s in ("L", "R"):
        Hd, E = J[f"hand_{s}"], J[f"elbow_{s}"]
        O = E + 0.9 * (E - Hd)
        a = _unit(Hd - O)
        R = V - O
        t = R @ a
        rr = np.linalg.norm(R - t[:, None] * a, axis=1)
        te = float((E - O) @ a)
        sl = (np.abs(t - te) < 0.012 * h) & (rr < 0.06 * h)
        r = float(np.median(rr[sl])) if sl.sum() > 5 else 0.03 * h
        near = (rr < 3.5 * r) & (t > 0)
        L = float(t[near].max()) if near.any() else float((Hd - O) @ a) * 1.3
        arms[s] = {"O": O, "a": a, "r": max(r, 1e-4), "L": L}
    # the legs: the radius round the knee (across the horizontal slice), the ankle = the middle of the slice at 7 % of the
    # height; the crotch = the lowest height (going up from the knees) where the surface closes between the legs
    legs = {}
    for s, sg in (("L", 1.0), ("R", -1.0)):
        K = J[f"knee_{s}"]
        dxz = np.hypot(V[:, 0] - K[0], V[:, 2] - K[2])
        sl = (np.abs(V[:, 1] - K[1]) < 0.012 * h) & (sg * V[:, 0] > 0) & (dxz < 0.12 * h)
        rl = float(np.median(dxz[sl])) if sl.sum() > 5 else 0.04 * h
        ya = ymin + 0.07 * h
        sa = (np.abs(V[:, 1] - ya) < 0.012 * h) & (sg * V[:, 0] > 0) & (dxz < 0.2 * h)
        A = (V[sa].min(0) + V[sa].max(0)) / 2 if sa.sum() >= 3 else np.array([K[0], ya, K[2]])
        legs[s] = {"K": K, "A": A, "r": max(rl, 1e-4)}
    gap = 0.12 * min(abs(J["knee_L"][0]), abs(J["knee_R"][0]))   # (the thighs' insides come close below the crotch)
    zc = (J["knee_L"][2] + J["knee_R"][2]) / 2
    rl_ = min(legs["L"]["r"], legs["R"]["r"])
    ky = max(J["knee_L"][1], J["knee_R"][1])
    crotch = None
    mid = (np.abs(V[:, 0]) < gap) & (np.abs(V[:, 2] - zc) < 0.6 * rl_)
    for yy in np.arange(ky + 0.02 * h, neck, 0.004 * h):
        if (mid & (np.abs(V[:, 1] - yy) < 0.003 * h)).sum() >= 3:
            crotch = float(yy)
            break
    if crotch is None:
        crotch = float(ky + 0.9 * (ky - ymin))
    for s, g in legs.items():
        a = _unit(g["A"] - g["K"])
        if a[1] > -0.5:   # (a leg runs down)
            a = np.array([0.0, -1.0, 0.0])
        O = g["K"] + a * ((crotch - g["K"][1]) / a[1])   # (the axis's point at the crotch's height)
        t = (V - O) @ a
        g.update({"O": O, "a": a, "L": float(min(t.max(), (O[1] - ymin) / max(-a[1], 1e-6) * 1.15))})
    # the torso: half-width across the middle of the torso (inside the elbows), half-depth across its middle
    ym = (neck + crotch) / 2
    ex = 0.85 * min(abs(J["elbow_L"][0]), abs(J["elbow_R"][0]))
    sl = (np.abs(V[:, 1] - ym) < 0.01 * h) & (np.abs(V[:, 0]) < ex)
    Rx = float(np.abs(V[sl, 0]).max()) if sl.sum() > 5 else 0.95 * max(abs(arms["L"]["O"][0]), abs(arms["R"]["O"][0]))
    sl2 = sl & (np.abs(V[:, 0]) < 0.5 * Rx)
    # (the middle of the depth, not the median: a generator's mesh is often denser on the front)
    cz = float((V[sl2, 2].max() + V[sl2, 2].min()) / 2) if sl2.sum() > 5 else float(zc)
    Rz = float((V[sl2, 2].max() - V[sl2, 2].min()) / 2) if sl2.sum() > 5 else Rx * 0.7
    Rx, Rz = max(Rx, 1e-4), max(Rz, 1e-4)
    # the costs per face (its centre): the nearest part in its own radii
    big = 1e9
    above = C[:, 1] >= crotch
    cost = np.full((len(F), 5), big)
    cost[:, 0] = np.where(above, np.hypot(C[:, 0] / Rx, (C[:, 2] - cz) / Rz), big)
    for i, s in enumerate(("L", "R")):
        g = arms[s]
        cost[:, 1 + i] = _seg_dist(C, g["O"], g["a"], g["L"]) / g["r"]
        g = legs[s]
        cost[:, 3 + i] = np.where(above, big, _seg_dist(C, g["O"], g["a"], g["L"]) / g["r"])
    lab = np.argmin(cost, 1) + 1
    lab[head] = 0
    # (the head's level cut at the neck takes the tops of T-posed shoulders: those near an arm's axis go to the arm)
    back = head & (C[:, 1] < neck + 0.06 * h) & (np.minimum(cost[:, 1], cost[:, 2]) < 1.4)
    lab[back] = np.where(cost[back, 1] <= cost[back, 2], 2, 3)
    # an arm = the piece of its faces holding the hand; its other faces go back to the torso / the legs
    rep, k = weld(V, 1e-5)
    for i, s in enumerate(("L", "R")):
        idx = np.nonzero(lab == 2 + i)[0]
        if not len(idx):
            continue
        rows = np.repeat(np.arange(len(idx)), 3)
        A_ = sp_.coo_matrix((np.ones(len(rows)), (rows, rep[F[idx]].ravel())), shape=(len(idx), k)).tocsr()
        _, cc = connected_components(A_ @ A_.T, directed=False)
        keep = cc == cc[np.argmin(np.linalg.norm(C[idx] - J[f"hand_{s}"], axis=1))]
        rest = idx[~keep]
        if len(rest):
            c2 = cost[rest][:, [0, 3, 4]]
            lab[rest] = np.array([1, 4, 5])[np.argmin(c2, 1)]
    joints = {"neck": float(neck), "crotch": float(crotch), "torso": {"cz": cz, "Rx": Rx, "Rz": Rz},
              "arms": arms, "legs": legs}
    return {"labels": lab, "joints": joints}


def part_xy(P, p):
    """points -> (their panel coordinates on that part's cylinder, their distance from its axis)"""
    O, a, ef, eu = (np.asarray(p[k], float) for k in ("O", "a", "ef", "eu"))
    R = np.asarray(P, float) - O
    t = R @ a
    rr = R - t[:, None] * a
    th = np.arctan2(rr @ eu, rr @ ef)
    q = (np.asarray(p["anchor"], float) + (t * p["s"])[:, None] * np.asarray(p["tdir"], float)
         + (th * p["r"] * p["s"])[:, None] * np.asarray(p["hdir"], float))
    return q, np.linalg.norm(rr, axis=1)


def _frame(a, sg_up=None):
    """a part's cylinder frame round axis a: ef = the front (+Z) square to it; eu = +90 degrees of the angle: for an arm
    (sg_up = +1 left / -1 right) its top, else the model's left (+X)"""
    a = _unit(a)
    ef = np.array([0.0, 0.0, 1.0]) - a[2] * a
    if np.linalg.norm(ef) < 1e-3:
        ef = np.array([0.0, 1.0, 0.0]) - a[1] * a
    ef = _unit(ef)
    if sg_up is not None:
        eu = _unit(sg_up * np.cross(ef, a))
    else:
        eu = np.array([1.0, 0.0, 0.0])
        eu = _unit(eu - (eu @ a) * a - (eu @ ef) * ef)
    return ef, eu


def body_layout(M, cut, view, width=2048):
    """(params {"W", "H", "parts": {name: frame, scale, panel place}}, {name: face ids}) for a body skin, or None"""
    V, F = M["V"], M["F"]
    lab, J = cut["labels"], cut["joints"]
    L_ = lambda v: np.asarray(v, float).tolist()   # noqa: E731
    parts, faces = {}, {}

    def radius(fids, O, a):
        vid = np.unique(F[fids])
        R = V[vid] - O
        t = R @ a
        return float(np.median(np.linalg.norm(R - t[:, None] * a, axis=1))), t

    if view == "skin_torso":
        fids = np.nonzero(lab == 1)[0]
        if len(fids) < 50:
            return None
        vy = V[np.unique(F[fids]), 1]
        ytop, ybot = float(vy.max()), float(vy.min())
        O = np.array([0.0, ytop, J["torso"]["cz"]]); a = np.array([0.0, -1.0, 0.0])
        r, _ = radius(fids, O, a)
        s = width / (2 * np.pi * r)
        W, H = int(width), int(np.ceil((ytop - ybot) * s)) + 4
        parts["torso"] = {"O": L_(O), "a": L_(a), "ef": [0, 0, 1.0], "eu": [1.0, 0, 0], "r": r, "s": s,
                          "anchor": [W / 2, 2.0], "tdir": [0, 1.0], "hdir": [1.0, 0], "rect": [0, 0, W, H]}
        faces["torso"] = fids
    elif view == "skin_arms":
        info = {}
        for i, s_ in enumerate(("L", "R")):
            fids = np.nonzero(lab == 2 + i)[0]
            if len(fids) < 50:
                continue
            g = J["arms"][s_]
            r, t = radius(fids, g["O"], g["a"])
            info[s_] = (fids, g, r, float(t.max()), float(min(t.min(), 0)))
        if not info:
            return None
        r = float(np.mean([x[2] for x in info.values()]))
        Lm = max(x[3] for x in info.values())
        back = min(max(-x[4] for x in info.values()), 0.3 * Lm)
        s = width / (2 * (Lm + back))
        W, H = int(width), int(np.ceil(2 * np.pi * r * s)) + 4
        for s_, (fids, g, _, _, _) in info.items():
            sg = 1.0 if s_ == "L" else -1.0
            ef, eu = _frame(g["a"], sg)
            parts[f"arm_{s_}"] = {"O": L_(g["O"]), "a": L_(g["a"]), "ef": L_(ef), "eu": L_(eu), "r": r, "s": s,
                                  "anchor": [W / 2 + sg * back * s, H / 2], "tdir": [sg, 0], "hdir": [0, -1.0],
                                  "rect": [W / 2, 0, W, H] if s_ == "L" else [0, 0, W / 2, H]}
            faces[f"arm_{s_}"] = fids
    elif view == "skin_legs":
        info = {}
        for i, s_ in enumerate(("L", "R")):
            fids = np.nonzero(lab == 4 + i)[0]
            if len(fids) < 50:
                continue
            g = J["legs"][s_]
            r, t = radius(fids, g["O"], g["a"])
            info[s_] = (fids, g, r, float(t.max()), float(min(t.min(), 0)))
        if not info:
            return None
        r = float(np.mean([x[2] for x in info.values()]))
        Lm = max(x[3] for x in info.values())
        top = min(max(-x[4] for x in info.values()), 0.2 * Lm)
        s = min(width / (4 * np.pi * r), 2048 / (Lm + top))
        P = 2 * np.pi * r * s
        W, H = int(np.ceil(2 * P)), int(np.ceil((Lm + top) * s)) + 4
        for s_, (fids, g, _, _, _) in info.items():
            ef, eu = _frame(g["a"])
            cx = 1.5 * P if s_ == "L" else 0.5 * P
            parts[f"leg_{s_}"] = {"O": L_(g["O"]), "a": L_(g["a"]), "ef": L_(ef), "eu": L_(eu), "r": r, "s": s,
                                  "anchor": [cx, top * s + 2], "tdir": [0, 1.0], "hdir": [1.0, 0],
                                  "rect": [P, 0, 2 * P, H] if s_ == "L" else [0, 0, P, H]}
            faces[f"leg_{s_}"] = fids
    else:
        return None
    return {"W": W, "H": H, "parts": parts}, faces


def body_build(M, prm, faces):
    """every pixel of a body skin: the outermost surface point of its part along the part's radius, its normal"""
    V, F = M["V"], M["F"]
    N_ = M.get("N")
    if N_ is None:
        N_ = M["N"] = smooth_normals(V, F)
    W, H = prm["W"], prm["H"]
    xyz = np.full((H, W, 3), np.nan, np.float32); nrm = np.zeros((H, W, 3), np.float32)
    zall = np.full((H, W), -np.inf)
    fid_all = np.full((H, W), -1, np.int64); bary_all = np.zeros((H, W, 3), np.float32)
    yy, xx = np.mgrid[0:H, 0:W] + 0.5
    for name, p in prm["parts"].items():
        fids = faces[name]
        Q, rho = part_xy(V, p)
        per = 2 * np.pi * p["r"] * p["s"]
        hd = np.asarray(p["hdir"], float)
        c = (Q - np.asarray(p["anchor"], float)) @ hd   # (the angle's coordinate: -per/2 .. per/2)
        tc = c[F[fids]]
        wrap = (tc.max(1) - tc.min(1)) > per / 2   # (triangles across the back seam: drawn on both edges)
        Qw = Q.copy(); Qw[c < 0] += per * hd
        Qw2 = Qw - per * hd
        x0, y0, x1, y1 = p["rect"]
        inr = (xx >= x0) & (xx < x1) & (yy >= y0) & (yy < y1)
        for grp, QQ in ((fids[~wrap], Q), (fids[wrap], Qw), (fids[wrap], Qw2)):
            if not len(grp):
                continue
            fid, bary, zb = raster(QQ, F[grp], W, H, z=rho)
            sel = (fid >= 0) & (zb > zall) & inr
            fid_all[sel] = grp[fid[sel]]; bary_all[sel] = bary[sel]; zall[sel] = zb[sel]
    ok = fid_all >= 0
    tri = F[fid_all[ok]]
    b = bary_all[ok].astype(np.float64)
    xyz[ok] = (V[tri] * b[..., None]).sum(1)
    n = (N_[tri] * b[..., None]).sum(1)
    nrm[ok] = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    return xyz, nrm


def body_guide(xyz, nrm, prm):
    """a body skin's relief: lit along each part's own radius and from above"""
    ok = np.isfinite(xyz[..., 0])
    rad = np.zeros_like(nrm)
    H, W = ok.shape
    yy, xx = np.mgrid[0:H, 0:W] + 0.5
    for p in prm["parts"].values():
        x0, y0, x1, y1 = p["rect"]
        m = ok & (xx >= x0) & (xx < x1) & (yy >= y0) & (yy < y1)
        O, a = np.asarray(p["O"], float), np.asarray(p["a"], float)
        R = xyz[m].astype(np.float64) - O
        rad[m] = R - (R @ a)[:, None] * a
    rad /= np.maximum(np.linalg.norm(rad, axis=2, keepdims=True), 1e-9)
    Lt = rad * 0.8 + np.array([0, 0.45, 0])
    Lt /= np.maximum(np.linalg.norm(Lt, axis=2, keepdims=True), 1e-9)
    g = 0.25 + 0.55 * np.clip((nrm * Lt).sum(2), 0, 1) + 0.2 * np.clip((nrm * rad).sum(2), 0, 1)
    img = np.zeros((H, W, 4), np.uint8)
    v = (g * 235).clip(0, 255).astype(np.uint8)
    img[ok, 0] = v[ok]; img[ok, 1] = v[ok]; img[ok, 2] = (v[ok] * 1.03).clip(0, 255).astype(np.uint8); img[ok, 3] = 255
    return Image.fromarray(img, "RGBA")


def _skin_at(xyz, xnrm, q, rect):
    """a skin map's 3D point and normal at panel points q (nearest pixel, kept inside the rect)"""
    from scipy.ndimage import map_coordinates
    x0, y0, x1, y1 = rect
    xs = np.clip(q[:, 0] - 0.5, x0, x1 - 1); ys = np.clip(q[:, 1] - 0.5, y0, y1 - 1)
    P = np.stack([map_coordinates(xyz[..., k], [ys, xs], order=0, mode="nearest") for k in range(3)], 1)
    N = np.stack([map_coordinates(xnrm[..., k], [ys, xs], order=0, mode="nearest") for k in range(3)], 1)
    return P, N


def body_move(pos, nrm, fid, prm, faces, xyz, xnrm, pins):
    """a body part's texels read from where its pins dragged them (as skin_move, per part: only the pins on that
    part's panel move it) -> (texel ids, positions, normals) or None"""
    if not pins:
        return None
    P_ = np.asarray(pins, float).reshape(-1, 4)
    ids, Ps, Ns = [], [], []
    for name, p in prm["parts"].items():
        x0, y0, x1, y1 = p["rect"]
        pp = P_[(P_[:, 2] >= x0) & (P_[:, 2] < x1) & (P_[:, 3] >= y0) & (P_[:, 3] < y1)]
        fs = faces.get(name)
        if not len(pp) or fs is None or not len(fs):
            continue
        m = np.isin(fid, fs)
        if not m.any():
            continue
        q, _ = part_xy(pos[m], p)
        D = pin_field(pp)(q)
        qq = q + D
        per = 2 * np.pi * p["r"] * p["s"]
        hd = np.asarray(p["hdir"], float)
        c = (qq - np.asarray(p["anchor"], float)) @ hd
        qq = qq + (np.mod(c + per / 2, per) - per / 2 - c)[:, None] * hd   # (round the cylinder, not off its panel)
        Pa, Na = _skin_at(xyz, xnrm, q, (x0, y0, x1, y1))
        Pb, Nb = _skin_at(xyz, xnrm, qq, (x0, y0, x1, y1))
        good = (np.linalg.norm(D, axis=1) > 0.05) & np.isfinite(Pa).all(1) & np.isfinite(Pb).all(1)
        idx = np.nonzero(m)[0]
        P2, N2 = pos[idx].copy(), nrm[idx].copy()
        # (moved by the skin's own move from q to q + D: a layer under the outermost one - skin under the cloth, a
        # fold's far side - keeps its depth instead of jumping onto the outer surface)
        P2[good] += Pb[good] - Pa[good]
        n2 = N2[good] + Nb[good] - Na[good]
        N2[good] = n2 / np.maximum(np.linalg.norm(n2, axis=1, keepdims=True), 1e-9)
        ids.append(idx); Ps.append(P2); Ns.append(N2)
    if not ids:
        return None
    return np.concatenate(ids), np.concatenate(Ps), np.concatenate(Ns)


def body_state(d: Path, st: dict, base: Path, view: str, M=None, width=2048):
    """a body skin for base.glb, built once (cached by the model's time and the landmarks that cut it); None when the
    landmarks are missing or the part was not found -> (params, faces, xyz, nrm, M)"""
    m3 = st.get("marks3d") or {}
    if M is not None and not m3:
        m3 = guess_marks3d(M)
    mk = hashlib.md5(json.dumps({k: m3.get(k) for k in BODY_MARKS}, sort_keys=True).encode()).hexdigest()[:10]
    key = f"{base.stat().st_mtime_ns}/{mk}"
    bk = (st.get("skin") or {}).get(view)
    if bk and bk.get("key") == key and (d / f"{view}_xyz.npy").exists():
        faces = {n: np.load(d / f"{view}_faces_{n}.npy") for n in bk["params"]["parts"]}
        return bk["params"], faces, np.load(d / f"{view}_xyz.npy"), np.load(d / f"{view}_nrm.npy"), M
    M = M or load(base)
    if not m3:
        m3 = guess_marks3d(M)
    cut = body_cut(M, m3)
    lay = body_layout(M, cut, view, width) if cut else None
    if not lay:
        return None
    prm, faces = lay
    xyz, nrm = body_build(M, prm, faces)
    np.save(d / f"{view}_xyz.npy", xyz); np.save(d / f"{view}_nrm.npy", nrm)
    for n, f_ in faces.items():
        np.save(d / f"{view}_faces_{n}.npy", f_)
    body_guide(xyz, nrm, prm).save(d / f"{view}_guide.png")
    st.setdefault("skin", {})[view] = {"key": key, "params": prm}
    save_state(d, st)
    return prm, faces, xyz, nrm, M


# ------------------------------------------------------------------ the brush and the stamp on the skins
# Strokes painted on a skin (st["brush"][view]: [{"kind": "only", "view": "front", "c": [[x, y, r], ...]},
# {"kind": "clone", "off": [dx, dy], "c": [...]}], in the skin's pixels; a later stroke wins where they overlap):
#   only   there the projection takes that one picture (a side's doubled brow or nostril painted over: the front paints
#          it; where that picture does not see either, the model's own texture fills in)
#   clone  the stamp: there each texel takes the surface point off pixels away on the skin - what the pictures show there
#          (a patch of skin nearby over a spot no picture sees)
VCODE = {"front": 0, "back": 1, "left": 2, "right": 3, "top": 4, "head_front": 5, "head_left": 6, "head_right": 7, "head_back": 8}   # (no «only» tool paints the top: it gives way)


def brush_masks(strokes, W, H):
    """-> (only (H, W) int8: the view's code, -1 none; its strength (H, W) float32: 1 inside, falling to 0 over the
    circle's outer third - no edge seen; clone (H, W, 2) float32: the stamp's offset, NaN none)"""
    only = np.full((H, W), -1, np.int8)
    strength = np.zeros((H, W), np.float32)
    clone = np.full((H, W, 2), np.nan, np.float32)
    for s in strokes or []:
        code = VCODE.get(s.get("view")) if s.get("kind") == "only" else None
        off = s.get("off") if s.get("kind") == "clone" else None
        if code is None and off is None:
            continue
        for x, y, r in s.get("c") or []:
            x0, x1 = max(0, int(x - r)), min(W, int(x + r) + 1)
            y0, y1 = max(0, int(y - r)), min(H, int(y + r) + 1)
            if x0 >= x1 or y0 >= y1:
                continue
            yy, xx = np.mgrid[y0:y1, x0:x1] + 0.5
            dd = np.sqrt((xx - x) ** 2 + (yy - y) ** 2)
            m = dd <= r
            o, sg, c = only[y0:y1, x0:x1], strength[y0:y1, x0:x1], clone[y0:y1, x0:x1]
            if code is not None:
                k = np.clip((r - dd) / max(r / 3, 1e-6), 0, 1).astype(np.float32)
                same = o == code
                sg[m] = np.where(same[m], np.maximum(sg[m], k[m]), k[m])
                o[m] = code
                c[m] = np.nan
            else:
                c[m] = off
                o[m] = -1
                sg[m] = 0
    return only, strength, clone


def skin_coords(view, prm, faces, pos, nrm, fid, M):
    """the texels a skin holds -> (their ids, their pixels on that skin (k, 2))"""
    if view == "skin_head":
        keep, _ = head_faces(M)
        on = np.nonzero(keep[fid])[0]
        q = skin_xy(pos[on], prm)
        ins = (q[:, 1] >= 0) & (q[:, 1] < prm["H"])
        return on[ins], q[ins]
    if view == "skin_ears":
        on, q = ears_coords(pos, nrm, fid, prm, faces)
        return np.nonzero(on)[0], q[on]
    ids, qs = [], []
    for name, p in prm["parts"].items():
        fs = faces.get(name)
        if fs is None or not len(fs):
            continue
        m = np.isin(fid, fs)
        if m.any():
            q, _ = part_xy(pos[m], p)
            ids.append(np.nonzero(m)[0])
            qs.append(q)
    if not ids:
        return np.zeros(0, np.int64), np.zeros((0, 2))
    return np.concatenate(ids), np.concatenate(qs)


def tone_masks(strokes, W, H):
    """«tone from here» strokes -> (rgb (H, W, 3) float32: the tone, NaN none; its strength (H, W): 1 inside, falling to
    0 over the circle's outer third; a later stroke wins where they overlap)"""
    rgb_ = np.full((H, W, 3), np.nan, np.float32)
    strength = np.zeros((H, W), np.float32)
    for s in strokes or []:
        if s.get("kind") != "tone" or not s.get("rgb"):
            continue
        col = np.asarray(s["rgb"], np.float32)
        for x, y, r in s.get("c") or []:
            x0, x1 = max(0, int(x - r)), min(W, int(x + r) + 1)
            y0, y1 = max(0, int(y - r)), min(H, int(y + r) + 1)
            if x0 >= x1 or y0 >= y1:
                continue
            yy, xx = np.mgrid[y0:y1, x0:x1] + 0.5
            dd = np.sqrt((xx - x) ** 2 + (yy - y) ** 2)
            k = np.clip((r - dd) / max(r / 3, 1e-6), 0, 1).astype(np.float32)
            m = k > 0
            t, sg = rgb_[y0:y1, x0:x1], strength[y0:y1, x0:x1]
            same = np.isfinite(t[..., 0]) & (np.abs(t - col).sum(-1) < 1e-3)
            sg[m] = np.where(same[m], np.maximum(sg[m], k[m]), k[m])
            t[m] = col
    return rgb_, strength


def brush_of(d: Path, st: dict, base: Path, M=None):
    """the skins with strokes, ready for project(): [(view, params, faces, xyz, nrm, only, clone), ...] or None"""
    out = []
    for view, strokes in (st.get("brush") or {}).items():
        if not strokes:
            continue
        faces = None
        if view == "skin_head":
            sp, xyz, nrm, _ = skin_state(d, st, base, M)
        elif view == "skin_ears":
            ep = ears_state(d, st, base, M)
            if not ep:
                continue
            sp, faces, xyz, nrm, _ = ep
        elif view in BODY_SKINS:
            bp = body_state(d, st, base, view, M)
            if not bp:
                continue
            sp, faces, xyz, nrm, _ = bp
        else:
            continue
        only, strength, clone = brush_masks(strokes, sp["W"], sp["H"])
        trgb, tstr = tone_masks(strokes, sp["W"], sp["H"])
        out.append((view, sp, faces, xyz, nrm, only, strength, clone, trgb, tstr))
    return out or None


def brush_apply(Tx, pos0, nrm0, brush, M):
    """project()'s texels under the strokes: the stamp's ones moved to the surface it takes (Tx changed in place), the
    «only» ones -> ((k,) int8 per texel: the one view to take, -1 any; (k,) its strength; (k, 3) the «tone from here»
    colour (RGB, NaN none); (k,) its strength)"""
    only = np.full(len(Tx["idx"]), -1, np.int8)
    strength = np.zeros(len(Tx["idx"]), np.float32)
    tone = np.full((len(Tx["idx"]), 3), np.nan, np.float32)
    tone_s = np.zeros(len(Tx["idx"]), np.float32)
    for view, sp, faces, xyz, xnrm, om, sm, cm, trgb, tstr in brush:
        ids, q = skin_coords(view, sp, faces, pos0, nrm0, Tx["fid"], M)
        if not len(ids):
            continue
        ix = np.clip(q[:, 0].astype(int), 0, sp["W"] - 1)
        iy = np.clip(q[:, 1].astype(int), 0, sp["H"] - 1)
        o = om[iy, ix]
        sel = o >= 0
        only[ids[sel]] = o[sel]
        strength[ids[sel]] = sm[iy, ix][sel]
        ts = tstr[iy, ix]
        tsel = ts > 0
        tone[ids[tsel]] = trgb[iy, ix][tsel]
        tone_s[ids[tsel]] = ts[tsel]
        off = cm[iy, ix]
        cs = np.isfinite(off[:, 0])
        if cs.any():
            qq = q[cs] + off[cs]
            if view == "skin_head":   # (round the head)
                qq[:, 0] = np.mod(qq[:, 0], sp["W"])
            Pn, Nn = _skin_at(xyz, xnrm, qq, (0, 0, sp["W"], sp["H"]))
            good = np.isfinite(Pn).all(1)
            t = ids[cs][good]
            Tx["pos"] = Tx["pos"].copy(); Tx["nrm"] = Tx["nrm"].copy()
            Tx["pos"][t], Tx["nrm"][t] = Pn[good], Nn[good]
    return only, strength, tone, tone_s


def set_brush(cat: str, stem: str, cfg: dict, view: str, strokes: list) -> dict:
    """a skin's strokes (each: kind only + view, or clone + off; circles [x, y, r] in the skin's pixels)"""
    d = improve_dir(cfg, cat, stem)
    st = load_state(d)
    keep = []
    for s in strokes or []:
        c = [[round(float(x), 1), round(float(y), 1), round(float(r), 1)] for x, y, r in (s.get("c") or [])[:5000]]
        if not c:
            continue
        if s.get("kind") == "only" and s.get("view") in VCODE:
            keep.append({"kind": "only", "view": s["view"], "c": c})
        elif s.get("kind") == "clone" and s.get("off") is not None:
            keep.append({"kind": "clone", "off": [round(float(s["off"][0]), 1), round(float(s["off"][1]), 1)], "c": c})
        elif s.get("kind") == "tone" and s.get("rgb") is not None:
            keep.append({"kind": "tone", "rgb": [int(np.clip(round(float(v)), 0, 255)) for v in s["rgb"][:3]], "c": c})
    st.setdefault("brush", {})[view] = keep
    save_state(d, st)
    return st


# ------------------------------------------------------------------ the brush on the model itself
# Strokes painted on the model in 3D (st["brush3d"]: [{"kind": "only", "view": ..., "pts": [[x, y, z, r], ...]},
# {"kind": "tone", "rgb": [r, g, b], "pts": ...}, {"kind": "blend", "pts": ...}, {"kind": "clone", "pts": ...,
# "src": [[x, y, z, nx, ny, nz, dab nx, ny, nz], ...], "heal": true} - the stamp, the skin at the source copied as it
# is, its directions on the surface carried from the dab to the source; «heal»: its tone then fitted to the skin round
# the stroke, «blend» laid under it - the patch's pattern on the place's own tone] in the model's own coordinates, as model_improve.load reads it and the
# viewer shows it): the same «only this picture» and «tone from here» as on the skins, a texel taking a stroke when it
# lies within r of one of its points (a soft edge over the outer third; a later stroke wins). No skin needed: they work
# the same on the head, the ears, the body and across the skins' seams.
def seam_level(M, Tx, per_view, lam=3.0, mu=1e-3, mu_front=0.05, t=0.05):
    """The pictures' light evened out where they meet (seam leveling, after Lempitsky & Ivanov 2007 and Waechter et
    al. 2014): per picture a smooth colour correction on the mesh's vertices g (Lab), solved by least squares so that
    where two pictures both see the surface their corrected colours agree (weighted by how well each sees it), the
    correction changes little from vertex to vertex (lam per edge), and stays small (mu; the front picture held more,
    mu_front: the others come to it). Each picture's colours get its correction (per texel, by the face's corners) -
    a seam between a lit front and a darker side fades, the pictures' detail stays. per_view's colours changed in place.
    -> {"pairs": vertices compared, "mean_shift": mean |g| per view}"""
    import scipy.sparse as sp_
    from scipy.sparse.linalg import splu
    rep, k = weld(M["V"], 1e-5)
    nv = len(per_view)
    cv, Wv, tri = [], [], None
    for _, w, col in per_view:
        vals, _, tri = vertex_field(M, Tx, col, w, thresh=1e-6)
        wv, _, _ = vertex_field(M, Tx, w[:, None].astype(np.float64), np.ones(len(w)), thresh=1e-6)
        cv.append(vals)
        Wv.append(wv[:, 0])
    act = [W > 0.05 for W in Wv]
    idx = -np.ones((nv, k), np.int64)
    n = 0
    for i in range(nv):
        ii = np.nonzero(act[i])[0]
        idx[i, ii] = n + np.arange(len(ii))
        n += len(ii)
    if not n:
        return {}
    rows, cols, vals, rhs = [], [], [], []
    r = 0
    pairs = 0
    for a in range(nv):
        for c in range(a + 1, nv):
            ii = np.nonzero(act[a] & act[c] & (Wv[a] > t) & (Wv[c] > t))[0]
            if not len(ii):
                continue
            wt = np.sqrt(np.minimum(Wv[a][ii], Wv[c][ii]))
            rr = r + np.arange(len(ii))
            rows += [rr, rr]; cols += [idx[a, ii], idx[c, ii]]; vals += [wt, -wt]
            rhs.append(wt[:, None] * (cv[c][ii] - cv[a][ii]))
            r += len(ii)
            pairs += len(ii)
    Fw = rep[M["F"]]
    e = np.concatenate([Fw[:, [0, 1]], Fw[:, [1, 2]], Fw[:, [2, 0]]])
    e = e[e[:, 0] != e[:, 1]]
    e = np.unique(np.sort(e, 1), axis=0)
    sl = np.sqrt(lam)
    for a in range(nv):
        ee = e[act[a][e[:, 0]] & act[a][e[:, 1]]]
        rr = r + np.arange(len(ee))
        rows += [rr, rr]; cols += [idx[a, ee[:, 0]], idx[a, ee[:, 1]]]; vals += [np.full(len(ee), sl), np.full(len(ee), -sl)]
        rhs.append(np.zeros((len(ee), 3)))
        r += len(ee)
    for a, (v, _, _) in enumerate(per_view):
        ii = np.nonzero(act[a])[0]
        rr = r + np.arange(len(ii))
        rows.append(rr); cols.append(idx[a, ii]); vals.append(np.full(len(ii), np.sqrt(mu_front if v == "front" else mu)))
        rhs.append(np.zeros((len(ii), 3)))
        r += len(ii)
    A = sp_.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), shape=(r, n))
    B = np.concatenate(rhs)
    lu = splu((A.T @ A).tocsc())
    AtB = A.T @ B
    G = np.stack([lu.solve(AtB[:, ch]) for ch in range(3)], 1)
    out = {"pairs": int(pairs), "mean_shift": {}}
    for a, (v, _, col) in enumerate(per_view):
        gv = np.zeros((k, 3))
        gv[act[a]] = G[idx[a, act[a]]]
        col += (gv[tri] * Tx["bary"][..., None]).sum(1)
        out["mean_shift"][v] = round(float(np.abs(gv[act[a]]).mean()), 2)
    return out


def unshade_glb(src_glb, out_glb, strength=1.0, log=None) -> dict:
    """The light baked into a texture taken out (the source picture's light: a bright forehead, dark eye sockets, a
    shadow under the nose and the chin - the game's light then adds it a second time). The texture's broad luminance
    (linear, blurred over 1 % of the height on the mesh) is fitted, in logs, by the geometry - the surface's direction
    (spherical harmonics up to the second degree) and its hollowness at two scales (a vertex against its smoothed
    place, along the normal) - plus one level per colour region (k-means on the blurred chroma: skin, cloth, eyes);
    what the geometry explains is shading and is divided out (strength x), each region's mean kept. The colour and the
    fine detail stay. -> info"""
    import scipy.sparse as sp_
    from scipy.cluster.vq import kmeans2
    say = log or (lambda *_: None)
    M = load(src_glb)
    if M["tex"] is None:
        raise RuntimeError("the model has no colour texture")
    H0, W0 = M["tex"].shape[:2]
    Tx = texels(M, W0, H0)
    n = len(Tx["idx"])
    srgb = M["tex"].reshape(-1, 3)[Tx["idx"]].astype(np.float64) / 255
    linr = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)
    Y = linr @ np.array([0.2126, 0.7152, 0.0722])
    say("unshade: blur")
    Ylow = smooth_weighted(M, Tx, Y[:, None], np.ones(n), 0.01)[:, 0]
    lab_ = lab((srgb * 255).clip(0, 255))
    ablow = smooth_weighted(M, Tx, lab_[:, 1:], np.ones(n), 0.01)
    # the geometry per texel: its normal; the hollowness at two scales (welded vertices against their smoothed place)
    rep, k = weld(M["V"], 1e-5)
    Vw = np.zeros((k, 3)); np.add.at(Vw, rep, M["V"]); Vw /= np.maximum(np.bincount(rep, minlength=k), 1)[:, None]
    Fw = rep[M["F"]]
    Nw = smooth_normals(Vw, Fw)
    e = np.concatenate([Fw[:, [0, 1]], Fw[:, [1, 2]], Fw[:, [2, 0]]])
    e = e[e[:, 0] != e[:, 1]]
    e = np.concatenate([e, e[:, ::-1]])
    A = sp_.coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(k, k)).tocsr()
    A.data[:] = 1
    P = sp_.diags(1 / np.maximum(np.asarray(A.sum(1)).ravel(), 1)) @ A
    h = float(np.ptp(Vw[:, 1]))
    feats_v = []
    Vs = Vw.copy()
    for it in (8, 40):
        for _ in range(it - (8 if it == 40 else 0)):
            Vs = 0.5 * Vs + 0.5 * (P @ Vs)
        feats_v.append(((Vw - Vs) * Nw).sum(1) / (0.01 * h))
    tri = rep[M["F"]][Tx["fid"]]
    cv = np.stack([(f[tri] * Tx["bary"]).sum(1) for f in feats_v], 1)
    nn = Tx["nrm"]
    x_, y_, z_ = nn[:, 0], nn[:, 1], nn[:, 2]
    Xs = np.stack([x_, y_, z_, x_ * y_, y_ * z_, x_ * z_, 3 * z_ ** 2 - 1, x_ ** 2 - y_ ** 2,
                   np.clip(cv[:, 0], -3, 3), np.clip(cv[:, 1], -3, 3)], 1)
    # colour regions (one level each)
    rng = np.random.default_rng(0)
    smp = rng.choice(n, min(n, 60000), replace=False)
    _, lab_k = kmeans2(ablow[smp], 4, minit="++", seed=1)
    cent = np.stack([ablow[smp][lab_k == j].mean(0) if (lab_k == j).any() else np.full(2, 1e9) for j in range(4)])
    seg = np.argmin(((ablow[:, None] - cent[None]) ** 2).sum(-1), 1)
    y = np.log(np.maximum(Ylow, 1e-4))
    fit = rng.choice(n, min(n, 300000), replace=False)
    Xf = np.concatenate([Xs[fit], np.eye(4)[seg[fit]]], 1)
    w = np.ones(len(fit))
    beta = None
    for _ in range(3):   # (reweighted: an odd patch - a painted mark - counts less)
        beta, *_ = np.linalg.lstsq(Xf * w[:, None], y[fit] * w, rcond=None)
        r = y[fit] - Xf @ beta
        sdev = 1.4826 * np.median(np.abs(r)) + 1e-6
        w = 1 / np.maximum(1, np.abs(r) / (2 * sdev))
    shade = Xs @ beta[:10]
    for j in range(4):   # (each region's mean brightness kept)
        m = seg == j
        if m.any():
            shade[m] -= shade[m].mean()
    S = np.exp(np.clip(strength * shade, -1.5, 1.5))
    lin2 = linr / S[:, None]
    srgb2 = np.where(lin2 <= 0.0031308, lin2 * 12.92, 1.055 * np.clip(lin2, 0, None) ** (1 / 2.4) - 0.055)
    img = M["tex"].copy().reshape(-1, 3)
    img[Tx["idx"]] = (srgb2 * 255).clip(0, 255).astype(np.uint8)
    mask = np.zeros(W0 * H0, bool); mask[Tx["idx"]] = True
    save_images(src_glb, out_glb, {M["base_img"]: Image.fromarray(grow_fill(img.reshape(H0, W0, 3), mask.reshape(H0, W0)))})
    expl = 1 - np.var(y[fit] - Xf @ beta) / max(np.var(y[fit]), 1e-9)
    return {"explained": round(float(expl), 3), "shade_sd": round(float(shade.std()), 3), "strength": strength,
            "beta": [round(float(b_), 3) for b_ in beta[:10]]}


def skin_bands(M, Tx, final, on, small=0.004, big=0.015):
    """the texture's colour (Lab) in three bands over the mesh: broad (blurred over 1.5 % of the height), middle (its
    mottling: blurred over 0.4 % minus the broad) and fine (pores, flecks: the rest); the middle and the fine bands
    with their big jumps softly pressed (tanh, 2.5 times their typical size where `on`) - a seam, a streak, a
    scratch, an ear's imprint goes down to the size of the skin's own pattern -> (broad, middle pressed, fine pressed,
    the 0.4 % blur)"""
    n = len(final)
    Ls = smooth_weighted(M, Tx, final, np.ones(n), small)
    Lb = smooth_weighted(M, Tx, final, np.ones(n), big)
    mid, fine = Ls - Lb, final - Ls
    out = []
    for x, lo in ((mid, 2.0), (fine, 1.0)):
        tau = np.maximum(lo, 2.5 * np.median(np.abs(x[on]), axis=0)) if on.any() else np.full(3, lo)
        out.append(tau * np.tanh(x / tau))
    return Lb, out[0], out[1], Ls


def tone_apply(M, Tx, final, trgb, ts):
    """«tone from here»: under the strokes the skin's broad colour becomes the tone (by the stroke's strength, soft at
    its edge) and its own pattern stays on it - the mottling and the pores (skin_bands: their big jumps pressed, so a
    scratch, a streak or an ear's imprint goes under the tone) - not a flat coat of paint"""
    on = ts > 0
    _, mid_c, fine_c, _ = skin_bands(M, Tx, final, on)
    out = final.copy()
    tl = lab(np.nan_to_num(trgb[on]).clip(0, 255))
    out[on] = final[on] * (1 - ts[on, None]) + (tl + mid_c[on] + fine_c[on]) * ts[on, None]
    return out


def blend_membrane(M, Tx, final, bs, small=0.004, big=0.015):
    """«blend»: under the strokes the colour's broad part (the texture blurred over 1.5 % of the height) is replaced by a
    membrane stretched from the colours just outside the strokes (Laplace on the mesh's vertices); the skin's detail
    stays in two bands - the fine one (pores, flecks: finer than 0.4 %) as it is, the middle one (its mottling, the
    shades of the skin up to 1.5 %) too, only its big jumps (a seam between two pictures, a streak) softly pressed down
    (to 2.5 times its typical size there, tanh): a seam becomes a gradient from one side's colour to the other's, the
    skin lightened or darkened there, and it does not look painted over"""
    import scipy.sparse as sp_
    from scipy.sparse.linalg import spsolve
    n = len(final)
    on = bs > 0
    Ls = smooth_weighted(M, Tx, final, np.ones(n), small)
    Lb = smooth_weighted(M, Tx, final, np.ones(n), big)
    mid = Ls - Lb
    tau = np.maximum(2.0, 2.5 * np.median(np.abs(mid[on]), axis=0)) if on.any() else np.full(3, 2.0)
    mid_c = tau * np.tanh(mid / tau)
    Lv, known, tri = vertex_field(M, Tx, Lb, np.ones(n), thresh=1e-6)
    bv, _, _ = vertex_field(M, Tx, bs[:, None].astype(np.float64), np.ones(n), thresh=1e-6)
    k = len(Lv)
    reg = (bv[:, 0] > 1e-3) & known
    if not reg.any():
        return final
    rep, _ = weld(M["V"], 1e-5)
    Fw = rep[M["F"]]
    e = np.concatenate([Fw[:, [0, 1]], Fw[:, [1, 2]], Fw[:, [2, 0]]])
    e = e[e[:, 0] != e[:, 1]]
    e = np.concatenate([e, e[:, ::-1]])
    A = sp_.coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(k, k)).tocsr()
    A.data[:] = 1
    ri = np.nonzero(reg)[0]
    Arr = A[ri][:, ri]
    deg = np.asarray(A[ri].sum(1)).ravel()
    Arb = A[ri][:, ~reg]
    rhs = Arb @ Lv[~reg]
    has_b = np.asarray(Arb.sum(1)).ravel() > 0
    # (a piece of the strokes with no edge outside - a closed part painted whole - keeps its own colour)
    Lsys = sp_.diags(deg) - Arr + sp_.diags(np.where(has_b, 0.0, 1e-6))
    H = np.stack([spsolve(Lsys.tocsc(), rhs[:, c] + np.where(has_b, 0.0, 1e-6 * Lv[ri, c])) for c in range(3)], 1)
    Hv = Lv.copy(); Hv[ri] = H
    Ht = (Hv[tri] * Tx["bary"][..., None]).sum(1)
    out = final.copy()
    # (the broad part from the membrane, the middle band with its jumps pressed, the fine band as it is)
    out[on] = final[on] + (Ht[on] + mid_c[on] - Ls[on]) * bs[on, None]
    return out


def brush3d_apply(pos0, strokes, prev=None):
    """the 3D strokes for project()'s texels, over the skins' strokes (prev: brush_apply's result or None) -> the same
    (only, strength, tone, tone strength, blend strength) per texel"""
    from scipy.spatial import cKDTree
    n = len(pos0)
    if prev is None:
        prev = (np.full(n, -1, np.int8), np.zeros(n, np.float32), np.full((n, 3), np.nan, np.float32), np.zeros(n, np.float32))
    only, strength, tone, tone_s = (x.copy() for x in prev[:4])
    blend = prev[4].copy() if len(prev) > 4 else np.zeros(n, np.float32)
    clones = []
    tree = cKDTree(pos0)
    for s in strokes or []:
        pts = np.asarray(s.get("pts") or [], float).reshape(-1, 4)
        if not len(pts):
            continue
        if s.get("kind") == "clone":
            src = np.asarray(s.get("src") or [], float).reshape(-1, 9)
            if len(src) == len(pts):
                c_ = clone_texels(pos0, tree, pts, src)
                if c_ is not None:
                    clones.append(c_)
                    if s.get("heal"):   # (its tone fitted to the skin round the stroke: «blend» under it)
                        blend[c_[0]] = np.maximum(blend[c_[0]], c_[1])
            continue
        code = VCODE.get(s.get("view")) if s.get("kind") == "only" else None
        col = np.asarray(s["rgb"], np.float32) if s.get("kind") == "tone" and s.get("rgb") else None
        if code is None and col is None and s.get("kind") != "blend":
            continue
        k_all = np.zeros(n, np.float32)
        for x, y, z, r in pts:
            ids = tree.query_ball_point([x, y, z], r)
            if not ids:
                continue
            ids = np.asarray(ids)
            dd = np.linalg.norm(pos0[ids] - [x, y, z], axis=1)
            k = np.clip((r - dd) / max(r / 3, 1e-9), 0, 1).astype(np.float32)
            k_all[ids] = np.maximum(k_all[ids], k)
        on = k_all > 0
        if s.get("kind") == "blend":
            blend[on] = np.maximum(blend[on], k_all[on])
        elif code is not None:
            only[on] = code
            strength[on] = k_all[on]
        else:   # (over an earlier tone by the stroke's strength: its soft edge blends into it, it cuts no ring)
            a = k_all[on]
            s0, t0 = tone_s[on], tone[on]
            b = np.where(np.isfinite(t0).all(1), s0 * (1 - a), 0.0)
            tone[on] = (col * a[:, None] + np.nan_to_num(t0) * b[:, None]) / np.maximum(a + b, 1e-9)[:, None]
            tone_s[on] = np.maximum(s0, a)
    return only, strength, tone, tone_s, blend, clones


def surf_frame(n):
    """a surface point's own directions: (across, up) on its tangent plane - «up» the world's up laid on the plane (the
    world's forward where the surface faces up or down); the 3D view's stamp builds the same ones"""
    n = np.asarray(n, float)
    n = n / max(float(np.linalg.norm(n)), 1e-12)
    ref = np.array([0.0, 0.0, 1.0]) if abs(n[1]) > 0.95 else np.array([0.0, 1.0, 0.0])
    t2 = ref - (ref @ n) * n
    t2 /= max(float(np.linalg.norm(t2)), 1e-12)
    return np.cross(t2, n), t2


def clone_texels(pos0, tree, pts, src):
    """one stamp stroke's texels: each dab [x, y, z, r] with its source [sx, sy, sz, source normal, dab normal]; a texel
    within r of a dab is that dab's offset from its centre along the dab's surface directions, laid along the source's
    -> (texel ids, strength (soft over the outer third, the most any dab gives), the points they copy, those points'
    normals) or None"""
    n = len(pos0)
    best_k = np.zeros(n, np.float32)
    sp_ = np.full((n, 3), np.nan)
    sn_ = np.zeros((n, 3))
    for (x, y, z, r), sv in zip(pts, src):
        ids = tree.query_ball_point([x, y, z], r)
        if not ids:
            continue
        ids = np.asarray(ids)
        d = pos0[ids] - [x, y, z]
        k = np.clip((r - np.linalg.norm(d, axis=1)) / max(r / 3, 1e-9), 0, 1).astype(np.float32)
        a1, a2 = surf_frame(sv[6:9])
        b1, b2 = surf_frame(sv[3:6])
        u, v = d @ a1, d @ a2
        q = sv[:3] + u[:, None] * b1 + v[:, None] * b2
        take = k > best_k[ids]
        ii = ids[take]
        best_k[ii] = k[take]
        sp_[ii] = q[take]
        sn_[ii] = sv[3:6]
    on = np.nonzero(best_k > 0)[0]
    if not len(on):
        return None
    return on, best_k[on], sp_[on], sn_[on]


def clone_apply(final, pos0, nrm0, clones):
    """the stamp strokes in order: each texel gets the colour (before any stamp) of the surface point it copies (the
    nearest texel there facing the same way: a thin ear's other side is not taken), over its own by the strength"""
    from scipy.spatial import cKDTree
    tree = cKDTree(pos0)
    src = final.copy()
    out = final.copy()
    for ids, k, sp_, sn_ in clones:
        dd, j = tree.query(sp_, k=6)
        ok = (nrm0[j] * sn_[:, None, :]).sum(-1) > 0.2
        pick = np.where(ok.any(1), j[np.arange(len(j)), ok.argmax(1)], j[:, 0])
        out[ids] = out[ids] * (1 - k[:, None]) + src[pick] * k[:, None]
    return out


def set_brush3d(cat: str, stem: str, cfg: dict, strokes: list) -> dict:
    """the strokes painted on the model (kind only + view, tone + rgb, blend, or clone + src: per point its source
    [x, y, z, its normal, the point's normal]; points [x, y, z, r] in the model's units)"""
    d = improve_dir(cfg, cat, stem)
    st = load_state(d)
    keep = []
    for s in strokes or []:
        pts = [[round(float(v), 5) for v in p[:4]] for p in (s.get("pts") or [])[:5000] if len(p) >= 4]
        if not pts:
            continue
        if s.get("kind") == "only" and s.get("view") in VCODE:
            keep.append({"kind": "only", "view": s["view"], "pts": pts})
        elif s.get("kind") == "tone" and s.get("rgb") is not None:
            keep.append({"kind": "tone", "rgb": [int(np.clip(round(float(v)), 0, 255)) for v in s["rgb"][:3]], "pts": pts})
        elif s.get("kind") == "blend":
            keep.append({"kind": "blend", "pts": pts})
        elif s.get("kind") == "clone":
            src = [[round(float(v), 5) for v in q[:9]] for q in (s.get("src") or [])[:5000] if len(q) >= 9]
            if len(src) == len(pts):
                keep.append({"kind": "clone", "pts": pts, "src": src, **({"heal": True} if s.get("heal") else {})})
    st["brush3d"] = keep
    save_state(d, st)
    return st


# ------------------------------------------------------------------ a skin painted by an AI where no picture sees
# A skin laid flat is a picture an image AI can paint: its holes (where no picture paints - behind an ear, under the
# chin) pre-filled with our tone (the skin round them spread in, «tone from here» strokes over it) and outlined in
# magenta for the AI to add skin texture to, the rest the pictures as the projection lays them. The AI's answer is taken only in the holes
# (a soft edge where the pictures see a little): the rest stays ours whatever the AI changed. Kept as <view>_ai.png
# (RGBA: its colour, how much it counts). The projection takes its fine detail (pores, colour flecks) on the tone the
# texture has round it, so a hole never shows as a patch of another shade; the editor shows it tone-matched.
SKIN_AI_PROMPT = (
    "The FIRST attached picture is the skin of a 3D game character laid out flat (an unwrapped map: {what}). Some areas "
    "are drawn with a thin bright magenta (#FF00FF) outline: inside them the skin is only a flat even colour with no "
    "detail. Inside the outlines, add the fine skin texture of the skin around them - pores, soft colour variation, "
    "small flecks - keeping their colour and brightness as they are; paint the magenta outlines themselves as skin too, "
    "so no line is left. No lighting, no shadows (a flat albedo map), no rims or bands along the edges: where an "
    "outlined area meets the old skin there must be no visible border. Match the character in the SECOND attached "
    "picture. Leave every pixel outside the outlines exactly as it is: do not move, redraw, recolour, sharpen or blur "
    "anything there; the dark background around the skin stays dark. Keep the exact picture size and layout.")
SKIN_WHAT = {"skin_head": "the face in the middle, the sides of the head and the ears to the left and right, the back of "
             "the head at both edges", "skin_ears": "four panels, each ear's back and front",
             "skin_torso": "the chest and the belly in the middle, the back at both edges",
             "skin_arms": "both arms side by side, the shoulders in the middle, the hands at the edges",
             "skin_legs": "both legs side by side, each one's front in the middle of its half, the hips at the top"}


def _skin_of(d: Path, st: dict, base: Path, view: str, M=None):
    """(params, faces or None, xyz, nrm, M) of a skin, or None"""
    if view == "skin_head":
        sp, xyz, nrm, M = skin_state(d, st, base, M)
        return sp, None, xyz, nrm, M
    if view == "skin_ears":
        return ears_state(d, st, base, M)
    if view in BODY_SKINS:
        return body_state(d, st, base, view, M)
    return None


def skin_export(cat: str, stem: str, cfg: dict, draft_dir: Path, view: str) -> dict:
    """the skin for an AI: <view>_for_ai.png (the pictures as laid, with the strokes; the holes magenta; off the skin
    dark), <view>_holes.png (white: to paint), the relief guide -> their paths"""
    a = align(cat, stem, cfg, draft_dir, view)   # (the skin, its pictures layer and layers made or taken from the cache)
    if not a.get("ok"):
        return {"ok": False}
    d = improve_dir(cfg, cat, stem)
    st = load_state(d)
    base = d / "before.glb"
    sk = _skin_of(d, st, base, view)
    sp, _, xyz, nrm, M = sk
    ok = np.isfinite(xyz[..., 0])
    pics = np.asarray(Image.open(d / f"{view}_pics.png").convert("RGBA")).astype(np.float32)
    strokes = (st.get("brush") or {}).get(view) or []
    if strokes:   # (the strokes as the projection takes them: the layers mixed again with them)
        info_p = Path(draft_dir) / f"{stem}.json"
        info = json.loads(info_p.read_text(encoding="utf-8")) if info_p.exists() else {}
        pp = pictures(st, info)
        cams, use = {}, {}
        for v, x in pp.items():
            cams[v], _, M = fitted(d, st, base, v, x["path"], M)
            use[v] = x["path"]
        mirror = (st.get("options") or {}).get("mirror", (info.get("category") or cat) == "character")
        if mirror and "left" in use and "right" not in use:
            cams["right"], _, M = fitted(d, st, base, "right", use["left"], M, flip=True); use["right"] = ("flip", use["left"])
        if mirror and "right" in use and "left" not in use:
            cams["left"], _, M = fitted(d, st, base, "left", use["right"], M, flip=True); use["left"] = ("flip", use["right"])
        M = M or load(base)
        sizes = {v: Image.open(x["path"]).size for v, x in pp.items()}
        fields, ear_fids = view_fields(d, st, base, info, cat, cfg, pp, cams, M, bool(mirror))
        vp = view_pins(st, cams, {v: x["path"] for v, x in pp.items()}, bool(mirror), sizes, fields)
        ear_pts = M["V"][np.unique(M["F"][ear_fids])] if ear_fids is not None else None
        pics = np.asarray(skin_pictures(M, xyz, nrm, sp, use, cams, vp, brush=brush_masks(strokes, sp["W"], sp["H"]),
                                        wrap=view == "skin_head", fields=fields, ear_pts=ear_pts)).astype(np.float32)
    al = pics[..., 3] / 255
    holes = ok & (al < 0.5)
    Image.fromarray(pics.clip(0, 255).astype(np.uint8), "RGBA").save(d / f"{view}_ours.png")
    # (how much the AI's paint counts: 1 in the holes, fading out where the pictures see well - a soft edge)
    take = np.clip((0.85 - al) / 0.25, 0, 1) * ok   # (the pictures' weak, darkened edge too: the tone is ours anyway)
    Image.fromarray((take * 255).astype(np.uint8)).save(d / f"{view}_take.png")
    # (the holes pre-filled with our tone: the skin round them spread in smoothly, «tone from here» strokes over it;
    # the AI only adds texture - the projection takes nothing else from it)
    from scipy.ndimage import binary_dilation, gaussian_filter
    wgt = (al * ok).astype(np.float32)
    fill = np.zeros((sp["H"], sp["W"], 3), np.float32)
    acc_w = np.zeros((sp["H"], sp["W"]), np.float32)
    for sig in (0.01 * sp["W"], 0.03 * sp["W"], 0.08 * sp["W"]):   # (near first, far where the near is empty)
        wb = gaussian_filter(wgt, sig)
        cb = np.stack([gaussian_filter(pics[..., c] * wgt, sig) for c in range(3)], -1) / np.maximum(wb, 1e-6)[..., None]
        take_ = np.clip(wb / 0.05, 0, 1) * (1 - np.clip(acc_w, 0, 1))
        fill += cb * take_[..., None]
        acc_w += take_
    fill /= np.maximum(acc_w, 1e-6)[..., None]
    trgb, tstr = tone_masks(strokes, sp["W"], sp["H"])
    tm = np.isfinite(trgb[..., 0])
    fill[tm] = fill[tm] * (1 - tstr[tm, None]) + trgb[tm] * tstr[tm, None]
    img = np.zeros((sp["H"], sp["W"], 3), np.float32)
    img[:] = (24, 24, 28)
    img[ok] = pics[ok, :3] * al[ok, None] + fill[ok] * (1 - al[ok, None])
    line = binary_dilation(holes, iterations=2) & ~holes & ok
    img[line] = (255, 0, 255)
    Image.fromarray(img.clip(0, 255).astype(np.uint8)).save(d / f"{view}_for_ai.png")
    Image.fromarray((holes * 255).astype(np.uint8)).save(d / f"{view}_holes.png")
    return {"ok": True, "image": str(d / f"{view}_for_ai.png"), "holes": str(d / f"{view}_holes.png"),
            "guide": str(d / f"{view}_guide.png"), "holes_share": round(float(holes.sum() / max(ok.sum(), 1)), 3),
            "size": [sp["W"], sp["H"]]}


def skin_ai_accept(cat: str, stem: str, cfg: dict, view: str, path) -> dict:
    """an AI's painted skin (any size: scaled to the skin's) taken in the holes only (grown 4 px, a 3 px soft edge) ->
    <view>_ai.png; path None: the painted skin dropped"""
    from scipy.ndimage import binary_dilation, gaussian_filter
    d = improve_dir(cfg, cat, stem)
    st = load_state(d)
    out = d / f"{view}_ai.png"
    if not path:
        out.unlink(missing_ok=True)
        (st.get("skin_ai") or {}).pop(view, None)
        save_state(d, st)
        return {"ok": True, "removed": True}
    holes = np.asarray(Image.open(d / f"{view}_holes.png")) > 127
    H, W = holes.shape
    im = Image.open(path).convert("RGB")
    aspect = (im.width / im.height) / (W / H)
    im = np.asarray(im.resize((W, H), Image.LANCZOS)).astype(np.float32)
    tp = d / f"{view}_take.png"
    if tp.exists():
        m = gaussian_filter(np.asarray(Image.open(tp)).astype(np.float32) / 255, 1.5)
    else:
        m = np.clip(gaussian_filter(binary_dilation(holes, iterations=4).astype(np.float32), 1.5) * 1.5, 0, 1)
    # (still magenta where the AI left a hole, or dark like the background round the skin: not taken)
    mag = (im[..., 0] > 200) & (im[..., 1] < 80) & (im[..., 2] > 200)
    mag |= im.max(-1) < 70
    m[mag] = 0
    op = d / f"{view}_ours.png"
    if op.exists():   # (an AI paints its own light: its tone pulled to ours over a ring round the holes, spread smoothly in)
        ours = np.asarray(Image.open(op).convert("RGBA")).astype(np.float32)
        ring = (ours[..., 3] > 150) & (m < 0.05) & binary_dilation(m > 0.05, iterations=40) & ~mag
        if ring.sum() > 50:
            la, lo = lab(im[ring]), lab(ours[ring][:, :3])
            diff = np.zeros((H, W, 3))
            diff[ring] = lo - la
            sig = max(12.0, 0.03 * W)
            wr = gaussian_filter(ring.astype(np.float64), sig)
            fld = np.stack([gaussian_filter(diff[..., c], sig) for c in range(3)], -1) / np.maximum(wr, 1e-4)[..., None]
            gm = (lo - la).mean(0)   # (far from any ring: the mean shift)
            far = np.clip(wr / 0.02, 0, 1)[..., None]
            fld = fld * far + gm * (1 - far)
            sel = m > 0.002
            im[sel] = rgb(lab(im[sel]) + fld[sel]).astype(np.float32)
    rgba = np.concatenate([im, (m * 255)[..., None]], -1).clip(0, 255).astype(np.uint8)
    Image.fromarray(rgba, "RGBA").save(out)
    st.setdefault("skin_ai", {})[view] = {"source": str(path), "when": time.strftime("%Y-%m-%d %H:%M"),
                                          "aspect": round(aspect, 3), "left_magenta": int((mag & holes).sum())}
    save_state(d, st)
    return {"ok": True, "aspect": round(aspect, 3), "left_magenta": int((mag & holes).sum())}


def skin_ai_codex(cat: str, stem: str, cfg: dict, draft_dir: Path, view: str, log=None, provider: str = "codex") -> dict:
    """the skin's holes painted by an AI, taken in: ChatGPT (Codex, the user's plan) or the OpenRouter key's picture
    model (its answer put back into the skin's own size, so the holes land where they are)"""
    import refgen as RF
    say = log or (lambda *_: None)
    ex = skin_export(cat, stem, cfg, draft_dir, view)
    if not ex.get("ok"):
        raise RuntimeError("no skin")
    d = improve_dir(cfg, cat, stem)
    st = load_state(d)
    info_p = Path(draft_dir) / f"{stem}.json"
    info = json.loads(info_p.read_text(encoding="utf-8")) if info_p.exists() else {}
    front = (pictures(st, info).get("front") or {}).get("path")
    t = time.time()
    say("Codex")
    out = d / f"{view}_ai_codex.png"
    prompt, srcs = SKIN_AI_PROMPT.format(what=SKIN_WHAT.get(view, "a part of the body")), [ex["image"]] + ([front] if front else [])
    if provider == "openrouter":
        size = Image.open(ex["image"]).size
        RF.openrouter_image(cfg.get("openrouter_key", ""), cfg.get("openrouter_image_model", "google/gemini-2.5-flash-image"),
                            prompt, srcs, out, aspect=RF.nearest_ratio(*size))
        RF.fit_frame(out, size)
    else:
        RF.codex_image(prompt, srcs, out, timeout=900)
    r = skin_ai_accept(cat, stem, cfg, view, out)
    r["seconds"] = round(time.time() - t, 1)
    return r


def skin_ai_of(d: Path, st: dict, base: Path, M=None):
    """the painted skins for project(): [(view, params, faces, rgba (H, W, 4))]"""
    out = []
    for view in (st.get("skin_ai") or {}):
        p = d / f"{view}_ai.png"
        if not p.exists():
            continue
        sk = _skin_of(d, st, base, view, M)
        if not sk:
            continue
        sp, faces, _, _, M = sk
        out.append((view, sp, faces, np.asarray(Image.open(p).convert("RGBA"))))
    return out or None


# ------------------------------------------------------------------ landmarks: named pins whose model end is a 3D point
# For characters: ear tips, ear holes, elbows, hands (the palm's middle), knees; L = the model's own left (+X). The model
# point lives in 3D (one for every view: an ear tip marked once lands in the front AND the side picture - the ear fitted
# in two planes); the picture point is per view. A side view takes only its own side's marks (the far ear is hidden).
MARK_PARTS = [("ear_tip", "surface"), ("ear_hole", "surface"), ("ear_base", "surface"), ("eye", "surface"),
              ("elbow", "joint"), ("hand", "joint"), ("knee", "joint")]
MARK_MID = [("nose_tip", "surface"), ("chin", "surface")]   # (one each, in the middle: named _C)
MARK_NAMES = [f"{p}_{s}" for p, _ in MARK_PARTS for s in ("L", "R")] + [f"{p}_C" for p, _ in MARK_MID]
MARK_KIND = {**{f"{p}_{s}": k for p, k in MARK_PARTS for s in ("L", "R")}, **{f"{p}_C": k for p, k in MARK_MID}}
EAR_MARKS = ("ear_tip", "ear_hole", "ear_base")


def mirror_name(n: str) -> str:
    if n.endswith("_C"):
        return n
    return n[:-1] + ("R" if n.endswith("L") else "L")


def mark_in_view(n: str, view: str) -> bool:
    """front: all; back: all but the face's (eyes, nose, chin); a side view: its own side's ears, eye and knee (a
    T-posed arm points at the camera there) and the nose and the chin; from above: none"""
    if view == "top" or is_closeup(view):
        return False
    if n.endswith("_C"):
        return view != "back"
    if view == "front":
        return True
    if view == "back":
        return not n.startswith("eye")
    return (view == "left") == n.endswith("_L") and not n.startswith(("elbow", "hand"))


def guess_marks3d(M) -> dict:
    """first guesses on a T / A-posed character facing +Z: the hand = a slice across the arm a little in from its
    farthest point, the elbow 42 % of the way from the torso's edge to that point, the knee a slice across each leg at
    27 % of the height (joints: the slice's middle, inside the limb); the ear tip = the farthest-out point above the arms
    and the neck, the ear hole = the middle of the ear's outer part (surface marks)"""
    V = M["V"]
    ymin, ymax = V[:, 1].min(), V[:, 1].max()
    h = ymax - ymin
    out = {}
    for s, sg in (("L", 1.0), ("R", -1.0)):
        side = V[sg * V[:, 0] > 0.02 * h]
        if len(side) < 50:
            continue
        tip = side[np.argmax(sg * side[:, 0])]
        arm_y = tip[1]

        def mid(sel):
            pts = side[sel]
            return (pts.min(0) + pts.max(0)) / 2 if len(pts) >= 3 else None

        hx = tip[0] - sg * 0.06 * h
        hand = mid((np.abs(side[:, 0] - hx) < 0.012 * h) & (np.abs(side[:, 1] - arm_y) < 0.12 * h))
        chest = side[(side[:, 1] < arm_y - 0.08 * h) & (side[:, 1] > arm_y - 0.16 * h) & (sg * side[:, 0] < 0.5 * sg * tip[0])]
        sh_x = chest[np.argmax(sg * chest[:, 0]), 0] if len(chest) else 0.3 * tip[0]
        ex = sh_x + 0.42 * (tip[0] - sh_x)
        elbow = mid((np.abs(side[:, 0] - ex) < 0.012 * h) & (np.abs(side[:, 1] - arm_y) < 0.14 * h))
        ky = ymin + 0.27 * h
        knee = mid((np.abs(side[:, 1] - ky) < 0.012 * h) & (sg * side[:, 0] < 0.25 * h))
        head = side[side[:, 1] > max(arm_y + 0.06 * h, ymin + 0.72 * h)]
        for n, p in (("hand", hand), ("elbow", elbow), ("knee", knee)):
            if p is not None:
                out[f"{n}_{s}"] = p
        if len(head) >= 10:
            et = head[np.argmax(sg * head[:, 0])]
            out[f"ear_tip_{s}"] = et
            ear = head[sg * head[:, 0] > 0.6 * sg * et[0]]
            eh = ear.mean(0) if len(ear) >= 10 else et
            out[f"ear_hole_{s}"] = eh
            # the ear's base: the ear hole drawn a third of the way in toward the head's middle, onto the surface
            hc = head[np.abs(head[:, 1] - eh[1]) < 0.03 * h]
            tgt = eh + (np.array([0.0, eh[1], float(np.median(hc[:, 2])) if len(hc) else eh[2]]) - eh) * 0.35
            out[f"ear_base_{s}"] = side[np.argmin(np.linalg.norm(side - tgt, axis=1))]
    # the nose's tip: the most forward point in the head's middle; the chin: the most forward point below the mouth
    mid = V[(np.abs(V[:, 0]) < 0.015 * h) & (V[:, 1] > ymin + 0.72 * h)]
    if len(mid) >= 10:
        nt = mid[np.argmax(mid[:, 2])]
        out["nose_tip_C"] = nt
        low = mid[(mid[:, 1] < nt[1] - 0.05 * h) & (mid[:, 1] > nt[1] - 0.12 * h)]
        if len(low) >= 5:
            out["chin_C"] = low[np.argmax(low[:, 2] - 0.3 * (nt[1] - low[:, 1]))]
    return {k: [round(float(x), 5) for x in v] for k, v in out.items()}


def unproject(M, view, cam, x, y, W, H, kind="surface"):
    """a picture pixel of that view back onto the model: the nearest surface under it (surface marks) or the middle
    between the nearest and the farthest (joint marks: inside the limb). None off the model."""
    d, r, u = view_axes(view)
    s, tx, ty = cam
    P2, z = project_pts(M["V"], view, cam)
    _, _, zn = raster(P2, M["F"], W, H, z=z)
    _, _, zf = raster(P2, M["F"], W, H, z=-z)
    ok = np.isfinite(zn)
    ix, iy = int(np.clip(x, 0, W - 1)), int(np.clip(y, 0, H - 1))
    if not ok[iy, ix]:   # (a click just off the edge: the nearest pixel of the model within 8 px)
        ys, xs = np.nonzero(ok[max(0, iy - 8):iy + 9, max(0, ix - 8):ix + 9])
        if not len(xs):
            return None
        k = np.argmin((xs + max(0, ix - 8) - ix) ** 2 + (ys + max(0, iy - 8) - iy) ** 2)
        ix, iy = xs[k] + max(0, ix - 8), ys[k] + max(0, iy - 8)
    near, far = zn[iy, ix], -zf[iy, ix]
    depth = near if kind == "surface" else (near + far) / 2
    return (r * ((x - tx) / s) + u * (-(y - ty) / s) + d * depth).tolist()


def mark_model_2d(m3, view, cam):
    (xy,), _ = project_pts(np.asarray([m3], float), view, cam)
    return [round(float(xy[0]), 2), round(float(xy[1]), 2)]


def view_pins(st: dict, cams: dict, pics: dict, mirror: bool, sizes: dict, fields=None) -> dict:
    """every view's pins for the projection: the free ones plus the landmarks (picture point -> the 3D point drawn
    from that view's camera); a mirrored side (no picture of its own) takes the other side's, mirrored with its picture.
    fields: the ears a view's field moves whole - their landmarks are not pins there."""
    out = {}
    m3 = st.get("marks3d") or {}

    def rigid(v, n):
        for f_ in (fields or {}).get(v) or []:
            if isinstance(f_, dict) and n.startswith(EAR_MARKS) and n[-1] in (f_.get("ears") or {}):
                return True
        return False
    for v in ORDER:
        if v in pics:
            ps = [tuple(p) for p in (st.get("pins") or {}).get(v, [])]
            for n, sp in ((st.get("marks") or {}).get(v) or {}).items():
                if rigid(v, n):
                    continue
                if n in m3 and mark_in_view(n, v) and v in cams:
                    dx, dy = mark_model_2d(m3[n], v, cams[v])
                    ps.append((sp[0], sp[1], dx, dy))
            out[v] = ps
        elif mirror and v in ("left", "right") and ({"left", "right"} - {v}) & set(pics) and v in cams:
            o = "left" if v == "right" else "right"
            Wp = sizes[o][0]
            ps = [(Wp - a, b, Wp - c, e) for a, b, c, e in (st.get("pins") or {}).get(o, [])]
            for n, sp in ((st.get("marks") or {}).get(o) or {}).items():
                mn = mirror_name(n)
                if rigid(v, mn):
                    continue
                if mn in m3 and mark_in_view(mn, v):
                    dx, dy = mark_model_2d(m3[mn], v, cams[v])
                    ps.append((Wp - sp[0], sp[1], dx, dy))
            out[v] = ps
    return out


def _marks3d(st: dict, base: Path, M=None, cat=""):
    """the landmarks' model points: guessed once, the ones added later guessed when missing (what was moved by hand
    stays); the eyes, the nose and the chin from the face model's points when the face was found"""
    if cat not in ("character", "creature"):
        return st.get("marks3d") or {}
    m3 = st.get("marks3d")
    face_m3 = (st.get("face") or {}).get("marks3d") or {}
    if m3 is None or any(n not in m3 for n in MARK_NAMES):
        g = {**guess_marks3d(M or load(base)), **face_m3}
        m3 = {**g, **(m3 or {})}
        st["marks3d"] = m3
    return m3


def guess_pic_ear(alpha, model_xy, mid_x, sg_img, H):
    """an ear tip on a front / back picture: the cut's farthest point outward in a band round the model's ear tip"""
    band = int(0.05 * H)
    y0, y1 = max(0, int(model_xy[1]) - band), min(alpha.shape[0], int(model_xy[1]) + band)
    m = alpha[y0:y1] > 0.5
    ys, xs = np.nonzero(m)
    if not len(xs):
        return None
    sel = (xs - mid_x) * sg_img > 0
    if not sel.any():
        return None
    xs, ys = xs[sel], ys[sel]
    k = np.argmax((xs - mid_x) * sg_img)
    return [float(xs[k]), float(ys[k] + y0)]


def marks_for_editor(st, view, cam, pic, W, H, mid):
    """the landmarks of a view for the editor: the model point (3D drawn from the camera), the picture point (set, or a
    first guess: the ear tips on front / back pictures from the cut's outline, the rest where the model point is)"""
    m3 = st.get("marks3d") or {}
    if not m3:
        return []
    set_ = (st.get("marks") or {}).get(view) or {}
    alpha = None
    out = []
    for n in MARK_NAMES:
        if n not in m3 or not mark_in_view(n, view):
            continue
        mxy = mark_model_2d(m3[n], view, cam)
        p, guess = set_.get(n), False
        if p is None:
            guess = True
            p = mxy
            if n.startswith("ear_tip") and view in ("front", "back") and mid is not None:
                if alpha is None:
                    alpha = pic_alpha(pic)[1]
                # (front: the model's +X shows on the image's right; back: on its left)
                sg_img = (1 if n.endswith("_L") else -1) * (1 if view == "front" else -1)
                p = guess_pic_ear(alpha, mxy, mid, sg_img, H) or mxy
        out.append({"name": n, "kind": MARK_KIND[n], "model": mxy, "pic": [round(float(p[0]), 2), round(float(p[1]), 2)],
                    "set": not guess})
    return out


def set_marks(cat: str, stem: str, cfg: dict, view: str, marks: dict) -> dict:
    """the picture points of a view's landmarks ({name: [x, y]}; the ones not given are left as first guesses)"""
    d = improve_dir(cfg, cat, stem)
    st = load_state(d)
    st.setdefault("marks", {})[view] = {n: [round(float(p[0]), 2), round(float(p[1]), 2)] for n, p in (marks or {}).items()
                                        if n in MARK_KIND}
    save_state(d, st)
    return st


def set_mark3d(cat: str, stem: str, cfg: dict, draft_dir: Path, view: str, name: str, x: float, y: float,
               mirror: bool = False) -> dict:
    """a landmark's model point moved in one view (the pixel put back onto the model); mirrored to the other side's
    mark (x -> -x) when asked. -> the view's editor data again"""
    d = improve_dir(cfg, cat, stem)
    st = load_state(d)
    info_p = Path(draft_dir) / f"{stem}.json"
    info = json.loads(info_p.read_text(encoding="utf-8")) if info_p.exists() else {}
    pics = pictures(st, info)
    base = d / "before.glb"
    cam, _, M = fitted(d, st, base, view, pics[view]["path"])
    M = M or load(base)
    W, H = Image.open(pics[view]["path"]).size
    p = unproject(M, view, cam, x, y, W, H, MARK_KIND.get(name, "surface"))
    if p is not None:
        st = load_state(d)
        m3 = st.setdefault("marks3d", {})
        m3[name] = [round(float(c), 5) for c in p]
        if mirror:
            m3[mirror_name(name)] = [round(-float(p[0]), 5), round(float(p[1]), 5), round(float(p[2]), 5)]
        save_state(d, st)
    return align(cat, stem, cfg, draft_dir, view)


def align(cat: str, stem: str, cfg: dict, draft_dir: Path, view: str) -> dict:
    """what the pins editor shows for a view: the picture, the model drawn from the fitted camera at the picture's size
    (PNG), the model's middle line in the picture (for mirrored pins: front / back), the pins so far. view "skin_head":
    the head's skin laid flat - its relief as the ground, the pictures as the projection lays them on it"""
    glb = Path(draft_dir) / f"{stem}.glb"
    info_p = Path(draft_dir) / f"{stem}.json"
    info = json.loads(info_p.read_text(encoding="utf-8")) if info_p.exists() else {}
    d = improve_dir(cfg, cat, stem)
    base = d / "before.glb"
    if not base.exists():
        shutil.copy2(glb, base)
    st = load_state(d)
    pics = pictures(st, info)
    if view in ("skin_head", "skin_ears", *BODY_SKINS):
        if not pics:
            return {"ok": False, "view": view}
        cams, M = {}, None
        for v, x in pics.items():
            cams[v], _, M = fitted(d, st, base, v, x["path"], M)
        mirror = (st.get("options") or {}).get("mirror", (info.get("category") or cat) == "character")
        use = {v: x["path"] for v, x in pics.items()}
        if mirror and "left" in use and "right" not in use:
            cams["right"], _, M = fitted(d, st, base, "right", use["left"], M, flip=True); use["right"] = ("flip", use["left"])
        if mirror and "right" in use and "left" not in use:
            cams["left"], _, M = fitted(d, st, base, "left", use["right"], M, flip=True); use["left"] = ("flip", use["right"])
        M = M or load(base)
        _marks3d(st, base, M, info.get("category") or cat)
        save_state(d, st)
        if view == "skin_head":
            sp, xyz, nrm, M = skin_state(d, st, base, M)
        elif view == "skin_ears":
            ep = ears_state(d, st, base, M)
            if not ep:
                return {"ok": False, "view": view, "error": "no ears found"}
            sp, _, xyz, nrm, M = ep
            M = M or load(base)
        else:
            bp = body_state(d, st, base, view, M)
            if not bp:
                return {"ok": False, "view": view, "error": "no body part found"}
            sp, _, xyz, nrm, M = bp
            M = M or load(base)
        st = load_state(d)
        sizes = {v: Image.open(x["path"]).size for v, x in pics.items()}
        fields, ear_fids = view_fields(d, st, base, info, cat, cfg, pics, cams, M, bool(mirror))
        vp = view_pins(st, cams, {v: x["path"] for v, x in pics.items()}, bool(mirror), sizes, fields)
        ear_pts = M["V"][np.unique(M["F"][ear_fids])] if ear_fids is not None else None
        strokes = (st.get("brush") or {}).get(view) or []
        # (the pictures without the strokes, and each one's own layer: the editor lays the strokes over them live)
        layers = {}
        skin_pictures(M, xyz, nrm, sp, use, cams, vp, wrap=view == "skin_head", fields=fields, ear_pts=ear_pts, layers=layers).save(d / f"{view}_pics.png")
        for v_, L_ in layers.items():
            Image.fromarray(L_, "RGBA").save(d / f"{view}_layer_{v_}.png")
        aip = d / f"{view}_ai.png"
        if aip.exists():   # (a skin painted by an AI: over the pictures where it counts, as the projection lays it)
            pim = np.asarray(Image.open(d / f"{view}_pics.png").convert("RGBA")).astype(np.float32)
            aim = np.asarray(Image.open(aip).convert("RGBA")).astype(np.float32)
            if aim.shape == pim.shape:
                m, pa = aim[..., 3:] / 255, pim[..., 3:] / 255   # (the AI's paint over the pictures, «over»)
                oa = m + pa * (1 - m)
                pim[..., :3] = (aim[..., :3] * m + pim[..., :3] * pa * (1 - m)) / np.maximum(oa, 1e-6)
                pim[..., 3:] = oa * 255
                Image.fromarray(pim.clip(0, 255).astype(np.uint8), "RGBA").save(d / f"{view}_pics.png")
        lines = d / f"{view}_lines.png"   # (the model's relief as height lines, made again with the skin)
        if not lines.exists() or lines.stat().st_mtime < (d / f"{view}_xyz.npy").stat().st_mtime:
            h, sc, fc = skin_height(view, xyz, sp, nrm)
            relief_lines(h, sc, float(np.ptp(M["V"][:, 1])), fc).save(lines)
        return {"ok": True, "view": view, "picture": str(d / f"{view}_pics.png"), "model": str(d / f"{view}_guide.png"),
                "lines": str(lines), "size": [sp["W"], sp["H"]], "cam": None, "iou": None, "mid_x": sp["W"] / 2,
                "pins": (st.get("pins") or {}).get(view, []), "kind": "skin", "marks": [], "brush": strokes,
                # (the model's left on the skin: the right half, but the ears' panels have the left ear on the left)
                "left_x": -1 if view == "skin_ears" else 1, "views": sorted(use, key=ORDER.index),
                "layers": {v_: str(d / f"{view}_layer_{v_}.png") for v_ in layers}, "sharp": 4.0,
                "ai": (st.get("skin_ai") or {}).get(view) if (d / f"{view}_ai.png").exists() else None,
                "prio": {"front": 1.0, "back": 0.85, "left": 0.6, "right": 0.6, "top": 0.55,
                         **{v: 1.4 for v in use if is_closeup(v)}, **{v: 1.4 for v in HEAD_VIEWS}}, "wrap": view == "skin_head",
                "ver": (d / f"{view}_pics.png").stat().st_mtime_ns // 1000000}
    if view not in pics:
        return {"ok": False, "view": view}
    pic = pics[view]["path"]
    cam, iou, M = fitted(d, st, base, view, pic)
    M = M or load(base)
    W, H = Image.open(pic).size
    png = d / f"align_{view}.png"
    lines = d / f"lines_{view}.png"
    key = (st.get("cams") or {}).get(view, {}).get("key")
    if not png.exists() or not lines.exists() or (st.get("align_keys") or {}).get(view) != key:
        shade_render(M, view, cam, W, H).save(png)
        view_lines(M, view, cam, W, H).save(lines)
        st.setdefault("align_keys", {})[view] = key
        save_state(d, st)
    mid = cam[1] if view in ("front", "back") else None
    cat_ = info.get("category") or cat
    if cat_ in ("character", "creature"):
        _marks3d(st, base, M, cat_)
        save_state(d, st)
    cams_ = {}
    for v_, x_ in pics.items():
        cams_[v_], _, M = fitted(d, st, base, v_, x_["path"], M)
    mirror = (st.get("options") or {}).get("mirror", cat_ == "character")
    fields, _ = view_fields(d, st, base, info, cat, cfg, pics, cams_, M, bool(mirror))
    face = fields.get(view)
    st = load_state(d)
    return {"ok": True, "view": view, "picture": pic, "model": str(png), "lines": str(lines), "size": [W, H], "cam": list(cam),
            "face": face_for_editor(face),
            "rigid_ears": sorted({sd for f_ in (face or []) if isinstance(f_, dict) for sd in (f_.get("ears") or {})}),
            "iou": iou, "mid_x": mid, "pins": (st.get("pins") or {}).get(view, []), "kind": pics[view]["kind"],
            "marks": marks_for_editor(st, view, cam, pic, W, H, mid)}


def status(cat: str, stem: str, cfg: dict, draft_dir: Path) -> dict:
    """the step's panel: the draft's engine / category, its pictures by view, Codex candidates, defaults or the last
    options, whether D can work, the last run"""
    info_p = Path(draft_dir) / f"{stem}.json"
    info = json.loads(info_p.read_text(encoding="utf-8")) if info_p.exists() else {}
    d = improve_root(cfg) / cat / stem
    st = load_state(d) if d.exists() else load_state(Path("."))
    pics = pictures(st, info)
    has_raw = raw_mesh_of(info) is not None
    codex = {v: ({**c, "color": c.get("color") or ("model" if Path(Path(c["path"]).with_name(Path(c["path"]).stem + "_raw.png")).exists()
                                                    else "concept")} if is_closeup(v) and c.get("path") else c)
             for v, c in (st.get("codex") or {}).items()}
    return {"engine": engine_of(info), "category": info.get("category") or cat, "pictures": pics,
            "codex": codex, "pins": {v: len(p) for v, p in (st.get("pins") or {}).items()},
            "marks": {v: len(m) for v, m in (st.get("marks") or {}).items()},
            "brush3d": len(st.get("brush3d") or []), "brush3d_head": len(head_strokes(st)),
            "rt_picture": st.get("rt_picture") if st.get("rt_picture") and Path(st["rt_picture"]).exists() else None,
            "options": st.get("options") or defaults(info, pics, has_raw), "defaults": defaults(info, pics, has_raw),
            "has_raw": has_raw, "improved": info.get("improved"), "can_undo": (d / "before.glb").exists(),
            "fingers": {**{k: v for k, v in (st.get("fingers") or {}).items() if k in ("cuts", "tubes", "gap", "sym", "round", "applied")},
                        "cut": (d / "before_uncut.glb").exists()},
            "before_time": (d / "before.glb").stat().st_mtime if (d / "before.glb").exists() else None,
            "before": str(d / "before.glb") if (d / "before.glb").exists() else None,
            "fit": {v: x.get("iou") for v, x in (st.get("cams") or {}).items()},
            "face": {"available": bool(facemark_paths(cfg)), **{k: v for k, v in (st.get("face") or {}).items() if k != "key"}}}
