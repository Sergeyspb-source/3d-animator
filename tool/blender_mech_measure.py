"""Runs INSIDE Blender (background): how a skinned model's triangles hold up in its clips, and how far each joint
turns - the numbers the mechanical rig is judged by and decides with.

    blender -b -P blender_mech_measure.py -- job.json

job.json: {"glb": a model with clips (<name>_anim.glb, <name>_clips.glb, <name>_mech_anim.glb), "out": json,
"samples": frames per clip (16), "clips": [names] (all if missing), "stretch": 0.15, "bend": 0.05}

out: {"clips": {clip: {"stretched": triangles whose edge changed > 15 % in some frame, "bent": > 5 %,
"worst": the largest change}}, "triangles", "border": triangles on more than one bone (the borders), "stretched_any",
"bent_any", "stretched_border", "ranges": {bone: {"deg": the largest turn from rest, "axis": the turns' main axis
(glTF axes), "ratio": its share of the turning (1 = one axis: a hinge)}}}. Prints MECH_MEASURE_OK.
"""
import json
import math
import struct
import sys
from pathlib import Path

import bpy
import numpy as np

job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))
B2G = lambda p: [p[0], p[2], -p[1]]   # noqa: E731


def key_rate(glb):
    with open(glb, "rb") as f:
        f.read(12)
        n, _ = struct.unpack("<II", f.read(8))
        doc = json.loads(f.read(n))
    best = (0, 0.0)
    for an in doc.get("animations", []):
        for sm in an["samplers"]:
            a = doc["accessors"][sm["input"]]
            if a["count"] > best[0] and a.get("max"):
                best = (a["count"], float(a["max"][0]) - float(a.get("min", [0])[0]))
    return 30 if best[0] < 3 or best[1] <= 0 else max(1, int(round((best[0] - 1) / best[1])))


bpy.ops.wm.read_factory_settings(use_empty=True)
fps = key_rate(job["glb"])
bpy.context.scene.render.fps = fps
bpy.ops.import_scene.gltf(filepath=job["glb"])
scene = bpy.context.scene
arm = next(o for o in scene.objects if o.type == "ARMATURE")
meshes = [o for o in scene.objects if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers)]
ad = arm.animation_data or arm.animation_data_create()
for t in list(ad.nla_tracks):
    t.mute = True

# rest: triangles, their edges, which bones lead them
rest = []
arm.data.pose_position = "REST"
bpy.context.view_layer.update()
dg = bpy.context.evaluated_depsgraph_get()
for o in meshes:
    me = o.data
    me.calc_loop_triangles()
    T = np.array([tuple(t.vertices) for t in me.loop_triangles], np.int64)
    if not len(T):
        continue
    ev = o.evaluated_get(dg)
    m2 = ev.to_mesh()
    X = np.empty(len(m2.vertices) * 3)
    m2.vertices.foreach_get("co", X)
    ev.to_mesh_clear()
    X = X.reshape(-1, 3)
    E = np.stack([np.linalg.norm(X[T[:, 1]] - X[T[:, 0]], axis=1), np.linalg.norm(X[T[:, 2]] - X[T[:, 1]], axis=1),
                  np.linalg.norm(X[T[:, 0]] - X[T[:, 2]], axis=1)], 1)
    lead = np.full(len(me.vertices), -1)
    pure = np.zeros(len(me.vertices), bool)
    for v in me.vertices:
        gs = [(g.weight, g.group) for g in v.groups if g.weight > 1e-4]
        if gs:
            w, gi = max(gs)
            lead[v.index] = gi
            pure[v.index] = len(gs) == 1 or w > 0.999
    L = lead[T]
    border = ~((L[:, 0] == L[:, 1]) & (L[:, 1] == L[:, 2]))   # (where the leading bone changes: the parts' borders)
    mixed = ~pure[T].all(1)                                    # (a vertex on more than one bone: the skin blends)
    gname = {g.index: g.name for g in o.vertex_groups}
    rest.append({"o": o, "T": T, "E": np.maximum(E, 1e-9), "ok": E.min(1) > 1e-7, "border": border, "mixed": mixed,
                 "worst": np.zeros(len(T)), "lead": [gname.get(int(x), "?") for x in L[:, 0]]})
arm.data.pose_position = "POSE"

acts = [a for a in bpy.data.actions if any(True for _ in getattr(a, "layers", []) or [None])]
acts = list(bpy.data.actions)
want = set(job.get("clips") or [])
samples = int(job.get("samples", 16))
TH_S, TH_B = float(job.get("stretch", 0.15)), float(job.get("bend", 0.05))
clips = {}
rot = {b.name: [] for b in arm.pose.bones}
for act in acts:
    if want and act.name not in want:
        continue
    ad.action = act
    if hasattr(ad, "action_slot") and getattr(act, "slots", None) and len(act.slots):
        ad.action_slot = act.slots[0]
    f0, f1 = act.frame_range
    frames = sorted({int(round(f0 + (f1 - f0) * k / max(samples - 1, 1))) for k in range(samples)})
    per = [np.zeros(len(r["T"])) for r in rest]
    for f in frames:
        scene.frame_set(f)
        dg = bpy.context.evaluated_depsgraph_get()
        for k, r in enumerate(rest):
            ev = r["o"].evaluated_get(dg)
            m2 = ev.to_mesh()
            X = np.empty(len(m2.vertices) * 3)
            m2.vertices.foreach_get("co", X)
            ev.to_mesh_clear()
            X = X.reshape(-1, 3)
            T = r["T"]
            E = np.stack([np.linalg.norm(X[T[:, 1]] - X[T[:, 0]], axis=1), np.linalg.norm(X[T[:, 2]] - X[T[:, 1]], axis=1),
                          np.linalg.norm(X[T[:, 0]] - X[T[:, 2]], axis=1)], 1)
            ch = np.abs(E / r["E"] - 1).max(1)
            ch[~r["ok"]] = 0
            per[k] = np.maximum(per[k], ch)
        for pb in arm.pose.bones:
            q = pb.matrix_basis.to_quaternion()
            ang = 2 * math.acos(min(1.0, abs(q.w)))
            if ang > 1e-4:
                ax = q.axis if q.w >= 0 else -q.axis
                wv = (arm.matrix_world.to_3x3() @ pb.bone.matrix_local.to_3x3()) @ ax
                rot[pb.name].append(np.array(wv) * ang)
            else:
                rot[pb.name].append(np.zeros(3))
    allc = np.concatenate(per) if per else np.zeros(0)
    clips[act.name] = {"stretched": int((allc > TH_S).sum()), "bent": int((allc > TH_B).sum()),
                       "worst": round(float(allc.max()) if len(allc) else 0.0, 3), "frames": len(frames)}
    for k, r in enumerate(rest):
        r["worst"] = np.maximum(r["worst"], per[k])
ad.action = None
W = np.concatenate([r["worst"] for r in rest]) if rest else np.zeros(0)
Bd = np.concatenate([r["border"] for r in rest]) if rest else np.zeros(0, bool)
Mx = np.concatenate([r["mixed"] for r in rest]) if rest else np.zeros(0, bool)
where = {}   # the stretched triangles by the bone that leads them (where the rest of the trouble is)
for r in rest:
    for x, b in zip(r["worst"] > TH_S, r["lead"]):
        if x:
            where[b] = where.get(b, 0) + 1
ranges = {}
for name, vs in rot.items():
    if not vs:
        continue
    A = np.array(vs)
    mag = np.linalg.norm(A, axis=1)
    if mag.max() < math.radians(0.5):
        continue
    C = (A.T @ A) / len(A)
    ev, evec = np.linalg.eigh(C)
    ax = evec[:, -1]
    ranges[name] = {"deg": round(math.degrees(float(mag.max())), 1), "axis": [round(x, 4) for x in B2G(ax.tolist())],
                    "ratio": round(float(ev[-1] / max(ev.sum(), 1e-12)), 3)}
res = {"glb": job["glb"], "clips": clips, "triangles": int(len(W)), "border": int(Bd.sum()), "mixed": int(Mx.sum()),
       "stretched_any": int((W > TH_S).sum()), "bent_any": int((W > TH_B).sum()),
       "stretched_border": int(((W > TH_S) & Bd).sum()), "bent_border": int(((W > TH_B) & Bd).sum()),
       "worst": round(float(W.max()) if len(W) else 0.0, 3), "ranges": ranges,
       "stretched_where": dict(sorted(where.items(), key=lambda kv: -kv[1])[:12])}
Path(job["out"]).write_text(json.dumps(res, indent=1), encoding="utf-8")
print("MECH_MEASURE_OK " + json.dumps({k: res[k] for k in ("triangles", "border", "stretched_any", "bent_any", "worst")}), flush=True)
