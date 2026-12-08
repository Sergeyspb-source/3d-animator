#!/bin/bash
# UniRig step 1: skeleton prediction. Staged files live in a space-free folder (SF3D_RIG_STAGE, config «rig_stage»).
# Uses the "lowmem" task (5 beams, fewer surface samples): the original needs more than 6 GB of VRAM on a 8 GB card
# and runs out of memory next to the Windows desktop; this one needs about 3.5 GB and gave the same skeleton.
# Usage: run_skel.sh <name> [faces_target_count] [seed]
# rigging.py gives SF3D_UNIRIG_SRC and SF3D_RIG_STAGE as Git Bash paths (/d/...).
name="${1:-model}"
faces="${2:-50000}"
seed="${3:-12345}"
stage="${SF3D_RIG_STAGE:-/d/conda/rig}"
cd "${SF3D_UNIRIG_SRC:-/d/My projects/SF3D/unirig-src}" || exit 1
bash launch/inference/generate_skeleton.sh \
    --input "${stage}/in/${name}.glb" \
    --output "${stage}/out/${name}_skel.fbx" \
    --output_dir "${stage}/out" \
    --faces_target_count "${faces}" \
    --seed "${seed}" \
    --skeleton_task configs/task/quick_inference_skeleton_articulationxl_ar_256_lowmem.yaml
echo "SKEL_EXIT=$?"
