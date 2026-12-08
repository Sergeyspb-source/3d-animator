# Builds TRELLIS.2 (trellis.cpp, MIT) from source into <engines' folder>\trellis: trellis-cli.exe + ggml DLLs, for the
# card's own CUDA architecture (nvidia-smi).
# Needs: VS 2022 Build Tools (C++), CMake, and the Hunyuan env (hunyuan3d-install.ps1) - its CUDA 12.1 toolkit
# (nvcc, cuBLAS) is used to compile, and its bin folder holds the CUDA runtime DLLs the app puts on PATH.
# The source is pinned to the commit that was tested on the RTX 4060 Laptop (2026-11-24). ~25 min. Run again to rebuild.
$ErrorActionPreference = 'Continue'   # git and cmake write progress to stderr; exit codes are checked below
. (Join-Path $PSScriptRoot 'tool\install\common.ps1')   # the engines' folder (tool\config.json «deps_root»)
$P = Get-Sf3dPaths
Set-Sf3dEnv $P
$tmp = $P.Tmp
$root = $P.TrellisRoot
$src = "$root\src"
$build = "$root\build"
$commit = '7c600c64b547fddb989c66df0b1cb045add788ed'   # pwilkin/trellis.cpp, 2026-11-24 (ggml submodule f8697b3)
$cuda = $P.HunyuanEnv                                    # CUDA 12.1 toolkit from conda (nvcc + cuBLAS)
$arch = (Get-GpuArch) -replace '\.', ''                  # 89 RTX 40xx, 86 RTX 30xx, 120 RTX 50xx

if (-not (Test-Path "$cuda\bin\nvcc.exe")) { throw "nvcc not found in $cuda\bin: install Hunyuan3D first (hunyuan3d-install.ps1, hunyuan3d-texgen-install.ps1)" }
$vs = Find-VsInstall
if (-not $vs) { throw 'Visual Studio 2022 C++ build tools not found' }
$ninja = "$vs\Common7\IDE\CommonExtensions\Microsoft\CMake\Ninja"
if (-not (Test-Path "$ninja\ninja.exe")) { $ninja = "$cuda\Scripts" }   # the hunyuan env has pip's ninja too

New-Item -ItemType Directory -Force $root | Out-Null
if (-not (Test-Path "$src\.git")) { git clone --no-checkout https://github.com/pwilkin/trellis.cpp $src }
git -C $src fetch --depth 1 origin $commit
git -C $src checkout --force $commit
if ($LASTEXITCODE -ne 0) { throw "could not check out $commit" }
git -C $src submodule update --init --depth 1
if ($LASTEXITCODE -ne 0) { throw 'could not fetch the ggml submodule' }

# cmd.exe for vcvars64; a .bat keeps the quoting of the paths with spaces simple
$bat = "$root\build_cuda.bat"
@"
@echo off
set "TMP=$tmp"
set "TEMP=$tmp"
call "$vs\VC\Auxiliary\Build\vcvars64.bat" >nul || exit /b 1
set "CUDA_PATH=$cuda"
set "PATH=$cuda\bin;$ninja;%PATH%"
cmake -S "$src" -B "$build" -G Ninja -DCMAKE_BUILD_TYPE=Release -DGGML_CUDA=ON -DGGML_OPENMP=OFF -DCMAKE_CUDA_ARCHITECTURES=$arch ^
  -DCMAKE_CUDA_COMPILER=$($cuda.Replace('\','/'))/bin/nvcc.exe -DCUDAToolkit_ROOT=$($cuda.Replace('\','/')) ^
  "-DCMAKE_CUDA_FLAGS=-allow-unsupported-compiler -D_ALLOW_COMPILER_AND_STL_VERSION_MISMATCH" || exit /b 2
cmake --build "$build" --target trellis-cli -j 8 || exit /b 3
"@ | Set-Content -Encoding ascii $bat
cmd.exe /c "`"$bat`""
if ($LASTEXITCODE -ne 0) { throw "build failed ($LASTEXITCODE), see the output above" }

Copy-Item "$build\trellis-cli.exe", "$build\ggml*.dll" $root -Force
Write-Output "INSTALL_DONE $root\trellis-cli.exe  (weights: trellis2-weights.ps1)"
