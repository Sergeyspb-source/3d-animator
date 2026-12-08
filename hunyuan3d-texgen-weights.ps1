# Downloads Hunyuan3D-2 texture models (delight + paint v2-0) into the Hugging Face cache of the engines' folder (tool\config.json «deps_root»). Resumable.
# Symlinks are forced off: this Windows account cannot create them (WinError 1314).
. (Join-Path $PSScriptRoot 'tool\install\common.ps1')
$P = Get-Sf3dPaths
Set-Sf3dEnv $P
$py = $P.Sf3dPy
& $py -c @"
import huggingface_hub.file_download as fd
fd.are_symlinks_supported = lambda *a, **k: False
import time
from huggingface_hub import snapshot_download
for attempt in range(1, 7):   # a dropped connection is retried; a part already loaded is not loaded again
    try:
        p = snapshot_download('tencent/Hunyuan3D-2', max_workers=3,
            allow_patterns=['hunyuan3d-delight-v2-0/*', 'hunyuan3d-paint-v2-0/*'],
            # fp16 safetensors only where a .bin duplicate exists; keep the text encoder (.bin only)
            ignore_patterns=['*/unet/diffusion_pytorch_model.bin', '*/vae/diffusion_pytorch_model.bin', '*.ckpt', '*.onnx', '*.msgpack'])
        break
    except Exception as e:
        if attempt == 6:
            raise
        print(f'attempt {attempt} failed ({type(e).__name__}), again in {20 * attempt} s', flush=True)
        time.sleep(20 * attempt)
print('TEXWEIGHTS_DONE', p)
"@
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
