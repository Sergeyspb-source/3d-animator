# Pose-aware clearance bake for one cloth piece over one outer piece.
# Reads the fitting-room capture (the bench's JSON: objects, rest pose, clips), finds, for every inner vertex,
# the smallest inward move that keeps it behind the outer surface in every frame, adds a margin, and writes
# <piece>.clearance.json next to the piece (offsets in the piece's own local axes).
#
#   blender -b -P tool/blender_cloth_bake.py -- job.json
#
# job.json:
#   {"capture": "...json", "inner": "undercloth_shirt", "outer": "cuirass_leather",
#    "out": "...clearance.json", "margin_mm": 3, "max_mm": 15, "smooth_cm": 1.0}
#
# The capture is made by the fitting room (see work/cloth_fix_lab/capture.gd): objs[] each with item, surfaces
# (p, n, b, w, i), joints, bind; rest[] the skeleton's rest transforms; clips[] the poses by frame.
import ast, json, sys
from pathlib import Path
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

# the bench's ray rule (work/mage_clothes/cloth_check.py)
SRC = Path(__file__).resolve().parent.parent / "work/mage_clothes/cloth_check.py"
for node in ast.parse(SRC.read_text(encoding="utf-8-sig")).body:
    if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) in ("(reach, depth, e)", "reach, depth, e"):
        exec(compile(ast.Module(body=[node], type_ignores=[]), "cloth_check.py", "exec"))
assert depth == .05 and reach == .04


class Mesh:
    def __init__(self, obj):
        self.item = obj.get("item", "")
        self.joints = obj["joints"]
        self.bind = np.tile(np.eye(4), (len(self.joints), 1, 1))
        self.bind[:, :3, :] = np.array(obj["bind"]).reshape(-1, 3, 4)
        verts = np.vstack([s["p"] for s in obj["surfaces"]])
        self.n = np.vstack([s["n"] for s in obj["surfaces"]])
        self.p = np.column_stack((verts, np.ones(len(verts))))
        self.b = np.vstack([np.array(s["b"]).reshape(len(s["p"]), -1) for s in obj["surfaces"]])
        self.w = np.vstack([np.array(s["w"]).reshape(len(s["p"]), -1) for s in obj["surfaces"]])
        start, faces = 0, []
        for s in obj["surfaces"]:
            faces.extend((np.array(s["i"]).reshape(-1, 3) + start).tolist())
            start += len(s["p"])
        self.faces = faces
        self.use(np.arange(len(verts)))

    def use(self, ids):
        self.ids = np.asarray(ids)
        self.groups = []
        for j in np.unique(self.b[self.ids]):
            ii, ic = np.nonzero((self.b[self.ids] == j) & (self.w[self.ids] > 0))
            if len(ii):
                weight = self.w[self.ids[ii], ic, None]
                self.groups.append((j, ii, self.p[self.ids[ii]] * weight, self.n[self.ids[ii]] * weight))

    def frame(self, t):
        matrix = t[self.joints] @ self.bind
        p = np.zeros((len(self.ids), 3)); n = np.zeros_like(p)
        for j, ii, wp, wn in self.groups:
            p[ii] += wp @ matrix[j].T
            n[ii] += wn @ matrix[j, :, :3].T
        return p, n / np.maximum(1e-10, np.linalg.norm(n, axis=1, keepdims=True))


def tf(x):
    return np.array(x).reshape(-1, 3, 4)


def poked_at(tree, p, n, d):
    p = Vector(p) - Vector(n) * d
    n = Vector(n)
    return tree.ray_cast(p - n * e, -n, depth)[0] is not None and tree.ray_cast(p + n * e, n, reach)[0] is None


def main(job):
    data = json.loads(Path(job["capture"]).read_text(encoding="utf-8-sig"))
    inner_obj = next(o for o in data["objs"] if o.get("item") == job["inner"])
    outer_obj = next(o for o in data["objs"] if o.get("item") == job["outer"])
    inner, outer = Mesh(inner_obj), Mesh(outer_obj)
    rest = tf(data["rest"])
    clips = data["clips"]
    margin = float(job.get("margin_mm", 3.0)) / 1000.0
    cap = float(job.get("max_mm", 15.0)) / 1000.0

    p, n = inner.frame(rest); op, _ = outer.frame(rest)
    tree = BVHTree.FromPolygons(op, outer.faces, all_triangles=True)
    covered = np.array([i for i, (a, b) in enumerate(zip(map(Vector, p), map(Vector, n)))
                        if tree.ray_cast(a + b * e, b, reach)[0] is not None and not poked_at(tree, p[i], n[i], 0)])
    print("COVERED", len(covered), flush=True)

    want = np.zeros(len(inner.p))
    for clip, samples in clips.items():
        for frame, s in enumerate(samples):
            mats = tf(s["poses"])
            p, n = inner.frame(mats); op, _ = outer.frame(mats)
            tree = BVHTree.FromPolygons(op, outer.faces, all_triangles=True)
            for i in covered:
                if not poked_at(tree, p[i], n[i], 0):
                    continue
                lo, hi = 0.0, cap
                if poked_at(tree, p[i], n[i], hi):
                    want[i] = max(want[i], hi)
                    continue
                for _ in range(6):
                    mid = (lo + hi) / 2
                    if poked_at(tree, p[i], n[i], mid):
                        lo = mid
                    else:
                        hi = mid
                want[i] = max(want[i], hi)

    moved = np.nonzero(want)[0]
    if margin:
        want[moved] += margin
    if job.get("smooth_cm"):
        rad = float(job["smooth_cm"]) / 100.0
        kd = KDTree(len(moved))
        for j, i in enumerate(moved):
            kd.insert(Vector(inner.p[i, :3]), j)
        kd.balance()
        smooth = want.copy()
        for i in range(len(inner.p)):
            near = kd.find_range(Vector(inner.p[i, :3]), rad)
            if near:
                smooth[i] = max(smooth[i], max(want[moved[j]] for _co, j, _d in near))
        want = smooth
    want = np.clip(want, 0.0, cap)

    offsets = []
    for i in np.nonzero(want)[0]:
        v = -inner.n[i, :3] * want[i]
        offsets.append([int(i), round(float(v[0]), 6), round(float(v[1]), 6), round(float(v[2]), 6)])

    out = {"v": 1, "piece": job["inner"], "outer": job["outer"], "verts": int(len(inner.p)),
           "clips": list(clips.keys()), "margin_mm": round(margin * 1000, 2), "max_mm": round(cap * 1000, 2),
           "moved": len(offsets), "offsets": offsets}
    Path(job["out"]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print("WROTE", job["out"], "moved", len(offsets), "mean_mm",
          round(float(want[want > 0].mean() * 1000) if offsets else 0, 2), flush=True)


if __name__ == "__main__":
    main(json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8-sig")))
