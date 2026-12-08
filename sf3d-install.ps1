# Installs the main environment «sf3d»: the interface's server, Stable Fast 3D, materials and the glue code. Everything
# goes to the engines' folder (tool\config.json «deps_root», see tool\install\common.ps1), nothing to C: but conda's
# own small files. Resumable: run it again, finished parts are skipped. ~20-40 min, ~9 GB.
# Needs Miniconda, Git, Visual Studio 2022 Build Tools (C++) and an NVIDIA driver; install.bat checks and installs them.
# The CUDA 12.1 compiler comes from conda into the env itself: no CUDA Toolkit is installed in Windows.
param([switch] $SkipBuild)
$ErrorActionPreference = 'Continue'   # git, conda and pip write progress to stderr; exit codes are checked (Invoke-Native)
. (Join-Path $PSScriptRoot 'tool\install\common.ps1')
$P = Get-Sf3dPaths
Set-Sf3dEnv $P
$conda = Find-Conda
if (-not $conda) { throw 'conda is not found: install Miniconda (install.bat does it) or open an Anaconda prompt' }
$env_ = $P.Sf3dEnv; $py = $P.Sf3dPy; $src = $P.Sf3dSrc
$sf3dCommit = 'ff21fc491b4dc5314bf6734c7c0dabd86b5f5bb2'   # stable-fast-3d main, 2026-10 (the one the app is tested with)

Write-Output "1/6 Stable Fast 3D sources -> $src"
if (-not (Test-Path "$src\.git")) { Invoke-Native 'git clone' { git clone -q https://github.com/Stability-AI/stable-fast-3d.git $src } }
if ((git -C $src rev-parse HEAD) -ne $sf3dCommit) {
    Invoke-Native 'git fetch' { git -C $src fetch -q origin }
    Invoke-Native 'git checkout' { git -C $src -c advice.detachedHead=false checkout -q $sf3dCommit }
}

Write-Output "2/6 conda environment $env_ (Python 3.10) and the CUDA 12.1 compiler"
Initialize-CondaEnv $conda $env_ '3.10'
if (-not (Test-Path "$env_\bin\nvcc.exe")) {
    Invoke-Native 'conda install nvcc' { & $conda install -y -q -p $env_ @CondaCuda cuda-nvcc cuda-cudart-dev cuda-libraries-dev }
}

Write-Output '3/6 PyTorch 2.4.1 for CUDA 12.1 (~2.5 GB)'
Invoke-Native 'pip torch' { & $py -m pip install --disable-pip-version-check --progress-bar off torch==2.4.1 torchvision==0.19.1 --index-url https://download.pytorch.org/whl/cu121 }
Invoke-Native 'pip setuptools' { & $py -m pip install --disable-pip-version-check --progress-bar off setuptools==69.5.1 wheel==0.48.0 ninja }

Write-Output '4/6 packages, the versions the app is tested with (tool\install\locks\sf3d.txt)'
Invoke-Native 'pip packages' { & $py -m pip install --disable-pip-version-check --progress-bar off --no-deps -r (Join-Path $P.Tool 'install\locks\sf3d.txt') }

if (-not $SkipBuild) {
    $arch = Get-GpuArch
    Write-Output "5/6 SF3D's native parts (texture_baker, uv_unwrapper), CUDA architecture $arch"
    $vcvars = Find-VcVars
    if (-not $vcvars) { throw 'Visual Studio 2022 C++ build tools are not found (install.bat installs them)' }
    $bat = Join-Path $P.Tmp 'sf3d_build.bat'
    @"
@echo off
call "$vcvars" >nul || exit /b 1
set "CUDA_HOME=$env_"
set "CUDA_PATH=$env_"
set "PATH=$env_\bin;$env_\Library\bin;$env_\Scripts;%PATH%"
set "TORCH_CUDA_ARCH_LIST=$arch"
set "USE_CUDA=1"
set "USE_NATIVE_ARCH=0"
set "DISTUTILS_USE_SDK=1"
set "NVCC_APPEND_FLAGS=-allow-unsupported-compiler -D_ALLOW_COMPILER_AND_STL_VERSION_MISMATCH"
set "MAX_JOBS=4"
"$py" -m pip install --disable-pip-version-check --progress-bar off --no-build-isolation --no-deps "$src\texture_baker" || exit /b 2
"$py" -m pip install --disable-pip-version-check --progress-bar off --no-build-isolation --no-deps "$src\uv_unwrapper" || exit /b 3
"@ | Set-Content -Encoding ascii $bat
    Invoke-Native 'the native build' { cmd.exe /c "`"$bat`"" }
}

Write-Output '6/6 Robust Weight Transfer parts (libigl, robust_laplacian) into tool\vendor\rwt\deps'
$deps = Join-Path $P.Tool 'vendor\rwt\deps'
if (-not (Test-Path (Join-Path $deps 'igl'))) {
    Invoke-Native 'pip rwt' { & $py -m pip install --disable-pip-version-check --progress-bar off --no-deps --target $deps libigl==2.6.1 robust_laplacian==1.0.0 }
}
Invoke-Native 'the check' { & $py -c "import torch, texture_baker, uv_unwrapper, fastapi, rembg; print('SF3D_ENV_OK torch', torch.__version__, 'cuda', torch.cuda.is_available())" }
Write-Output 'SF3D_INSTALL_DONE'
