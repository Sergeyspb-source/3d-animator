"""Pixal3D's flow checkpoints are stored in float32 (5.4-5.6 GB each), but the model turns most of its transformer
weights to bfloat16 the moment it is built (config "dtype": "bfloat16"): those numbers are rounded to bf16 on every
load anyway. This stores exactly the tensors the built model keeps in bf16 as bf16 (480 of 700 in a shape flow) and
leaves the rest (norms, embedders, input/output layers) float32: the file is half the size and the loaded model is
the same bit for bit (checked with --check).

python convert_bf16.py <src ckpts dir> <dst ckpts dir> [--check]    (only the bf16 flows; the decoders stay where they are)
Needs the Pixal3D sources on sys.path (P3_SRC, default /mnt/d/conda/wsl/src/Pixal3D).
"""
import contextlib
import json
import os
import shutil
import sys
import time

import torch
from safetensors.torch import load_file, save_file

sys.path.insert(0, os.environ.get("P3_SRC", "/mnt/d/conda/wsl/src/Pixal3D"))
from pixal3d import models  # noqa: E402


@contextlib.contextmanager
def no_init():
    """build a model without its random initialisation (every weight is overwritten by the checkpoint anyway)"""
    names = [n for n in dir(torch.nn.init) if n.endswith("_") and not n.startswith("_")]
    saved = {n: getattr(torch.nn.init, n) for n in names}
    for n in names:
        setattr(torch.nn.init, n, lambda x, *a, **k: x)
    try:
        yield
    finally:
        for n, f in saved.items():
            setattr(torch.nn.init, n, f)


def build(cfg_path):
    with open(cfg_path) as f:
        cfg = json.load(f)
    with no_init():
        return getattr(models, cfg["name"])(**cfg["args"]), cfg


def main():
    src, dst = sys.argv[1], sys.argv[2]
    check = "--check" in sys.argv
    os.makedirs(dst, exist_ok=True)
    for name in sorted(os.listdir(src)):
        p, q = os.path.join(src, name), os.path.join(dst, name)
        if not name.endswith(".safetensors"):
            continue
        cfg_path = p[:-len(".safetensors")] + ".json"
        with open(cfg_path) as f:
            if json.load(f).get("args", {}).get("dtype") != "bfloat16":
                continue   # (the decoders are float16 already: read from the source folder)
        shutil.copy2(cfg_path, q[:-len(".safetensors")] + ".json")
        if os.path.exists(q) and os.path.getsize(q) > 0:
            print("have", name, flush=True)
            continue
        t = time.time()
        model, _ = build(cfg_path)
        want = {k: v.dtype for k, v in model.state_dict().items()}
        sd = load_file(p)
        n = 0
        for k, v in sd.items():
            if want.get(k) == torch.bfloat16 and v.dtype == torch.float32:
                sd[k] = v.to(torch.bfloat16)
                n += 1
        save_file(sd, q + ".part", metadata={"converted": "tensors the built model keeps in bfloat16 -> bfloat16"})
        os.replace(q + ".part", q)
        line = f"bf16 {name}: {n} of {len(sd)} tensors, {os.path.getsize(p) / 1e9:.2f} -> {os.path.getsize(q) / 1e9:.2f} GB"
        if check:
            a, b = build(cfg_path)[0], build(cfg_path)[0]
            a.load_state_dict(load_file(p), strict=False)
            b.load_state_dict(load_file(q), strict=False)
            sa, sb = a.state_dict(), b.state_dict()
            same = all(torch.equal(sa[k], sb[k]) for k in sa)
            line += f", loaded model identical: {same}"
            if not same:
                os.remove(q)
                sys.exit(line + " - removed")
        print(line + f" ({time.time() - t:.0f} s)", flush=True)


if __name__ == "__main__":
    main()
