# Downloads the Hunyuan3D-2mv shape models (multiview: the base one and the turbo one for «Fast shape», ~4.9 GB each)
# into the Hugging Face cache of the engines' folder (tool\config.json «deps_root»). Resumable: just run again.
. (Join-Path $PSScriptRoot 'tool\install\common.ps1')
$P = Get-Sf3dPaths
Set-Sf3dEnv $P
$py = $P.Sf3dPy   # sf3d env already has huggingface_hub
& $py -c @"
import time
from huggingface_hub import snapshot_download
for attempt in range(1, 7):   # a dropped connection is retried; a part already loaded is not loaded again
    try:
        p = snapshot_download('tencent/Hunyuan3D-2mv',
            allow_patterns=['hunyuan3d-dit-v2-mv/config.yaml', 'hunyuan3d-dit-v2-mv/model.fp16.safetensors',
                            'hunyuan3d-dit-v2-mv-turbo/config.yaml', 'hunyuan3d-dit-v2-mv-turbo/model.fp16.safetensors',
                            '*.md', 'LICENSE*'])
        break
    except Exception as e:
        if attempt == 6:
            raise
        print(f'attempt {attempt} failed ({type(e).__name__}), again in {20 * attempt} s', flush=True)
        time.sleep(20 * attempt)
print('WEIGHTS_DONE', p)
"@
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
