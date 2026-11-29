#!/bin/bash
# One Pixal3D shape run inside WSL (called by tool/pixal3d_engine.py): bash run.sh <shape.py args...>
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/wsl_env.sh" pixal3d
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
exec python -u "$HERE/shape.py" "$@"
