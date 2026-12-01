// The clip editor's bake (anim_fix.py calls it): node anim_fix_bake.mjs <job.json>
// job = {src: the character's clip GLB, out: the fixed clips' GLB, fist: the character's fist (landmarks.fist_hand) or
// null, clips: [{name, layers, time: {start, end, speed, mirror, name}}]} -> out (the skeleton, no mesh, the fixed
// clips under their own names - or time.name; the other channels of each clip copied as they are unless its time
// changed), a line «ANIM_FIX_OK {...}» with the clips' frames and the check before / after. The same code as the
// editor's preview (anim_fix_core.mjs).
//   node anim_fix_bake.mjs inject <target.glb> <fixed.glb> <out.glb> [loops.json] - the fixed clips put into the target
//   (same names replaced, new ones added): «Watch the clips» shows them, «To the game» writes them -> «ANIM_FIX_INJECT {...}»
import { readFileSync, writeFileSync, renameSync } from 'node:fs';
import { Rig, Skin, readGLB, readClips, bake, writeFixGLB, joints, evaluate, timeOf, mergeClips, injectClips } from './anim_fix_core.mjs';

if (process.argv[2] === 'inject') {
  const [, , , target, fixed, out, loopsF] = process.argv;
  const loops = new Set(loopsF ? JSON.parse(readFileSync(loopsF, 'utf8')) : []);
  const r = injectClips(readGLB(readFileSync(target)), readGLB(readFileSync(fixed)), loops);
  writeFileSync(out + '.part', r.glb); renameSync(out + '.part', out);
  console.log('ANIM_FIX_INJECT ' + JSON.stringify({ out, replaced: r.replaced, added: r.added, bytes: r.glb.length }));
  process.exit(0);
}
const job = JSON.parse(readFileSync(process.argv[2], 'utf8'));
// a gallery block (clips only) on the character's model: one file of both
const g = job.model ? mergeClips(readGLB(readFileSync(job.model)), readGLB(readFileSync(job.src))) : readGLB(readFileSync(job.src));
const rig = new Rig(g.json);
rig.skin = new Skin(g, rig);
rig.fist = job.fist || null;
const all = readClips(g);
const items = [], info = [];
for (const c of job.clips || []) {
  const clip = all.find((x) => x.name === c.name);
  if (!clip) { info.push({ name: c.name, error: 'no such clip' }); continue; }
  const t0 = Date.now();
  const layers = c.layers || [];
  const baked = bake(rig, clip, layers, c.time);
  // the joints out of their ranges and the feet under the floor, before and after (frames counted, source frames)
  const sk = rig.skin.ok ? rig.skin : null, tol = 0.006 * rig.height;
  const count = (ls) => {
    let bad = 0, under = 0;
    for (let f = 0; f < clip.frames; f++) {
      const W = rig.world(evaluate(rig, clip, f, ls));
      if (joints(rig, W).some((j) => j.bad.length)) bad++;
      if (sk && (sk.floor - sk.lowest(W, 'L') > tol || sk.floor - sk.lowest(W, 'R') > tol)) under++;
    }
    return [bad, under];
  };
  const [b0, u0] = count([]), [b1, u1] = count(layers);
  const name = (c.time && c.time.name) || c.name, t = timeOf(clip, c.time);
  items.push({ clip, name, baked });
  info.push({ name, source: c.name, frames: t.frames, fps: clip.fps, seconds: +((t.frames - 1) / clip.fps).toFixed(3),
    bones: baked.rot.size, moved: baked.pos.size, full: baked.full, mirror: t.mirror, speed: t.speed, trim: [t.start, t.end],
    bad_before: b0, bad_after: b1, under_before: u0, under_after: u1, seam: layers.some((L) => L.kind === 'seam' && L.on !== false), ms: Date.now() - t0 });
}
if (items.length) {
  const tmp = job.out + '.part';
  writeFileSync(tmp, writeFixGLB(g, items));
  renameSync(tmp, job.out);
}
console.log('ANIM_FIX_OK ' + JSON.stringify({ out: items.length ? job.out : null, clips: info }));
