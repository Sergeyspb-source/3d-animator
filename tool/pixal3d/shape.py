"""Pixal3D (TencentARC/Pixal3D, MIT; master f7cf384), SHAPE ONLY, on an 8 GB card, inside WSL.
Called by tool/pixal3d_engine.py through run.sh; the test that chose it: docs/Solve problems/2026-11-29_pixal3d-exact-shape.

- one network on the GPU at a time (Pixal3D's own low_vram moves); each is read from disk only for its own stage and
  dropped after it (WSL has ~15 GB of RAM); built WITHOUT its random initialisation (27 s of a 50 s load, every weight
  is overwritten by the checkpoint anyway) and read from the bf16 copies (convert_bf16.py) when they are there;
- the condition features are projected only for the occupied voxels (Pixal3D projects the whole 64^3 grid x 2048
  channels = 2 GiB and keeps a few thousand: 8.3 -> 4.4 GB peak, the same numbers);
- one DINOv3 (the camenduru mirror, checked layer by layer against our TRELLIS.2 copy) for every stage;
- NAF upsampler from the pinned local clone, weights read with the tensors-only unpickler;
- RMBG-2.0 never loaded: the views come with alpha; attention through PyTorch SDPA;
- the decoder's mesh is remeshed and cleaned as TRELLIS.2's own to_glb does (narrow-band dual contouring, simplify,
  non-manifold repair): straight from the decoder it has many non-manifold edges and Blender cannot simplify it.

python shape.py mv <views dir with transforms.json> <out.glb> [--faces 50000] [--seed 42] [--res 1024] [--run-id X]
python shape.py single <front RGBA png> <out.glb> [--fov-deg 20] ...
Prints "P3STEP <i>/<n> <what>" lines for the app; writes <out>.run.json (stage times, peaks).
"""
import argparse
import contextlib
import json
import math
import os
import sys
import time

os.environ.setdefault("ATTN_BACKEND", "sdpa")
os.environ.setdefault("SPARSE_ATTN_BACKEND", "sdpa")
# the paths come from run.sh / wsl_env.sh (P3_ROOT, P3_WEIGHTS, P3_DINO given by the app from tool/config.json)
for _k in ("P3_SRC", "P3_NAF", "P3_WEIGHTS", "P3_DINO"):
    if not os.environ.get(_k):
        sys.exit(f"{_k} is not set: run through tool/pixal3d/run.sh with P3_ROOT, P3_WEIGHTS and P3_DINO")
SRC, NAF_DIR, WEIGHTS, DINO = (os.environ[_k] for _k in ("P3_SRC", "P3_NAF", "P3_WEIGHTS", "P3_DINO"))
sys.path.insert(0, SRC)

import numpy as np  # noqa: E402
import torch  # noqa: E402
from PIL import Image  # noqa: E402

STEPS = 6
T0 = time.time()
LOG = {"stages": [], "loads": []}


def step(i, what):
    print(f"P3STEP {i}/{STEPS} {what}", flush=True)


def mark(name):
    torch.cuda.synchronize()
    LOG["stages"].append({"stage": name, "t": round(time.time() - T0, 2),
                          "torch_peak_gb": round(torch.cuda.max_memory_allocated() / 2**30, 3),
                          "torch_reserved_peak_gb": round(torch.cuda.max_memory_reserved() / 2**30, 3)})
    print(f"[{time.time() - T0:7.1f}s] {name}  peak {torch.cuda.max_memory_allocated() / 2**30:.2f} GB", flush=True)


# ---- torch.hub: NAF from the local pinned clone, weights with weights_only=True
_hub_load = torch.hub.load
_lsd = torch.hub.load_state_dict_from_url


def _hub(repo, model, *a, **k):
    if repo == "valeoai/NAF":
        k.pop("trust_repo", None)
        return _hub_load(NAF_DIR, model, *a, source="local", **k)
    return _hub_load(repo, model, *a, **k)


torch.hub.load = _hub
torch.hub.load_state_dict_from_url = lambda url, *a, **k: _lsd(url, *a, **{**k, "weights_only": True})

# ---- one DINOv3 for every extractor
import transformers  # noqa: E402

_dino_from = transformers.DINOv3ViTModel.from_pretrained.__func__
_dino_cache = {}


def _dino_cached(cls, name, *a, **k):
    if name not in _dino_cache:
        _dino_cache[name] = _dino_from(cls, name, *a, **k)
    return _dino_cache[name]


transformers.DINOv3ViTModel.from_pretrained = classmethod(_dino_cached)

# ---- no RMBG-2.0
import pixal3d.pipelines.rembg as _rembg  # noqa: E402


class _NoRembg:
    def __init__(self, *a, **k):
        pass

    def to(self, *a, **k):
        return self

    cpu = cuda = to

    def __call__(self, im):
        raise RuntimeError("background removal is off here: give RGBA views")


_rembg.BiRefNet = _NoRembg

from pixal3d import models as P3models  # noqa: E402
from pixal3d.modules.sparse import SparseTensor  # noqa: E402
from pixal3d.pipelines import Pixal3DImageTo3DPipeline, Pixal3DMVImageTo3DPipeline, samplers  # noqa: E402

SHAPE_KEYS = ["sparse_structure_flow_model", "sparse_structure_decoder", "shape_slat_flow_model_512",
              "shape_slat_flow_model_1024", "shape_slat_decoder"]


@contextlib.contextmanager
def no_init():
    names = [n for n in dir(torch.nn.init) if n.endswith("_") and not n.startswith("_")]
    saved = {n: getattr(torch.nn.init, n) for n in names}
    for n in names:
        setattr(torch.nn.init, n, lambda x, *a, **k: x)
    try:
        yield
    finally:
        for n, f in saved.items():
            setattr(torch.nn.init, n, f)


def load_model(rel):
    """ckpts_bf16/<name> when convert_bf16.py made it (the same model bit for bit), else ckpts/<name>"""
    from safetensors.torch import load_file
    name = os.path.basename(rel)
    for d in ("ckpts_bf16", "ckpts"):
        base = os.path.join(WEIGHTS, d, name)
        if os.path.exists(base + ".safetensors"):
            break
    with open(base + ".json") as f:
        cfg = json.load(f)
    with no_init():
        m = getattr(P3models, cfg["name"])(**cfg["args"])
    missing, _ = m.load_state_dict(load_file(base + ".safetensors"), strict=False)
    if missing:
        raise RuntimeError(f"{name}: {len(missing)} weights missing in the checkpoint")
    return m.eval(), base


class LazyModels(dict):
    """Reads a model from disk when a stage asks for it; keeps one big flow model in RAM at a time."""

    def __init__(self, paths):
        super().__init__()
        self.paths = paths

    def __contains__(self, k):
        return k in self.paths

    def __getitem__(self, k):
        if not dict.__contains__(self, k):
            if "flow" in k:
                for other in [o for o in dict.keys(self) if "flow" in o]:
                    dict.__delitem__(self, other)
            t = time.time()
            m, base = load_model(self.paths[k])
            dict.__setitem__(self, k, m)
            LOG["loads"].append({"model": base, "seconds": round(time.time() - t, 1)})
        return dict.__getitem__(self, k)


def build(mv):
    from pixal3d.trainers.flow_matching.mixins.image_conditioned_proj import (
        DinoV3ProjFeatureExtractor, DinoV3ProjMultiViewFeatureExtractor)
    with open(os.path.join(WEIGHTS, "pipeline_mv.json" if mv else "pipeline.json")) as f:
        args = json.load(f)["args"]
    cls = Pixal3DMVImageTo3DPipeline if mv else Pixal3DImageTo3DPipeline
    smp = {k: getattr(samplers, args[k]["name"])(**args[k]["args"])
           for k in ("sparse_structure_sampler", "shape_slat_sampler", "tex_slat_sampler")}
    p = cls(models=LazyModels({k: args["models"][k] for k in SHAPE_KEYS}),
            sparse_structure_sampler=smp["sparse_structure_sampler"], shape_slat_sampler=smp["shape_slat_sampler"],
            tex_slat_sampler=smp["tex_slat_sampler"],
            sparse_structure_sampler_params=args["sparse_structure_sampler"]["params"],
            shape_slat_sampler_params=args["shape_slat_sampler"]["params"],
            tex_slat_sampler_params=args["tex_slat_sampler"]["params"],
            shape_slat_normalization=args["shape_slat_normalization"],
            tex_slat_normalization=args["tex_slat_normalization"], rembg_model=_NoRembg(), low_vram=True)
    p._device = torch.device("cuda")
    ext = DinoV3ProjMultiViewFeatureExtractor if mv else DinoV3ProjFeatureExtractor
    extra = {"multiview_fusion": "average"} if mv else {}
    p.image_cond_model_ss = ext(model_name=DINO, image_size=512, grid_resolution=16, **extra).eval()
    p.image_cond_model_shape_512 = ext(model_name=DINO, image_size=512, grid_resolution=32, use_naf_upsample=True,
                                       naf_target_size=512, **extra).eval()
    p.image_cond_model_shape_1024 = ext(model_name=DINO, image_size=1024, grid_resolution=64, use_naf_upsample=True,
                                        naf_target_size=512, **extra).eval()
    for m in (p.image_cond_model_shape_512, p.image_cond_model_shape_1024):
        m._load_naf()
    p.get_proj_cond_shape = sparse_cond_shape(p, mv)
    return p


def sparse_cond_shape(p, mv):
    """get_proj_cond_shape that projects only the occupied voxels (same numbers for them, a fraction of the memory)"""
    @torch.no_grad()
    def f(image_cond_model, image, coords, camera_angle_x=None, distance=None, mesh_scale=1.0,
          grid_resolution_override=None):
        dev = p.device
        image_cond_model.to(dev)
        R = grid_resolution_override or image_cond_model.grid_resolution
        old_pg, old_R = image_cond_model.proj_grid, image_cond_model.grid_resolution
        pg = old_pg.__class__(grid_resolution=R, image_resolution=old_pg.image_resolution).to(dev)
        idx = coords[:, 1].long() * R * R + coords[:, 2].long() * R + coords[:, 3].long()
        pg.grid_points = pg.grid_points[idx]
        image_cond_model.proj_grid, image_cond_model.grid_resolution = pg, R
        try:
            if mv:
                z_global, z_proj = p._run_extractor(image_cond_model, p._views_of(image), camera_angle_x, distance,
                                                    mesh_scale)
            else:
                z_global, z_proj = image_cond_model(
                    image, camera_angle_x=torch.tensor([camera_angle_x], device=dev),
                    distance=torch.tensor([distance], device=dev), mesh_scale=torch.tensor([mesh_scale], device=dev))
        finally:
            image_cond_model.proj_grid, image_cond_model.grid_resolution = old_pg, old_R
            image_cond_model.cpu()
        feats = z_proj[0]
        return {"cond": {"global": z_global, "proj": SparseTensor(feats=feats, coords=coords)},
                "neg_cond": {"global": torch.zeros_like(z_global),
                             "proj": SparseTensor(feats=torch.zeros_like(feats), coords=coords)}}
    return f


@torch.no_grad()
def run_shape(p, image, cam, seed, hr_resolution, max_num_tokens=49152):
    """Pixal3DImageTo3DPipeline.run() stages 1-3b (shape) + the shape decode; no texture stages."""
    ca, dist, ms = cam["camera_angle_x"], cam["distance"], cam.get("mesh_scale", 1.0)
    torch.manual_seed(seed)
    step(1, "sparse structure")
    cond_ss = p.get_proj_cond_ss([image], camera_angle_x=ca, distance=dist, mesh_scale=ms)
    mark("structure condition (DINOv3)")
    coords = p.sample_sparse_structure(cond_ss, 32, 1, {})
    del cond_ss
    torch.cuda.empty_cache()
    mark(f"sparse structure: {coords.shape[0]} voxels")
    step(2, "shape 512")
    cond_lr = p.get_proj_cond_shape(p.image_cond_model_shape_512, [image], coords, camera_angle_x=ca,
                                    distance=dist, mesh_scale=ms)
    lr_slat = p.sample_shape_slat(cond_lr, p.models["shape_slat_flow_model_512"], coords, {})
    del cond_lr
    torch.cuda.empty_cache()
    mark("shape 512")
    step(3, f"shape {hr_resolution}")
    dec = p.models["shape_slat_decoder"]
    dec.to(p.device)
    dec.low_vram = True
    hr_coords = dec.upsample(lr_slat, upsample_times=4)
    dec.cpu()
    dec.low_vram = False
    res = hr_resolution
    while True:
        grid_res = res // 16
        q = torch.cat([hr_coords[:, :1], ((hr_coords[:, 1:] + 0.5) / 512 * (grid_res - 1)).round().int()], 1)
        hr_unique = q.unique(dim=0)
        if hr_unique.shape[0] < max_num_tokens or res == 1024:
            break
        res -= 128
    del lr_slat, hr_coords, q
    torch.cuda.empty_cache()
    LOG["hr_tokens"], LOG["hr_resolution"] = int(hr_unique.shape[0]), res
    cond_hr = p.get_proj_cond_shape(p.image_cond_model_shape_1024, [image], hr_unique, camera_angle_x=ca,
                                    distance=dist, mesh_scale=ms, grid_resolution_override=res // 16)
    flow = p.models["shape_slat_flow_model_1024"]
    noise = SparseTensor(feats=torch.randn(hr_unique.shape[0], flow.in_channels).to(p.device), coords=hr_unique)
    flow.to(p.device)
    hr = p.shape_slat_sampler.sample(flow, noise, **cond_hr, **p.shape_slat_sampler_params, verbose=True,
                                     tqdm_desc=f"HR shape {res}").samples
    flow.cpu()
    std = torch.tensor(p.shape_slat_normalization["std"])[None].to(hr.device)
    mean = torch.tensor(p.shape_slat_normalization["mean"])[None].to(hr.device)
    shape_slat = hr * std + mean
    del cond_hr, noise, hr
    torch.cuda.empty_cache()
    mark(f"shape {res}: {LOG['hr_tokens']} tokens")
    step(4, "decode")
    meshes, _ = p.decode_shape_slat(shape_slat, res)
    mesh = meshes[0]
    mesh.fill_holes()
    mark("decoded")
    return mesh, res


def clean(v, f, faces, res=1024):
    """the geometry half of o_voxel.postprocess.to_glb (remesh branch), as TRELLIS.2 exports its own meshes"""
    import cumesh
    v = v.float().cuda()
    f = f.int().cuda()
    lo, hi = v.min(0).values, v.max(0).values
    center, scale = (lo + hi) / 2, float((hi - lo).max()) * 1.02
    mesh = cumesh.CuMesh()
    mesh.init(v, f)
    mesh.fill_holes(max_hole_perimeter=3e-2)
    v, f = mesh.read()
    bvh = cumesh.cuBVH(v, f)
    mesh.init(*cumesh.remeshing.remesh_narrow_band_dc(v, f, center=center, scale=(res + 3) / res * scale,
                                                      resolution=res, band=1, project_back=0, verbose=False, bvh=bvh))
    mesh.simplify(faces * 3)
    for target in (None, faces):
        if target:
            mesh.simplify(target)
        mesh.remove_duplicate_faces()
        mesh.repair_non_manifold_edges()
        mesh.remove_small_connected_components(1e-5)
        mesh.fill_holes(max_hole_perimeter=3e-2)
    mesh.unify_face_orientations()
    return mesh.read()


def camera_single(fov):
    """inference.py's manual-FOV branch: the cube edge (x = -0.5) lands on the picture's border"""
    f_pixels = (16.0 / math.tan(fov / 2.0)) * 512 / 32.0
    return {"camera_angle_x": fov, "distance": f_pixels * -0.5 / (0 - 256.0), "mesh_scale": 1.0}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["single", "mv"])
    ap.add_argument("inp")
    ap.add_argument("out")
    ap.add_argument("--res", type=int, default=1024)
    ap.add_argument("--fov-deg", type=float, default=20.0)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--faces", type=int, default=50000)
    ap.add_argument("--run-id", default="")   # (only a mark on the command line: the app stops the run by it)
    a = ap.parse_args()
    import trimesh
    torch.cuda.reset_peak_memory_stats()
    mv = a.mode == "mv"
    step(0, "loading")
    mark("python and torch ready")
    p = build(mv)
    mark("pipeline built (DINOv3, NAF; flows stay on disk)")
    if mv:
        sys.path.insert(0, SRC)
        from inference_mv import load_views   # Pixal3D's own reader (RGBA, premultiplied, 512 + 1024)
        views = load_views(a.inp, None, rembg=None)
        image = views
        cam = {"camera_angle_x": views["camera_angle_x"], "distance": views["camera_distance"],
               "mesh_scale": views["mesh_scale"]}
        LOG["views"] = views["view_names"]
    else:
        image = p.preprocess_image(Image.open(a.inp))
        cam = camera_single(math.radians(a.fov_deg))
    mark("views read")
    mesh, res = run_shape(p, image, cam, a.seed, a.res)
    step(5, "remesh and clean")
    v, f = clean(mesh.vertices, mesh.faces, a.faces)
    mark("cleaned")
    # the decoder's mesh is already Y up with the front toward +Z (glTF, like our other engines)
    trimesh.Trimesh(v.cpu().numpy(), f.cpu().numpy(), process=False).export(a.out)
    LOG.update({"mode": a.mode, "input": a.inp, "res": a.res, "seed": a.seed, "faces": int(len(f)),
                "verts": int(len(v)), "seconds": round(time.time() - T0, 1)})
    with open(a.out + ".run.json", "w") as fh:
        json.dump(LOG, fh, indent=1)
    step(6, "done")
    print("P3DONE " + json.dumps({k: LOG[k] for k in ("seconds", "faces", "hr_tokens")}), flush=True)


if __name__ == "__main__":
    main()
