#!/bin/bash
# Pixal3D engine, the Linux side (run by pixal3d-install.ps1 inside WSL; resumable: run again after a failure).
# Everything goes under P3_ROOT (pixal3d-install.ps1 -Root, a folder on a big Windows disk seen as /mnt/<drive>/...):
# micromamba, the env «pixal3d», pip cache, pinned sources, builds.
#   env: Python 3.10, CUDA 12.6 compiler + headers (conda), PyTorch 2.7.0 cu126 (NATTEN 0.21.0 has official wheels
#   only for torch 2.7), Pixal3D's requirements, NATTEN, utils3d (the Pixal3D author's pure-Python wheel, SHA-256
#   pinned), einops; built from pinned sources: FlexGEMM, CuMesh, o-voxel (TRELLIS.2), nvdiffrast 0.4.0.
# Shape only: no flash-attn (PyTorch SDPA), no MoGe (the views come with their cameras).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/wsl_env.sh" pixal3d
renice -n 15 $$ >/dev/null 2>&1 || true
S=$R/src
echo "== Pixal3D (WSL side) -> $R"

# ---- sources, one commit each
clone() {   # url dir sha [--recursive]
  local url=$1 dir=$2 sha=$3 rec=${4:-}
  [ -d $S/$dir/.git ] || git -c core.autocrlf=false clone $rec $url $S/$dir
  git -C $S/$dir fetch -q origin || true
  git -C $S/$dir checkout -q $sha
  [ -z "$rec" ] || git -C $S/$dir submodule update -q --init --recursive
  echo "  $dir $(git -C $S/$dir rev-parse --short HEAD)"
}
command -v git >/dev/null || { echo "git is needed inside WSL: sudo apt install git"; exit 1; }
command -v g++ >/dev/null || { echo "a C++ compiler is needed inside WSL: sudo apt install build-essential"; exit 1; }
clone https://github.com/TencentARC/Pixal3D.git Pixal3D f7cf38429b0bd264f1995f0f8743a88b1c728b94
clone https://github.com/microsoft/TRELLIS.2.git TRELLIS.2 75fbf0183001ed9876c8dbb35de6b68552ee08bd --recursive
clone https://github.com/JeffreyXiang/CuMesh.git CuMesh 12289e1062f0603f2f0d0771b02e1395d247f26f --recursive
clone https://github.com/JeffreyXiang/FlexGEMM.git FlexGEMM 6dd94a859c26ee8246888502eada3dd8ad85532e --recursive
clone https://github.com/valeoai/NAF.git NAF 37f2dfc180f2de53d98bd601109c0da0dd6b0f43
clone https://github.com/NVlabs/nvdiffrast.git nvdiffrast v0.4.0

# ---- the env
if [ ! -x $R/bin/micromamba ]; then
  curl -fsSL -o $R/bin/micromamba https://github.com/mamba-org/micromamba-releases/releases/download/2.10.0-0/micromamba-linux-64
  chmod +x $R/bin/micromamba
fi
[ -x $ENV_PREFIX/bin/python ] || micromamba create -y -p $ENV_PREFIX -c conda-forge python=3.10 pip git
[ -x $ENV_PREFIX/bin/nvcc ] || micromamba install -y -p $ENV_PREFIX -c nvidia/label/cuda-12.6.3 -c conda-forge \
  cuda-nvcc cuda-cudart-dev cuda-libraries-dev cuda-nvtx-dev cuda-cccl cuda-profiler-api cuda-nvrtc-dev
cd $R/tmp
python -m pip install -q --upgrade pip wheel setuptools
python -c "import torch" 2>/dev/null || python -m pip install torch==2.7.0 torchvision==0.22.0 --index-url https://download.pytorch.org/whl/cu126
python -m pip install -q pillow==12.0.0 imageio==2.37.2 imageio-ffmpeg==0.6.0 tqdm==4.67.1 easydict==1.13 \
  opencv-python-headless==4.12.0.88 trimesh==4.10.1 transformers==4.57.3 zstandard==0.25.0 kornia==0.8.2 \
  timm==1.0.22 diffusers==0.37.1 accelerate==1.13.0 plyfile==1.1.3 ninja scipy safetensors huggingface_hub \
  "numpy<2.3" psutil einops==0.8.1 moderngl
python -c "import natten" 2>/dev/null || python -m pip install "natten==0.21.0+torch270cu126" -f https://whl.natten.org
if ! python -c "import utils3d" 2>/dev/null; then
  W=$S/dl/utils3d-0.0.2-py3-none-any.whl
  mkdir -p $S/dl
  [ -f $W ] || curl -fsSL -o $W https://github.com/LDYang694/Storages/releases/download/20260430/utils3d-0.0.2-py3-none-any.whl
  echo "ff63440827d6933807dd06c8a5a2db7e51fd5f33c7f3dddcc766a80e0f419252  $W" | sha256sum -c -
  python -m pip install --no-deps $W
  # the wheel carries its author's compiled .pyc files: dropped, Python compiles the .py sources itself
  find "$(python -c 'import utils3d,os;print(os.path.dirname(utils3d.__file__))')" -name __pycache__ -type d -prune -exec rm -r {} +
fi
build() {   # import-name source-dir
  python -c "import torch, $1" 2>/dev/null && { echo "  have $1"; return; }
  python -m pip install --no-build-isolation --no-deps -v $2 > $R/tmp/build_$1.log 2>&1 || { tail -40 $R/tmp/build_$1.log; exit 1; }
  echo "  built $1"
}
build flex_gemm $S/FlexGEMM
build cumesh $S/CuMesh
build nvdiffrast $S/nvdiffrast
build o_voxel $S/TRELLIS.2/o-voxel
python - <<'EOF'
import torch, natten, flex_gemm, cumesh, o_voxel, utils3d, transformers, nvdiffrast.torch, einops
print("  torch", torch.__version__, "natten", natten.__version__, "transformers", transformers.__version__,
      "cuda", torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else "-")
EOF
echo "PIXAL3D_INSTALL_DONE"
