"""Model defects mended in a GLB itself (numpy, no Blender: the clips, skins and pictures stay byte for byte).

fix_normals: the vertex normals that point against the skin's own faces turned back. Tripo leaves some (the nurgl:
52 faces of 45 393): lit from the wrong side they show as dark or light squares on the skin, whatever the texture.
Each vertex's normal is checked against the faces round its position (their windings, area-weighted, across the
UV seams' split vertices); where it points away from them (dot < 0) it takes theirs. Everything else is left exact.
"""
import json
import struct
from pathlib import Path

import numpy as np

_CT = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
_NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def _read(path: Path):
    raw = Path(path).read_bytes()
    magic, _ver, _total = struct.unpack_from("<III", raw, 0)
    if magic != 0x46546C67:
        raise RuntimeError(f"not a GLB: {path}")
    off, js, bin_ = 12, None, b""
    while off < len(raw):
        ln, kind = struct.unpack_from("<II", raw, off)
        chunk = raw[off + 8: off + 8 + ln]
        if kind == 0x4E4F534A:
            js = json.loads(chunk.decode("utf-8"))
        elif kind == 0x004E4942:
            bin_ = chunk
        off += 8 + ln
    return js, bytearray(bin_)


def _write(path: Path, js: dict, bin_: bytes):
    jb = json.dumps(js, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    jb += b" " * (-len(jb) % 4)
    bin_ = bytes(bin_) + b"\0" * (-len(bin_) % 4)
    body = struct.pack("<II", len(jb), 0x4E4F534A) + jb + struct.pack("<II", len(bin_), 0x004E4942) + bin_
    Path(path).write_bytes(struct.pack("<III", 0x46546C67, 2, 12 + len(body)) + body)


def _view(js, bin_, ai):
    """(array view of the accessor's data, its byte positions) - tightly packed or strided"""
    a = js["accessors"][ai]
    bv = js["bufferViews"][a["bufferView"]]
    dt = np.dtype(_CT[a["componentType"]])
    n = _NC[a["type"]]
    start = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    stride = bv.get("byteStride") or dt.itemsize * n
    idx = start + np.arange(a["count"])[:, None] * stride + np.arange(n)[None, :] * dt.itemsize
    flat = np.frombuffer(bytes(bin_), dtype=np.uint8)
    data = flat[idx[..., None] + np.arange(dt.itemsize)].copy().view(dt).reshape(a["count"], n)
    return data, idx


def fix_normals(src: Path, out: Path | None = None, mode: str = "all", angle: float = 0.0) -> int:
    """The vertex normals made again from the skin's faces: mode "all" - every vertex (smooth everywhere, across the
    UV seams' split vertices: no seam shows), "off" - only those further than `angle` degrees from the faces round
    them (90 = only the ones pointing away). Writes `out` (default: in place) only when anything changed. Returns how
    many vertices changed."""
    js, bin_ = _read(src)
    fixed = 0
    for mesh in js.get("meshes", []):
        for prim in mesh.get("primitives", []):
            at = prim.get("attributes", {})
            if prim.get("mode", 4) != 4 or "NORMAL" not in at or "POSITION" not in at or "indices" not in prim:
                continue
            if js["accessors"][at["NORMAL"]].get("componentType") != 5126 or "sparse" in js["accessors"][at["NORMAL"]]:
                continue
            pos, _ = _view(js, bin_, at["POSITION"])
            nrm, nidx = _view(js, bin_, at["NORMAL"])
            tri = _view(js, bin_, prim["indices"])[0].reshape(-1, 3).astype(np.int64)
            pos = pos.astype(np.float64)
            fn = np.cross(pos[tri[:, 1]] - pos[tri[:, 0]], pos[tri[:, 2]] - pos[tri[:, 0]])   # (area-weighted)
            # the same position = one point of the skin (a seam's split vertices together)
            size = float(np.ptp(pos, axis=0).max()) or 1.0
            keys = np.round(pos / (size * 1e-5)).astype(np.int64)
            _, grp = np.unique(keys, axis=0, return_inverse=True)
            grp = grp.reshape(-1)
            acc = np.zeros((grp.max() + 1, 3))
            for c in range(3):
                np.add.at(acc, grp[tri[:, c]], fn)
            want = acc[grp]
            ln = np.linalg.norm(want, axis=1)
            ok = ln > 1e-20
            want[ok] /= ln[ok, None]
            cosv = np.einsum("ij,ij->i", nrm.astype(np.float64), want)
            if mode == "all":   # (changed: those not already within a hair of it)
                bad = ok & (cosv < 0.99999)
            else:
                bad = ok & (cosv < np.cos(np.radians(angle or 90.0)))
            if not bad.any():
                continue
            nrm[bad] = want[bad].astype(np.float32)
            raw = nrm.astype(np.float32).view(np.uint8).reshape(len(nrm), 3, 4)
            arr = np.frombuffer(bytes(bin_), dtype=np.uint8).copy()
            arr[nidx[bad][..., None] + np.arange(4)] = raw[bad]
            bin_ = bytearray(arr.tobytes())
            fixed += int(bad.sum())
    if fixed:
        _write(out or src, js, bin_)
    return fixed


def count_bad_normals(src: Path, angle: float = 45.0) -> int:
    """How many vertices stand further than `angle` degrees from the faces round them (nothing written)."""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        return fix_normals(src, Path(d) / "x.glb", mode="off", angle=angle)


# ------------------------------------------------------------------ holes
def _relayout(js, bin_, new_data: dict) -> bytes:
    """the binary chunk laid out again view by view (4-byte aligned), some views' data replaced"""
    out = bytearray()
    for vi, bv in enumerate(js.get("bufferViews", [])):
        data = new_data.get(vi)
        if data is None:
            s = bv.get("byteOffset", 0)
            data = bytes(bin_[s: s + bv["byteLength"]])
        while len(out) % 4:
            out.append(0)
        bv["byteOffset"] = len(out)
        bv["byteLength"] = len(data)
        bv["buffer"] = 0
        out += data
    while len(out) % 4:
        out.append(0)
    js["buffers"] = [{"byteLength": len(out)}]
    return bytes(out)


def _ear_clip(P2):
    """triangles (index triples into P2, in its order's orientation) of a simple polygon; a fan if clipping stalls"""
    n = len(P2)
    idx = list(range(n))
    area = sum(P2[i][0] * P2[(i + 1) % n][1] - P2[(i + 1) % n][0] * P2[i][1] for i in range(n))
    sgn = 1.0 if area >= 0 else -1.0
    tris = []

    def inside(p, a, b, c):
        d = lambda u, v, w: (u[0] - w[0]) * (v[1] - w[1]) - (v[0] - w[0]) * (u[1] - w[1])  # noqa: E731
        s1, s2, s3 = d(p, a, b), d(p, b, c), d(p, c, a)
        return not (((s1 < 0) or (s2 < 0) or (s3 < 0)) and ((s1 > 0) or (s2 > 0) or (s3 > 0)))
    guard = 0
    while len(idx) > 3 and guard < 4 * n:
        guard += 1
        for k in range(len(idx)):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            a, b, c = P2[i0], P2[i1], P2[i2]
            cr = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if cr * sgn <= 1e-15:
                continue
            if any(inside(P2[j], a, b, c) for j in idx if j not in (i0, i1, i2)):
                continue
            tris.append((i0, i1, i2))
            idx.pop(k)
            break
        else:
            break
    if len(idx) == 3:
        tris.append(tuple(idx))
    elif len(idx) > 3:   # (a fan for what is left)
        tris += [(idx[0], idx[k], idx[k + 1]) for k in range(1, len(idx) - 1)]
    return tris


def fix_winding(src: Path, out: Path | None = None, faces: list | None = None) -> int:
    """The faces turned inside out put back. Tripo's crumpled spots in hair have patches wound the other way: seen
    from outside a game does not draw them, and the floor shows through a whole surface (a goblin child: 183 such
    faces in the hair - «просвечивает пол», after every hole was closed). Over each piece the faces are oriented
    alike across every edge two of them share (a breadth-first walk), the piece's outside chosen by its volume, and
    every face against it turned over (two indices swapped; normals as they were: fix_normals after). Writes only
    when anything was turned. Returns the faces turned; faces (a list): each primitive's turned face indices appended,
    in the file's order (their colour is Tripo's patchwork: model_improve.recolor_faces paints them over)."""
    from collections import defaultdict, deque
    js, bin_ = _read(src)
    new_views, turned = {}, 0
    for mesh in js.get("meshes", []):
        for prim in mesh.get("primitives", []):
            at = prim.get("attributes", {})
            if prim.get("mode", 4) != 4 or "POSITION" not in at or "indices" not in prim:
                continue
            acc = js["accessors"][prim["indices"]]
            pos = _view(js, bin_, at["POSITION"])[0].astype(np.float64)
            tri = _view(js, bin_, prim["indices"])[0].reshape(-1, 3).astype(np.int64)
            size = float(np.ptp(pos, axis=0).max()) or 1.0
            _, grp = np.unique(np.round(pos / (size * 1e-5)).astype(np.int64), axis=0, return_inverse=True)
            G = grp.reshape(-1)[tri]
            ef = defaultdict(list)
            for fi, (a, b, c) in enumerate(G):
                for u, v in ((a, b), (b, c), (c, a)):
                    ef[(min(u, v), max(u, v))].append((fi, u < v))
            state = np.full(len(tri), -1)
            P = pos[tri]
            vol6 = np.einsum("ij,ij->i", P[:, 0], np.cross(P[:, 1], P[:, 2]))
            flip = np.zeros(len(tri), bool)
            for s in range(len(tri)):
                if state[s] >= 0:
                    continue
                state[s] = 0; q = deque([s]); comp = [s]
                while q:
                    f = q.popleft()
                    a, b, c = G[f]
                    for u, v in ((a, b), (b, c), (c, a)):
                        l = ef[(min(u, v), max(u, v))]
                        if len(l) != 2:   # (an edge of the boundary, or one of three or more faces: no guide)
                            continue
                        (f1, d1), (f2, d2) = l
                        g, dg, df = (f2, d2, d1) if f1 == f else (f1, d1, d2)
                        if state[g] < 0:
                            state[g] = state[f] if dg != df else 1 - state[f]
                            q.append(g); comp.append(g)
                comp = np.array(comp)
                if len(comp) < 4:
                    continue
                # its outside: a closed piece by its volume (the state whose volume is positive); an open one (a cap,
                # a scrap: no volume to go by) as most of its faces are
                gc = G[comp]
                closed = all(len(ef[(min(u, v), max(u, v))]) >= 2 for a, b, c in gc for u, v in ((a, b), (b, c), (c, a)))
                if closed:
                    sgn = np.where(state[comp] == 1, -1.0, 1.0)
                    outward = 0 if float((vol6[comp] * sgn).sum()) >= 0 else 1
                else:
                    outward = 0 if (state[comp] == 0).sum() >= len(comp) / 2 else 1
                flip[comp[state[comp] != outward]] = True
            n = int(flip.sum())
            if faces is not None:
                faces.append(np.nonzero(flip)[0])
            if not n:
                continue
            tri2 = tri.copy()
            tri2[flip] = tri2[flip][:, [0, 2, 1]]
            dt = np.dtype(_CT[acc["componentType"]])
            new_views[acc["bufferView"]] = tri2.astype(dt).tobytes()
            acc.pop("byteOffset", None)
            turned += n
    if turned:
        _write(out or src, js, _relayout(js, bin_, new_views))
    return turned


def _boundary_loops(badj, xyz):
    """the boundary's edges (badj: point -> its boundary neighbours) as simple loops. A hole whose edge touches itself
    at a point (a figure eight: the point has four boundary edges) is two loops; a slit whose two ends did not meet
    (they are a little apart, not welded) is closed between them when they are within three of its edge lengths.
    Anything else that does not make a loop (a branching edge) is left."""
    from collections import defaultdict
    adj = defaultdict(list)
    for u, l in badj.items():
        for v in l:
            if u < v:
                adj[u].append(v); adj[v].append(u)
    seen, comps = set(), []
    for s in adj:
        if s in seen:
            continue
        st, c = [s], []
        seen.add(s)
        while st:
            x = st.pop(); c.append(x)
            for y in adj[x]:
                if y not in seen:
                    seen.add(y); st.append(y)
        comps.append(c)
    out = []
    for c in comps:
        ends = [v for v in c if len(adj[v]) == 1]
        if len(ends) == 2 and all(len(adj[v]) in (1, 2) for v in c):
            el = [float(np.linalg.norm(xyz[v] - xyz[w])) for v in c for w in adj[v] if v < w]
            if float(np.linalg.norm(xyz[ends[0]] - xyz[ends[1]])) <= 3 * float(np.median(el)):
                adj[ends[0]].append(ends[1]); adj[ends[1]].append(ends[0])
        if any(len(adj[v]) % 2 for v in c):
            continue
        # every point even: walk the unused edges; when the walk comes back to a point it passed, that stretch is a loop
        free = {v: list(adj[v]) for v in c}
        for s in c:
            while free[s]:
                path, at = [s], {s: 0}
                x = s
                while free[x]:
                    y = free[x].pop(); free[y].remove(x)
                    if y in at:
                        i = at[y]
                        out.append(path[i:])
                        for v in path[i + 1:]:
                            at.pop(v, None)
                        path = path[:i + 1]
                    else:
                        at[y] = len(path); path.append(y)
                    x = y
    return out


def fill_holes(src: Path, out: Path | None = None, max_edges: int = 40, max_extent: float = 0.03,
               flakes: dict | None = None) -> tuple[int, int]:
    """Small holes in the skin closed (Tripo leaves some: you see through them, dark or light squares). Each hole -
    a loop of boundary edges (by position: a seam's split vertices are one point) at most `max_edges` long and
    `max_extent` of the model's size across - is closed by triangles over its own edge's vertices: their UVs (the
    texture's colour round the hole), skin weights and normals come with them, nothing new is added; each patch faces
    as the faces round it. Holes next to a creature's eyes (their openings, cut on purpose) are left, and so is the
    edge of a small loose piece (a flake of hair beside the head: its own edge, not a hole). Writes only when anything
    was closed. Returns (holes closed, triangles added).

    flakes (a dict, filled with {pieces, faces}): the small loose scraps lying on the skin taken out too - an open
    piece (it has an edge), smaller than the small-piece limit, every point of it within 1 % of the model's size of the
    main surface, half of them within 0.5 %. Tripo leaves dozens on hair (a goblin child: 68 of 20-140 faces, 1-3 mm
    over the hair, a third of them turned inside out): dark and light slivers, the inside seen through them from
    below. The surface under them is whole; a hole under one is closed by the loops above."""
    from collections import defaultdict
    flake_pieces, flake_faces = [0], [0]
    js, bin_ = _read(src)
    # the eyes' openings: near an eye's or a socket's mesh
    eye_pts = []
    for node in js.get("nodes", []):
        if str(node.get("name", "")).startswith(("Eye_", "EyeSocket_", "EyeLid_")) and "mesh" in node:
            for prim in js["meshes"][node["mesh"]].get("primitives", []):
                eye_pts.append(_view(js, bin_, prim["attributes"]["POSITION"])[0].astype(np.float64))
    eye_pts = np.concatenate(eye_pts) if eye_pts else np.zeros((0, 3))
    new_views, holes, added = {}, 0, 0
    for mesh in js.get("meshes", []):
        for prim in mesh.get("primitives", []):
            at = prim.get("attributes", {})
            if prim.get("mode", 4) != 4 or "POSITION" not in at or "indices" not in prim:
                continue
            acc = js["accessors"][prim["indices"]]
            pos = _view(js, bin_, at["POSITION"])[0].astype(np.float64)
            tri = _view(js, bin_, prim["indices"])[0].reshape(-1, 3).astype(np.int64)
            size = float(np.ptp(pos, axis=0).max()) or 1.0
            keys = np.round(pos / (size * 1e-5)).astype(np.int64)
            _, grp = np.unique(keys, axis=0, return_inverse=True)
            grp = grp.reshape(-1)
            G = grp[tri]
            # a point on a seam of the unwrap is several vertices (one per island): the patch takes, at each point,
            # the copy nearest in the texture to where the hole starts - one patch, one place of the texture (by its
            # first copies a patch across a seam took colours from all over the atlas: light slivers in dark hair)
            uv = _view(js, bin_, at["TEXCOORD_0"])[0].astype(np.float64) if "TEXCOORD_0" in at else None
            copies = defaultdict(list)
            if uv is not None:
                for vi, g in enumerate(grp):
                    copies[g].append(vi)
            cnt = defaultdict(int)
            for a, b, c in G:
                for u, v in ((a, b), (b, c), (c, a)):
                    cnt[(min(u, v), max(u, v))] += 1
            # the pieces the faces make (joined by shared points): a loop round a small loose piece - a flake of hair
            # Tripo left beside the head - is that piece's own edge, not a hole (closed, it got a cap: the flake's
            # back, seen from outside)
            par = np.arange(int(grp.max()) + 1)

            def root(x):
                while par[x] != x:
                    par[x] = par[par[x]]; x = par[x]
                return x
            for a, b, c in G:
                ra, rb, rc = root(a), root(b), root(c)
                par[rb] = ra; par[root(rc)] = ra
            comp = np.array([root(x) for x in range(len(par))])
            piece = np.bincount(comp[G[:, 0]], minlength=len(par))   # faces per piece (by its root)
            small_piece = max(200, int(.02 * len(tri)))
            fn = np.cross(pos[tri[:, 1]] - pos[tri[:, 0]], pos[tri[:, 2]] - pos[tri[:, 0]])
            # the boundary's edges, undirected: walked by the faces' own direction a loop broke wherever a face round
            # it was wound the other way (Tripo's crumpled spots) - three holes at the back of a goblin's head were
            # left open, «Заделать дыры» said nothing. A point where more than two boundary edges meet ends the walk.
            badj, rep, owner = defaultdict(list), {}, {}
            for fi, (t, (a, b, c)) in enumerate(zip(tri, G)):
                for (u, v), (iu, iv) in (((a, b), (t[0], t[1])), ((b, c), (t[1], t[2])), ((c, a), (t[2], t[0]))):
                    if cnt[(min(u, v), max(u, v))] == 1:
                        badj[u].append(v); badj[v].append(u)
                        rep.setdefault(u, iu); rep.setdefault(v, iv); owner[v] = fi; owner.setdefault(u, fi)
            newtri = []
            for loop in _boundary_loops(badj, {g: pos[rep[g]] for g in badj}):
                if len(loop) < 3 or len(loop) > max_edges:
                    continue
                if piece[comp[loop[0]]] < small_piece:   # (a loose piece's edge)
                    continue
                P = np.array([pos[rep[g]] for g in loop])
                if float(np.ptp(P, axis=0).max()) > max_extent * size:
                    continue
                if len(eye_pts):
                    c0 = P.mean(axis=0)
                    if np.min(np.linalg.norm(eye_pts - c0, axis=1)) < 3 * float(np.ptp(P, axis=0).max()) + 1e-9:
                        continue
                # the loop's plane (its main directions), clipped there
                c0 = P.mean(axis=0)
                _, _, vt = np.linalg.svd(P - c0)
                P2 = (P - c0) @ vt[:2].T
                pick = rep
                if uv is not None:
                    u0 = uv[rep[loop[0]]]
                    pick = {g: min(copies[g], key=lambda vi: float(((uv[vi] - u0) ** 2).sum())) for g in loop}
                patch = [(pick[loop[i]], pick[loop[j]], pick[loop[k]]) for i, j, k in _ear_clip(P2.tolist())]
                # facing as the faces round it (a crumpled edge can turn the walk's patch over: seen from outside
                # it was the inside, the hole still open in Godot)
                pt = np.array(patch, dtype=np.int64)
                pn = np.cross(pos[pt[:, 1]] - pos[pt[:, 0]], pos[pt[:, 2]] - pos[pt[:, 0]]).sum(axis=0)
                if float(pn @ fn[[owner[g] for g in loop]].sum(axis=0)) < 0:
                    patch = [(a, c, b) for a, b, c in patch]
                newtri += patch
                holes += 1
            keep = np.ones(len(tri), bool)
            if flakes is not None:   # (loose scraps lying on the skin: see the docstring)
                from scipy.spatial import cKDTree
                fcomp = comp[G[:, 0]]
                mainc = int(np.bincount(fcomp).argmax())
                mv = np.unique(G[fcomp == mainc])
                gp = np.zeros((len(par), 3)); gp[grp] = pos
                tree = cKDTree(gp[mv])
                open_ = {comp[g] for g in badj}
                for r in set(fcomp.tolist()) - {mainc}:
                    if piece[r] >= small_piece or r not in open_:
                        continue
                    f_ = np.nonzero(fcomp == r)[0]
                    dd = tree.query(gp[np.unique(G[f_])])[0]
                    if float(np.median(dd)) <= .005 * size and float(dd.max()) <= .01 * size:
                        keep[f_] = False
                dropped = int((~keep).sum())
                if dropped:
                    flake_faces[0] += dropped
                    flake_pieces[0] += len(set(fcomp[~keep].tolist()))
            if not newtri and keep.all():
                continue
            # the patch's winding: as the faces round it (each patch edge v->u against the face's u->v)
            allt = np.concatenate([tri[keep], np.array(newtri, dtype=np.int64).reshape(-1, 3)])
            dt = np.dtype(_CT[acc["componentType"]])
            if allt.max() >= np.iinfo(dt).max:
                continue
            new_views[acc["bufferView"]] = allt.astype(dt).tobytes()
            acc["count"] = int(allt.size)
            acc.pop("byteOffset", None)
            added += len(newtri)
    if flakes is not None:
        flakes.update(pieces=flake_pieces[0], faces=flake_faces[0])
    if added or flake_faces[0]:
        # (an index view shared with something else would be cut wrong: each primitive's own, as exporters make them)
        _write(out or src, js, _relayout(js, bin_, new_views))
    return holes, added
