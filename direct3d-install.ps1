# OPTIONAL: Direct3D-V3 «shape detail» (Models -> Improve, and the option after TRELLIS.2 / Pixal3D in Make a model).
# It gives an existing model's shape fine relief (rivets, mail, muscles, wood grain) that the app bakes into the model's
# normal map; shape only - the colour stays the model's own. Needs WSL2 and an NVIDIA card with 8 GB.
# Makes its own WSL distribution (Ubuntu 24.04, official image) whose Linux disk lies in -Root, then inside it:
# /opt/d3 = env (Python 3.12, PyTorch 2.14.1 cu130, CUDA 13.0 compiler from conda: ~10 GB), sources (Direct3D-V3,
# pinned commit), weights (~6 GB: int8 stage weights + DINOv3 ViT-H+). About 20 GB in -Root, 30-60 min.
#   -Root   a folder on a big disk (not C:), e.g. D:\conda\wsl\d3ext4
#   -Token  a text file with a Hugging Face token whose account accepted Meta's DINOv3 terms on
#           https://huggingface.co/facebook/dinov3-vith16plus-pretrain-lvd1689m (the file is read inside WSL for the
#           download only; the token is not stored anywhere)
#   -Name   the distribution (default SF3D-D3); written to tool\config.json «direct3d_distro»
#   -SkipWeights / -SkipEnv  only one half again
# Licences: Direct3D-V3 code and weights MIT (DreamTechAI); DINOv3 - Meta's DINOv3 License (not MIT). Never used:
# VecShape (Tencent FlashVDM code, not licensed in the EU/UK/South Korea), Qwen-Image (research licence), BiRefNet.
# Remove: wsl --unregister SF3D-D3, then delete -Root.
param([string] $Root = '', [string] $Token = '', [string] $Name = 'SF3D-D3', [switch] $SkipWeights, [switch] $SkipEnv)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'tool\pixal3d\config.ps1')   # (Set-P3Settings / ConvertTo-WslPath: generic config helpers)
if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) { throw 'WSL is not installed: wsl --install (admin), restart, run this again' }
$tool = ConvertTo-WslPath (Join-Path $PSScriptRoot 'tool\direct3d')
$list = (wsl.exe -l -q) -replace "`0", '' | ForEach-Object { $_.Trim() } | Where-Object { $_ }
if ($list -notcontains $Name) {
    if (-not $Root) { throw 'give -Root <folder on a big disk>, e.g. -Root D:\conda\wsl\d3ext4 (about 20 GB)' }
    $Root = [IO.Path]::GetFullPath($Root)
    if ($Root.Substring(0, 1) -eq 'C') { throw "-Root is on C: ($Root): put it on a big disk" }
    Write-Output "1/3 new WSL distribution '$Name' (Ubuntu 24.04), its disk in $Root"
    wsl.exe --install Ubuntu-24.04 --name $Name --location $Root --no-launch
    if ($LASTEXITCODE -ne 0) { throw 'wsl --install failed (WSL 2.4 or newer is needed: wsl --update)' }
    wsl.exe -d $Name -u root -- bash -c "printf '[user]\ndefault=root\n[boot]\nsystemd=false\n' > /etc/wsl.conf"
    wsl.exe --terminate $Name | Out-Null
} else {
    Write-Output "1/3 '$Name' is there already"
}
if (-not $SkipEnv) {
    Write-Output '2/3 env and sources inside it (30-40 min the first time)'
    wsl.exe -d $Name -u root -- bash "$tool/install_wsl.sh"
    if ($LASTEXITCODE -ne 0) { throw 'the env failed: see the lines above (run again to resume)' }
}
if (-not $SkipWeights) {
    if (-not $Token -or -not (Test-Path $Token)) { throw 'give -Token <file with a Hugging Face token> (DINOv3 is gated: accept its terms on Hugging Face first)' }
    Write-Output '3/3 weights (~6 GB)'
    wsl.exe -d $Name -u root -- bash "$tool/weights.sh" (ConvertTo-WslPath $Token)
    if ($LASTEXITCODE -ne 0) { throw 'weights failed: a 403 on DINOv3 = its terms not accepted (yet) on that account' }
}
Set-P3Settings @{ direct3d_distro = $Name }
Write-Output "tool\config.json: direct3d_distro = $Name. Direct3D-V3 is on in the app after its next start."
