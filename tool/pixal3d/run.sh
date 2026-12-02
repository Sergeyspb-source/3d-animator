#!/bin/bash
# One Pixal3D shape run inside WSL (called by tool/pixal3d_engine.py): bash run.sh <shape.py args...>
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# The ext4 copy (pixal3d-ext4.ps1): in that distribution the env, sources and weights also lie on its own Linux disk
# (a file on a Windows disk, not on C:). /opt/p3/binds lists «copy<TAB>original path»; each copy is laid over the
# /mnt/<drive> path everything else uses. Read through /mnt/<drive> (9P) every run re-read 50k files and 10 GB of
# weights at ~120 MB/s: 443 s -> 157 s per run (docs/Solve problems/2026-12-02_cold-start). Elsewhere: nothing.
if [ -f /opt/p3/binds ] && [ "$(id -u)" = 0 ]; then
  while IFS=$'\t' read -r src dst; do
    [ -n "$src" ] && [ -d "$src" ] && [ -d "$dst" ] && { mountpoint -q "$dst" || mount --bind "$src" "$dst"; }
  done < /opt/p3/binds
fi
source "$HERE/wsl_env.sh" pixal3d
export PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
exec python -u "$HERE/shape.py" "$@"
