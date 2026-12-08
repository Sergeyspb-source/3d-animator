# Installs Hunyuan3D-2 (shape from several views, texturing) into its own env «hunyuan» in the engines' folder
# (tool\config.json «deps_root»). Resumable. Next: hunyuan3d-texgen-install.ps1, hunyuan3d-weights.ps1,
# hunyuan3d-texgen-weights.ps1 (install.bat runs them in this order).
$ErrorActionPreference = 'Continue'   # git, conda and pip write progress to stderr; exit codes are checked
. (Join-Path $PSScriptRoot 'tool\install\common.ps1')
$P = Get-Sf3dPaths
Set-Sf3dEnv $P
$conda = Find-Conda
if (-not $conda) { throw 'conda is not found: install Miniconda (install.bat does it) or open an Anaconda prompt' }
$env_ = $P.HunyuanEnv; $py = $P.HunyuanPy; $src = $P.HunyuanSrc
$commit = 'f8db63096c8282cb27354314d896feba5ba6ff8a'   # Hunyuan3D-2 main (the one the app is tested with)
$patch = Join-Path $PSScriptRoot 'patches\hunyuan3d-paint-safetensors.patch'

Write-Output "1/4 Hunyuan3D-2 sources -> $src (+ the local patch: the paint UNet from .safetensors)"
if (-not (Test-Path "$src\.git")) { Invoke-Native 'git clone' { git clone -q https://github.com/Tencent-Hunyuan/Hunyuan3D-2.git $src } }
if ((git -C $src rev-parse HEAD) -ne $commit) {
    Invoke-Native 'git fetch' { git -C $src fetch -q origin }
    Invoke-Native 'git checkout' { git -C $src -c advice.detachedHead=false checkout -q $commit }
}
git -C $src apply --reverse --check $patch 2>$null
if ($LASTEXITCODE -ne 0) { Invoke-Native 'git apply' { git -C $src apply $patch } }

Write-Output "2/4 conda environment $env_ (Python 3.10)"
Initialize-CondaEnv $conda $env_ '3.10'

Write-Output '3/4 PyTorch 2.4.1 for CUDA 12.1 (~2.5 GB)'
Invoke-Native 'pip torch' { & $py -m pip install --disable-pip-version-check --progress-bar off torch==2.4.1 torchvision==0.19.1 --index-url https://download.pytorch.org/whl/cu121 }

Write-Output '4/4 packages, the versions the app is tested with (tool\install\locks\hunyuan.txt), and hy3dgen'
Invoke-Native 'pip setuptools' { & $py -m pip install --disable-pip-version-check --progress-bar off setuptools==83.0.0 wheel==0.47.0 }
Invoke-Native 'pip packages' { & $py -m pip install --disable-pip-version-check --progress-bar off --no-deps -r (Join-Path $P.Tool 'install\locks\hunyuan.txt') }
Invoke-Native 'pip hy3dgen' { & $py -m pip install --disable-pip-version-check --progress-bar off -e $src --no-deps }
Invoke-Native 'the check' { & $py -c "import torch, hy3dgen; print('HUNYUAN_ENV_OK torch', torch.__version__, 'cuda', torch.cuda.is_available())" }
Write-Output 'INSTALL_DONE'
