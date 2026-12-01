// The clip editor's layers (anim_fix_editor.html, «Character → Animations → Edit»): fixes kept BESIDE a clip, never in
// it - a bone's turn (and the hips' shift) or a hand's / foot's pull solved by two-bone IK, over a range of frames
// with soft edges (the weight eases in and out). One code for the editor's preview and the bake (anim_fix_bake.mjs in
// node): what is seen is what is baked. Plain JS, no imports; glTF in, glTF out (no Blender round trip: the bones'
// axes and the other clips stay byte for byte).
//
// Units: frames of the clip's own rate (30 for Blender's exports); a layer = {id, name, kind: 'bone' | 'ik', on,
//   a, b (full-weight frames, inclusive), ein, eout (frames of the ease before a / after b),
//   bone: node name, rot: [x,y,z,w] turn in the bone's own frame, pos: [x,y,z] shift in its parent's frame,
//   limb: 'hand_L' | 'hand_R' | 'foot_L' | 'foot_R', off: [x,y,z] pull of the hand / foot (space 'body' = turns with
//   the hips, 'world'), twist: degrees the elbow / knee swings about the shoulder-to-hand line, keep: the hand / foot
//   keeps its turn in the world (default), rot: its own turn after the IK}.

// ---------------------------------------------------------------- vectors [x,y,z], quaternions [x,y,z,w]
export const V = {
  add: (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]],
  sub: (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]],
  mul: (a, s) => [a[0] * s, a[1] * s, a[2] * s],
  dot: (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2],
  cross: (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]],
  len: (a) => Math.hypot(a[0], a[1], a[2]),
  dist: (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]),
  norm: (a) => { const l = Math.hypot(a[0], a[1], a[2]); return l > 1e-12 ? [a[0] / l, a[1] / l, a[2] / l] : [0, 0, 0]; },
  lerp: (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t],
  cmul: (a, b) => [a[0] * b[0], a[1] * b[1], a[2] * b[2]],
  perp: (a, u) => { const d = a[0] * u[0] + a[1] * u[1] + a[2] * u[2]; return [a[0] - u[0] * d, a[1] - u[1] * d, a[2] - u[2] * d]; },
};
export const Q = {
  id: () => [0, 0, 0, 1],
  mul: (a, b) => [
    a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1],
    a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0],
    a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3],
    a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2]],
  conj: (q) => [-q[0], -q[1], -q[2], q[3]],
  norm: (q) => { const l = Math.hypot(q[0], q[1], q[2], q[3]) || 1; return [q[0] / l, q[1] / l, q[2] / l, q[3] / l]; },
  rot: (q, v) => {   // v + 2w(u×v) + 2u×(u×v)
    const u = [q[0], q[1], q[2]], w = q[3], c = V.cross(u, v), cc = V.cross(u, c);
    return [v[0] + 2 * (w * c[0] + cc[0]), v[1] + 2 * (w * c[1] + cc[1]), v[2] + 2 * (w * c[2] + cc[2])];
  },
  slerp: (a, b, t) => {
    let d = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3], s = 1;
    if (d < 0) { d = -d; s = -1; }
    let k0, k1;
    if (d > 0.9995) { k0 = 1 - t; k1 = t * s; }
    else { const th = Math.acos(d), sn = Math.sin(th); k0 = Math.sin((1 - t) * th) / sn; k1 = s * Math.sin(t * th) / sn; }
    return Q.norm([a[0] * k0 + b[0] * k1, a[1] * k0 + b[1] * k1, a[2] * k0 + b[2] * k1, a[3] * k0 + b[3] * k1]);
  },
  pow: (q, t) => (t >= 1 ? q.slice() : Q.slerp([0, 0, 0, 1], q, t)),   // the share t of a turn from no turn
  axis: (ax, ang) => { const s = Math.sin(ang / 2), n = V.norm(ax); return [n[0] * s, n[1] * s, n[2] * s, Math.cos(ang / 2)]; },
  fromTo: (a, b) => {   // the shortest turn taking the direction a to b
    const u = V.norm(a), v = V.norm(b), d = V.dot(u, v);
    if (d < -0.999999) { let ax = V.cross([1, 0, 0], u); if (V.len(ax) < 1e-6) ax = V.cross([0, 1, 0], u); return Q.axis(ax, Math.PI); }
    const c = V.cross(u, v); return Q.norm([c[0], c[1], c[2], 1 + d]);
  },
  basis: (x, y, z) => {   // the turn whose columns are x, y, z
    const m00 = x[0], m01 = y[0], m02 = z[0], m10 = x[1], m11 = y[1], m12 = z[1], m20 = x[2], m21 = y[2], m22 = z[2];
    const tr = m00 + m11 + m22;
    let q;
    if (tr > 0) { const s = 0.5 / Math.sqrt(tr + 1); q = [(m21 - m12) * s, (m02 - m20) * s, (m10 - m01) * s, 0.25 / s]; }
    else if (m00 > m11 && m00 > m22) { const s = 2 * Math.sqrt(1 + m00 - m11 - m22); q = [0.25 * s, (m01 + m10) / s, (m02 + m20) / s, (m21 - m12) / s]; }
    else if (m11 > m22) { const s = 2 * Math.sqrt(1 + m11 - m00 - m22); q = [(m01 + m10) / s, 0.25 * s, (m12 + m21) / s, (m02 - m20) / s]; }
    else { const s = 2 * Math.sqrt(1 + m22 - m00 - m11); q = [(m02 + m20) / s, (m12 + m21) / s, 0.25 * s, (m10 - m01) / s]; }
    return Q.norm(q);
  },
  angle: (q) => 2 * Math.acos(Math.min(1, Math.abs(q[3]))),
};
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
const smooth = (x) => x * x * (3 - 2 * x);
const DEG = Math.PI / 180;

// ---------------------------------------------------------------- GLB in
export function readGLB(buf) {
  const u8 = buf instanceof Uint8Array ? buf : new Uint8Array(buf);
  const dv = new DataView(u8.buffer, u8.byteOffset, u8.byteLength);
  if (dv.getUint32(0, true) !== 0x46546C67) throw new Error('not a GLB');
  let off = 12, json = null, bin = new Uint8Array(0);
  while (off + 8 <= u8.length) {
    const len = dv.getUint32(off, true), type = dv.getUint32(off + 4, true), chunk = u8.subarray(off + 8, off + 8 + len);
    if (type === 0x4E4F534A) json = JSON.parse(new TextDecoder().decode(chunk));
    else if (type === 0x004E4942) bin = chunk;
    off += 8 + len;
  }
  return { json, bin };
}
const NCOMP = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4, MAT2: 4, MAT3: 9, MAT4: 16 };
const CSIZE = { 5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4 };
export function accessor(g, i) {   // any accessor as floats (normalised integers turned into -1..1 / 0..1)
  const a = g.json.accessors[i], n = NCOMP[a.type], out = new Float32Array(a.count * n);
  if (a.bufferView === undefined) return out;
  const bv = g.json.bufferViews[a.bufferView], size = CSIZE[a.componentType];
  const base = (bv.byteOffset || 0) + (a.byteOffset || 0), stride = bv.byteStride || size * n;
  const dv = new DataView(g.bin.buffer, g.bin.byteOffset);
  const rd = {
    5126: (o) => dv.getFloat32(o, true), 5120: (o) => dv.getInt8(o), 5121: (o) => dv.getUint8(o),
    5122: (o) => dv.getInt16(o, true), 5123: (o) => dv.getUint16(o, true), 5125: (o) => dv.getUint32(o, true),
  }[a.componentType];
  const nm = a.normalized ? { 5120: (x) => Math.max(x / 127, -1), 5121: (x) => x / 255, 5122: (x) => Math.max(x / 32767, -1), 5123: (x) => x / 65535 }[a.componentType] : null;
  for (let k = 0; k < a.count; k++) {
    for (let c = 0; c < n; c++) {
      const x = rd(base + k * stride + c * size);
      out[k * n + c] = nm ? nm(x) : x;
    }
  }
  return out;
}

// ---------------------------------------------------------------- the skeleton
// humanoid bones by the names our rigs use (Mixamo's, Godot's humanoid; «mixamorig:» or any «xx:» / «xx_» prefix)
const SEM = { hips: ['Hips'], spine: ['Spine'], head: ['Head'] };
for (const s of ['L', 'R']) {
  const m = s === 'L' ? 'Left' : 'Right';
  Object.assign(SEM, {
    ['clav_' + s]: [m + 'Shoulder'], ['arm_' + s]: [m + 'Arm', m + 'UpperArm'], ['forearm_' + s]: [m + 'ForeArm', m + 'LowerArm'],
    ['hand_' + s]: [m + 'Hand'], ['thigh_' + s]: [m + 'UpLeg', m + 'UpperLeg'], ['shin_' + s]: [m + 'Leg', m + 'LowerLeg'],
    ['foot_' + s]: [m + 'Foot'], ['toe_' + s]: [m + 'ToeBase', m + 'Toes'], ['mid_' + s]: [m + 'HandMiddle1', m + 'MiddleProximal'],
  });
}
export const LIMBS = { hand_L: ['arm_L', 'forearm_L', 'hand_L'], hand_R: ['arm_R', 'forearm_R', 'hand_R'],
  foot_L: ['thigh_L', 'shin_L', 'foot_L'], foot_R: ['thigh_R', 'shin_R', 'foot_R'] };

export class Rig {
  constructor(json) {
    const N = json.nodes || [];
    this.n = N.length;
    this.names = N.map((x, i) => x.name || 'node' + i);
    this.parent = new Array(this.n).fill(-1);
    N.forEach((x, i) => (x.children || []).forEach((c) => { this.parent[c] = i; }));
    this.t = []; this.r = []; this.s = [];
    N.forEach((x) => {
      if (x.matrix) { const d = decompose(x.matrix); this.t.push(d.t); this.r.push(d.r); this.s.push(d.s); return; }
      this.t.push(x.translation ? [...x.translation] : [0, 0, 0]);
      this.r.push(x.rotation ? Q.norm([...x.rotation]) : [0, 0, 0, 1]);
      this.s.push(x.scale ? [...x.scale] : [1, 1, 1]);
    });
    this.order = [];
    const seen = new Uint8Array(this.n);
    const visit = (i) => { if (seen[i]) return; seen[i] = 1; this.order.push(i); (N[i].children || []).forEach(visit); };
    for (let i = 0; i < this.n; i++) if (this.parent[i] < 0) visit(i);
    this.joints = new Set((json.skins || []).flatMap((s) => s.joints || []));
    this.byName = new Map(this.names.map((nm, i) => [nm, i]));
    this.sem = {};
    for (const [k, cands] of Object.entries(SEM)) {
      for (const c of cands) {
        const i = this.names.findIndex((nm, j) => this.joints.has(j) && (nm === c || nm.endsWith(':' + c) || nm.endsWith('_' + c)));
        if (i >= 0) { this.sem[k] = i; break; }
      }
    }
    this.rest = this.world(this.restLocals());
    // the body's forward at rest: from the heels to the toes (else +Z, glTF's front)
    let f = [0, 0, 0];
    for (const s of ['L', 'R']) if (this.sem['foot_' + s] !== undefined && this.sem['toe_' + s] !== undefined) f = V.add(f, V.sub(this.rest.pos[this.sem['toe_' + s]], this.rest.pos[this.sem['foot_' + s]]));
    f[1] = 0;
    this.fwd = V.len(f) > 1e-9 ? V.norm(f) : [0, 0, 1];
    this.height = this.measure();
    this.limbs = {};
    for (const [k, [u, l, e]] of Object.entries(LIMBS)) {
      const c = { upper: this.sem[u], lower: this.sem[l], end: this.sem[e] };
      if (c.upper === undefined || c.lower === undefined || c.end === undefined) continue;
      if (!this.isAncestor(c.upper, c.lower) || !this.isAncestor(c.lower, c.end)) continue;
      const leg = k.startsWith('foot');
      // the hinge (elbow, knee) in the upper bone's own frame: the lower bone swings forward (elbow) or back (knee)
      const A = this.rest.pos[c.upper], B = this.rest.pos[c.lower];
      const n = V.norm(V.cross(V.norm(V.sub(B, A)), leg ? V.mul(this.fwd, -1) : this.fwd));
      c.hinge = Q.rot(Q.conj(this.rest.rot[c.upper]), n);
      c.bendRest = leg ? this.fwd : V.norm(V.add(V.mul(this.fwd, -1), [0, -0.5, 0]));   // where the knee / elbow points when straight
      // the hand's / foot's axis in the lower bone's frame (twist of the wrist measured about it)
      c.axis = V.norm(Q.rot(Q.conj(this.rest.rot[c.lower]), V.sub(this.rest.pos[c.end], B)));
      c.relRest = Q.mul(Q.conj(this.rest.rot[c.lower]), this.rest.rot[c.end]);
      c.leg = leg;
      this.limbs[k] = c;
    }
  }
  isAncestor(a, b) { for (let p = this.parent[b]; p >= 0; p = this.parent[p]) if (p === a) return true; return false; }
  measure() {
    let lo = Infinity, hi = -Infinity;
    for (const j of this.joints) { const y = this.rest.pos[j][1]; lo = Math.min(lo, y); hi = Math.max(hi, y); }
    return hi > lo ? (hi - lo) * 1.08 : 1;   // (bones only: the head's top and the soles are a bit further)
  }
  restLocals() { return { t: this.t.map((v) => v.slice()), r: this.r.map((v) => v.slice()), s: this.s.map((v) => v.slice()) }; }
  // world places and turns of every node (uniform scales: a skeleton's)
  world(L) {
    const pos = new Array(this.n), rot = new Array(this.n), scl = new Array(this.n);
    for (const i of this.order) {
      const p = this.parent[i];
      if (p < 0) { pos[i] = L.t[i].slice(); rot[i] = L.r[i].slice(); scl[i] = L.s[i].slice(); continue; }
      pos[i] = V.add(pos[p], Q.rot(rot[p], V.cmul(scl[p], L.t[i])));
      rot[i] = Q.norm(Q.mul(rot[p], L.r[i]));
      scl[i] = V.cmul(scl[p], L.s[i]);
    }
    return { pos, rot, scl };
  }
  parentRot(W, i) { const p = this.parent[i]; return p < 0 ? [0, 0, 0, 1] : W.rot[p]; }
  // the hips' turn now against their turn at rest (offsets «with the body» turn by it)
  bodyRot(W) { const h = this.sem.hips; return h === undefined ? [0, 0, 0, 1] : Q.norm(Q.mul(W.rot[h], Q.conj(this.rest.rot[h]))); }
}
function decompose(m) {   // column-major 4x4 -> t, r, s
  const t = [m[12], m[13], m[14]];
  const sx = Math.hypot(m[0], m[1], m[2]), sy = Math.hypot(m[4], m[5], m[6]), sz = Math.hypot(m[8], m[9], m[10]);
  const r = Q.basis([m[0] / sx, m[1] / sx, m[2] / sx], [m[4] / sy, m[5] / sy, m[6] / sy], [m[8] / sz, m[9] / sz, m[10] / sz]);
  return { t, r, s: [sx, sy, sz] };
}

// ---------------------------------------------------------------- clips
export function readClips(g) {
  return (g.json.animations || []).map((a, ai) => {
    const channels = [];
    let t0 = Infinity, t1 = -Infinity, steps = [];
    for (const c of a.channels || []) {
      if (c.target.node === undefined || !['translation', 'rotation', 'scale'].includes(c.target.path)) continue;
      const s = a.samplers[c.sampler];
      const times = accessor(g, s.input), values = accessor(g, s.output);
      const interp = s.interpolation || 'LINEAR';
      channels.push({ node: c.target.node, path: c.target.path, times, values, interp, input: s.input, output: s.output, sampler: c.sampler });
      if (times.length) { t0 = Math.min(t0, times[0]); t1 = Math.max(t1, times[times.length - 1]); }
      if (interp === 'LINEAR' && times.length > 2) steps.push(times[1] - times[0]);
    }
    if (!isFinite(t0)) { t0 = 0; t1 = 0; }
    steps.sort((x, y) => x - y);
    const dt = steps.length ? steps[steps.length >> 1] : 1 / 30;
    const fps = clamp(Math.round(1 / Math.max(dt, 1e-4)), 10, 120);
    const frames = Math.max(1, Math.round((t1 - t0) * fps) + 1);
    return { index: ai, name: a.name || 'clip' + ai, channels, t0, t1, fps, frames };
  });
}
function sampleChannel(ch, t) {
  const T = ch.times, n = ch.path === 'rotation' ? 4 : 3, m = T.length, cub = ch.interp === 'CUBICSPLINE';
  const val = (k) => { const o = (cub ? k * 3 + 1 : k) * n; return Array.from(ch.values.subarray(o, o + n)); };
  if (!m) return null;
  if (t <= T[0]) return val(0);
  if (t >= T[m - 1]) return val(m - 1);
  let lo = 0, hi = m - 1;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (T[mid] <= t) lo = mid; else hi = mid; }
  if (ch.interp === 'STEP') return val(lo);
  const d = T[hi] - T[lo], u = d > 0 ? (t - T[lo]) / d : 0;
  if (cub) {
    const p0 = val(lo), p1 = val(hi), o0 = (lo * 3 + 2) * n, i1 = (hi * 3) * n, u2 = u * u, u3 = u2 * u;
    const out = p0.map((x, c) => (2 * u3 - 3 * u2 + 1) * x + (u3 - 2 * u2 + u) * d * ch.values[o0 + c]
      + (-2 * u3 + 3 * u2) * p1[c] + (u3 - u2) * d * ch.values[i1 + c]);
    return n === 4 ? Q.norm(out) : out;
  }
  return n === 4 ? Q.slerp(val(lo), val(hi), u) : V.lerp(val(lo), val(hi), u);
}
export const frameTime = (clip, f) => clip.t0 + f / clip.fps;
// the clip's pose at frame f (fractions allowed): every node's local place / turn / scale, rest where the clip says nothing
export function pose(rig, clip, f) {
  const L = rig.restLocals(), t = frameTime(clip, f);
  for (const ch of clip.channels) {
    const v = sampleChannel(ch, t); if (!v) continue;
    if (ch.path === 'rotation') L.r[ch.node] = Q.norm(v); else if (ch.path === 'translation') L.t[ch.node] = v; else L.s[ch.node] = v;
  }
  return L;
}

// ---------------------------------------------------------------- layers
export function weight(L, f) {
  if (!L || L.on === false) return 0;
  const a = L.a ?? 0, b = L.b ?? a, ei = Math.max(0, L.ein || 0), eo = Math.max(0, L.eout || 0);
  if (f >= a && f <= b) return 1;
  if (f < a) return ei > 0 && f > a - ei ? smooth((f - (a - ei)) / ei) : 0;
  return eo > 0 && f < b + eo ? smooth((b + eo - f) / eo) : 0;
}
// the nodes a layer changes (what the bake writes anew)
export function touched(rig, L) {
  if (L.kind === 'bone') { const i = rig.byName.get(L.bone); return i === undefined ? [] : [i]; }
  const c = rig.limbs[L.limb]; return c ? [c.upper, c.lower, c.end] : [];
}
// layers [0, upto) put on the pose P (changed in place); IK layers solve on what the layers before them made
export function applyLayers(rig, P, f, layers, upto = layers.length) {
  for (let k = 0; k < upto; k++) {
    const L = layers[k], w = weight(L, f);
    if (w <= 0) continue;
    if (L.kind === 'bone') {
      const i = rig.byName.get(L.bone); if (i === undefined) continue;
      if (L.rot) P.r[i] = Q.norm(Q.mul(P.r[i], Q.pow(L.rot, w)));
      if (L.pos) P.t[i] = V.add(P.t[i], V.mul(L.pos, w));
    } else if (L.kind === 'ik') ikLayer(rig, P, L, w);
  }
  return P;
}
export function evaluate(rig, clip, f, layers, upto) { return applyLayers(rig, pose(rig, clip, f), f, layers || [], upto); }

// two-bone IK: the hand / foot pulled by off (scaled by the weight), the elbow / knee kept in its plane (swung by twist)
function ikLayer(rig, P, L, w) {
  const c = rig.limbs[L.limb]; if (!c) return;
  const off = L.off || [0, 0, 0], tw = (L.twist || 0) * w * DEG;
  const moved = Math.abs(off[0]) + Math.abs(off[1]) + Math.abs(off[2]) > 1e-9 || Math.abs(tw) > 1e-9;
  let W = rig.world(P);
  const endRot = W.rot[c.end];
  if (moved) {
    const A = W.pos[c.upper], B = W.pos[c.lower], C = W.pos[c.end];
    const body = rig.bodyRot(W);
    const T = V.add(C, V.mul(L.space === 'world' ? off : Q.rot(body, off), w));
    const a = V.dist(A, B), b = V.dist(B, C);
    const u0 = V.norm(V.sub(C, A));
    // the bend plane: where the elbow / knee is off the shoulder-hand line (a straight limb: its usual way, by the body)
    const AB = V.sub(B, A), side = V.perp(AB, u0), sl = V.len(side) / Math.max(a, 1e-9);
    const usual = V.norm(V.perp(Q.rot(body, c.bendRest), u0));
    const k = smooth(clamp((sl - 0.02) / 0.06, 0, 1));
    let v0 = V.norm(V.lerp(usual, V.norm(side), k));
    if (V.len(v0) < 1e-6) v0 = V.norm(V.perp([0, 0, 1], u0));
    const alpha0 = Math.atan2(V.dot(AB, v0), V.dot(AB, u0));
    const AT = V.sub(T, A), dT = V.len(AT);
    const u = dT > 1e-9 ? V.mul(AT, 1 / dT) : u0;
    const d = clamp(dT, Math.abs(a - b) + 1e-4 * (a + b), (a + b) * 0.9995);
    let v = V.norm(V.perp(Q.rot(Q.fromTo(u0, u), v0), u));
    if (tw) v = Q.rot(Q.axis(u, tw), v);
    const alpha = Math.acos(clamp((a * a + d * d - b * b) / (2 * a * d), -1, 1));
    const F0 = Q.basis(u0, v0, V.cross(u0, v0)), n1 = V.cross(u, v), F1 = Q.basis(u, v, n1);
    const Q1 = Q.mul(Q.axis(n1, alpha - alpha0), Q.mul(F1, Q.conj(F0)));
    P.r[c.upper] = Q.norm(Q.mul(Q.conj(rig.parentRot(W, c.upper)), Q.mul(Q1, W.rot[c.upper])));
    W = rig.world(P);
    const B2 = W.pos[c.lower], C2 = W.pos[c.end], Ct = V.add(A, V.mul(u, d));
    const Q2 = Q.fromTo(V.sub(C2, B2), V.sub(Ct, B2));
    P.r[c.lower] = Q.norm(Q.mul(Q.conj(rig.parentRot(W, c.lower)), Q.mul(Q2, W.rot[c.lower])));
    if (L.keep !== false) { W = rig.world(P); P.r[c.end] = Q.norm(Q.mul(Q.conj(rig.parentRot(W, c.end)), endRot)); }
  }
  if (L.rot) P.r[c.end] = Q.norm(Q.mul(P.r[c.end], Q.pow(L.rot, w)));
}

// ---------------------------------------------------------------- joint check («the joints bend as they can»)
export const LIM = { elbow: [-10, 150], knee: [-8, 150], wrist_bend: 80, wrist_twist: 85, ankle_bend: 70 };
// per limb: the elbow / knee bend in degrees (negative = bent the wrong way), the wrist's / ankle's bend and twist
// against its rest; bad: what is out of the range
export function joints(rig, W) {
  const out = [];
  for (const [k, c] of Object.entries(rig.limbs)) {
    const A = W.pos[c.upper], B = W.pos[c.lower], C = W.pos[c.end];
    const ab = V.norm(V.sub(B, A)), bc = V.norm(V.sub(C, B)), n = Q.rot(W.rot[c.upper], c.hinge);
    const bend = Math.atan2(V.dot(V.cross(ab, bc), n), V.dot(ab, bc)) / DEG;
    const lim = c.leg ? LIM.knee : LIM.elbow;
    const rel = Q.mul(Q.conj(W.rot[c.lower]), W.rot[c.end]), D = Q.norm(Q.mul(rel, Q.conj(c.relRest)));
    const p = V.dot([D[0], D[1], D[2]], c.axis), twist = 2 * Math.atan2(p, D[3]) / DEG;
    const twQ = Q.norm([c.axis[0] * p, c.axis[1] * p, c.axis[2] * p, D[3]]), swing = Q.angle(Q.mul(D, Q.conj(twQ))) / DEG;
    const tw = ((twist + 540) % 360) - 180;
    out.push({ limb: k, bend, swing, twist: tw,
      bad: [bend < lim[0] || bend > lim[1] ? (c.leg ? 'knee' : 'elbow') : null,
        swing > (c.leg ? LIM.ankle_bend : LIM.wrist_bend) ? (c.leg ? 'ankle' : 'wrist') : null,
        !c.leg && Math.abs(tw) > LIM.wrist_twist ? 'twist' : null].filter(Boolean) });
  }
  return out;
}

// ---------------------------------------------------------------- the bake
// every frame of the clip with the layers on: new turns (and places) of the nodes they touch
export function bake(rig, clip, layers) {
  const on = (layers || []).filter((L) => L && L.on !== false);
  const rotN = new Set(), posN = new Set();
  for (const L of on) {
    for (const i of touched(rig, L)) rotN.add(i);
    if (L.kind === 'bone' && L.pos && V.len(L.pos) > 0) { const i = rig.byName.get(L.bone); if (i !== undefined) posN.add(i); }
  }
  const F = clip.frames, times = new Float32Array(F);
  const rot = new Map([...rotN].map((i) => [i, new Float32Array(F * 4)])), pos = new Map([...posN].map((i) => [i, new Float32Array(F * 3)]));
  for (let f = 0; f < F; f++) {
    times[f] = frameTime(clip, f);
    const P = evaluate(rig, clip, f, on);
    for (const [i, arr] of rot) {
      let q = P.r[i];
      if (f > 0) { const o = (f - 1) * 4; if (q[0] * arr[o] + q[1] * arr[o + 1] + q[2] * arr[o + 2] + q[3] * arr[o + 3] < 0) q = q.map((x) => -x); }   // (no flips between keys)
      arr.set(q, f * 4);
    }
    for (const [i, arr] of pos) arr.set(P.t[i], f * 3);
  }
  return { times, rot, pos };
}

// ---------------------------------------------------------------- GLB out: the skeleton (no mesh) + the fixed clips
// items: [{clip (readClips), name, baked (bake())}]; every other channel of the clip copied as it is
export function writeFixGLB(g, items, generator = 'SF3D anim_fix') {
  const J = g.json, parts = [], views = [], accs = [];
  let size = 0;
  const push = (arr, type, extra = {}) => {
    const bytes = new Uint8Array(arr.buffer, arr.byteOffset, arr.byteLength);
    const pad = (4 - (size % 4)) % 4;
    if (pad) { parts.push(new Uint8Array(pad)); size += pad; }
    views.push({ buffer: 0, byteOffset: size, byteLength: bytes.byteLength });
    parts.push(bytes); size += bytes.byteLength;
    accs.push({ bufferView: views.length - 1, componentType: 5126, count: arr.length / NCOMP[type], type, ...extra });
    return accs.length - 1;
  };
  const copied = new Map();
  const copyAcc = (i, withMinMax) => {   // an accessor of the source, as floats
    if (copied.has(i)) return copied.get(i);
    const a = J.accessors[i], arr = accessor(g, i);
    const extra = withMinMax ? minmax(arr, NCOMP[a.type]) : {};
    const k = push(arr, a.type, extra); copied.set(i, k); return k;
  };
  const nodes = (J.nodes || []).map((x) => {
    const o = { name: x.name };
    for (const key of ['children', 'translation', 'rotation', 'scale', 'matrix']) if (x[key] !== undefined) o[key] = x[key];
    return o;
  });
  const skins = (J.skins || []).map((s) => {
    const o = { joints: s.joints };
    if (s.name !== undefined) o.name = s.name;
    if (s.skeleton !== undefined) o.skeleton = s.skeleton;
    if (s.inverseBindMatrices !== undefined) o.inverseBindMatrices = copyAcc(s.inverseBindMatrices, false);
    return o;
  });
  const animations = items.map(({ clip, name, baked }) => {
    const src = J.animations[clip.index], samplers = [], channels = [];
    const tAcc = push(baked.times, 'SCALAR', minmax(baked.times, 1));
    const done = new Set();
    for (const c of src.channels) {
      const node = c.target.node, path = c.target.path;
      if ((path === 'rotation' && baked.rot.has(node)) || (path === 'translation' && baked.pos.has(node))) continue;
      const s = src.samplers[c.sampler];
      samplers.push({ input: copyAcc(s.input, true), output: copyAcc(s.output, false), interpolation: s.interpolation || 'LINEAR' });
      channels.push({ sampler: samplers.length - 1, target: { node, path } });
      done.add(node + path);
    }
    for (const [node, arr] of baked.rot) {
      samplers.push({ input: tAcc, output: push(arr, 'VEC4'), interpolation: 'LINEAR' });
      channels.push({ sampler: samplers.length - 1, target: { node, path: 'rotation' } });
    }
    for (const [node, arr] of baked.pos) {
      samplers.push({ input: tAcc, output: push(arr, 'VEC3'), interpolation: 'LINEAR' });
      channels.push({ sampler: samplers.length - 1, target: { node, path: 'translation' } });
    }
    return { name, channels, samplers };
  });
  const bin = new Uint8Array(size + ((4 - (size % 4)) % 4));
  let o = 0; for (const p of parts) { bin.set(p, o); o += p.byteLength; }
  const json = { asset: { version: '2.0', generator }, scene: J.scene || 0, scenes: J.scenes, nodes, skins, animations,
    accessors: accs, bufferViews: views, buffers: [{ byteLength: bin.byteLength }] };
  if (!skins.length) delete json.skins;
  return packGLB(json, bin);
}
function minmax(arr, n) {
  const mn = new Array(n).fill(Infinity), mx = new Array(n).fill(-Infinity);
  for (let k = 0; k < arr.length; k++) { const c = k % n; if (arr[k] < mn[c]) mn[c] = arr[k]; if (arr[k] > mx[c]) mx[c] = arr[k]; }
  return { min: mn, max: mx };
}
export function packGLB(json, bin) {
  let js = new TextEncoder().encode(JSON.stringify(json));
  const jpad = (4 - (js.length % 4)) % 4;
  if (jpad) { const t = new Uint8Array(js.length + jpad).fill(0x20); t.set(js); js = t; }
  const total = 12 + 8 + js.length + (bin.length ? 8 + bin.length : 0);
  const out = new Uint8Array(total), dv = new DataView(out.buffer);
  dv.setUint32(0, 0x46546C67, true); dv.setUint32(4, 2, true); dv.setUint32(8, total, true);
  dv.setUint32(12, js.length, true); dv.setUint32(16, 0x4E4F534A, true); out.set(js, 20);
  if (bin.length) { const o = 20 + js.length; dv.setUint32(o, bin.length, true); dv.setUint32(o + 4, 0x004E4942, true); out.set(bin, o + 8); }
  return out;
}
