// The clip editor's bake (anim_fix.py calls it): node anim_fix_bake.mjs <job.json>
// job = {src: the character's clip GLB, out: the fixed clips' GLB, clips: [{name, layers}]} -> out (the skeleton, no
// mesh, the fixed clips under their own names; the other channels of each clip copied as they are), a line
// «ANIM_FIX_OK {...}» with the clips' frames. The same code as the editor's preview (anim_fix_core.mjs).
import { readFileSync, writeFileSync, renameSync } from 'node:fs';
import { Rig, readGLB, readClips, bake, writeFixGLB, joints, evaluate } from './anim_fix_core.mjs';

const job = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const g = readGLB(readFileSync(job.src));
const rig = new Rig(g.json);
const all = readClips(g);
const items = [], info = [];
for (const c of job.clips || []) {
  const clip = all.find((x) => x.name === c.name);
  if (!clip) { info.push({ name: c.name, error: 'no such clip' }); continue; }
  const t0 = Date.now();
  const baked = bake(rig, clip, c.layers || []);
  // the joints out of their ranges before and after (frames counted)
  let before = 0, after = 0;
  for (let f = 0; f < clip.frames; f++) {
    if (joints(rig, rig.world(evaluate(rig, clip, f, []))).some((j) => j.bad.length)) before++;
    if (joints(rig, rig.world(evaluate(rig, clip, f, c.layers || []))).some((j) => j.bad.length)) after++;
  }
  items.push({ clip, name: c.name, baked });
  info.push({ name: c.name, frames: clip.frames, fps: clip.fps, seconds: +((clip.frames - 1) / clip.fps).toFixed(3),
    bones: baked.rot.size, moved: baked.pos.size, bad_before: before, bad_after: after, ms: Date.now() - t0 });
}
if (items.length) {
  const tmp = job.out + '.part';
  writeFileSync(tmp, writeFixGLB(g, items));
  renameSync(tmp, job.out);
}
console.log('ANIM_FIX_OK ' + JSON.stringify({ out: items.length ? job.out : null, clips: info }));
