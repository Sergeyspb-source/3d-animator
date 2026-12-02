#!/bin/bash
# pixal3d-ext4.ps1, step 1: a small root filesystem of an existing distribution (the one Pixal3D was installed in),
# without /home and caches (~3 GB), as a tarball on a Windows disk. Reads only: nothing in that distribution changes.
#   wsl -d <distro> -u root -- bash ext4_rootfs.sh /mnt/d/.../rootfs.tar
set -e
out="${1:?out.tar}"
cd /
tar --numeric-owner --xattrs --acls -cpf "$out" \
  --exclude=./home/* --exclude=./root/* --exclude=./mnt/* --exclude=./proc/* --exclude=./sys/* --exclude=./dev/* \
  --exclude=./run/* --exclude=./tmp/* --exclude=./var/tmp/* --exclude=./var/cache/* --exclude=./var/log/* \
  --exclude=./var/lib/apt/lists/* --exclude=./usr/lib/wsl/* --exclude=./swap.img --exclude=./lost+found \
  --exclude=./snap/* --exclude=./var/lib/snapd/* . 2>&1 | grep -v "socket ignored\|file changed as we read it" || true
ls -la "$out"
