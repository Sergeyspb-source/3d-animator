# OPTIONAL. Installs the Pixal3D engine («Make a model → Pixal3D: exact shape by 4 views») into WSL. The rest of the
# app does not need it and the main install never runs this. Pixal3D's pieces (NATTEN, TRELLIS.2's FlexGEMM / CuMesh /
# o-voxel) exist for Linux only, so it runs in WSL2 with the Windows NVIDIA driver. Everything it installs goes to the
# -Root folder on a Windows disk (seen in WSL as /mnt/<drive>/...), nothing to the WSL system disk (that one is on C:).
#   ~35-45 min (CUDA extensions are compiled), ~12 GB in -Root. Then: pixal3d-weights.ps1.
#   -Root     where the WSL env, sources and builds go, e.g. D:\conda\wsl (a big disk, not C:); remembered in
#             tool\config.json «pixal3d_root», so later runs need no -Root
#   -Distro   the WSL distribution (default Ubuntu; it needs git and build-essential: sudo apt install git build-essential)
#   -Arch     CUDA architecture of the card: 8.9 RTX 40xx, 8.6 RTX 30xx, 12.0 RTX 50xx (default: asked from nvidia-smi)
param([string] $Root = '', [string] $Distro = '', [string] $Arch = '')
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'tool\install\common.ps1')   # (+ tool\pixal3d\config.ps1)
if (-not $Arch) { $Arch = Get-GpuArch }
if (-not $Root) { $Root = Get-P3Root }
if (-not $Root) { throw 'give -Root <folder on a big disk>, e.g. -Root D:\conda\wsl (about 12 GB; it is remembered)' }
$Root = [IO.Path]::GetFullPath($Root)
$wslRoot = ConvertTo-WslPath $Root
if (-not $Distro) { $Distro = Get-P3Setting 'pixal3d_distro' }
if (-not $Distro) { $Distro = 'Ubuntu' }
if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    throw 'WSL is not installed. In an administrator PowerShell: wsl --install -d Ubuntu, restart, open Ubuntu once (user + password), then: sudo apt install git build-essential'
}
$list = (wsl.exe -l -q) -replace "`0", '' | Where-Object { $_.Trim() }
if ($list -notcontains $Distro) { throw "no WSL distribution '$Distro' (have: $($list -join ', ')); wsl --install -d Ubuntu" }
$gpu = wsl.exe -d $Distro -- nvidia-smi --query-gpu=name --format=csv,noheader 2>$null
if (-not $gpu) { throw "the GPU is not visible inside WSL ($Distro): update the NVIDIA driver" }
Write-Output "WSL $Distro, GPU: $gpu; installing into $Root ($wslRoot)"
New-Item -ItemType Directory -Force $Root | Out-Null
$wslTool = ConvertTo-WslPath (Join-Path $PSScriptRoot 'tool\pixal3d')
wsl.exe -d $Distro -- bash -c "P3_ROOT='$wslRoot' TORCH_CUDA_ARCH_LIST=$Arch bash '$wslTool/install_wsl.sh'"
if ($LASTEXITCODE -ne 0) { throw 'the WSL install failed: see the lines above (run again to resume)' }
Set-P3Settings @{ pixal3d_root = ($Root -replace '\\', '/'); pixal3d_distro = $Distro }
Write-Output "tool\config.json: pixal3d_root, pixal3d_distro set"
Write-Output 'Next: powershell -ExecutionPolicy Bypass -File pixal3d-weights.ps1'
