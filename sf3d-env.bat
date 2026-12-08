@echo off
rem Environment for SF3D: the sf3d conda env, caches and Hugging Face models in the engines' folder
rem (tool\config.json «deps_root», rules in tool\install\common.ps1; D:\conda on the original machine).
for /f "usebackq tokens=1,* delims==" %%a in (`powershell -NoProfile -ExecutionPolicy Bypass -Command ". '%~dp0tool\install\common.ps1'; $p = Get-Sf3dPaths; 'ENVDIR=' + $p.Sf3dEnv; 'HF_HOME=' + $p.HfHome; 'SF3D_TMP=' + $p.Tmp; 'PIP_CACHE_DIR=' + $p.PipCache"`) do set "%%a=%%b"
if not exist "%ENVDIR%\python.exe" (
  echo The sf3d environment is not installed ^(%ENVDIR%^): run install.bat first.
  exit /b 1
)
if not exist "%SF3D_TMP%" mkdir "%SF3D_TMP%"
set "PATH=%ENVDIR%;%ENVDIR%\Scripts;%ENVDIR%\bin;%ENVDIR%\Library\bin;%PATH%"
set "TMP=%SF3D_TMP%"
set "TEMP=%SF3D_TMP%"
cd /d "%~dp0sf3d-src"
