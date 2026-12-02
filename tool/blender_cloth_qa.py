# Cloth-through-cloth QA on a fitting-room capture: per clip, the frame where the most inner points are out
# through the outer piece (the bench's rule, work/mage_clothes/cloth_check.py).
#   blender -b -P tool/blender_cloth_qa.py -- job.json
# job.json: {"capture": "...json", "inner": "undercloth_shirt", "outer": "cuirass_leather", "out": "...qa.json"}
import ast, json, sys
from pathlib import Path
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

SRC = Path(__file__).resolve().parent.parent / "work/mage_clothes/cloth_check.py"
for node in ast.parse(SRC.read_text(encoding="utf-8")).body:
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


def poked_at(tree, p, n):
    p = Vector(p); n = Vector(n)
    return tree.ray_cast(p - n * e, -n, depth)[0] is not None and tree.ray_cast(p + n * e, n, reach)[0] is None


def main(job):
    data = json.loads(Path(job["capture"]).read_text(encoding="utf-8-sig"))
    inner = Mesh(next(o for o in data["objs"] if o.get("item") == job["inner"]))
    outer = Mesh(next(o for o in data["objs"] if o.get("item") == job["outer"]))
    rest = tf(data["rest"])
    p, n = inner.frame(rest); op, _ = outer.frame(rest)
    tree = BVHTree.FromPolygons(op, outer.faces, all_triangles=True)
    covered = np.array([i for i, (a, b) in enumerate(zip(map(Vector, p), map(Vector, n)))
                        if tree.ray_cast(a + b * e, b, reach)[0] is not None and not poked_at(tree, p[i], n[i])])
    inner.use(covered)
    clips = {}
    total = 0
    for clip, samples in data["clips"].items():
        rows = []
        for frame, s in enumerate(samples):
            mats = tf(s["poses"])
            p, n = inner.frame(mats); op, _ = outer.frame(mats)
            tree = BVHTree.FromPolygons(op, outer.faces, all_triangles=True)
            rows.append(sum(1 for i in range(len(p)) if poked_at(tree, p[i], n[i])))
        best = max(range(len(rows)), key=lambda i: rows[i])
        clips[clip] = {"max": rows[best], "frame": best, "t": data["clips"][clip][best]["t"], "counts": rows}
        total += rows[best]
    out = {"inner": job["inner"], "outer": job["outer"], "covered": int(len(covered)),
           "clips": clips, "total": total}
    Path(job["out"]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print("QA", job["out"], "covered", len(covered), "total", total, flush=True)


main(json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8-sig")))
