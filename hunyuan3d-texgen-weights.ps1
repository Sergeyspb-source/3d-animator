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
# The paint pipeline builds its UNet from the model folder's own unet/modules.py (not from hunyuan3d-src): the same
# local patch as patches/hunyuan3d-paint-safetensors.patch goes there too, or it asks for the .bin left out above.
import os
m = os.path.join(p, 'hunyuan3d-paint-v2-0', 'unet', 'modules.py')
src = open(m, encoding='utf-8', newline='').read()
if 'local patch' not in src:
    nl = '\r\n' if '\r\n' in src else '\n'
    # (single quotes only: Windows PowerShell 5.1 strips double quotes from a native program's argument)
    old = '        unet_ckpt = torch.load(unet_ckpt_path, map_location=\'cpu\', weights_only=True)' + nl
    if old not in src:
        raise SystemExit('PAINT_PATCH: the line to patch is not in ' + m)
    new = nl.join(['        # local patch: use the .safetensors copy when the 3.5 GB .bin was not downloaded',
                   '        st_path = os.path.join(pretrained_model_name_or_path, \'diffusion_pytorch_model.safetensors\')',
                   '        if not os.path.exists(unet_ckpt_path) and os.path.exists(st_path):',
                   '            from safetensors.torch import load_file',
                   '            unet_ckpt = load_file(st_path, device=\'cpu\')',
                   '        else:',
                   '            unet_ckpt = torch.load(unet_ckpt_path, map_location=\'cpu\', weights_only=True)']) + nl
    open(m, 'w', encoding='utf-8', newline='').write(src.replace(old, new, 1))
    print('PAINT_PATCH applied', m)
print('TEXWEIGHTS_DONE', p)
"@
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
