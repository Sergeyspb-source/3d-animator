"""Runs INSIDE Blender (background): an exploded kit put back together and onto a rigged body, as a puzzle. Tripo's
Smart Segment can hand the parts laid out in a grid (each part only moved apart, the sheet scaled to 1 unit, facing -X):
there is no dressed model to carry them from.

    blender -b -P blender_kit_assemble.py -- body.glb parts.glb out_dir [root=Breastplate] [turn=90]

1) every pair of parts: the move that lands most of B's open-edge vertices exactly on A's (votes on a 0.2 mm grid: the
   parts were cut out of one mesh, the two sides of a cut share their vertices; no names needed),
2) the strongest votes make a tree from the root part (the one with the most votes if not given); every part's place
   follows from it; a part with no seam to any other is left out (place.json «not_placed»),
3) the whole kit turned 90 deg about the vertical (the sheet faces -X) and fitted onto the body with one scale, one turn
   and one move (trimmed ICP: the body's points find their nearest point on the kit; the farther half of the pairs is
   armour round the bones and is dropped),
4) per part: how far its region of the body's bones still is from it (a check), out: assembled.glb + place.json."""
import json
import math
import sys
from collections import deque
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

a = sys.argv[sys.argv.index("--") + 1:]
BODY, PARTS, OUT = a[0], a[1], Path(a[2])
OPT = dict(x.split("=", 1) for x in a[3:] if "=" in x)
OUT.mkdir(parents=True, exist_ok=True)
rep = {}

GRID = 2e-4

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=PARTS)
parts = {}
for o in [o for o in bpy.data.objects if o.type == "MESH"]:
    o.data.transform(o.matrix_world)
    o.parent = None
    o.matrix_world.identity()
    nm = o.name.split(".")[0]
    o.name = nm
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-6)
    edge = np.array([v.co[:] for v in bm.verts if any(len(e.link_faces) == 1 for e in v.link_edges)])
    bm.free()
    parts[nm] = (o, edge)


def vote(A, Bn):
    ea, eb = parts[A][1], parts[Bn][1]
    if not len(ea) or not len(eb):
        return None
    sa, sb = ea[:: max(1, len(ea) // 700)], eb[:: max(1, len(eb) // 700)]
    d = np.round((sa[:, None, :] - sb[None, :, :]).reshape(-1, 3) / GRID).astype(np.int64)
    u, c = np.unique(d, axis=0, return_counts=True)
    k = int(c.argmax())
    return u[k] * GRID, int(c[k]), int(min(len(sa), len(sb)))


edges = []
names = sorted(parts)
pairs = [(A, Bn) for ia, A in enumerate(names) for Bn in names[ia + 1:]]
for A, Bn in pairs:
    r = vote(A, Bn)
    if r is None:
        continue
    mv, n, of = r
    if n >= max(20, .03 * of):   # (a seam: 20 points or 3 % of the cut's land exactly; parts that never touched: 3-6)
        rep[f"{A}+{Bn}"] = {"votes": n, "of": of}
        edges.append((n, A, Bn, mv))   # B's place = A's place + mv
# a tree of the strongest votes from the root
score = {}
for n, A, Bn, mv in edges:
    score[A] = score.get(A, 0) + n
    score[Bn] = score.get(Bn, 0) + n
ROOT_PART = OPT.get("root") if OPT.get("root") in parts else max(score, key=score.get)
rep["root"] = ROOT_PART
place = {ROOT_PART: np.zeros(3)}
adj = {}
for n, A, Bn, mv in edges:
    adj.setdefault(A, []).append((n, Bn, mv))
    adj.setdefault(Bn, []).append((n, A, -mv))
import heapq
heap = [(-n, ROOT_PART, Bn, mv) for n, Bn, mv in adj.get(ROOT_PART, [])]
heapq.heapify(heap)
while heap:
    nn, frm, to, mv = heapq.heappop(heap)
    if to in place:
        continue
    place[to] = place[frm] + mv
    rep.setdefault("tree", []).append([frm, to, -nn])
    for n, nxt, mv2 in adj.get(to, []):
        if nxt not in place:
            heapq.heappush(heap, (-n, to, nxt, mv2))
rep["placed"] = sorted(place)
rep["not_placed"] = sorted(set(parts) - set(place))
for nm, (o, _e) in parts.items():
    if nm in place:
        o.data.transform(Matrix.Translation(Vector(place[nm])))
        o.data.update()

# the kit onto the body: turn, then one similarity by trimmed ICP
ROT = Matrix.Rotation(math.radians(float(OPT.get("turn", 90))), 4, "Z")   # (the sheet faces -X: glTF about Y = Blender about Z)
for nm, (o, _e) in parts.items():
    o.data.transform(ROT)
    o.data.update()
before = set(bpy.data.objects)
bpy.ops.import_scene.gltf(filepath=BODY)
arm = next(o for o in bpy.data.objects if o.type == "ARMATURE" and o not in before)
arm.data.pose_position = "REST"
bpy.context.view_layer.update()
B = next(o for o in bpy.data.objects if o.type == "MESH" and o.vertex_groups and o not in before)
bw = np.array([(B.matrix_world @ v.co)[:] for v in B.data.vertices])
H = bw[:, 2].max() - bw[:, 2].min()
kit = [parts[n][0] for n in place]
KV = np.concatenate([np.array([v.co[:] for v in o.data.vertices]) for o in kit])
kit_bvh = BVHTree.FromPolygons([Vector(v) for o in kit for v in [vv.co for vv in o.data.vertices]],
                               [tuple(i + off for i in p.vertices) for o, off in zip(kit, np.cumsum([0] + [len(o.data.vertices) for o in kit])[:-1])
                                for p in o.data.polygons])


def umeyama(P, Q, scale=True):
    mp, mq = P.mean(0), Q.mean(0)
    X, Y = P - mp, Q - mq
    U, D, Vt = np.linalg.svd(Y.T @ X / len(P))
    S = np.eye(3)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        S[2, 2] = -1
    Rm = U @ S @ Vt
    s = (D * np.diag(S)).sum() / ((X ** 2).sum() / len(P)) if scale else 1.0
    return Rm, s, mq - s * Rm @ mp


s = (bw[:, 2].max() - bw[:, 2].min()) / (KV[:, 2].max() - KV[:, 2].min())   # by the heights at first
Rm = np.eye(3)
t = np.array([bw[:, 0].mean() - s * KV[:, 0].mean(), bw[:, 1].mean() - s * KV[:, 1].mean(), bw[:, 2].min() - s * KV[:, 2].min()])
sub = bw[:: max(1, len(bw) // 6000)]
for k in range(60):
    local = (sub - t) @ np.linalg.inv(s * Rm).T
    near = np.array([(kit_bvh.find_nearest(Vector(p))[0] or Vector(p))[:] for p in local])
    world = (s * (Rm @ near.T)).T + t
    d = np.linalg.norm(world - sub, axis=1)
    m = d <= np.quantile(d, .6)
    Rm, s, t = umeyama(near[m], sub[m])
    res = float(np.median(d[m]))
ang = math.degrees(math.acos(max(-1, min(1, (np.trace(Rm) - 1) / 2))))
rep["fit"] = {"scale": round(float(s), 4), "turn": round(ang, 2), "move": [round(float(x), 4) for x in t], "res_share": round(res / H, 5)}
M = Matrix([[*(s * Rm[i]), t[i]] for i in range(3)] + [[0, 0, 0, 1]])
for o in kit:
    o.data.transform(M)
    o.data.update()
for nm in rep["not_placed"]:
    o = parts[nm][0]
    bpy.data.objects.remove(o, do_unlink=True)
(OUT / "place.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
for o in [o for o in bpy.data.objects if o not in kit]:
    bpy.data.objects.remove(o, do_unlink=True)
bpy.ops.object.select_all(action="DESELECT")
for o in kit:
    o.select_set(True)
bpy.context.view_layer.objects.active = kit[0]
bpy.ops.export_scene.gltf(filepath=str(OUT / "assembled.glb"), export_format="GLB", use_selection=True, export_skins=False,
                          export_image_format="JPEG", export_jpeg_quality=88)
print("KIT_OK " + json.dumps({k: rep[k] for k in ("fit", "not_placed")}))
