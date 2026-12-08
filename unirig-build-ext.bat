@echo off
rem torch_scatter / torch_cluster are built from source here (no prebuilt wheel for this torch).
rem CPU-only on purpose: UniRig's Windows patch falls back to CPU kernels for them.
rem unirig-install.ps1 sets SF3D_UNIRIG_ENV, SF3D_VCVARS and TMP; run on its own it uses the original machine's layout.
if not defined SF3D_VCVARS set "SF3D_VCVARS=C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
if not defined SF3D_UNIRIG_ENV set "SF3D_UNIRIG_ENV=D:\conda\envs\unirig"
call "%SF3D_VCVARS%" || exit /b 1
set "ENVDIR=%SF3D_UNIRIG_ENV%"
set "PATH=%ENVDIR%;%ENVDIR%\Scripts;%PATH%"
set "DISTUTILS_USE_SDK=1"
set "FORCE_CUDA=0"
set "MAX_JOBS=4"
"%ENVDIR%\python.exe" -m pip install --no-build-isolation --no-cache-dir torch_scatter==2.1.2 torch_cluster==1.6.3 || exit /b 1
"%ENVDIR%\python.exe" -c "import torch, torch_scatter, torch_cluster; print('EXT_OK', torch.__version__)"
