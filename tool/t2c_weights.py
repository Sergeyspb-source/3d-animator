"""Weights for trellis2-texture-mesh (trellis2c-install.ps1): the TRELLIS.2-4B texturing parts (MIT) and DINOv3
ViT-L/16 (gated, Meta's DINOv3 License), resumable, each file's SHA-256 against the Hub's LFS id.
python t2c_weights.py <model dir> <dino dir> <token file> <trellis2.c's models/trellis2/model.json>"""
import hashlib
import json
import shutil
import sys
import urllib.request
from pathlib import Path

model, dino, tok_file, manifest = map(Path, sys.argv[1:5])
TOKEN = tok_file.read_text(encoding="utf-8").strip() if tok_file.is_file() else ""
JOBS = [("microsoft/TRELLIS.2-4B", model, ["pipeline.json", "texturing_pipeline.json", "README.md"] +
         [f"ckpts/{b}.{x}" for b in ("shape_enc_next_dc_f16c32_fp16", "tex_dec_next_dc_f16c32_fp16",
                                     "slat_flow_imgshape2tex_dit_1_3B_512_bf16") for x in ("json", "safetensors")], False),
        ("facebook/dinov3-vitl16-pretrain-lvd1689m", dino,
         ["config.json", "preprocessor_config.json", "LICENSE.md", "README.md", "model.safetensors"], True)]


def req(url, auth):
    r = urllib.request.Request(url, headers={"User-Agent": "sf3d-installer"})
    if auth and TOKEN:
        r.add_header("Authorization", "Bearer " + TOKEN)
    return urllib.request.urlopen(r)


bad = 0
for repo, root, files, auth in JOBS:
    tree = {x["path"]: x for x in json.load(req(f"https://huggingface.co/api/models/{repo}/tree/main?recursive=1", auth))}
    for f in files:
        dst = root / f
        dst.parent.mkdir(parents=True, exist_ok=True)
        lfs = (tree.get(f) or {}).get("lfs")
        ok = dst.with_name(dst.name + ".ok")
        if dst.exists() and (not lfs or ok.exists()):
            continue
        print("  ", repo, f, flush=True)
        with req(f"https://huggingface.co/{repo}/resolve/main/{f}", auth) as r, open(dst, "wb") as o:
            shutil.copyfileobj(r, o, 1 << 24)
        if lfs:
            h = hashlib.sha256()
            with open(dst, "rb") as fh:
                for b in iter(lambda: fh.read(1 << 24), b""):
                    h.update(b)
            if h.hexdigest() == lfs["oid"]:
                ok.touch()
                print("   OK", f, flush=True)
            else:
                print("   BAD", f, flush=True)
                bad = 1
shutil.copy2(manifest, model / "model.json")   # (else its loader looks for ss_flow, 2.5 GB, as the package marker)
sys.exit(bad)
