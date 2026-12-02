# OPTIONAL, after pixal3d-install.ps1 + pixal3d-weights.ps1: makes Pixal3D start ~3x faster by giving it its own WSL
# distribution whose Linux disk (ext4.vhdx) lies in -Root on a Windows disk (not C:). The Pixal3D env, sources,
# weights and DINOv3 are copied onto that disk; tool\pixal3d\run.sh lays the copies over the usual /mnt/<drive> paths,
# so nothing else changes. Why: WSL reads /mnt/<drive> through 9P (~120 MB/s, nothing cached), and every run re-read
# 50k env files and 10 GB of weights: on an RTX 4060 laptop 443 s -> 157 s for the first model after a break,
# 357 s -> 123 s for the next one (docs\Solve problems\2026-12-02_cold-start).
#   ~25 GB more in -Root (the originals stay: the app checks them, pixal3d-weights.ps1 updates them), ~45 min of
#   copying once (no download: the new distribution's system is a copy of the existing one, without /home).
#   -Root       the folder for the new distribution's disk, e.g. D:\conda\wsl\p3ext4 (a big disk, not C:)
#   -Name       the new distribution (default SF3D-P3); written to tool\config.json «pixal3d_distro»
#   -From       the distribution Pixal3D is installed in (default: «pixal3d_distro» of config.json, else Ubuntu)
#   -BindsOnly  the copies are already there: only rewrite /opt/p3/binds (after moving pixal3d_root / weights)
#   -Refill     copy the env, sources and weights again (after pixal3d-install.ps1 / pixal3d-weights.ps1 changed them)
# Back to the old way: tool\config.json «pixal3d_distro» = the old name; remove: wsl --unregister <Name>.
param([string] $Root = '', [string] $Name = 'SF3D-P3', [string] $From = '', [switch] $BindsOnly, [switch] $Refill)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'tool\pixal3d\config.ps1')
if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) { throw 'WSL is not installed (see pixal3d-install.ps1)' }
$p3root = Get-P3Root
$weights = Get-P3Setting 'pixal3d_weights'
$dino = Get-P3Setting 'pixal3d_dino'
if (-not ($p3root -and $weights -and $dino)) { throw 'Pixal3D is not set up yet: pixal3d-install.ps1, then pixal3d-weights.ps1' }
if (-not $From) { $From = Get-P3Setting 'pixal3d_distro' }
if (-not $From -or $From -eq $Name) { $From = 'Ubuntu' }
$list = (wsl.exe -l -q) -replace "`0", '' | ForEach-Object { $_.Trim() } | Where-Object { $_ }
$tool = ConvertTo-WslPath (Join-Path $PSScriptRoot 'tool\pixal3d')
$args3 = @((ConvertTo-WslPath $p3root), (ConvertTo-WslPath $weights), (ConvertTo-WslPath $dino))

if ($list -notcontains $Name) {
    if ($BindsOnly) { throw "no WSL distribution '$Name' yet: run without -BindsOnly" }
    if (-not $Root) { throw 'give -Root <folder on a big disk>, e.g. -Root D:\conda\wsl\p3ext4 (about 35 GB)' }
    $Root = [IO.Path]::GetFullPath($Root)
    if ($Root.Substring(0, 1) -eq 'C') { throw "-Root is on C: ($Root): the copy needs ~35 GB, put it on a big disk" }
    if ($list -notcontains $From) { throw "no WSL distribution '$From' to copy the system from (have: $($list -join ', '))" }
    New-Item -ItemType Directory -Force $Root | Out-Null
    $tar = Join-Path $Root 'rootfs.tar'
    Write-Output "1/3 system of '$From' (without /home) -> $tar"
    wsl.exe -d $From -u root -- bash "$tool/ext4_rootfs.sh" (ConvertTo-WslPath $tar)
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $tar)) { throw 'the system copy failed: see the lines above' }
    Write-Output "2/3 new distribution '$Name', its disk in $Root"
    wsl.exe --import $Name $Root $tar --version 2
    if ($LASTEXITCODE -ne 0) { throw 'wsl --import failed: see the lines above' }
    Remove-Item -LiteralPath $tar
    $Refill = $true
}
$mode = if ($Refill) { 'all' } else { 'binds' }
if (-not $Refill -and -not $BindsOnly) {
    Write-Output "'$Name' is there already: only the binds are rewritten (-Refill copies everything again)"
}
Write-Output "3/3 $(if ($Refill) { 'copying the env, sources and weights (~45 min) and ' })writing /opt/p3/binds in '$Name'"
wsl.exe -d $Name -u root -- bash "$tool/ext4_fill.sh" @args3 $mode
if ($LASTEXITCODE -ne 0) { throw 'the copy into the new distribution failed: see the lines above' }
wsl.exe --terminate $Name | Out-Null   # its /etc/wsl.conf (root, no systemd) applies from the next start
Set-P3Settings @{ pixal3d_distro = $Name }
Write-Output "tool\config.json: pixal3d_distro = $Name. Back to the old way: set it to '$From'."
