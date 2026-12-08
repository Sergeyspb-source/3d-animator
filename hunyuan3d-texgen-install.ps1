# The CUDA 12.1 compiler into the hunyuan env (from conda, nothing in Windows), then the two native parts of Hunyuan's
# texturing (custom_rasterizer, mesh_processor) built for this card. Needs Visual Studio 2022 Build Tools (C++).
$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot 'tool\install\common.ps1')
$P = Get-Sf3dPaths
Set-Sf3dEnv $P
$conda = Find-Conda
if (-not $conda) { throw 'conda is not found: install Miniconda (install.bat does it) or open an Anaconda prompt' }
if (-not (Test-Path $P.HunyuanPy)) { throw "no hunyuan env ($($P.HunyuanEnv)): run hunyuan3d-install.ps1 first" }
if (-not (Test-Path "$($P.HunyuanEnv)\bin\nvcc.exe")) {
    Invoke-Native 'conda install nvcc' { & $conda install -y -q -p $P.HunyuanEnv @CondaCuda cuda-nvcc cuda-cudart-dev cuda-libraries-dev }
}
if (-not (Test-Path "$($P.HunyuanEnv)\bin\nvcc.exe")) { Write-Output 'NVCC_MISSING'; exit 1 }
$vcvars = Find-VcVars
if (-not $vcvars) { throw 'Visual Studio 2022 C++ build tools are not found (install.bat installs them)' }
# hunyuan3d-texgen-build.bat reads these
$env:SF3D_HY_ENV = $P.HunyuanEnv
$env:SF3D_HY_SRC = Join-Path $P.HunyuanSrc 'hy3dgen\texgen'
$env:SF3D_CUDA_ARCH = Get-GpuArch
$env:SF3D_VCVARS = $vcvars
Write-Output "building for CUDA architecture $($env:SF3D_CUDA_ARCH)"
Invoke-Native 'the texgen build' { cmd /c "`"$(Join-Path $PSScriptRoot 'hunyuan3d-texgen-build.bat')`"" }
Write-Output 'BUILD_FINISHED'
