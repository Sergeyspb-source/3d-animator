# UniRig (auto-rigging) in its own env «unirig» in the engines' folder (tool\config.json «deps_root»). Uses the Windows
# support of UniRig's pull request #70 and the local low-memory configs (patches\unirig) for 8 GB cards. Resumable.
# Its weights (VAST-AI/UniRig) download on the first rig. Needs Visual Studio 2022 Build Tools (C++) for
# torch_scatter / torch_cluster (built from source, CPU: UniRig's Windows patch uses CPU kernels for them).
$ErrorActionPreference = 'Continue'   # git, conda and pip write progress to stderr; exit codes are checked
. (Join-Path $PSScriptRoot 'tool\install\common.ps1')
$P = Get-Sf3dPaths
Set-Sf3dEnv $P
$conda = Find-Conda
if (-not $conda) { throw 'conda is not found: install Miniconda (install.bat does it) or open an Anaconda prompt' }
$env_ = $P.UnirigEnv; $py = Join-Path $env_ 'python.exe'; $src = $P.UnirigSrc
$commit = 'bc95f6eeb158c4f05c4ef43a1ae3768454723283'   # pull request #70 (Windows support), the one the app is tested with

Write-Output "1/5 UniRig sources -> $src (pull request #70) + the low-memory configs"
if (-not (Test-Path "$src\.git")) { Invoke-Native 'git clone' { git clone -q https://github.com/VAST-AI-Research/UniRig.git $src } }
if ((git -C $src rev-parse HEAD) -ne $commit) {
    Invoke-Native 'git fetch' { git -C $src fetch -q origin pull/70/head:pr70 }
    Invoke-Native 'git checkout' { git -C $src -c advice.detachedHead=false checkout -q $commit }
}
Copy-Item -Recurse -Force (Join-Path $PSScriptRoot 'patches\unirig\configs\*') (Join-Path $src 'configs')

Write-Output "2/5 conda environment $env_ (Python 3.11)"
Initialize-CondaEnv $conda $env_ '3.11'

Write-Output '3/5 PyTorch 2.11 for CUDA 12.8 (~3 GB)'
Invoke-Native 'pip torch' { & $py -m pip install --disable-pip-version-check --progress-bar off torch==2.11.0 torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cu128 }

Write-Output '4/5 packages, the versions the app is tested with (tool\install\locks\unirig.txt)'
Invoke-Native 'pip setuptools' { & $py -m pip install --disable-pip-version-check --progress-bar off setuptools==78.1.0 wheel==0.47.0 }
Invoke-Native 'pip packages' { & $py -m pip install --disable-pip-version-check --progress-bar off --no-deps -r (Join-Path $P.Tool 'install\locks\unirig.txt') }

Write-Output '5/5 torch_scatter / torch_cluster from source (CPU, ~10 min) and the flash-attn shim'
& $py -c "import torch_scatter, torch_cluster" 2>$null
if ($LASTEXITCODE -ne 0) {
    $vcvars = Find-VcVars
    if (-not $vcvars) { throw 'Visual Studio 2022 C++ build tools are not found (install.bat installs them)' }
    $env:SF3D_UNIRIG_ENV = $env_; $env:SF3D_VCVARS = $vcvars
    Invoke-Native 'the torch_scatter build' { cmd /c "`"$(Join-Path $PSScriptRoot 'unirig-build-ext.bat')`"" }
}
Push-Location $src
Invoke-Native 'the flash-attn shim' { & $py install_flash_attn_shim.py }
Pop-Location
Invoke-Native 'the check' { & $py -c "import torch, spconv, torch_scatter, torch_cluster, lightning; print('UNIRIG_ENV_OK torch', torch.__version__, 'cuda', torch.cuda.is_available())" }
Write-Output 'UNIRIG_INSTALL_DONE'
