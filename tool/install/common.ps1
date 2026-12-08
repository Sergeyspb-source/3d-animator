# Shared by the install scripts, the installer window and the launchers (dot-sourced):
#   . (Join-Path <repo> 'tool\install\common.ps1')
# Where the toolkit's outside pieces live, by the same rules as tool\sf3d_paths.py: one «engines' folder» (deps_root)
# holds the Python environments, model weights, caches and builds. Its order:
#   SF3D_DEPS (environment)  ->  tool\config.json «deps_root»  ->  D:\conda when it exists  ->  <repo drive>:\sf3d-deps
# Nothing here prints a key or a token.
. (Join-Path (Split-Path $PSScriptRoot) 'pixal3d\config.ps1')   # Get-P3Setting / Set-P3Settings / ConvertTo-WslPath

$Sf3dTool = Split-Path $PSScriptRoot
$Sf3dRepo = Split-Path $Sf3dTool
# conda packages from conda-forge only: a fresh Miniconda stops at the Terms of Service of Anaconda's own channels in a
# non-interactive run, and those channels have commercial-use terms; the CUDA compiler from NVIDIA's label channel
$CondaForge = @('-c', 'conda-forge', '--override-channels')
$CondaCuda = @('-c', 'nvidia/label/cuda-12.1.0', '-c', 'conda-forge', '--override-channels')

function Get-Sf3dDeps {
    $d = Get-P3Setting 'deps'        # SF3D_DEPS in the environment
    if (-not $d) { $d = Get-P3Setting 'deps_root' }
    if (-not $d -and (Test-Path 'D:\conda\envs')) { $d = 'D:\conda' }
    if (-not $d) { $d = (Split-Path -Qualifier $Sf3dRepo) + '\sf3d-deps' }
    return [IO.Path]::GetFullPath($d)
}

function Get-Sf3dPaths {
    $d = Get-Sf3dDeps
    $hf = Get-P3Setting 'hf_home'
    if (-not $hf) { $hf = Join-Path $d 'hf' }
    $sf3dPy = Get-P3Setting 'sf3d_python'
    $sf3dEnv = if ($sf3dPy) { Split-Path $sf3dPy } else { Join-Path $d 'envs\sf3d' }
    $hyPy = Get-P3Setting 'hunyuan_python'
    $hyEnv = if ($hyPy) { Split-Path $hyPy } else { Join-Path $d 'envs\hunyuan' }
    $ur = Get-P3Setting 'unirig_env'
    if (-not $ur) { $ur = Join-Path $d 'envs\unirig' }
    [ordered] @{
        Repo = $Sf3dRepo; Tool = $Sf3dTool; Deps = $d
        HfHome = [IO.Path]::GetFullPath($hf)
        Tmp = Join-Path $d 'tmp'; PipCache = Join-Path $d 'pip-cache'; CondaPkgs = Join-Path $d 'pkgs'
        Logs = Join-Path $d 'install-logs'
        Sf3dEnv = $sf3dEnv; Sf3dPy = Join-Path $sf3dEnv 'python.exe'
        HunyuanEnv = $hyEnv; HunyuanPy = Join-Path $hyEnv 'python.exe'
        UnirigEnv = $ur
        FacemarkEnv = Join-Path $d 'envs\facemark'
        TrellisRoot = Join-Path $d 'trellis'
        T2cRoot = Join-Path $d 't2c'
        WslRoot = Join-Path $d 'wsl'
        Sf3dSrc = Join-Path $Sf3dRepo 'sf3d-src'
        HunyuanSrc = Join-Path $Sf3dRepo 'hunyuan3d-src'
        UnirigSrc = Join-Path $Sf3dRepo 'unirig-src'
    }
}

function Set-Sf3dEnv($P) {
    # temp files, caches and downloads into the engines' folder, not C:
    foreach ($k in 'Tmp', 'PipCache', 'CondaPkgs', 'HfHome', 'Logs') { New-Item -ItemType Directory -Force $P[$k] | Out-Null }
    $env:TMP = $P.Tmp; $env:TEMP = $P.Tmp
    $env:PIP_CACHE_DIR = $P.PipCache; $env:CONDA_PKGS_DIRS = $P.CondaPkgs
    $env:HF_HOME = $P.HfHome; $env:HF_HUB_DISABLE_SYMLINKS_WARNING = '1'
    $env:PYTHONIOENCODING = 'utf-8'
}

function Find-Conda {
    $c = @($env:CONDA_EXE, (Get-Command conda.exe -ErrorAction SilentlyContinue).Source,
        (Join-Path (Get-Sf3dDeps) 'miniconda3\Scripts\conda.exe'),
        "$env:USERPROFILE\miniconda3\Scripts\conda.exe", "$env:LOCALAPPDATA\miniconda3\Scripts\conda.exe",
        "$env:ProgramData\miniconda3\Scripts\conda.exe", "$env:USERPROFILE\anaconda3\Scripts\conda.exe",
        "$env:ProgramData\anaconda3\Scripts\conda.exe") | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    return [string] $c
}

function Find-VsInstall {
    # the newest Visual Studio 2022 (any edition, Build Tools too) with the C++ x64 tools
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    if (-not (Test-Path $vswhere)) { return '' }
    $vs = & $vswhere -latest -products * -version '[17.0,18.0)' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    if (-not $vs) { $vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath }
    return [string] ($vs | Select-Object -First 1)
}

function Find-VcVars {
    $vs = Find-VsInstall
    if ($vs -and (Test-Path "$vs\VC\Auxiliary\Build\vcvars64.bat")) { return "$vs\VC\Auxiliary\Build\vcvars64.bat" }
    return ''
}

function Find-Ninja {
    $vs = Find-VsInstall
    if ($vs -and (Test-Path "$vs\Common7\IDE\CommonExtensions\Microsoft\CMake\Ninja\ninja.exe")) {
        return "$vs\Common7\IDE\CommonExtensions\Microsoft\CMake\Ninja"
    }
    return ''
}

function Get-FixedDrives {
    Get-PSDrive -PSProvider FileSystem -ErrorAction SilentlyContinue | Where-Object { $_.Root -match '^[A-Z]:\\$' -and $_.Free -ne $null }
}

function Find-NewestFile([string[]] $Patterns) {
    $f = foreach ($p in $Patterns) { Get-ChildItem -Path $p -File -ErrorAction SilentlyContinue }
    $f | Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
}

function Find-Blender {
    $c = Get-P3Setting 'blender_exe'
    if ($c -and (Test-Path $c)) { return $c }
    $pats = @("$env:ProgramFiles\Blender Foundation\Blender*\blender.exe")
    $pats += Get-FixedDrives | ForEach-Object { "$($_.Root)Blender*\blender.exe" }
    $pats += "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\BlenderFoundation.Blender*\*\blender.exe"
    return [string] (Find-NewestFile $pats)
}

function Find-Godot {
    $c = Get-P3Setting 'godot_exe'
    if ($c -and (Test-Path $c)) { return $c }
    $pats = @("$env:ProgramFiles\Godot*\Godot*console*.exe", "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\GodotEngine.GodotEngine*\Godot*console*.exe",
        "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\GodotEngine.GodotEngine*\*\Godot*console*.exe")
    $pats += Get-FixedDrives | ForEach-Object { "$($_.Root)Godot*console*.exe"; "$($_.Root)*\Godot*console*.exe" }
    return [string] (Find-NewestFile $pats)
}

function Find-Git {
    $g = (Get-Command git.exe -ErrorAction SilentlyContinue).Source
    if (-not $g) {
        $g = @("$env:ProgramFiles\Git\cmd\git.exe", "$env:LOCALAPPDATA\Programs\Git\cmd\git.exe") + (Get-FixedDrives | ForEach-Object { "$($_.Root)Git\cmd\git.exe" }) |
            Where-Object { Test-Path $_ } | Select-Object -First 1
    }
    return [string] $g
}

function Find-Node {
    $n = (Get-Command node.exe -ErrorAction SilentlyContinue).Source
    if (-not $n -and (Test-Path "$env:ProgramFiles\nodejs\node.exe")) { $n = "$env:ProgramFiles\nodejs\node.exe" }
    return [string] $n
}

function Update-SessionPath {
    # programs installed a moment ago (winget) are on the registry's PATH, not yet on this process's
    $have = $env:Path -split ';' | Where-Object { $_ }
    $reg = ([Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')) -split ';' |
        Where-Object { $_ }
    $env:Path = (@($reg) + @($have | Where-Object { $reg -notcontains $_ }) | Select-Object -Unique) -join ';'
    foreach ($exe in (Find-Git), (Find-Node)) {
        if (-not $exe) { continue }
        $d = Split-Path $exe
        if (($env:Path -split ';') -notcontains $d) { $env:Path = "$d;$env:Path" }
    }
}

function Get-GpuArch {
    # the card's CUDA architecture, "8.9" for an RTX 40xx, "8.6" for an RTX 30xx, "12.0" for an RTX 50xx
    $a = ''
    try { $a = (& nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>$null | Select-Object -First 1) } catch { }
    if ($a) { $a = $a.Trim() }
    if ($a -notmatch '^\d+\.\d+$') { $a = '8.9' }
    return $a
}

function Initialize-CondaEnv([string] $Conda, [string] $Prefix, [string] $Python) {
    # a conda env with Python and pip (conda-forge's python does not bring pip by itself); resumable
    $py = Join-Path $Prefix 'python.exe'
    if (-not (Test-Path $py)) { Invoke-Native 'conda create' { & $Conda create -y -q -p $Prefix @CondaForge "python=$Python" pip } }
    & $py -m pip --version *> $null
    if ($LASTEXITCODE -ne 0) { Invoke-Native 'conda install pip' { & $Conda install -y -q -p $Prefix @CondaForge pip } }
}

function Invoke-Native {
    # run a program, stop the script with its exit code when it fails
    param([string] $What, [scriptblock] $Block)
    & $Block
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE): see the lines above" }
}
