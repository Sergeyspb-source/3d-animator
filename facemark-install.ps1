# OPTIONAL. MediaPipe Face Landmarker (Apache-2.0) for «Models -> Improve -> Face by its points» and «Character -> Face
# -> Face from a video»: its own small venv «facemark» (MediaPipe pins its numpy and protobuf, the app's env stays apart)
# made from the sf3d env's Python, and the face_landmarker.task model (3.6 MB, SHA-256 checked). ~1 GB, ~3 min.
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
. (Join-Path $PSScriptRoot 'tool\install\common.ps1')
$P = Get-Sf3dPaths
Set-Sf3dEnv $P
if (-not (Test-Path $P.Sf3dPy)) { throw "no sf3d env ($($P.Sf3dEnv)): run sf3d-install.ps1 first" }
$venv = $P.FacemarkEnv
$py = Join-Path $venv 'Scripts\python.exe'
$model = Join-Path $P.Deps 'models\mediapipe\face_landmarker.task'
$url = 'https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task'
$sha = '64184E229B263107BC2B804C6625DB1341FF2BB731874B0BCC2FE6544E0BC9FF'

Write-Output "1/2 venv $venv with MediaPipe 0.10.21 (tool\install\locks\facemark.txt)"
if (-not (Test-Path $py)) { Invoke-Native 'venv' { & $P.Sf3dPy -m venv $venv } }
Invoke-Native 'pip mediapipe' { & $py -m pip install --disable-pip-version-check --progress-bar off --no-deps -r (Join-Path $P.Tool 'install\locks\facemark.txt') }

Write-Output "2/2 the model -> $model"
New-Item -ItemType Directory -Force (Split-Path $model) | Out-Null
if (-not (Test-Path $model) -or (Get-FileHash $model -Algorithm SHA256).Hash -ne $sha) {
    curl.exe -L --fail --retry 5 -s -S -o $model $url
    if (-not (Test-Path $model) -or (Get-FileHash $model -Algorithm SHA256).Hash -ne $sha) {
        if (Test-Path $model) { Remove-Item $model -Confirm:$false }
        throw 'face_landmarker.task: download failed or SHA-256 differs; run again'
    }
}
Invoke-Native 'the check' { & $py -c "import mediapipe; print('FACEMARK_OK mediapipe', mediapipe.__version__)" }
Write-Output 'FACEMARK_INSTALL_DONE'
