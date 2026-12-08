# Builds the interface's web page (tool\web\front -> dist) with Node.js 18+ and npm. The launchers do the same when the
# page's sources change; the installer runs it once so the first start is quick.
$ErrorActionPreference = 'Continue'   # npm writes notices to stderr; exit codes are checked
. (Join-Path $PSScriptRoot 'common.ps1')
Update-SessionPath
$npm = (Get-Command npm.cmd -ErrorAction SilentlyContinue).Source
if (-not $npm) { throw 'npm is not found: install Node.js 18+ (install.bat does it)' }
$front = Join-Path $Sf3dTool 'web\front'
Push-Location $front
Write-Output "1/2 npm install ($front)"
Invoke-Native 'npm install' { & $npm install --no-audit --no-fund }
Write-Output '2/2 npm run build'
Invoke-Native 'npm run build' { & $npm run build }
Pop-Location
if (-not (Test-Path (Join-Path $front 'dist\index.html'))) { throw 'the page was not built (no dist\index.html)' }
Write-Output 'PAGE_BUILD_DONE'
