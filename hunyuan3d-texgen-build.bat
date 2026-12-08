@echo off
rem Builds the two native extensions of Hunyuan3D texture generation inside the 'hunyuan' env.
rem nvcc 12.1 comes from conda (installed into the env), MSVC from Visual Studio 2022 Build Tools.
rem hunyuan3d-texgen-install.ps1 sets SF3D_HY_ENV, SF3D_HY_SRC, SF3D_CUDA_ARCH (8.9 RTX 40xx, 8.6 RTX 30xx,
rem 12.0 RTX 50xx), SF3D_VCVARS and TMP; run on its own it falls back to the original machine's layout.
if not defined SF3D_VCVARS set "SF3D_VCVARS=C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
if not defined SF3D_HY_ENV set "SF3D_HY_ENV=D:\conda\envs\hunyuan"
if not defined SF3D_HY_SRC set "SF3D_HY_SRC=%~dp0hunyuan3d-src\hy3dgen\texgen"
if not defined SF3D_CUDA_ARCH set "SF3D_CUDA_ARCH=8.9"
call "%SF3D_VCVARS%" || exit /b 1
set "ENVDIR=%SF3D_HY_ENV%"
set "CUDA_HOME=%ENVDIR%"
set "CUDA_PATH=%ENVDIR%"
set "PATH=%ENVDIR%\bin;%ENVDIR%\Library\bin;%ENVDIR%\Scripts;%PATH%"
set "TORCH_CUDA_ARCH_LIST=%SF3D_CUDA_ARCH%"
set "DISTUTILS_USE_SDK=1"
set "NVCC_APPEND_FLAGS=-allow-unsupported-compiler -D_ALLOW_COMPILER_AND_STL_VERSION_MISMATCH"
set "MAX_JOBS=4"
set "SRC=%SF3D_HY_SRC%"
nvcc --version || exit /b 1
cd /d "%SRC%\custom_rasterizer" || exit /b 1
"%ENVDIR%\python.exe" -m pip install --no-build-isolation --no-deps . || exit /b 1
cd /d "%SRC%\differentiable_renderer" || exit /b 1
"%ENVDIR%\python.exe" -m pip install --no-build-isolation --no-deps . || exit /b 1
rem torch first: the extensions load its CUDA DLLs
"%ENVDIR%\python.exe" -c "import torch, custom_rasterizer, mesh_processor; print('TEXGEN_EXT_OK')"
