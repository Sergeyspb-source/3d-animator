"""A piece's own small textures in place of the whole atlas it was cut out of (no Blender: the GLB is edited as it is).

A generated model (Tripo, Hunyuan3D, TRELLIS.2) is painted on one atlas for all of it; every piece cut out of it (the
knife, a Tripo segment) carried the full 2048 maps though a bracer used 1.2 % of them: 17 pieces of one knight, 17 copies
of the same three pictures in the game's video memory (88 MB of files for the set).

    python glb_own_atlas.py piece.glb [out.glb]      own_atlas(glb, out=None) -> report

1) the piece's UV islands (triangles joined by the vertices they share: a glTF vertex has one UV, so an island is
   exactly what shares its paint); each island's box on the atlas, a pixel round it and a 2 px frame of the atlas's own
   pixels (mipmaps read past an island's edge), is copied pixel for pixel into a new square, the boxes shelved by
   height; the square is the smallest multiple of 64 that holds them. Nothing is scaled, turned or resampled: the paint,
   the normal map's directions and the sharpness stay. (Cutting the atlas in cells and keeping the cells under the
   piece did not work: a generated atlas is thousands of small islands, a cuirass's mixed with everything else's, and
   its cells covered half the atlas; packing the islands with Blender's pack_islands and a margin each shrank them all),
2) each vertex's UV moved by its island's offset (written over the old ones in the binary, the same size), the pictures
   re-encoded (JPEG when opaque) and the binary chunk laid out again.
Primitives sharing a material's pictures are done together; UVs off the 0..1 square (a repeating texture) or pictures of
different sizes in one material: left as they are."""
import io
import json
import struct
import sys
from pathlib import Path

import numpy as np
from PIL import Image

BORDER, STEP = 2, 64
COMP = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def _read(glb):
    raw = Path(glb).read_bytes()
    magic, ver, _ = struct.unpack_from("<III", raw, 0)
    jl = struct.unpack_from("<I", raw, 12)[0]
    J = json.loads(raw[20:20 + jl].decode("utf-8"))
    o = 20 + jl
    bl = struct.unpack_from("<I", raw, o)[0]
    return magic, ver, J, bytearray(raw[o + 8:o + 8 + bl]), len(raw)


def _acc(J, BIN, i):
    """(array, (offset, stride, itemsize)) of accessor i - the place in BIN to write it back"""
    a = J["accessors"][i]
    v = J["bufferViews"][a["bufferView"]]
    dt = np.dtype(COMP[a["componentType"]])
    n = NCOMP[a["type"]]
    off = v.get("byteOffset", 0) + a.get("byteOffset", 0)
    stride = v.get("byteStride") or dt.itemsize * n
    arr = np.ndarray((a["count"], n), dtype=dt, buffer=BIN, offset=off, strides=(stride, dt.itemsize)).copy()
    return arr, (off, stride, dt.itemsize)


def _write_uv(BIN, place, uv):
    off, stride, isz = place
    view = np.ndarray(uv.shape, dtype=np.float32, buffer=BIN, offset=off, strides=(stride, isz))
    view[:] = uv.astype(np.float32)


def _shelf(rects, N):
    """places (x, y) for rects [(w, h)] on shelves in an N square, or None"""
    order = sorted(range(len(rects)), key=lambda i: -rects[i][1])
    pos = [None] * len(rects)
    x = y = shelf = 0
    for i in order:
        w, h = rects[i]
        if w > N:
            return None
        if x + w > N:
            x, y, shelf = 0, y + shelf, 0
        if y + h > N:
            return None
        pos[i] = (x, y)
        x += w
        shelf = max(shelf, h)
    return pos


def own_atlas(glb, out=None, border=BORDER, step=STEP, quality=90) -> dict:
    magic, ver, J, BIN, size_in = _read(glb)
    rep = {"bytes_in": size_in, "groups": []}
    tex_src = lambda t: J["textures"][t["index"]]["source"]   # noqa: E731
    groups = {}
    for mesh in J.get("meshes", []):
        for prim in mesh["primitives"]:
            if "material" not in prim or "TEXCOORD_0" not in prim["attributes"] or "indices" not in prim:
                continue
            m = J["materials"][prim["material"]]
            refs = [m.get("pbrMetallicRoughness", {}).get(k) for k in ("baseColorTexture", "metallicRoughnessTexture")]
            refs += [m.get(k) for k in ("normalTexture", "occlusionTexture", "emissiveTexture")]
            refs = [r for r in refs if r]
            if not refs or any(r.get("texCoord", 0) != 0 or "extensions" in r for r in refs):
                continue
            groups.setdefault(tuple(sorted({tex_src(r) for r in refs})), []).append(prim)
    views = [bytes(BIN[v.get("byteOffset", 0):v.get("byteOffset", 0) + v["byteLength"]]) for v in J.get("bufferViews", [])]
    done_uv = set()
    new_imgs = {}
    for imgs, prims in groups.items():
        pics = {i: Image.open(io.BytesIO(views[J["images"][i]["bufferView"]])) for i in imgs if "bufferView" in J["images"][i]}
        if len(pics) != len(imgs) or len({p.size for p in pics.values()}) != 1:
            rep["groups"].append({"images": list(imgs), "skipped": "pictures of different sizes or outside"})
            continue
        W, H = next(iter(pics.values())).size
        data = []
        if any(J["accessors"][p_["attributes"]["TEXCOORD_0"]]["componentType"] != 5126 for p_ in prims):
            rep["groups"].append({"images": list(imgs), "skipped": "UV not float"})
            continue
        for prim in prims:
            ia = prim["attributes"]["TEXCOORD_0"]
            uv, place = _acc(J, BIN, ia)
            idx = _acc(J, BIN, prim["indices"])[0].reshape(-1, 3).astype(np.int64)
            data.append((ia, uv, place, idx))
        allv = np.concatenate([d[1] for d in data])
        if allv.min() < -1e-3 or allv.max() > 1 + 1e-3 or any(d[0] in done_uv for d in data):
            rep["groups"].append({"images": list(imgs), "skipped": "UV off the square or shared"})
            continue
        parts, vpart = [], []   # boxes on the atlas (x0, y0, x1, y1); per primitive: each vertex's island
        for _ia, uv, _pl, idx in data:
            par = np.arange(len(uv))

            def find(x):
                while par[x] != x:
                    par[x] = par[par[x]]
                    x = par[x]
                return x
            for a_, b_, c_ in idx:
                ra = find(a_)
                par[find(b_)] = ra
                par[find(c_)] = ra
            roots = np.array([find(v) for v in range(len(uv))])
            used = np.unique(roots[idx.ravel()])
            k = np.full(len(uv), -1)
            P = uv * [W, H]   # (pixels; glTF's v from the top, as the picture's rows)
            order = np.argsort(roots, kind="stable")
            bounds = np.searchsorted(roots[order], used)
            ends = np.append(bounds[1:], len(order))
            for r, s, e in zip(used, bounds, ends):
                vs = order[s:e]
                q = P[vs]
                x0, y0 = max(0, int(np.floor(q[:, 0].min())) - 1), max(0, int(np.floor(q[:, 1].min())) - 1)
                x1, y1 = min(W, int(np.ceil(q[:, 0].max())) + 1), min(H, int(np.ceil(q[:, 1].max())) + 1)
                k[vs] = len(parts)
                parts.append((x0, y0, max(x1, x0 + 1), max(y1, y0 + 1)))
            vpart.append(k)
        rects = [(x1 - x0 + 2 * border, y1 - y0 + 2 * border) for x0, y0, x1, y1 in parts]
        need = sum(w * h for w, h in rects)
        N = max(step, int(-(-np.sqrt(need) // step) * step))
        pos = None
        while N < max(W, H):
            pos = _shelf(rects, N)
            if pos:
                break
            N += step
        if not pos:
            rep["groups"].append({"images": list(imgs), "skipped": "no smaller square holds the islands", "islands": len(parts)})
            continue
        # the pictures: each part with its frame copied over
        for i, pic in pics.items():
            mode = pic.mode if pic.mode in ("RGB", "RGBA", "L", "LA") else "RGB"
            src = pic.convert(mode)
            dst = Image.new(mode, (N, N))
            for (x0, y0, x1, y1), (px, py) in zip(parts, pos):
                bx0, by0, bx1, by1 = max(0, x0 - border), max(0, y0 - border), min(W, x1 + border), min(H, y1 + border)
                dst.paste(src.crop((bx0, by0, bx1, by1)), (px + border - (x0 - bx0), py + border - (y0 - by0)))
            new_imgs[i] = dst
        # the UVs: each vertex by its island's offset
        off = np.array([(px + border - x0, py + border - y0) for (x0, y0, _x1, _y1), (px, py) in zip(parts, pos)], float)
        for (ia, uv, place, idx), k in zip(data, vpart):
            P = uv * [W, H]
            nuv = np.where((k >= 0)[:, None], (P + off[np.maximum(k, 0)]) / N, uv)   # (a vertex no triangle uses: left)
            _write_uv(BIN, place, nuv)
            a = J["accessors"][ia]
            if "min" in a or "max" in a:
                a["min"], a["max"] = nuv.min(0).tolist(), nuv.max(0).tolist()
            done_uv.add(ia)
        rep["groups"].append({"images": list(imgs), "from": [W, H], "to": N, "islands": len(parts)})
    if not new_imgs:
        rep["bytes_out"] = size_in
        return rep
    # the binary laid out again: the UVs written in place, the pictures re-encoded
    views = [bytes(BIN[v.get("byteOffset", 0):v.get("byteOffset", 0) + v["byteLength"]]) for v in J.get("bufferViews", [])]
    for i, im in new_imgs.items():
        img = J["images"][i]
        buf = io.BytesIO()
        opaque = im.mode in ("RGB", "L") or im.getchannel("A").getextrema()[0] >= 250
        if opaque:
            im.convert("RGB").save(buf, "JPEG", quality=quality)
            img["mimeType"] = "image/jpeg"
        else:
            im.save(buf, "PNG", optimize=True)
            img["mimeType"] = "image/png"
        views[img["bufferView"]] = buf.getvalue()
    outb = bytearray()
    for v, data in zip(J["bufferViews"], views):
        outb += b"\0" * ((-len(outb)) % 4)
        v["byteOffset"] = len(outb)
        v["byteLength"] = len(data)
        outb += data
    outb += b"\0" * ((-len(outb)) % 4)
    J["buffers"][0]["byteLength"] = len(outb)
    js = json.dumps(J, separators=(",", ":")).encode("utf-8")
    js += b" " * ((-len(js)) % 4)
    blob = (struct.pack("<III", magic, ver, 12 + 8 + len(js) + 8 + len(outb)) + struct.pack("<II", len(js), 0x4E4F534A) + js
            + struct.pack("<II", len(outb), 0x004E4942) + bytes(outb))
    Path(out or glb).write_bytes(blob)
    rep["bytes_out"] = len(blob)
    return rep


if __name__ == "__main__":
    print(json.dumps(own_atlas(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)))
