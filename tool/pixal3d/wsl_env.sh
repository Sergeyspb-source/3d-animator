# Environment of the Pixal3D engine inside WSL (Linux). Everything under P3_ROOT on a Windows disk (/mnt/<drive>/...),
# never on the WSL system disk (that one lives on C:).
#   source tool/pixal3d/wsl_env.sh [env-name]
# P3_ROOT (required): micromamba, envs, pip cache, sources, temp. The app passes it from tool/config.json
# «pixal3d_root», pixal3d-install.ps1 from -Root. P3_WEIGHTS / P3_DINO (shape weights, DINOv3): «pixal3d_weights»,
# «pixal3d_dino» - needed by shape.py only, not by the install.
: "${P3_ROOT:?P3_ROOT is not set (pixal3d-install.ps1 and the app pass it)}"
export P3_ROOT
export R=$P3_ROOT
export MAMBA_ROOT_PREFIX=$R
export CONDA_PKGS_DIRS=$R/pkgs
export PIP_CACHE_DIR=$R/pip-cache
export TMPDIR=$R/tmp
export HF_HOME=${HF_HOME:-$R/hf-cache}
export HF_HUB_DISABLE_SYMLINKS_WARNING=1
export TORCH_HOME=$R/torch-home
export XDG_CACHE_HOME=$R/cache
export TORCH_CUDA_ARCH_LIST=${TORCH_CUDA_ARCH_LIST:-8.9}   # RTX 40xx; 8.6 for RTX 30xx, 12.0 for RTX 50xx
export MAX_JOBS=${MAX_JOBS:-4}
export P3_SRC=${P3_SRC:-$R/src/Pixal3D}
export P3_NAF=${P3_NAF:-$R/src/NAF}
export P3_WEIGHTS=${P3_WEIGHTS:-}
export P3_DINO=${P3_DINO:-}
mkdir -p $R/bin $R/tmp $R/src $R/pkgs $R/pip-cache $R/torch-home $R/cache
if [ -n "${1:-}" ]; then
  export ENV_PREFIX=$R/envs/$1
  export PATH=$ENV_PREFIX/bin:$R/bin:$PATH
  export CUDA_HOME=$ENV_PREFIX
  # conda keeps cuda.h / libcudart under targets/: the host compiler (g++) must see them too
  export CPATH=$ENV_PREFIX/targets/x86_64-linux/include:${CPATH:-}
  export LIBRARY_PATH=$ENV_PREFIX/targets/x86_64-linux/lib:$ENV_PREFIX/lib:${LIBRARY_PATH:-}
  export LD_LIBRARY_PATH=$ENV_PREFIX/lib:/usr/lib/wsl/lib:${LD_LIBRARY_PATH:-}
fi
