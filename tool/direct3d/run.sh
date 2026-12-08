#!/bin/bash
# One Direct3D-V3 run inside the WSL distribution SF3D-D3 (called by tool/direct3d_engine.py): bash run.sh <d3run.py args>
# Everything it reads lies on that distribution's own Linux disk (/opt/d3: env, sources, weights - direct3d-install.ps1).
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
R=${D3_ROOT:-/opt/d3}
export PATH=$R/env/bin:/usr/lib/wsl/lib:/usr/local/bin:/usr/bin:/bin HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HOME=$R/hf \
       PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True TMPDIR=$R/tmp D3_SRC=$R/src D3_W=$R/w
mkdir -p $R/tmp
[ "${1:-}" = "--simplify" ] && { shift; exec python -u "$HERE/simplify.py" "$@"; }   # (no GPU: pyfqmr)
exec python -u "$HERE/d3run.py" "$@"
