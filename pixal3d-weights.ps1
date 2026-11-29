# OPTIONAL (only for the Pixal3D engine; the rest of the app does not need it). Downloads the Pixal3D weights for
# «Make a model -> Pixal3D» (shape only, single picture and 4 views) and checks every file's SHA-256, then stores the
# shape flows as bf16 copies (the same model bit for bit, half the size, read twice as fast). Prints what it takes and
# the licences first. Resumable: just run again. Needs pixal3d-install.ps1 first (the bf16 step runs in WSL).
#   -Weights   folder for the Pixal3D shape weights (default: tool\config.json «pixal3d_weights», else <hf_home>\pixal3d)
#   -Dino      folder for DINOv3 (default: «pixal3d_dino», else <hf_home>\dinov3-vitl16-camenduru)
#              (hf_home: the Hugging Face cache of tool\config.json or HF_HOME; both folders are remembered in config.json)
#   -Yes       do not ask before downloading
#   -KeepF32   keep the float32 originals after the bf16 copies are made (else they are deleted: the flows 33 GB -> 16.5 GB)
#   -Distro    the WSL distribution (default: the one pixal3d-install.ps1 used)
param([string] $Weights = '', [string] $Dino = '', [switch] $Yes, [switch] $KeepF32, [string] $Distro = '')
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'tool\pixal3d\config.ps1')
$root = Get-P3Root
if (-not $root) { throw 'the engine is not installed yet: pixal3d-install.ps1 -Root <folder> first' }
$hf = Get-P3Setting 'hf_home'
if (-not $hf) { $hf = $env:HF_HOME }
if (-not $Weights) { $Weights = Get-P3Setting 'pixal3d_weights' }
if (-not $Weights -and $hf) { $Weights = Join-Path $hf 'pixal3d' }
if (-not $Dino) { $Dino = Get-P3Setting 'pixal3d_dino' }
if (-not $Dino -and $hf) { $Dino = Join-Path $hf 'dinov3-vitl16-camenduru' }
if (-not ($Weights -and $Dino)) { throw 'give -Weights <folder> -Dino <folder> (on a big disk: 35.6 GB to download)' }
if (-not $Distro) { $Distro = Get-P3Setting 'pixal3d_distro' }
if (-not $Distro) { $Distro = 'Ubuntu' }
$ErrorActionPreference = 'Continue'   # curl's exit code is not trusted: every file is judged by its hash
$ProgressPreference = 'SilentlyContinue'
$p3 = [IO.Path]::GetFullPath($Weights)
$dino = [IO.Path]::GetFullPath($Dino)
$naf = Join-Path $root 'torch-home\hub\checkpoints'   # TORCH_HOME of tool\pixal3d\wsl_env.sh: NAF is read by torch.hub
$hfP3 = 'https://huggingface.co/TencentARC/Pixal3D/resolve/main'
$hfDino = 'https://huggingface.co/camenduru/dinov3-vitl16-pretrain-lvd1689m/resolve/main'
# path -> sha256, bytes, url, folder
$files = [ordered]@{}
function Add-File($rel, $sha, $size, $url, $dir) { $files[$rel] = @($sha, $size, $url, $dir) }
foreach ($f in @(
        @('pipeline.json', '1647217de06e32477702d14895e826fea73497d94537b809a53637f13482a237', 4068),
        @('pipeline_mv.json', '3bd8f005301423604aafbfab126639c675d7dc6968b8113271433f6593901715', 6036),
        @('ckpts/ss_flow_img_dit_1_3B_64_bf16.json', '2b3ef4c63b72a3de8adf745bd9d9d36b7960bdd7ba3740a6fa4d18fea6c475dd', 503),
        @('ckpts/ss_flow_img_dit_1_3B_64_bf16.safetensors', '6d0147bb347eb61fa81c304cc68c7fd69d447e91870357a549b47e1d0fd77242', 5359822584),
        @('ckpts/ss_flow_img_dit_1_3B_64_bf16_mv.json', '2b3ef4c63b72a3de8adf745bd9d9d36b7960bdd7ba3740a6fa4d18fea6c475dd', 503),
        @('ckpts/ss_flow_img_dit_1_3B_64_bf16_mv.safetensors', 'e7ce63050e317cff70ed2c6dfcc549e668cd948c47347f31985fd4996b4ce5a6', 5359822584),
        @('ckpts/slat_flow_img2shape_dit_1_3B_512_bf16.json', '2f7b736e8535aae96e7c41e8d123c24a14ee809fc25bea76eeac72643d21b997', 535),
        @('ckpts/slat_flow_img2shape_dit_1_3B_512_bf16.safetensors', '63569838c1da93f010e2fa805b202ecf802cc758830230abac202a81b70e5b45', 5546764048),
        @('ckpts/slat_flow_img2shape_dit_1_3B_512_bf16_mv.json', '2f7b736e8535aae96e7c41e8d123c24a14ee809fc25bea76eeac72643d21b997', 535),
        @('ckpts/slat_flow_img2shape_dit_1_3B_512_bf16_mv.safetensors', '043a0d7fc7ee81792fcb22f836c91f5aaf69f4fda15e25c38488db13dd7b77ec', 5546764048),
        @('ckpts/slat_flow_img2shape_dit_1_3B_1024_bf16.json', 'f47fca56311959a643e8cfd2750229a2c53cbab0027406d8426cd564ce4fb5bc', 535),
        @('ckpts/slat_flow_img2shape_dit_1_3B_1024_bf16.safetensors', '3e6d1df0e62bc5bc863320d1d63d6b996235eef4abb8b851e878c88f316369f1', 5546764048),
        @('ckpts/slat_flow_img2shape_dit_1_3B_1024_bf16_mv.json', 'f47fca56311959a643e8cfd2750229a2c53cbab0027406d8426cd564ce4fb5bc', 535),
        @('ckpts/slat_flow_img2shape_dit_1_3B_1024_bf16_mv.safetensors', '37b75c8f0f089a7e3e825dec035ac83b9c989efd14d0c8ada6a620d2be561c71', 5546764048),
        @('ckpts/ss_dec_conv3d_16l8_fp16.json', '646781293f1cda74720de85d1cef50a957fb4aebd9a4bd014e454e32f2330ac5', 245),
        @('ckpts/ss_dec_conv3d_16l8_fp16.safetensors', '1c76d4a40519aa2d711cc263a8404105231ac26db31d946bed48b84fee79009a', 147591972),
        @('ckpts/shape_dec_next_dc_f16c32_fp16.json', '5f1b856dffce79466fb18f5f0eefc08f08c673b24b3c05b20359c0b6d318a209', 678),
        @('ckpts/shape_dec_next_dc_f16c32_fp16.safetensors', 'e3b718d3e43e4f8780e9a24ac6fff231811a67e3b058e336e10fe654c911d581', 948490494))) {
    Add-File $f[0] $f[1] $f[2] "$hfP3/$($f[0])" $p3
}
foreach ($f in @(
        @('config.json', '135ecd23e34a70b6fbed8b083fdecb319b7e3a54e3d849258bbe4ddcf1783bb5', 745),
        @('preprocessor_config.json', '960c41d1f3a7778b936365769a2d90550b318a6c0a53a0296957adacfe5e0dd7', 585),
        @('model.safetensors', 'dcb2e45127cccbf1601e5f42fef165eea275c8e5213197e8dcf3f48822718179', 1212559808),
        @('LICENSE.md', '25d122eb8f5b880fd23c736fb6ea8018ee45c12237e00b8a86d14c653904999e', 7503))) {
    Add-File "dinov3/$($f[0])" $f[1] $f[2] "$hfDino/$($f[0])" $dino
}
Add-File 'naf_release.pth' 'c096c1ab2217a5c3ac136365f721685e2201379cb69d509cfb0261183847c98f' 2664431 'https://github.com/valeoai/NAF/releases/download/model/naf_release.pth' $naf

function Local-Path($rel, $dir) { Join-Path $dir (($rel -replace '^dinov3/', '') -replace '/', '\') }
function Bf16-Path($rel) { if ($rel -match '^ckpts/(.*_bf16(_mv)?\.safetensors)$') { Join-Path "$p3\ckpts_bf16" $Matches[1] } else { $null } }
$total = 0; $need = 0
foreach ($rel in $files.Keys) {
    $sha, $size, $url, $dir = $files[$rel]
    $total += $size
    $b = Bf16-Path $rel
    if (-not ((Test-Path (Local-Path $rel $dir)) -or ($b -and (Test-Path $b)))) { $need += $size }
}
Write-Output "Pixal3D, shape only (single picture + 4 views):"
Write-Output "  TencentARC/Pixal3D  shape flows + decoders  $([math]::Round(($total - 1212559808 - 2664431) / 1GB, 1)) GB  licence MIT"
Write-Output "  DINOv3 ViT-L/16 (camenduru mirror of facebook/dinov3-vitl16-pretrain-lvd1689m; the same network as the"
Write-Output "    DINOv3 inside the TRELLIS.2 weights, checked layer by layer)  1.1 GB  licence: Meta DINOv3 License"
Write-Output "  valeoai/NAF feature upsampler  2.5 MB  licence Apache-2.0"
Write-Output "  -> $p3, $dino, $naf"
Write-Output "  total $([math]::Round($total / 1GB, 1)) GB, still to download $([math]::Round($need / 1GB, 1)) GB; after the bf16 copies about 19 GB stay (-KeepF32: 52 GB)"
if (-not $Yes -and $need -gt 0) {
    $a = Read-Host 'Download? [y/N]'
    if ($a -notmatch ('^(y|yes|' + [char]0x0434 + '|' + [char]0x0434 + [char]0x0430 + ')$')) { Write-Output 'Nothing downloaded.'; exit 1 }
}
$bad = @()
foreach ($rel in $files.Keys) {
    $sha, $size, $url, $dir = $files[$rel]
    $path = Local-Path $rel $dir
    $b = Bf16-Path $rel
    if ($b -and (Test-Path $b) -and -not (Test-Path $path)) { Write-Output "bf16 copy $rel"; continue }
    New-Item -ItemType Directory -Force (Split-Path $path) | Out-Null
    $ok = { (Test-Path $path) -and (Get-Item $path).Length -eq $size -and (Get-FileHash $path -Algorithm SHA256).Hash -eq $sha }
    if (& $ok) { Write-Output "ok        $rel"; continue }
    Write-Output "download  $rel ($([math]::Round($size / 1GB, 2)) GB)"
    curl.exe -L --fail --retry 5 --retry-delay 5 -C - -s -S -o $path $url
    if (-not (& $ok)) {
        if (Test-Path $path) { Remove-Item $path -Confirm:$false }   # a broken or changed file: the next run fetches it again
        $bad += $rel
        Write-Output "BAD SHA-256 $rel (removed)"
    }
}
if ($bad) { throw "not verified: $($bad -join ', ') - run again" }

# the bf16 copies (inside WSL: they need the Pixal3D sources and torch)
$wslTool = ConvertTo-WslPath (Join-Path $PSScriptRoot 'tool\pixal3d')
$wslP3 = ConvertTo-WslPath $p3
$cmd = "export P3_ROOT='$(ConvertTo-WslPath $root)' && source '$wslTool/wsl_env.sh' pixal3d && python '$wslTool/convert_bf16.py' '$wslP3/ckpts' '$wslP3/ckpts_bf16' --check"
wsl.exe -d $Distro -- bash -c $cmd
if ($LASTEXITCODE -ne 0) { throw 'the bf16 copies failed (is the engine installed? pixal3d-install.ps1)' }
if (-not $KeepF32) {
    Get-ChildItem "$p3\ckpts_bf16\*.safetensors" | ForEach-Object {
        $orig = Join-Path "$p3\ckpts" $_.Name
        if (Test-Path $orig) { Remove-Item $orig -Confirm:$false; Write-Output "float32 original removed: $($_.Name)" }
    }
}
Set-P3Settings @{ pixal3d_weights = ($p3 -replace '\\', '/'); pixal3d_dino = ($dino -replace '\\', '/') }
Write-Output 'tool\config.json: pixal3d_weights, pixal3d_dino set'
Write-Output "WEIGHTS_DONE $p3"
