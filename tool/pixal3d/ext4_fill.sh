#!/bin/bash
# pixal3d-ext4.ps1, step 3, inside the new distribution (as root): copies the Pixal3D env, sources, weights and DINOv3
# from /mnt/<drive> onto this distribution's ext4 disk under /opt/p3 and writes /opt/p3/binds for run.sh. The
# originals stay where they are (pixal3d-install.ps1 / pixal3d-weights.ps1 and the app's checks use them).
#   bash ext4_fill.sh <P3_ROOT> <P3_WEIGHTS> <P3_DINO> [binds]      (all /mnt/<drive>/... paths)
# «binds»: only (re)write /opt/p3/binds and /etc/wsl.conf (the copies are already there).
# Copying ~22 GB took 46 min on an NVMe: the env is 50k small files and 9P pays per file.
set -e
R="${1:?P3_ROOT}"; W="${2:?P3_WEIGHTS}"; D="${3:?P3_DINO}"; mode="${4:-all}"
[ "$(id -u)" = 0 ] || { echo "run as root (wsl -u root)"; exit 1; }
# no systemd (a faster start), root by default (run.sh lays the copies with mount --bind)
cat > /etc/wsl.conf <<'EOF'
[boot]
systemd=false

[user]
default=root

[network]
generateResolvConf=true
EOF
mkdir -p /opt/p3
if [ "$mode" != "binds" ]; then
  t() { local s=$(date +%s); "$@"; echo "  $(( $(date +%s) - s )) s: ${*: -2:1}"; }
  rm -rf /opt/p3/env /opt/p3/src /opt/p3/w /opt/p3/dino
  mkdir -p /opt/p3/w/ckpts /opt/p3/w/ckpts_bf16
  t cp -a "$R/envs/pixal3d" /opt/p3/env
  t cp -a "$R/src" /opt/p3/src
  t cp -a "$D" /opt/p3/dino
  cp -a "$W"/*.json /opt/p3/w/
  cp -a "$W"/ckpts/*.json /opt/p3/w/ckpts/
  cp -a "$W"/ckpts_bf16/*.json /opt/p3/w/ckpts_bf16/ 2>/dev/null || true
  # what shape.py reads: the bf16 flows (multi- and single-view; the fp32 ckpts/ flows are only their source) + the
  # fp16 decoders
  t cp -a "$W"/ckpts_bf16/*.safetensors /opt/p3/w/ckpts_bf16/
  for n in ss_dec_conv3d_16l8_fp16 shape_dec_next_dc_f16c32_fp16; do cp -a "$W/ckpts/$n.safetensors" /opt/p3/w/ckpts/; done
fi
for p in env src w dino; do [ -d "/opt/p3/$p" ] || { echo "no /opt/p3/$p: run without «binds» first"; exit 2; }; done
printf '%s\t%s\n' /opt/p3/env "$R/envs/pixal3d" /opt/p3/src "$R/src" /opt/p3/w "$W" /opt/p3/dino "$D" > /opt/p3/binds
cat /opt/p3/binds
du -sh /opt/p3/* 2>/dev/null
df -h / | tail -1
