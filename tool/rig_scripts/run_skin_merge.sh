#!/bin/bash
# UniRig step 2+3: skinning (input = the skeleton FBX of step 1) and merge back onto the textured original.
# Usage: run_skin_merge.sh <name>
# rigging.py gives SF3D_UNIRIG_SRC and SF3D_RIG_STAGE as Git Bash paths (/d/...).
name="${1:-model}"
stage="${SF3D_RIG_STAGE:-/d/conda/rig}"
cd "${SF3D_UNIRIG_SRC:-/d/My projects/SF3D/unirig-src}" || exit 1
bash launch/inference/generate_skin.sh \
    --input "${stage}/out/${name}_skel.fbx" \
    --output "${stage}/out/${name}_skin.fbx" \
    --output_dir "${stage}/out"
echo "SKIN_EXIT=$?"
bash launch/inference/merge.sh \
    --source "${stage}/out/${name}_skin.fbx" \
    --target "${stage}/in/${name}.glb" \
    --output "${stage}/out/${name}_rigged.glb"
echo "MERGE_EXIT=$?"
