# The installer window (install.bat). Six pages: the computer's check (and winget for what is missing), the folders and
# the language, the components, the Hugging Face token, the installation (the repository's *-install.ps1 scripts one
# after another, each with its log; finished steps are skipped on the next run), the check of what works (doctor.py).
#   install.bat            the whole way
#   install.bat -Check     straight to the check
#   install.bat -Auto [-Components base,hunyuan,...]   no questions: the defaults (the found programs, the engines'
#                          folder, the saved token), straight to the installation and the check; the window stays open
#   -Snapshot <folder> [-Lang en]: every page drawn into page<N>.png and the window closed (a layout check; installs
#                          nothing); with -Auto: the installation's and the check's pages drawn at the end, then closed
# Windows PowerShell 5.1 + WinForms only: nothing has to be installed before it. Texts: wizard_text.json (ru, en).
# This file is UTF-8 WITH a BOM: Windows PowerShell reads a file without one in the ANSI code page.
param([switch] $Check, [switch] $Auto, [string] $Components = '', [string] $Snapshot = '', [string] $Lang = '')
$ErrorActionPreference = 'Continue'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()
. (Join-Path $PSScriptRoot 'common.ps1')
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
try { Add-Type -Name U -Namespace SF3DWiz -MemberDefinition '[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();'; [void][SF3DWiz.U]::SetProcessDPIAware() } catch { }

$TXT = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'wizard_text.json'), [Text.Encoding]::UTF8) | ConvertFrom-Json
$g = [Drawing.Graphics]::FromHwnd([IntPtr]::Zero); $UiScale = $g.DpiX / 96.0; $g.Dispose()
$F = New-Object Drawing.Font('Segoe UI', 9.5)
$FB = New-Object Drawing.Font('Segoe UI Semibold', 13)
$FS = New-Object Drawing.Font('Segoe UI', 8.5)
$FM = New-Object Drawing.Font('Consolas', 9)
$Grey = [Drawing.Color]::FromArgb(110, 110, 110)
$Red = [Drawing.Color]::FromArgb(190, 40, 40)
$Green = [Drawing.Color]::FromArgb(20, 130, 60)
$Amber = [Drawing.Color]::FromArgb(170, 110, 0)

# ------------------------------------------------------------------ state
$lang = if ($Lang) { $Lang } else { Get-P3Setting 'lang' }
if ($lang -notin @('ru', 'en')) { $lang = if ((Get-Culture).TwoLetterISOLanguageName -eq 'ru') { 'ru' } else { 'en' } }
$S = @{
    ui = $lang; lang = $lang; page = 0; deps = ''; blender = ''; godot = ''; token = ''; redo = $false
    comps = [ordered] @{ base = $true; facemark = $true; hunyuan = $true; trellis = $true; unirig = $true; t2c = $false; pixal3d = $false; direct3d = $false }
    checks = @(); doctor = $null; installDone = $false; tokenInfo = ''
}
$COMP = [ordered] @{   # GB, minutes
    base = @(16, 35); facemark = @(1, 3); hunyuan = @(28, 60); trellis = @(12, 40); unirig = @(12, 25)
    t2c = @(6, 30); pixal3d = @(66, 150); direct3d = @(22, 60)   # (measured on a clean install, 2026-12-09: README «Disk space»)
}

function L([string] $Key) {
    $v = $TXT.($S.ui).$Key
    if (-not $v) { $v = $TXT.en.$Key }
    if (-not $v) { $v = $Key }
    if ($args.Count) { $v = $v -f $args }
    return $v
}
function Z([double] $v) { [int][math]::Round($v * $UiScale) }
function Add-Ctl($Parent, [string] $Type, $X, $Y, $W, $H, [hashtable] $Props = @{}) {
    $c = New-Object "System.Windows.Forms.$Type"
    $c.Location = New-Object Drawing.Point((Z $X), (Z $Y))
    $c.Size = New-Object Drawing.Size((Z $W), (Z $H))
    $c.Font = $F
    foreach ($k in $Props.Keys) { $c.$k = $Props[$k] }
    [void] $Parent.Controls.Add($c)
    return $c
}
function Show-Msg([string] $Text, [string] $Buttons = 'OK', [string] $Icon = 'Information') {
    [Windows.Forms.MessageBox]::Show($form, $Text, (L 'title'), $Buttons, $Icon)
}
function Format-Minutes([int] $m) { if ($m -ge 90) { '{0:0.#} {1}' -f ($m / 60), (L 't_h') } else { "$m $(L 't_min')" } }

# ------------------------------------------------------------------ the runner: one process at a time, its log tailed
$R = @{ items = $null; i = -1; proc = $null; log = ''; pos = 0; buf = $null; start = $null; onItem = $null; onEnd = $null; box = $null; active = $false }
$timer = New-Object Windows.Forms.Timer
$timer.Interval = 400

function Start-Runner($Items, [scriptblock] $OnItem, [scriptblock] $OnEnd, $Box) {
    $R.items = @($Items); $R.i = -1; $R.onItem = $OnItem; $R.onEnd = $OnEnd; $R.box = $Box; $R.active = $true
    Start-NextItem
    $timer.Start()
}

function Start-NextItem {
    $R.i++
    if ($R.i -ge $R.items.Count) { Stop-Runner $true; return }
    $it = $R.items[$R.i]
    if ($it.skip) { & $R.onItem $it 'skip'; Start-NextItem; return }
    New-Item -ItemType Directory -Force (Split-Path $it.log) | Out-Null
    [IO.File]::WriteAllText($it.log, '')
    $si = New-Object Diagnostics.ProcessStartInfo 'cmd.exe', ('/s /c "' + $it.cmd + ' > "' + $it.log + '" 2>&1"')
    $si.UseShellExecute = $false; $si.CreateNoWindow = $true
    $si.WorkingDirectory = $Sf3dRepo
    $R.proc = [Diagnostics.Process]::Start($si)
    $R.log = $it.log; $R.pos = 0; $R.buf = New-Object Collections.Generic.List[byte]; $R.start = Get-Date
    if ($R.box) { $R.box.AppendText("`r`n===== $($it.title) =====`r`n") }
    & $R.onItem $it 'run'
}

function Read-LogTail {
    if (-not $R.log -or -not (Test-Path $R.log)) { return }
    try {
        $fs = [IO.File]::Open($R.log, 'Open', 'Read', 'ReadWrite')
        try {
            if ($fs.Length -le $R.pos) { return }
            [void] $fs.Seek($R.pos, 'Begin')
            $n = [int]($fs.Length - $R.pos)
            $bytes = New-Object byte[] $n
            $got = $fs.Read($bytes, 0, $n)
            $R.pos += $got
            $R.buf.AddRange([byte[]]($bytes[0..($got - 1)]))
        } finally { $fs.Dispose() }
    } catch { return }
    $arr = $R.buf.ToArray()
    $cut = [Array]::LastIndexOf($arr, [byte]10)
    if ($cut -lt 0 -and $R.proc -and -not $R.proc.HasExited) { return }
    if ($cut -lt 0) { $cut = $arr.Length - 1 }
    if ($cut -lt 0) { return }
    $chunk = New-Object byte[] ($cut + 1)
    [Array]::Copy($arr, $chunk, $cut + 1)
    $R.buf.RemoveRange(0, $cut + 1)
    try { $text = (New-Object Text.UTF8Encoding($false, $true)).GetString($chunk) }
    catch { $text = [Text.Encoding]::GetEncoding([Globalization.CultureInfo]::CurrentCulture.TextInfo.OEMCodePage).GetString($chunk) }
    # progress bars redraw a line with \r: keep the last state of each line
    $lines = foreach ($ln in ($text -split "`n")) { ($ln.TrimEnd("`r") -split "`r")[-1] }
    $text = ($lines -join "`r`n")
    if ($R.box -and $text.Trim()) {
        if ($R.box.TextLength -gt 300000) { $R.box.Text = $R.box.Text.Substring($R.box.TextLength - 150000) }
        $R.box.AppendText($text)
    }
}

function Stop-Runner([bool] $Ok) {
    $timer.Stop()
    $was = $R.active
    $R.active = $false
    if ($R.proc -and -not $R.proc.HasExited) {
        Start-Process taskkill.exe -ArgumentList '/PID', $R.proc.Id, '/T', '/F' -WindowStyle Hidden -Wait
    }
    $R.proc = $null
    if ($was -and $R.onEnd) { & $R.onEnd $Ok }
}

$timer.Add_Tick({
    if (-not $R.active -or -not $R.proc) { return }
    Read-LogTail
    $it = $R.items[$R.i]
    if (-not $R.proc.HasExited) { & $R.onItem $it 'tick'; return }
    $R.proc.WaitForExit()
    Read-LogTail
    $code = $R.proc.ExitCode
    $R.proc = $null
    if ($code -eq 0 -or $it.anyExit) { & $R.onItem $it 'ok'; Start-NextItem }
    else { & $R.onItem $it 'fail'; Stop-Runner $false }
})

# ------------------------------------------------------------------ the computer's check
function Get-VsAny {
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    if (-not (Test-Path $vswhere)) { return '' }
    return [string] (& $vswhere -latest -products * -version '[17.0,18.0)' -property installationPath | Select-Object -First 1)
}

function Get-Checks {
    Update-SessionPath
    $W = 'winget install --exact --silent --accept-package-agreements --accept-source-agreements --disable-interactivity --id'
    $rows = New-Object Collections.ArrayList
    function Add-Row($id, $state, $found, $cmd = '', $req = $true) {
        [void] $rows.Add(@{ id = $id; state = $state; found = $found; cmd = $cmd; req = $req })
    }
    $os = [Environment]::OSVersion.Version
    $osName = (Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue).Caption
    Add-Row 'os' $(if ([Environment]::Is64BitOperatingSystem -and $os.Major -ge 10) { 'ok' } else { 'miss' }) $(if ($osName) { $osName } else { L 'os_bad' })

    $q = $null; $cuda = ''
    try { $q = & nvidia-smi --query-gpu=name,memory.total,compute_cap,driver_version --format=csv,noheader,nounits 2>$null | Select-Object -First 1 } catch { }
    if ($q) {
        $p = $q -split ',\s*'
        $gb = [math]::Round([double]$p[1] / 1024, 1)
        try { $cuda = ((& nvidia-smi 2>$null) | Select-String 'CUDA Version:\s*([\d.]+)').Matches[0].Groups[1].Value } catch { }
        $state = 'ok'; $found = "$($p[0]), $gb GB, CUDA $($p[2]), driver $($p[3])"
        if ($gb -lt 7.5) { $state = 'warn'; $found += ' — ' + (L 'gpu_small') }
        if ($cuda -and [version]$cuda -lt [version]'12.8') { $state = 'warn'; $found += ' — ' + (L 'gpu_driver' $cuda) }
        Add-Row 'gpu' $state $found
    } else { Add-Row 'gpu' 'miss' (L 'gpu_none') }

    $ram = [math]::Round((Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue).TotalPhysicalMemory / 1GB)
    Add-Row 'ram' $(if ($ram -ge 30) { 'ok' } else { 'warn' }) $(if ($ram -ge 30) { "$ram GB" } else { "$ram GB — " + (L 'ram_low') }) '' $false

    # the programs (Build Tools with the Windows SDK, Miniconda) go to C: whatever the engines' folder: ~10 GB
    $cfree = 0; try { $cfree = [math]::Round((Get-PSDrive C -ErrorAction Stop).Free / 1GB) } catch { }
    Add-Row 'cdisk' $(if ($cfree -ge 12) { 'ok' } else { 'warn' }) $(if ($cfree -ge 12) { "$cfree GB" } else { "$cfree GB — " + (L 'cdisk_low') }) '' $false

    $ascii = $Sf3dRepo -notmatch '[^\x20-\x7E]'
    Add-Row 'path' $(if ($ascii) { 'ok' } else { 'miss' }) $(if ($ascii) { $Sf3dRepo } else { "$Sf3dRepo — " + (L 'path_bad') })

    $git = Find-Git
    Add-Row 'git' $(if ($git) { 'ok' } else { 'miss' }) $(if ($git) { $git } else { L 'found_none' }) "$W Git.Git"
    $conda = Find-Conda
    Add-Row 'conda' $(if ($conda) { 'ok' } else { 'miss' }) $(if ($conda) { $conda } else { L 'found_none' }) "$W Anaconda.Miniconda3"
    $node = Find-Node; $nv = ''
    if ($node) { try { $nv = (& $node --version 2>$null) } catch { } }
    $nodeOk = $nv -match '^v(\d+)' -and [int]$Matches[1] -ge 18
    Add-Row 'node' $(if ($nodeOk) { 'ok' } else { 'miss' }) $(if ($node) { "$nv ($node)" } else { L 'found_none' }) "$W OpenJS.NodeJS.LTS"
    $vc = Find-VcVars
    if ($vc) { Add-Row 'vs' 'ok' (Find-VsInstall) }
    else {
        $any = Get-VsAny
        if ($any) {
            $setup = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\setup.exe"
            Add-Row 'vs' 'miss' "$any — $(L 'vs_novc')" "`"$setup`" modify --installPath `"$any`" --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended --passive --norestart"
        } else {
            Add-Row 'vs' 'miss' (L 'found_none') "$W Microsoft.VisualStudio.2022.BuildTools --override `"--wait --passive --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended`""
        }
    }
    if (-not $S.blender) { $S.blender = Find-Blender }
    $bv = ''
    if ($S.blender) { try { $bv = (Get-Item $S.blender).VersionInfo.ProductVersion } catch { } }
    Add-Row 'blender' $(if ($S.blender) { 'ok' } else { 'miss' }) $(if ($S.blender) { "$bv $($S.blender)".Trim() } else { L 'found_none' }) "$W BlenderFoundation.Blender --version 5.2.2"
    if (-not $S.godot) { $S.godot = Find-Godot }
    Add-Row 'godot' $(if ($S.godot) { 'ok' } else { 'warn' }) $(if ($S.godot) { $S.godot } else { L 'found_none' }) "$W GodotEngine.GodotEngine --version 4.7.2" $false

    $wsl = ''
    if (Get-Command wsl.exe -ErrorAction SilentlyContinue) {
        $list = @((wsl.exe -l -q 2>$null) -replace "`0", '' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
        if ($LASTEXITCODE -eq 0 -and $list) { $wsl = $list -join ', ' }
    }
    $S.wslList = if ($wsl) { $wsl -split ', ' } else { @() }
    $S.hasWsl = [bool] $wsl
    $S.wslOk = $S.hasWsl
    if (-not $S.wslOk -and (Get-Command wsl.exe -ErrorAction SilentlyContinue)) { wsl.exe --status *> $null; $S.wslOk = $LASTEXITCODE -eq 0 }
    if (-not $wsl) { Add-Row 'wsl' 'warn' (L 'wsl_none') '' $false }
    elseif ($S.wslList -notcontains 'Ubuntu') { Add-Row 'wsl' 'warn' "$wsl — $(L 'wsl_noubuntu')" '' $false }
    else { Add-Row 'wsl' 'ok' $wsl '' $false }

    $f3d = @((Get-Command f3d-console.exe -ErrorAction SilentlyContinue).Source, "$env:ProgramFiles\F3D\bin\f3d-console.exe") +
        (Get-FixedDrives | ForEach-Object { "$($_.Root)F3D\bin\f3d-console.exe" }) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    Add-Row 'f3d' $(if ($f3d) { 'ok' } else { 'warn' }) $(if ($f3d) { $f3d } else { L 'found_none' }) "$W f3d-app.f3d" $false
    return $rows
}

function Get-DefaultDeps {
    $d = Get-Sf3dDeps
    if ((Get-P3Setting 'deps') -or (Get-P3Setting 'deps_root') -or (Test-Path (Join-Path $d 'envs'))) { return $d }
    $big = Get-FixedDrives | Where-Object { $_.Name -ne 'C' -and $_.DisplayRoot -notlike '\\*' -and $_.Free -gt 40GB } | Sort-Object Free -Descending | Select-Object -First 1
    if ($big) { return "$($big.Name):\sf3d-deps" }
    return 'C:\sf3d-deps'
}

function Test-DepsPath([string] $p) {
    if ($p -notmatch '^[A-Za-z]:\\') { return L 'f_bad_rel' }
    if ($p -match '^[A-Za-z]:\\?$') { return L 'f_bad_root' }
    if ($p -match ' ') { return L 'f_bad_space' }
    if ($p -notmatch '^[A-Za-z]:\\[A-Za-z0-9_\-\\.]+$') { return L 'f_bad_ascii' }
    if (-not (Test-Path ($p.Substring(0, 3)))) { return L 'f_bad_drive' }
    return ''
}

function Get-FreeGB([string] $p) {
    try { return [math]::Round((Get-PSDrive $p.Substring(0, 1) -ErrorAction Stop).Free / 1GB) } catch { return 0 }
}

function Test-Installed([string] $c) {
    $P = Get-Sf3dPaths
    switch ($c) {
        'base' { Test-Path $P.Sf3dPy }
        'facemark' { Test-Path (Join-Path $P.FacemarkEnv 'Scripts\python.exe') }
        'hunyuan' { Test-Path $P.HunyuanPy }
        'trellis' { Test-Path (Join-Path $P.TrellisRoot 'trellis-cli.exe') }
        'unirig' { Test-Path (Join-Path $P.UnirigEnv 'python.exe') }
        't2c' { [bool] (Get-P3Setting 't2c_exe') }
        'pixal3d' { [bool] (Get-P3Setting 'pixal3d_root') }
        'direct3d' { [bool] (Get-P3Setting 'direct3d_distro') }
    }
}

# ------------------------------------------------------------------ Hugging Face
function Get-SavedTokenPath {
    $hf = Join-Path $S.deps 'hf'
    $cfgHf = Get-P3Setting 'hf_home'
    if ($cfgHf) { $hf = $cfgHf }
    return (Join-Path $hf 'token')
}

function Test-HfFile([string] $Token, [string] $Url) {
    # HEAD without following the redirect: 200/302 = the account may download it, 401/403 = not
    try {
        $rq = [Net.HttpWebRequest]::Create($Url)
        $rq.Method = 'HEAD'; $rq.AllowAutoRedirect = $false; $rq.Timeout = 20000
        $rq.Headers.Add('Authorization', "Bearer $Token")
        $rs = $rq.GetResponse(); $code = [int]$rs.StatusCode; $rs.Close()
        return $code
    } catch [Net.WebException] {
        if ($_.Exception.Response) { return [int]$_.Exception.Response.StatusCode }
        return -1
    }
}

function Test-HfToken([string] $Token) {
    $out = New-Object Collections.ArrayList
    try {
        $me = Invoke-RestMethod -Uri 'https://huggingface.co/api/whoami-v2' -Headers @{ Authorization = "Bearer $Token" } -TimeoutSec 20
        [void] $out.Add((L 't_ok_user' $me.name))
    } catch { return @((L 't_bad' $_.Exception.Message)) }
    $repos = @(@('stabilityai/stable-fast-3d', 'config.yaml'))
    if ($S.comps.t2c) { $repos += , @('facebook/dinov3-vitl16-pretrain-lvd1689m', 'config.json') }
    if ($S.comps.direct3d) { $repos += , @('facebook/dinov3-vith16plus-pretrain-lvd1689m', 'config.json') }
    foreach ($r in $repos) {
        $code = Test-HfFile $Token "https://huggingface.co/$($r[0])/resolve/main/$($r[1])"
        if ($code -in 200, 302, 307) { [void] $out.Add((L 't_ok_repo' $r[0])) } else { [void] $out.Add((L 't_no_repo' $r[0])) }
    }
    return $out
}

# ------------------------------------------------------------------ the installation's steps
function Get-StateFile { Join-Path $S.deps 'install-logs\state.json' }
function Read-State {
    $h = @{}
    $f = Get-StateFile
    if (Test-Path $f) { try { ([IO.File]::ReadAllText($f) | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $h[$_.Name] = $_.Value } } catch { } }
    return $h
}
function Save-StateDone([string] $Id) {
    $h = Read-State; $h[$Id] = (Get-Date).ToString('s')
    New-Item -ItemType Directory -Force (Split-Path (Get-StateFile)) | Out-Null
    [IO.File]::WriteAllText((Get-StateFile), ($h | ConvertTo-Json), (New-Object Text.UTF8Encoding $false))
}

function Get-Steps {
    $ps = 'powershell -NoProfile -ExecutionPolicy Bypass -File'
    $r = $Sf3dRepo; $logs = Join-Path $S.deps 'install-logs'; $wsl = Join-Path $S.deps 'wsl'
    $tok = Get-SavedTokenPath
    $list = @(
        @('base', 'sf3d', 's_sf3d', "$ps `"$r\sf3d-install.ps1`""),
        @('base', 'page', 's_page', "$ps `"$r\tool\install\build-page.ps1`""),
        @('facemark', 'facemark', 's_facemark', "$ps `"$r\facemark-install.ps1`""),
        @('hunyuan', 'hy_env', 's_hy_env', "$ps `"$r\hunyuan3d-install.ps1`""),
        @('hunyuan', 'hy_tex', 's_hy_tex', "$ps `"$r\hunyuan3d-texgen-install.ps1`""),
        @('hunyuan', 'hy_w', 's_hy_w', "$ps `"$r\hunyuan3d-weights.ps1`""),
        @('hunyuan', 'hy_tw', 's_hy_tw', "$ps `"$r\hunyuan3d-texgen-weights.ps1`""),
        @('trellis', 'tr_build', 's_tr_build', "$ps `"$r\trellis2-install.ps1`""),
        @('trellis', 'tr_w', 's_tr_w', "$ps `"$r\trellis2-weights.ps1`" -Cascade"),
        @('unirig', 'unirig', 's_unirig', "$ps `"$r\unirig-install.ps1`""),
        @('t2c', 't2c', 's_t2c', "$ps `"$r\trellis2c-install.ps1`" -Token `"$tok`""),
        @('pixal3d', 'wsl_prep', 's_wsl_prep', "$ps `"$r\tool\install\wsl-prep.ps1`""),
        @('pixal3d', 'p3_env', 's_p3_env', "$ps `"$r\pixal3d-install.ps1`" -Root `"$wsl`""),
        @('pixal3d', 'p3_w', 's_p3_w', "$ps `"$r\pixal3d-weights.ps1`" -Yes"),
        @('pixal3d', 'p3_ext4', 's_p3_ext4', "$ps `"$r\pixal3d-ext4.ps1`" -Root `"$wsl\p3ext4`""),
        @('direct3d', 'd3', 's_d3', "$ps `"$r\direct3d-install.ps1`" -Root `"$wsl\d3ext4`" -Token `"$tok`"")
    )
    $done = Read-State
    $steps = foreach ($x in $list) {
        if (-not $S.comps[$x[0]]) { continue }
        @{ id = $x[1]; title = (L $x[2]); cmd = $x[3]; log = Join-Path $logs "$($x[1]).log"; skip = ((-not $S.redo) -and $done.ContainsKey($x[1])); anyExit = $false }
    }
    $py = (Get-Sf3dPaths).Sf3dPy
    $steps += @{ id = 'doctor'; title = (L 's_doctor'); cmd = "`"$py`" -I `"$r\tool\install\doctor.py`""; log = Join-Path $logs 'doctor.log'; skip = $false; anyExit = $true }
    return $steps
}

function Save-Setup {
    New-Item -ItemType Directory -Force $S.deps | Out-Null
    $v = @{ deps_root = ($S.deps -replace '\\', '/'); lang = $S.lang }
    if ($S.blender) { $v.blender_exe = $S.blender -replace '\\', '/' }
    if ($S.godot) { $v.godot_exe = $S.godot -replace '\\', '/' }
    Set-P3Settings $v
    if ($S.token) {
        $f = Get-SavedTokenPath
        New-Item -ItemType Directory -Force (Split-Path $f) | Out-Null
        [IO.File]::WriteAllText($f, $S.token.Trim(), (New-Object Text.ASCIIEncoding))
    }
}

function Read-Doctor([string] $Log) {
    if (-not (Test-Path $Log)) { return $null }
    $line = Get-Content $Log -Encoding UTF8 | Where-Object { $_ -like 'DOCTOR_JSON *' } | Select-Object -Last 1
    if (-not $line) { return $null }
    try { return ($line.Substring(12) | ConvertFrom-Json) } catch { return $null }
}

# ------------------------------------------------------------------ the window
$form = New-Object Windows.Forms.Form
$form.ClientSize = New-Object Drawing.Size((Z 940), (Z 640))
$form.FormBorderStyle = 'FixedDialog'; $form.MaximizeBox = $false; $form.StartPosition = 'CenterScreen'
$form.Font = $F; $form.AutoScaleMode = 'None'
$side = Add-Ctl $form 'Panel' 0 0 220 640 @{ BackColor = [Drawing.Color]::FromArgb(36, 40, 48) }
$navLabels = @()
for ($i = 0; $i -lt 6; $i++) { $navLabels += Add-Ctl $side 'Label' 18 (28 + $i * 38) 200 30 @{ ForeColor = [Drawing.Color]::FromArgb(170, 176, 186) } }
$langLbl = Add-Ctl $side 'Label' 18 548 190 22 @{ ForeColor = [Drawing.Color]::FromArgb(170, 176, 186); Font = $FS }
$langBox = Add-Ctl $side 'ComboBox' 18 572 120 26 @{ DropDownStyle = 'DropDownList' }
[void] $langBox.Items.AddRange(@('Русский', 'English'))
$header = Add-Ctl $form 'Label' 240 16 680 34 @{ Font = $FB }
$content = Add-Ctl $form 'Panel' 240 56 680 520
$btnBack = Add-Ctl $form 'Button' 590 594 110 32
$btnNext = Add-Ctl $form 'Button' 708 594 110 32
$btnClose = Add-Ctl $form 'Button' 826 594 100 32

$PAGES = @('nav_check', 'nav_folders', 'nav_comps', 'nav_token', 'nav_install', 'nav_done')

function Update-Chrome {
    $form.Text = L 'title'
    for ($i = 0; $i -lt 6; $i++) {
        $navLabels[$i].Text = L $PAGES[$i]
        $navLabels[$i].ForeColor = if ($i -eq $S.page) { [Drawing.Color]::White } else { [Drawing.Color]::FromArgb(150, 156, 166) }
        $navLabels[$i].Font = if ($i -eq $S.page) { New-Object Drawing.Font('Segoe UI Semibold', 10) } else { $F }
    }
    $langLbl.Text = L 'lang_label'
    $header.Text = (L $PAGES[$S.page]).Substring(3)
    $btnBack.Text = L 'btn_back'; $btnNext.Text = L 'btn_next'; $btnClose.Text = L 'btn_close'
    $btnBack.Enabled = $S.page -gt 0 -and $S.page -ne 5 -and -not $R.active
    $btnNext.Enabled = $S.page -lt 5 -and -not $R.active -and ($S.page -ne 4 -or $S.installDone)
}

function Show-Page([int] $n) {
    $S.page = $n
    $content.SuspendLayout()
    foreach ($c in @($content.Controls)) { $c.Dispose() }
    $content.Controls.Clear()
    switch ($n) { 0 { Build-Check } 1 { Build-Folders } 2 { Build-Comps } 3 { Build-Token } 4 { Build-Install } 5 { Build-Done } }
    $content.ResumeLayout()
    Update-Chrome
}

# ---- page 1: the computer
function Build-Check {
    Add-Ctl $content 'Label' 0 0 680 64 @{ Text = (L 'chk_intro') } | Out-Null
    $lv = Add-Ctl $content 'ListView' 0 68 680 300 @{ View = 'Details'; CheckBoxes = $true; FullRowSelect = $true; HeaderStyle = 'Nonclickable' }
    [void] $lv.Columns.Add((L 'col_what'), (Z 300)); [void] $lv.Columns.Add((L 'col_found'), (Z 356))
    $btnInst = Add-Ctl $content 'Button' 0 378 220 30 @{ Text = (L 'btn_install_sel') }
    $btnRe = Add-Ctl $content 'Button' 228 378 160 30 @{ Text = (L 'btn_recheck') }
    $status = Add-Ctl $content 'Label' 0 414 680 22 @{ ForeColor = $Grey }
    $log = Add-Ctl $content 'TextBox' 0 438 680 82 @{ Multiline = $true; ScrollBars = 'Vertical'; ReadOnly = $true; Font = $FM; WordWrap = $false }
    # the page's controls live in the script-level $PG: the handlers and the runner's callbacks run later, from events,
    # where this function's own variables are gone (a closure made inside another closure does not see them)
    $script:PG = @{ lv = $lv; status = $status; log = $log }
    $PG.fill = {
        $PG.lv.Items.Clear()
        foreach ($r in $S.checks) {
            $mark = switch ($r.state) { 'ok' { '✓  ' } 'warn' { '!  ' } default { '✗  ' } }
            $it = New-Object Windows.Forms.ListViewItem ($mark + (L "r_$($r.id)"))
            [void] $it.SubItems.Add([string]$r.found)
            $it.ForeColor = switch ($r.state) { 'ok' { $Green } 'warn' { $Amber } default { $Red } }
            $it.Tag = $r
            $it.Checked = [bool]($r.cmd -and $r.state -ne 'ok')
            [void] $PG.lv.Items.Add($it)
        }
    }
    $lv.Add_ItemCheck({ param($s, $e) $r = $s.Items[$e.Index].Tag; if (-not $r.cmd -or $r.state -eq 'ok') { $e.NewValue = $e.CurrentValue } })
    $PG.recheck = {
        $PG.status.Text = L 'chk_wait'; $form.Refresh()
        $S.checks = Get-Checks
        & $PG.fill
        $PG.status.Text = ''
    }
    $btnRe.Add_Click({ & $PG.recheck })
    $btnInst.Add_Click({
        $items = foreach ($it in $PG.lv.Items) {
            if (-not $it.Checked) { continue }
            $r = $it.Tag
            @{ id = $r.id; title = (L "r_$($r.id)"); cmd = $r.cmd; log = Join-Path $env:TEMP "sf3d-setup-$($r.id).log"; skip = $false; anyExit = $false }
        }
        if (-not $items) { return }
        $PG.log.Clear()
        Start-Runner $items {
            param($it, $what)
            if ($what -eq 'run') { $PG.status.Text = L 'chk_running' $it.title; Update-Chrome }
            if ($what -eq 'fail') { $PG.status.Text = L 'chk_fail' $it.title $it.log }
        } {
            param($ok)
            if ($ok) { $PG.status.Text = L 'chk_done'; $form.Refresh() }
            $keep = $PG.status.Text
            $S.checks = Get-Checks
            & $PG.fill
            $PG.status.Text = $keep
            Update-Chrome
        } $PG.log
    })
    if (-not $S.checks) { & $PG.recheck } else { & $PG.fill }
}

# ---- page 2: the folders and the language
function Build-Folders {
    if (-not $S.deps) { $S.deps = Get-DefaultDeps }
    Add-Ctl $content 'Label' 0 4 200 24 @{ Text = (L 'f_lang') } | Out-Null
    $ru = Add-Ctl $content 'RadioButton' 200 0 120 28 @{ Text = 'Русский'; Checked = ($S.lang -eq 'ru') }
    $en = Add-Ctl $content 'RadioButton' 330 0 120 28 @{ Text = 'English'; Checked = ($S.lang -eq 'en') }
    $ru.Add_CheckedChanged({ if ($ru.Checked) { $S.lang = 'ru' } }.GetNewClosure())
    $en.Add_CheckedChanged({ if ($en.Checked) { $S.lang = 'en' } }.GetNewClosure())
    Add-Ctl $content 'Label' 0 48 680 44 @{ Text = (L 'f_deps') } | Out-Null
    $tb = Add-Ctl $content 'TextBox' 0 94 560 26 @{ Text = $S.deps }
    $br = Add-Ctl $content 'Button' 568 92 112 30 @{ Text = (L 'f_browse') }
    $info = Add-Ctl $content 'Label' 0 126 680 44 @{ ForeColor = $Grey }
    $upd = {
        $S.deps = $tb.Text.Trim().TrimEnd('\')
        $err = Test-DepsPath $S.deps
        if ($err) { $info.Text = $err; $info.ForeColor = $Red; return }
        $t = L 'f_free' $S.deps.Substring(0, 1) (Get-FreeGB $S.deps)
        if (Test-Path (Join-Path $S.deps 'envs')) { $t += '. ' + (L 'f_existing') }
        $info.Text = $t; $info.ForeColor = $Grey
    }.GetNewClosure()
    $tb.Add_TextChanged($upd)
    $br.Add_Click({
        $d = New-Object Windows.Forms.FolderBrowserDialog
        $d.ShowNewFolderButton = $true
        if ($d.ShowDialog($form) -eq 'OK') { $p = $d.SelectedPath; if ($p -match '^[A-Za-z]:\\$') { $p += 'sf3d-deps' }; $tb.Text = $p }
    }.GetNewClosure())
    & $upd
    $y = 186
    foreach ($k in 'blender', 'godot') {
        Add-Ctl $content 'Label' 0 $y 680 22 @{ Text = (L "f_$k") } | Out-Null
        $t2 = Add-Ctl $content 'TextBox' 0 ($y + 24) 560 26 @{ Text = $S[$k] }
        $b2 = Add-Ctl $content 'Button' 568 ($y + 22) 112 30 @{ Text = (L 'f_browse') }
        $key = $k
        $t2.Add_TextChanged({ $S[$key] = $t2.Text.Trim().Trim('"') }.GetNewClosure())
        $b2.Add_Click({
            $d = New-Object Windows.Forms.OpenFileDialog
            $d.Filter = L 'f_exe_filter'
            if ($d.ShowDialog($form) -eq 'OK') { $t2.Text = $d.FileName }
        }.GetNewClosure())
        $y += 64
    }
    Add-Ctl $content 'Label' 0 ($y + 10) 680 44 @{ Text = (L 'f_models' $Sf3dRepo); ForeColor = $Grey } | Out-Null
}

# ---- page 3: the components
function Build-Comps {
    Add-Ctl $content 'Label' 0 0 680 24 @{ Text = (L 'c_intro') } | Out-Null
    $boxes = @{}
    $y = 32
    $UI = @{ boxes = $boxes; total = $null }
    foreach ($c in $COMP.Keys) {
        $have = Test-Installed $c
        $needWsl = ($c -eq 'pixal3d' -and $S.wslList -notcontains 'Ubuntu') -or ($c -eq 'direct3d' -and -not $S.wslOk)
        $cb = Add-Ctl $content 'CheckBox' 0 $y 680 24 @{ Text = (L "c_$c"); Checked = [bool]$S.comps[$c] }
        $note = (L 'c_size' $COMP[$c][0] (Format-Minutes $COMP[$c][1]))
        if ($have) { $note += ' · ' + (L 'c_have') }
        if ($needWsl) { $note += ' · ' + (L 'c_nowsl'); $cb.Enabled = $false; $cb.Checked = $false; $S.comps[$c] = $false }
        if ($c -eq 'base') { $cb.Enabled = $false; $cb.Checked = $true }
        Add-Ctl $content 'Label' 22 ($y + 24) 650 20 @{ Text = $note; ForeColor = $Grey; Font = $FS } | Out-Null
        $boxes[$c] = $cb
        $y += 52
    }
    $UI.total = Add-Ctl $content 'Label' 0 ($y + 6) 680 40 @{ }
    $sum = {
        $gb = 0; foreach ($c in $COMP.Keys) { if ($S.comps[$c]) { $gb += $COMP[$c][0] } }
        $UI.total.Text = L 'c_total' $gb $S.deps.Substring(0, 1) (Get-FreeGB $S.deps)
    }.GetNewClosure()
    $deps = @{ trellis = @('hunyuan'); t2c = @('hunyuan'); pixal3d = @('trellis', 'hunyuan') }
    foreach ($c in @($boxes.Keys)) {
        $name = $c
        $boxes[$c].Add_CheckedChanged({
            $S.comps[$name] = $UI.boxes[$name].Checked
            if ($UI.boxes[$name].Checked) { foreach ($d in $deps[$name]) { if ($UI.boxes[$d].Enabled) { $UI.boxes[$d].Checked = $true } } }
            else { foreach ($k in $deps.Keys) { if ($deps[$k] -contains $name) { $UI.boxes[$k].Checked = $false } } }
            & $sum
        }.GetNewClosure())
    }
    & $sum
}

# ---- page 4: Hugging Face
function Build-Token {
    Add-Ctl $content 'Label' 0 0 680 96 @{ Text = (L 't_intro') } | Out-Null
    $l1 = Add-Ctl $content 'LinkLabel' 0 100 220 22 @{ Text = (L 't_open_sf3d') }
    $l2 = Add-Ctl $content 'LinkLabel' 230 100 220 22 @{ Text = (L 't_open_tokens') }
    $l1.Add_LinkClicked({ Start-Process 'https://huggingface.co/stabilityai/stable-fast-3d' })
    $l2.Add_LinkClicked({ Start-Process 'https://huggingface.co/settings/tokens' })
    $y = 132
    if ($S.comps.t2c -or $S.comps.direct3d) {
        Add-Ctl $content 'Label' 0 $y 680 40 @{ Text = (L 't_dino') } | Out-Null
        $x = 0
        if ($S.comps.t2c) {
            $d1 = Add-Ctl $content 'LinkLabel' $x ($y + 42) 300 22 @{ Text = (L 't_open_dino' 'ViT-L/16 (trellis2.c)') }
            $d1.Add_LinkClicked({ Start-Process 'https://huggingface.co/facebook/dinov3-vitl16-pretrain-lvd1689m' }); $x += 310
        }
        if ($S.comps.direct3d) {
            $d2 = Add-Ctl $content 'LinkLabel' $x ($y + 42) 330 22 @{ Text = (L 't_open_dino' 'ViT-H+/16 (Direct3D-V3)') }
            $d2.Add_LinkClicked({ Start-Process 'https://huggingface.co/facebook/dinov3-vith16plus-pretrain-lvd1689m' })
        }
        $y += 76
    }
    $saved = Test-Path (Get-SavedTokenPath)
    if ($saved) { Add-Ctl $content 'Label' 0 $y 680 22 @{ Text = (L 't_saved'); ForeColor = $Green } | Out-Null; $y += 28 }
    Add-Ctl $content 'Label' 0 ($y + 4) 120 22 @{ Text = (L 't_token') } | Out-Null
    $tb = Add-Ctl $content 'TextBox' 124 $y 430 26 @{ UseSystemPasswordChar = $true; Text = $S.token }
    $bt = Add-Ctl $content 'Button' 562 ($y - 2) 118 30 @{ Text = (L 't_check') }
    $res = Add-Ctl $content 'Label' 0 ($y + 36) 680 96 @{ Text = $S.tokenInfo }
    Add-Ctl $content 'Label' 0 ($y + 140) 680 40 @{ Text = (L 't_note' (Get-SavedTokenPath)); ForeColor = $Grey; Font = $FS } | Out-Null
    $tb.Add_TextChanged({ $S.token = $tb.Text.Trim() }.GetNewClosure())
    $bt.Add_Click({
        $t = $S.token
        if (-not $t -and (Test-Path (Get-SavedTokenPath))) { $t = ([IO.File]::ReadAllText((Get-SavedTokenPath))).Trim() }
        if (-not $t) { return }
        $res.Text = L 't_checking'; $form.Refresh()
        $S.tokenInfo = (Test-HfToken $t) -join "`n"
        $res.Text = $S.tokenInfo
        $res.ForeColor = if ($S.tokenInfo -match '✗') { $Red } else { $Green }
    }.GetNewClosure())
}

# ---- page 5: the installation
function Build-Install {
    Add-Ctl $content 'Label' 0 0 680 40 @{ Text = (L 'i_intro' (Join-Path $S.deps 'install-logs')) } | Out-Null
    $lv = Add-Ctl $content 'ListView' 0 44 680 200 @{ View = 'Details'; FullRowSelect = $true; HeaderStyle = 'Nonclickable' }
    [void] $lv.Columns.Add((L 'i_col_step'), (Z 420)); [void] $lv.Columns.Add((L 'i_col_state'), (Z 150)); [void] $lv.Columns.Add((L 'i_col_time'), (Z 80))
    $bar = Add-Ctl $content 'ProgressBar' 0 250 680 14 @{ }
    $go = Add-Ctl $content 'Button' 0 270 150 30 @{ Text = (L 'i_start') }
    $stop = Add-Ctl $content 'Button' 158 270 130 30 @{ Text = (L 'i_stop'); Enabled = $false }
    $logs = Add-Ctl $content 'Button' 296 270 120 30 @{ Text = (L 'i_logs') }
    $redo = Add-Ctl $content 'CheckBox' 430 274 250 24 @{ Text = (L 'i_redo'); Checked = $S.redo }
    $msg = Add-Ctl $content 'Label' 0 304 680 40 @{ ForeColor = $Red }
    $log = Add-Ctl $content 'TextBox' 0 346 680 174 @{ Multiline = $true; ScrollBars = 'Both'; ReadOnly = $true; Font = $FM; WordWrap = $false }
    $script:PG = @{ lv = $lv; bar = $bar; go = $go; stop = $stop; msg = $msg; log = $log; redo = $redo; rows = @{}; steps = @() }   # (see Build-Check)
    $PG.fill = {
        $PG.lv.Items.Clear(); $PG.rows = @{}
        $PG.steps = Get-Steps
        foreach ($s in $PG.steps) {
            $it = New-Object Windows.Forms.ListViewItem $s.title
            [void] $it.SubItems.Add($(if ($s.skip) { L 'i_skip' } else { L 'i_wait' })); [void] $it.SubItems.Add('')
            [void] $PG.lv.Items.Add($it); $PG.rows[$s.id] = $it
        }
        $PG.bar.Maximum = [math]::Max(1, $PG.steps.Count); $PG.bar.Value = 0
    }
    & $PG.fill
    $redo.Add_CheckedChanged({ $S.redo = $PG.redo.Checked; if (-not $R.active) { & $PG.fill } })
    $logs.Add_Click({ $d = Join-Path $S.deps 'install-logs'; New-Item -ItemType Directory -Force $d | Out-Null; Start-Process explorer.exe $d })
    $stop.Add_Click({ Stop-Runner $false; $PG.go.Text = L 'i_retry' })
    $go.Add_Click({
        Save-Setup
        & $PG.fill
        $PG.msg.Text = ''; $PG.log.Clear()
        $PG.go.Enabled = $false; $PG.stop.Enabled = $true
        Start-Runner $PG.steps {
            param($it, $what)
            $row = $PG.rows[$it.id]
            switch ($what) {
                'run' { $row.SubItems[1].Text = L 'i_run'; $row.EnsureVisible(); Update-Chrome }
                'tick' { $row.SubItems[2].Text = '{0:mm\:ss}' -f ((Get-Date) - $R.start) }
                'skip' { $row.SubItems[1].Text = L 'i_skip'; $PG.bar.Value = [math]::Min($PG.bar.Maximum, $PG.bar.Value + 1) }
                'ok' {
                    $row.SubItems[1].Text = L 'i_ok'; $row.ForeColor = $Green
                    $row.SubItems[2].Text = '{0:mm\:ss}' -f ((Get-Date) - $R.start)
                    $PG.bar.Value = [math]::Min($PG.bar.Maximum, $PG.bar.Value + 1)
                    if ($it.id -eq 'doctor') { $S.doctor = Read-Doctor $it.log } else { Save-StateDone $it.id }
                }
                'fail' { $row.SubItems[1].Text = L 'i_fail'; $row.ForeColor = $Red; $PG.msg.Text = L 'i_failed' $it.title $it.log }
            }
        } {
            param($ok)
            $PG.go.Enabled = $true; $PG.stop.Enabled = $false
            if ($Auto -and $Snapshot) { Save-Shot 'auto_install' }
            if ($ok) { $S.installDone = $true; Show-Page 5 }
            else {
                $PG.go.Text = L 'i_retry'; if (-not $PG.msg.Text) { $PG.msg.Text = L 'i_stopped' }
                if ($Auto -and $Snapshot) { Save-Shot 'auto_install'; [void] $form.BeginInvoke([Action] { $form.Close() }) }
            }
            Update-Chrome
        } $PG.log
    })
}

# ---- page 6: what works
function Build-Done {
    $lbl = Add-Ctl $content 'Label' 0 0 680 24 @{ Text = (L 'd_intro') }
    $lv = Add-Ctl $content 'ListView' 0 28 680 360 @{ View = 'Details'; FullRowSelect = $true; HeaderStyle = 'Nonclickable' }
    [void] $lv.Columns.Add((L 'd_col_part'), (Z 210)); [void] $lv.Columns.Add((L 'd_col_state'), (Z 120)); [void] $lv.Columns.Add((L 'd_col_detail'), (Z 330))
    $msg = Add-Ctl $content 'Label' 0 394 680 40 @{ }
    $b1 = Add-Ctl $content 'Button' 0 440 210 32 @{ Text = (L 'd_launch') }
    $b2 = Add-Ctl $content 'Button' 218 440 210 32 @{ Text = (L 'd_shortcut') }
    $b3 = Add-Ctl $content 'Button' 436 440 160 32 @{ Text = (L 'd_recheck') }
    $script:PG = @{ lv = $lv; msg = $msg }   # (see Build-Check)
    $PG.show = {
        $PG.lv.Items.Clear()
        if (-not $S.doctor) { return }
        $bad = $false
        foreach ($d in $S.doctor) {
            $it = New-Object Windows.Forms.ListViewItem (L "k_$($d.id)")
            [void] $it.SubItems.Add((L "d_$($d.state)")); [void] $it.SubItems.Add([string]$d.detail)
            $it.ForeColor = switch ($d.state) { 'ok' { $Green } 'missing' { $Grey } default { $Red } }
            if ($d.state -eq 'broken') { $bad = $true }
            [void] $PG.lv.Items.Add($it)
        }
        $PG.msg.Text = if ($bad) { L 'd_some_bad' } else { L 'd_all_ok' }
        $PG.msg.ForeColor = if ($bad) { $Red } else { $Green }
    }
    $PG.run = {
        $py = (Get-Sf3dPaths).Sf3dPy
        if (-not (Test-Path $py)) { $PG.msg.Text = L 'd_nobase'; $PG.msg.ForeColor = $Red; return }
        $PG.msg.Text = L 'd_running'; $PG.msg.ForeColor = $Grey
        $item = @{ id = 'doctor'; title = (L 's_doctor'); cmd = "`"$py`" -I `"$Sf3dRepo\tool\install\doctor.py`""
                   log = Join-Path (Join-Path (Get-Sf3dDeps) 'install-logs') 'doctor.log'; skip = $false; anyExit = $true }
        Start-Runner @($item) { param($it, $what) if ($what -eq 'ok') { $S.doctor = Read-Doctor $it.log } } { param($ok) & $PG.show; Update-Chrome } $null
    }
    $b1.Add_Click({ Start-Process wscript.exe -ArgumentList "`"$Sf3dRepo\3d-animator.vbs`"" })
    $b2.Add_Click({
        $sh = New-Object -ComObject WScript.Shell
        $lnk = $sh.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) '3d-animator.lnk'))
        $lnk.TargetPath = "$env:SystemRoot\System32\wscript.exe"
        $lnk.Arguments = "`"$Sf3dRepo\3d-animator.vbs`""
        $lnk.WorkingDirectory = $Sf3dRepo
        $lnk.Save()
        Show-Msg (L 'd_shortcut_ok') | Out-Null
    })
    $b3.Add_Click({ & $PG.run })
    if ($S.doctor) { & $PG.show } elseif (-not $Snapshot) { & $PG.run }
    if ($Auto -and $Snapshot -and $S.doctor) { Save-Shot 'auto_done'; [void] $form.BeginInvoke([Action] { $form.Close() }) }
}

function Save-Shot([string] $Name) {
    [Windows.Forms.Application]::DoEvents()
    New-Item -ItemType Directory -Force $Snapshot | Out-Null
    $bmp = New-Object Drawing.Bitmap $form.Width, $form.Height
    $form.DrawToBitmap($bmp, (New-Object Drawing.Rectangle 0, 0, $form.Width, $form.Height))
    $bmp.Save((Join-Path $Snapshot "$Name.png"), [Drawing.Imaging.ImageFormat]::Png)
    $bmp.Dispose()
}

# ------------------------------------------------------------------ navigation
$btnNext.Add_Click({
    switch ($S.page) {
        0 {
            $need = @($S.checks | Where-Object { $_.req -and $_.state -eq 'miss' } | ForEach-Object { '• ' + (L "r_$($_.id)") })
            if ($need) { Show-Msg (L 'chk_need' ($need -join "`n")) 'OK' 'Warning' | Out-Null; return }
        }
        1 {
            $err = Test-DepsPath $S.deps
            if ($err) { Show-Msg $err 'OK' 'Warning' | Out-Null; return }
            if ($S.lang -ne $S.ui) { $S.ui = $S.lang; $langBox.SelectedIndex = $(if ($S.ui -eq 'ru') { 0 } else { 1 }) }
        }
        2 {
            $gb = 0; foreach ($c in $COMP.Keys) { if ($S.comps[$c]) { $gb += $COMP[$c][0] } }
            $free = Get-FreeGB $S.deps
            if ($free -lt $gb -and (Show-Msg (L 'c_low_space' $gb $free) 'YesNo' 'Warning') -ne 'Yes') { return }
        }
        3 {
            if (-not $S.token -and -not (Test-Path (Get-SavedTokenPath)) -and (Show-Msg (L 't_skip') 'YesNo' 'Warning') -ne 'Yes') { return }
        }
    }
    Show-Page ($S.page + 1)
})
$btnBack.Add_Click({ Show-Page ($S.page - 1) })
$btnClose.Add_Click({ $form.Close() })
$form.Add_FormClosing({
    param($s, $e)
    if ($R.active) {
        if ((Show-Msg (L 'i_close_running') 'YesNo' 'Warning') -ne 'Yes') { $e.Cancel = $true; return }
        Stop-Runner $false
    }
})
$langBox.SelectedIndex = $(if ($S.ui -eq 'ru') { 0 } else { 1 })
$langBox.Add_SelectedIndexChanged({
    $S.ui = if ($langBox.SelectedIndex -eq 0) { 'ru' } else { 'en' }
    if (-not $R.active) { Show-Page $S.page } else { Update-Chrome }
})

$S.deps = Get-DefaultDeps
if ($Check) { $S.page = 5 }
$form.Add_Shown({
    if ($Auto) {
        if ($Components) {
            foreach ($c in @($S.comps.Keys)) { $S.comps[$c] = ($c -eq 'base') -or (($Components -split '[,; ]+') -contains $c) }
        }
        $S.checks = Get-Checks   # (finds Blender and Godot for the config)
        Show-Page 4
        $go = $content.Controls | Where-Object { $_ -is [Windows.Forms.Button] -and $_.Text -eq (L 'i_start') } | Select-Object -First 1
        if ($go) { $go.PerformClick() }
        return
    }
    if (-not $Snapshot) { Show-Page $S.page; return }
    $S.doctor = Read-Doctor (Join-Path (Get-Sf3dDeps) 'install-logs\doctor.log')
    foreach ($n in 0..5) { Show-Page $n; Save-Shot "page$n" }
    $form.Close()
})
[void] $form.ShowDialog()
$timer.Dispose()
