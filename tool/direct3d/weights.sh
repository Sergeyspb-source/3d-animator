#!/bin/bash
# Direct3D-V3 weights into /opt/d3/w (run as root by direct3d-install.ps1; resumable; SHA-256 against Hugging Face):
#   MostAadTech/Direct3D-V3-int8 (MIT re-upload of the official weights, int8 w8g32 safetensors, 512 + 1024 stages,
#     ~2.7 GB) - read by tool/direct3d/d3run.py's own reader, never its author's node code;
#   wushuang98/Direct3D-V3: only the configs (config.json, model_index.json, the stages' config.json);
#   facebook/dinov3-vith16plus-pretrain-lvd1689m (3.2 GB): gated - its terms (Meta DINOv3 License) accepted on
#     Hugging Face by the account whose token is in the file given as $1 (read here only, handed to curl on stdin).
set -uo pipefail
TOK=${1:?token file}
W=/opt/d3/w
mkdir -p $W
bad=0
get() {  # repo path [auth]
  mkdir -p "$(dirname "$W/$1/$2")"
  if [ -n "${3:-}" ]; then
    printf 'header = "Authorization: Bearer %s"\n' "$(tr -d '\r\n ' < "$TOK")" | \
      curl --config - -fsSL --retry 5 -C - -o "$W/$1/$2" "https://huggingface.co/$1/resolve/main/$2" || { echo "FAIL $1/$2"; bad=1; }
  else
    curl -fsSL --retry 5 -C - -o "$W/$1/$2" "https://huggingface.co/$1/resolve/main/$2" || { echo "FAIL $1/$2"; bad=1; }
  fi
}
check() {  # repo path [auth]: the file's SHA-256 against the Hub's LFS id
  local api="https://huggingface.co/api/models/$1/tree/main?recursive=1"
  local want
  if [ -n "${3:-}" ]; then
    want=$(printf 'header = "Authorization: Bearer %s"\n' "$(tr -d '\r\n ' < "$TOK")" | curl --config - -s "$api" | \
           python3 -c "import json,sys;print(next(x['lfs']['oid'] for x in json.load(sys.stdin) if x['path']=='$2'))")
  else
    want=$(curl -s "$api" | python3 -c "import json,sys;print(next(x['lfs']['oid'] for x in json.load(sys.stdin) if x['path']=='$2'))")
  fi
  have=$(sha256sum "$W/$1/$2" | cut -d' ' -f1)
  [ "$want" = "$have" ] && echo "OK  $1/$2" || { echo "BAD $1/$2"; bad=1; }
}
O=wushuang98/Direct3D-V3; Q=MostAadTech/Direct3D-V3-int8; D=facebook/dinov3-vith16plus-pretrain-lvd1689m
for f in config.json model_index.json LICENSE shape_transformers_512/config.json shape_transformers_1024/config.json; do get $O $f; done
for s in 512 1024; do
  get $Q shape_transformers_$s/config.json
  [ -f $W/$Q/shape_transformers_$s/model.safetensors.ok ] || { get $Q shape_transformers_$s/model.safetensors &&
    check $Q shape_transformers_$s/model.safetensors && touch $W/$Q/shape_transformers_$s/model.safetensors.ok; }
done
for f in config.json preprocessor_config.json LICENSE.md README.md; do get $D $f auth; done
[ -f $W/$D/model.safetensors.ok ] || { get $D model.safetensors auth && check $D model.safetensors auth && touch $W/$D/model.safetensors.ok; }
[ $bad = 0 ] && echo "Direct3D-V3 weights ok" || { echo "Direct3D-V3 weights: something failed (see above); run again"; exit 1; }
