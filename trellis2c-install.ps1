# OPTIONAL: trellis2.c `trellis2-texture-mesh` for «Models -> Improve -> Texture the finished model»: new colour from
# the front picture painted on the model's OWN shape (TRELLIS.2's texturing), baked into the model's unwrap - the
# geometry, skeleton, skin and clips stay. Builds Wimacs/trellis2.c v0.1.0 (MIT) FROM SOURCE (no prebuilt exe):
#   - CUDA from the hunyuan env (its nvcc 12.x, the same toolkit trellis.cpp is built with), VS 2022 Build Tools, CMake;
#   - its Vulkan texture baker needs Vulkan headers (Khronos Vulkan-Headers, pinned tag), glslc (conda-forge shaderc,
#     env «t2cbuild», build time only) and an import library made from the driver's own System32\vulkan-1.dll;
# then the weights (SHA-256 checked): from microsoft/TRELLIS.2-4B (MIT) only the texturing parts (~4 GB: shape encoder,
# texture flow 512, texture decoder, configs) + model.json from the sources; DINOv3 ViT-L/16 (1.2 GB, gated: Meta's
# DINOv3 License - accept it on Hugging Face with the account whose token is in -Token).
#   -Root   where the build and sources go (default D:\conda\t2c)
#   -Model  the TRELLIS.2 texturing weights (default <hf_home>\trellis2-4b);  -Dino  (default <hf_home>\dinov3-vitl16-official)
#   -Token  a text file with a Hugging Face token (read for the DINOv3 download only, never stored)
# Writes t2c_exe, t2c_model, t2c_dino into tool\config.json. Never used: BiRefNet / RMBG-2.0 (non-commercial) - the app
# passes its own cut-out with --image-prepared.
param([string] $Root = 'D:\conda\t2c', [string] $Model = '', [string] $Dino = '', [string] $Token = '', [switch] $SkipBuild)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'tool\pixal3d\config.ps1')
$hf = Get-P3Setting 'hf_home'
if (-not $hf) { $hf = 'D:\conda\hf' }
if (-not $Model) { $Model = Join-Path $hf 'trellis2-4b' }
if (-not $Dino) { $Dino = Join-Path $hf 'dinov3-vitl16-official' }
$hy = 'D:\conda\envs\hunyuan'   # (the CUDA toolkit the app's other native builds use)
$conda = (Get-Command conda.exe -ErrorAction SilentlyContinue).Source
if (-not $conda) { $conda = Join-Path $env:USERPROFILE 'miniconda3\Scripts\conda.exe' }
$vcvars = 'C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat'
New-Item -ItemType Directory -Force $Root | Out-Null
$src = Join-Path $Root 'src'
if (-not $SkipBuild) {
    Write-Output '1/4 sources: trellis2.c v0.1.0 (+ ggml, meshoptimizer, eigen, raylib), Vulkan-Headers vulkan-sdk-1.4.363.0'
    if (-not (Test-Path (Join-Path $src '.git'))) {
        git -c core.autocrlf=false clone -q --branch v0.1.0 --recurse-submodules --shallow-submodules https://github.com/Wimacs/trellis2.c.git $src
    }
    if ((git -C $src rev-parse HEAD) -ne 'd0dc0394a2cd3352c612a80694f7816919ffc40c') { throw 'trellis2.c is not at v0.1.0 (d0dc039)' }
    $vkh = Join-Path $Root 'vkheaders'
    if (-not (Test-Path $vkh)) { git -c advice.detachedHead=false clone -q --depth 1 --branch vulkan-sdk-1.4.363.0 https://github.com/KhronosGroup/Vulkan-Headers.git $vkh }
    Write-Output '2/4 glslc (conda-forge shaderc, env t2cbuild) and vulkan-1.lib from the driver DLL'
    $env:CONDA_PKGS_DIRS = 'D:\conda\pkgs'
    if (-not (Test-Path 'D:\conda\envs\t2cbuild\Library\bin\glslc.exe')) {
        & $conda create -y -q -p 'D:\conda\envs\t2cbuild' -c conda-forge --override-channels shaderc
    }
    $lib = Join-Path $Root 'vklib'
    New-Item -ItemType Directory -Force $lib | Out-Null
    $bat = Join-Path $lib 'mklib.bat'
    @"
@echo off
call "$vcvars" >nul || exit /b 1
cd /d "$lib"
dumpbin /exports C:\Windows\System32\vulkan-1.dll > exports.txt || exit /b 2
echo LIBRARY vulkan-1> vulkan-1.def
echo EXPORTS>> vulkan-1.def
for /f "skip=19 tokens=4" %%a in (exports.txt) do echo %%a>> vulkan-1.def
lib /nologo /def:vulkan-1.def /machine:x64 /out:vulkan-1.lib || exit /b 3
"@ | Set-Content -Encoding ascii $bat
    cmd /c $bat
    if ($LASTEXITCODE -ne 0) { throw 'vulkan-1.lib was not made (is the NVIDIA driver installed?)' }
    Write-Output '3/4 build trellis2-texture-mesh (CUDA, sm_89 by default; ~15 min)'
    $arch = (& nvidia-smi --query-gpu=compute_cap --format=csv,noheader | Select-Object -First 1).Trim() -replace '\.', ''
    $b = Join-Path $Root 'build.bat'
    @"
@echo off
set TMP=D:\conda\tmp
set TEMP=D:\conda\tmp
call "$vcvars" >nul
set CUDA_PATH=$hy
set PATH=$hy\bin;D:\conda\envs\t2cbuild\Library\bin;C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\Common7\IDE\CommonExtensions\Microsoft\CMake\Ninja;%PATH%
cmake -S "$src" -B "$Root\build" -G Ninja -DCMAKE_BUILD_TYPE=Release -DTRELLIS2_C_BACKEND=cuda -DTRELLIS2_C_BUILD_TESTS=OFF -DTRELLIS2_C_BUILD_RAYLIB_VIEWER=OFF -DGGML_OPENMP=OFF -DCMAKE_CUDA_ARCHITECTURES=$arch -DCMAKE_CUDA_COMPILER=$($hy -replace '\\','/')/bin/nvcc.exe -DCUDAToolkit_ROOT=$($hy -replace '\\','/') "-DCMAKE_CUDA_FLAGS=-allow-unsupported-compiler -D_ALLOW_COMPILER_AND_STL_VERSION_MISMATCH" -DVulkan_INCLUDE_DIR=$($vkh -replace '\\','/')/include -DVulkan_LIBRARY=$($lib -replace '\\','/')/vulkan-1.lib -DVulkan_GLSLC_EXECUTABLE=D:/conda/envs/t2cbuild/Library/bin/glslc.exe || exit /b 2
cmake --build "$Root\build" --target trellis2-texture-mesh -j 8 || exit /b 3
"@ | Set-Content -Encoding ascii $b
    cmd /c $b
    if ($LASTEXITCODE -ne 0) { throw 'the build failed: see the lines above' }
}
$exe = Join-Path $Root 'build\trellis2-texture-mesh.exe'
if (-not (Test-Path $exe)) { throw "no $exe" }
Write-Output '4/4 weights (TRELLIS.2 texturing parts ~4 GB, MIT; DINOv3 ViT-L/16 1.2 GB, Meta DINOv3 License) with SHA-256'
$py = 'D:\conda\envs\sf3d\python.exe'
& $py -I (Join-Path $PSScriptRoot 'tool\t2c_weights.py') $Model $Dino $Token (Join-Path $src 'models\trellis2\model.json')
if ($LASTEXITCODE -ne 0) { throw 'weights failed: a 403 on DINOv3 = its terms not accepted (yet) on that account' }
Set-P3Settings @{ t2c_exe = $exe; t2c_model = $Model; t2c_dino = $Dino }
Write-Output "tool\config.json: t2c_exe, t2c_model, t2c_dino written. «Texture the finished model» is on at once."
