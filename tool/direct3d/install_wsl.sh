#!/bin/bash
# Direct3D-V3, the Linux side (run as root by direct3d-install.ps1 inside its own distribution SF3D-D3; resumable).
# Everything under /opt/d3 on that distribution's Linux disk: micromamba, the env (Python 3.12, CUDA 13.0 compiler from
# conda for the two CUDA extensions, PyTorch 2.14.1 cu130 from PyPI - the same build as download.pytorch.org's),
# the pinned sources (Direct3D-V3 d18f498: its code only - no VecShape, no Qwen-Image, no BiRefNet are ever used).
# No flash-attn build: tool/direct3d/flash_attn runs the same four calls on PyTorch's SDPA.
set -euo pipefail
R=/opt/d3
mkdir -p $R/bin $R/tmp $R/src
export MAMBA_ROOT_PREFIX=$R/mamba PIP_CACHE_DIR=$R/pipcache TMPDIR=$R/tmp
renice -n 15 $$ >/dev/null 2>&1 || true
command -v git >/dev/null && command -v g++ >/dev/null && command -v curl >/dev/null || {
  apt-get update -q && apt-get install -y -q build-essential git curl; }
if [ ! -x $R/bin/micromamba ]; then
  curl -fsSL -o $R/bin/micromamba https://github.com/mamba-org/micromamba-releases/releases/download/2.10.0-0/micromamba-linux-64
  chmod +x $R/bin/micromamba
fi
E=$R/env
[ -x $E/bin/python ] || $R/bin/micromamba create -y -q -p $E -c conda-forge python=3.12 pip
[ -x $E/bin/nvcc ] || $R/bin/micromamba install -y -q -p $E -c nvidia/label/cuda-13.0.2 -c conda-forge \
  cuda-nvcc cuda-cudart-dev cuda-libraries-dev cuda-cccl cuda-nvrtc-dev cuda-profiler-api
export PATH=$E/bin:$PATH
python -c "import torch" 2>/dev/null || python -m pip install -q torch==2.14.1 torchvision==0.29.1
python -m pip install -q "numpy==2.3.5" "pillow==13.0.0" "trimesh==5.2.2" "pyfqmr==0.5.0" "transformers==4.57.3" \
  "huggingface_hub==0.36.2" "safetensors==0.8.0" "scikit-image==0.26.0" "tqdm==4.70.1" "timm==1.0.31" \
  "kornia==0.9.2" "einops==0.8.2" "scipy==1.18.1" "ninja==1.13.2" setuptools wheel packaging
# (transformers 5.x: DINOv3ViTModel has no rope_embeddings any more -> 4.57.3)
S=$R/src/Direct3D-V3
[ -d $S/.git ] || git -c core.autocrlf=false clone -q --filter=blob:limit=512k https://github.com/DreamTechAI/Direct3D-V3.git $S
git -C $S fetch -q origin || true
git -C $S checkout -q d18f498943257c430258dca739fa99824a43fb5a
export CUDA_HOME=$E MAX_JOBS=4
ARCH=$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | head -1 | tr -d ' ')
export TORCH_CUDA_ARCH_LIST=${ARCH:-8.9}
python -c "import torch, cudavoxelize, fillhole_cpp" 2>/dev/null || for ext in voxelization fill_holes; do
  (cd $S/third_party/$ext && python -m pip install -q --no-build-isolation .)
done
python -c "import torch, cudavoxelize, fillhole_cpp; print('Direct3D-V3 env ok:', torch.__version__, torch.cuda.is_available())"
rm -rf $R/pipcache $R/tmp/* $R/mamba/pkgs   # (install caches: ~5 GB)
