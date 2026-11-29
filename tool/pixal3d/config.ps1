# Shared by pixal3d-install.ps1 and pixal3d-weights.ps1 (dot-sourced): the Pixal3D settings in tool\config.json.
# A key comes from the environment first (SF3D_PIXAL3D_ROOT ...), then from tool\config.json, like in
# tool\pixal3d_engine.py. Writing changes only the given top-level keys, as text: the rest of the file (other settings,
# the API key) stays byte for byte; nothing of it is printed. No config.json yet -> it starts from config.example.json.
$P3Cfg = Join-Path (Split-Path $PSScriptRoot) 'config.json'   # this file is tool\pixal3d\config.ps1

function Get-P3Setting([string] $Key) {
    $v = [Environment]::GetEnvironmentVariable('SF3D_' + $Key.ToUpper())
    if ($v) { return $v }
    if (Test-Path $P3Cfg) {
        $c = [IO.File]::ReadAllText($P3Cfg) | ConvertFrom-Json
        if ($c.PSObject.Properties[$Key] -and $c.$Key) { return [string] $c.$Key }
    }
    return ''
}

function Set-P3Settings([hashtable] $Values) {
    if (-not (Test-Path $P3Cfg)) { Copy-Item (Join-Path (Split-Path $P3Cfg) 'config.example.json') $P3Cfg }
    $text = [IO.File]::ReadAllText($P3Cfg)
    $null = $text | ConvertFrom-Json   # stop here if the file is not valid JSON: never write over it
    foreach ($k in $Values.Keys) {
        $val = '"' + (([string] $Values[$k]) -replace '\\', '\\' -replace '"', '\"') + '"'
        $re = '("' + [regex]::Escape($k) + '"\s*:\s*)(?:"(?:[^"\\]|\\.)*"|null)'
        if ($text -match $re) {
            $text = ([regex] $re).Replace($text, [Text.RegularExpressions.MatchEvaluator] { param($m) $m.Groups[1].Value + $val }, 1)
        } else {
            $end = $text.LastIndexOf('}')
            $body = $text.Substring(0, $end).TrimEnd()
            $sep = if ($body.EndsWith('{')) { '' } else { ',' }
            $text = $body + $sep + "`n    `"$k`": $val`n" + $text.Substring($end)
        }
    }
    $null = $text | ConvertFrom-Json
    [IO.File]::WriteAllText($P3Cfg, $text, (New-Object Text.UTF8Encoding $false))
}

function ConvertTo-WslPath([string] $Path) {
    $p = [IO.Path]::GetFullPath($Path) -replace '\\', '/'
    if ($p -notmatch '^[A-Za-z]:/') { throw "not a folder on a Windows drive: $Path" }
    '/mnt/' + $p.Substring(0, 1).ToLower() + $p.Substring(2).TrimEnd('/')
}

function Get-P3Root {
    $r = Get-P3Setting 'pixal3d_root'
    if (-not $r) { return '' }
    [IO.Path]::GetFullPath($r)
}
