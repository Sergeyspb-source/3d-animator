"""Direct3D-V3 «shape detail» run inside the WSL distribution SF3D-D3 (called by tool/direct3d_engine.py through run.sh).

A coarse mesh (the model the app already made) + its picture (RGBA, the background cut) -> the same shape with fine
relief (rivets, mail, muscles, wood grain): Direct3D-V3's 512 -> 1024 cascade (DreamTechAI/Direct3D-V3 d18f498, MIT;
image encoder DINOv3 ViT-H+, Meta DINOv3 License). Shape only, no colour. Differences from the official infer.py:
- one denoiser stage on the GPU at a time (the official .to() puts all of them there: no fit on 8 GB);
- int8 stage weights (MostAadTech/Direct3D-V3-int8, MIT re-upload, w8g32 safetensors) read by OUR reader below and
  kept int8 on the GPU (-1 GB torch peak; same detail as fp16 on the knight / goblin / shield, 2026-12-05);
- never Qwen-Image «enhance» (research licence), never VecShape (Tencent FlashVDM code: not for the EU), never
  BiRefNet (remote code): the picture comes cut out (RGBA), the coarse mesh from the app;
- flash-attn replaced by PyTorch SDPA (./flash_attn).
Output: <out>.ply - the dense mesh, pieces under 100 faces dropped (specks around TRELLIS meshes), moved onto the
coarse mesh's box (Direct3D-V3 works in its own centred unit frame); <out>.run.json - seconds, peaks, tokens.
Progress for the app: «D3STEP i/n text», «D3SAMPLE stage done total», «D3DONE {json}».

python d3run.py --ref rgba.png --coarse coarse.glb --out dense.ply [--res 1024] [--max-tokens 50000] [--steps N]
       [--cfg X] [--seed 2026] [--lo-faces N: also dense_lo.ply at the model's budget] [--run-id ID]
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ.get("D3_SRC", "/opt/d3/src")
W = os.environ.get("D3_W", "/opt/d3/w")
sys.path[:0] = [HERE, f"{SRC}/Direct3D-V3"]

import numpy as np  # noqa: E402
import torch  # noqa: E402
import trimesh  # noqa: E402
from PIL import Image  # noqa: E402

from direct3d.pipeline import RESOLUTIONS, Direct3DV3Pipeline  # noqa: E402
from direct3d.schedulers import sample_x0  # noqa: E402
from direct3d.utils.sparse_mc import sparse_mc_infer  # noqa: E402
from direct3d.utils.voxelization import mesh_patches  # noqa: E402

DEV = torch.device("cuda", 0)
LOG = {"phases": {}, "stages": {}}


def say(*a):
    print(*a, flush=True)


class Probe(threading.Thread):
    """nvidia-smi memory.used of the whole card every 0.5 s -> peak MiB"""

    def __init__(self):
        super().__init__(daemon=True)
        self.peak, self.stop_flag = 0, False

    def run(self):
        while not self.stop_flag:
            r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                               capture_output=True, text=True)
            try:
                self.peak = max(self.peak, int(r.stdout.split()[0]))
            except (ValueError, IndexError):
                pass
            time.sleep(0.5)


class Int8Linear(torch.nn.Module):
    """y = x @ (q * s)^T + b; q int8 [out, in], s fp32 [out, in / g] (one scale per group of g inputs)"""

    def __init__(self, q, s, bias, dtype):
        super().__init__()
        self.register_buffer("q", q)
        self.register_buffer("s", s.float())   # (dequantised in fp32, then cast)
        self.dtype = dtype
        self.bias = None if bias is None else torch.nn.Parameter(bias.to(dtype), requires_grad=False)
        self.g = q.shape[1] // s.shape[1]
        self.out_features, self.in_features = q.shape   # (read by PixelAttentionDecoder)

    @property
    def weight(self):   # (SparseDiT reads mlp[0].weight.dtype of the timestep MLP)
        o, i = self.q.shape
        return (self.q.view(o, i // self.g, self.g).float() * self.s.unsqueeze(-1)).view(o, i).to(self.dtype)

    def forward(self, x):
        return torch.nn.functional.linear(x, self.weight.to(x.dtype),
                                          None if self.bias is None else self.bias.to(x.dtype))


def load_int8_denoiser(path, config, dtype):
    """SparseDiT from a w8g32 file: a Linear's '<name>.weight' is '<name>.weight.q8' (int8) + '<name>.weight.s'
    (fp32 scales per group of 32 inputs); everything else plain tensors"""
    from safetensors import safe_open

    from direct3d.models.sparse_dit import SparseDiT
    with torch.device("meta"):
        model = SparseDiT(**config)
    want = model.state_dict()
    plain, quant = {}, {}
    with safe_open(path, framework="pt", device="cpu") as f:
        keys = set(f.keys())
        for k in keys:
            if k.endswith(".q8"):
                quant.setdefault(k[:-3], {})["q"] = f.get_tensor(k)
            elif k.endswith(".s") and k[:-2] + ".q8" in keys:
                quant.setdefault(k[:-2], {})["s"] = f.get_tensor(k)
            else:
                plain[k] = f.get_tensor(k)
    missing = [k for k in want if k not in plain and k not in quant]
    if missing:
        raise ValueError(f"int8 file lacks {len(missing)} tensors, e.g. {missing[:3]}")
    sd = {k: plain[k].to(dtype) for k in want if k not in quant}
    for name, mod in list(model.named_modules()):
        if isinstance(mod, torch.nn.Linear) and f"{name}.weight" in quant:
            qs = quant[f"{name}.weight"]
            bias = sd.pop(f"{name}.bias", None)
            parent = model.get_submodule(name.rsplit(".", 1)[0]) if "." in name else model
            setattr(parent, name.rsplit(".", 1)[-1], Int8Linear(qs["q"], qs["s"], bias, dtype))
    model.load_state_dict(sd, assign=True, strict=False)
    left = [n for n, p in model.named_parameters() if p.is_meta] + [n for n, b in model.named_buffers() if b.is_meta]
    if left:
        raise ValueError(f"unloaded tensors: {left[:5]}")
    return model.eval()


class SeqPipe(Direct3DV3Pipeline):
    """the official pipeline, one stage on the GPU at a time, int8 stages, progress lines"""
    n_stages = 2

    def _load_stage(self, resolution, folder, checkpoint):
        config = self._read_config(f"{folder}/config.json")
        int8_dir = os.environ.get("D3_INT8", f"{W}/MostAadTech/Direct3D-V3-int8")
        return config, load_int8_denoiser(f"{int8_dir}/{folder}/model.safetensors", config["denoiser"], self.dtype)

    def to(self, device):
        self.device = DEV
        return self

    def _generate_stage(self, vertices, faces, pixels, stage, sampling, generator, threshold, max_tokens,
                        on_sampling_step):
        t0 = time.time()
        k = sorted(self._stages).index(stage) + 1
        say(f"D3STEP {k}/{self.n_stages} {stage}")
        config, denoiser = self._denoisers[stage]
        patch = config["denoiser"]["patch_size"]
        coords = mesh_patches(vertices, faces, stage, patch, max_tokens)
        self._encoder.to(self.device)
        with torch.autocast("cuda", dtype=self.dtype):
            context = self._encoder(pixels, config["image_size"])
        self._encoder.cpu()
        torch.cuda.empty_cache()
        denoiser.to(self.device)
        try:
            with torch.autocast("cuda", dtype=self.dtype):
                sdf = sample_x0(denoiser, coords.int(), context, generator, patch_size=patch, resolution=stage,
                                on_sampling_step=on_sampling_step, **sampling)
        finally:
            denoiser.cpu()
            del context
            torch.cuda.empty_cache()
        mc = config["mc_threshold"] if threshold is None else threshold
        v, f = sparse_mc_infer(sdf.float(), coords[:, 1:], stage, patch, mc_threshold=mc)
        LOG["stages"][stage] = {"tokens": int(len(coords)), "steps": sampling["steps"], "s": round(time.time() - t0, 1),
                                "faces": int(len(f)), "torch_peak_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2)}
        return v, f


def coarse_mesh(path):
    """the model as one triangle mesh, Godot's collision proxies (<name>-colonly / -convcolonly) left out"""
    sc = trimesh.load(path, force="scene", process=False)
    parts = []
    for node in sc.graph.nodes_geometry:
        tf, gname = sc.graph[node]
        if "colonly" in str(node).lower() or "colonly" in str(gname).lower():
            continue
        g = sc.geometry[gname]
        if isinstance(g, trimesh.Trimesh) and len(g.faces):
            parts.append(trimesh.Trimesh(g.vertices, g.faces, process=False).apply_transform(tf))
    if not parts:
        raise ValueError(f"no triangles in {path}")
    return trimesh.util.concatenate(parts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", required=True)
    ap.add_argument("--coarse", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--res", type=int, default=1024, choices=RESOLUTIONS)
    ap.add_argument("--max-tokens", type=int, default=50000)
    ap.add_argument("--steps", type=int)
    ap.add_argument("--cfg", type=float)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--min-piece", type=int, default=100)
    ap.add_argument("--lo-faces", type=int, default=0, help="also <out>_lo.ply simplified to this many faces")
    ap.add_argument("--run-id", default="")   # (only so «Cancel» finds this process: pkill -f <id>)
    a = ap.parse_args()
    stem = os.path.splitext(a.out)[0]
    probe = Probe()
    probe.start()
    T = time.time()
    try:
        coarse = coarse_mesh(a.coarse)
        t0 = time.time()
        stages = tuple(r for r in RESOLUTIONS if r <= a.res)
        SeqPipe.n_stages = len(stages)
        pipe = SeqPipe(f"{W}/wushuang98/Direct3D-V3", image_encoder=os.environ.get(
            "D3_DINO", f"{W}/facebook/dinov3-vith16plus-pretrain-lvd1689m"), torch_dtype=torch.float16,
            revision=None, local_files_only=True, stages=stages).to(DEV)
        LOG["phases"]["load"] = round(time.time() - t0, 1)
        t0 = time.time()
        kw = {}
        if a.steps:
            kw["num_inference_steps"] = a.steps
        if a.cfg is not None:
            kw["guidance_scale"] = a.cfg

        def on_step(stage, done, total):
            say(f"D3SAMPLE {stage} {done} {total}")
        dense = pipe(Image.open(a.ref).convert("RGBA"), coarse, resolution=a.res, seed=a.seed, max_tokens=a.max_tokens,
                     target_faces=None, background_removed=True, on_sampling_step=on_step, **kw)
        LOG["phases"]["run"] = round(time.time() - t0, 1)
        say(f"D3STEP {len(stages)}/{len(stages)} clean")
        lab = trimesh.graph.connected_component_labels(dense.face_adjacency, node_count=len(dense.faces))
        cnt = np.bincount(lab)
        keep = cnt[lab] >= a.min_piece
        dropped = int((~keep).sum())
        dense.update_faces(keep)
        dense.remove_unreferenced_vertices()
        # onto the coarse mesh's box: Direct3D-V3 keeps the silhouette, its frame is centred and unit-sized
        lo, hi = coarse.bounds
        dlo, dhi = dense.bounds
        s = float((hi - lo).max() / (dhi - dlo).max())
        v = (np.asarray(dense.vertices) - (dlo + dhi) / 2) * s + (lo + hi) / 2
        dense = trimesh.Trimesh(v, dense.faces, process=False)
        dense.export(a.out)
        if a.lo_faces:
            from simplify import simplify
            LOG["lo_faces"] = simplify(a.out, stem + "_lo.ply", a.lo_faces)
        LOG["result"] = {"faces": int(len(dense.faces)), "dropped_faces": dropped, "pieces": int((cnt >= a.min_piece).sum()),
                         "coarse_faces": int(len(coarse.faces))}
        LOG["ok"] = True
    except Exception as e:  # noqa: BLE001 - into run.json, then raised
        LOG["ok"] = False
        LOG["error"] = f"{type(e).__name__}: {e}"
        raise
    finally:
        probe.stop_flag = True
        probe.join(2)
        LOG["seconds"] = round(time.time() - T, 1)
        LOG["torch_peak_gb"] = round(torch.cuda.max_memory_allocated() / 2**30, 2)
        LOG["card_peak_mb"] = probe.peak
        with open(stem + ".run.json", "w") as f:
            json.dump(LOG, f, indent=1)
    say("D3DONE " + json.dumps({"faces": LOG["result"]["faces"], "seconds": LOG["seconds"],
                                "torch_peak_gb": LOG["torch_peak_gb"], "card_peak_mb": LOG["card_peak_mb"],
                                "tokens": {k: v["tokens"] for k, v in LOG["stages"].items()}}))


if __name__ == "__main__":
    main()
