# For Pixal3D (optional): the WSL distribution it is built in (default Ubuntu) gets git and a C/C++ compiler, installed
# as root inside WSL (no password asked), and the card is checked from inside it.
param([string] $Distro = 'Ubuntu')
$ErrorActionPreference = 'Continue'
if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) { throw 'WSL is not installed: in an administrator PowerShell run  wsl --install -d Ubuntu , restart Windows, open Ubuntu once' }
$list = (wsl.exe -l -q) -replace "`0", '' | ForEach-Object { $_.Trim() } | Where-Object { $_ }
if ($list -notcontains $Distro) { throw "no WSL distribution '$Distro' (have: $($list -join ', ')): wsl --install -d Ubuntu, then open Ubuntu once" }
Write-Output "1/2 git and build-essential in $Distro"
wsl.exe -d $Distro -u root -- bash -c 'export DEBIAN_FRONTEND=noninteractive; command -v git >/dev/null && command -v g++ >/dev/null || { apt-get update -q && apt-get install -y -q git build-essential; }'
if ($LASTEXITCODE -ne 0) { throw "apt-get in $Distro failed: see the lines above" }
Write-Output "2/2 the card inside $Distro"
$gpu = wsl.exe -d $Distro -- nvidia-smi --query-gpu=name --format=csv,noheader 2>$null
if (-not $gpu) { throw "the GPU is not visible inside WSL ($Distro): update the NVIDIA driver in Windows (no driver inside Linux)" }
Write-Output "WSL_PREP_DONE $gpu"
