# Installs the Pixal3D engine («Make a model → Pixal3D: exact shape by 4 views») into WSL. Pixal3D's pieces (NATTEN,
# TRELLIS.2's FlexGEMM / CuMesh / o-voxel) exist for Linux only, so it runs in WSL2 with the Windows NVIDIA driver;
# everything it installs goes to D: (D:\conda\wsl = /mnt/d/conda/wsl), nothing to the WSL system disk.
#   ~35-45 min (CUDA extensions are compiled), ~12 GB on D:. Then: pixal3d-weights.ps1.
#   -Distro   the WSL distribution (default Ubuntu; it needs git and build-essential: sudo apt install git build-essential)
#   -Arch     CUDA architecture of the card: 8.9 RTX 40xx (default), 8.6 RTX 30xx, 12.0 RTX 50xx
param([string] $Distro = 'Ubuntu', [string] $Arch = '8.9')
$ErrorActionPreference = 'Stop'
if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) { throw 'WSL is not installed (wsl --install, then a restart)' }
$list = (wsl.exe -l -q) -replace "`0", '' | Where-Object { $_.Trim() }
if ($list -notcontains $Distro) { throw "no WSL distribution '$Distro' (have: $($list -join ', ')); wsl --install -d Ubuntu" }
$gpu = wsl.exe -d $Distro -- nvidia-smi --query-gpu=name --format=csv,noheader 2>$null
if (-not $gpu) { throw "the GPU is not visible inside WSL ($Distro): update the NVIDIA driver" }
Write-Output "WSL $Distro, GPU: $gpu"
$tool = (Join-Path $PSScriptRoot 'tool\pixal3d') -replace '\\', '/'
$wslTool = '/mnt/' + $tool.Substring(0, 1).ToLower() + $tool.Substring(2)
wsl.exe -d $Distro -- bash -c "TORCH_CUDA_ARCH_LIST=$Arch bash '$wslTool/install_wsl.sh'"
if ($LASTEXITCODE -ne 0) { throw 'the WSL install failed: see the lines above (run again to resume)' }
Write-Output 'Next: powershell -ExecutionPolicy Bypass -File pixal3d-weights.ps1'
