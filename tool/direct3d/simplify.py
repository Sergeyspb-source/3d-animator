"""A dense mesh simplified to N faces with pyfqmr (exact budget in seconds; Blender's Decimate stopped at 40-65k from
4.5-7M faces when asked for 25k, 2026-12-08). python simplify.py <in.ply> <out.ply> <N>"""
import sys

import pyfqmr
import trimesh


def simplify(src, dst, n):
    m = trimesh.load(src, force="mesh", process=False)
    if len(m.faces) > n:
        s = pyfqmr.Simplify()
        s.setMesh(m.vertices, m.faces)
        s.simplify_mesh(target_count=int(n), aggressiveness=5, preserve_border=True, verbose=False)
        v, f, _ = s.getMesh()
        m = trimesh.Trimesh(v, f, process=False)
    m.export(dst)
    return len(m.faces)


if __name__ == "__main__":
    print("D3SIMPLE", simplify(sys.argv[1], sys.argv[2], int(sys.argv[3])), flush=True)
