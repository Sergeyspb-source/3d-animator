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
// Stage 2 kinds: 'floor' (limb foot_*: pressed to the floor by its skin every frame; band: also put down from that
//   share of the height above it), 'lock' (limb foot_*: «the foot stands» where it is at frame ref, vel: the ground's
//   travel a frame), 'grip' (limb: kept on the bone `to` as at frame ref), 'fingers' (side L/R, pose fist | open | curl,
//   amount 0..1), 'seam' (the loop's last ein frames led into its first). The clip's time (per clip, beside its layers):
//   {start, end, speed, mirror, name}.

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
const SEM = { hips: ['Hips'], spine: ['Spine'], spine1: ['Spine1', 'Chest'], spine2: ['Spine2', 'UpperChest'], neck: ['Neck'], head: ['Head'] };
export const FINGERS = ['thumb', 'index', 'middle', 'ring', 'pinky'];
const GODOT_PHAL = { thumb: ['Metacarpal', 'Proximal', 'Distal'], other: ['Proximal', 'Intermediate', 'Distal'] };
for (const s of ['L', 'R']) {
  const m = s === 'L' ? 'Left' : 'Right';
  Object.assign(SEM, {
    ['clav_' + s]: [m + 'Shoulder'], ['arm_' + s]: [m + 'Arm', m + 'UpperArm'], ['forearm_' + s]: [m + 'ForeArm', m + 'LowerArm'],
    ['hand_' + s]: [m + 'Hand'], ['thigh_' + s]: [m + 'UpLeg', m + 'UpperLeg'], ['shin_' + s]: [m + 'Leg', m + 'LowerLeg'],
    ['foot_' + s]: [m + 'Foot'], ['toe_' + s]: [m + 'ToeBase', m + 'Toes'], ['mid_' + s]: [m + 'HandMiddle1', m + 'MiddleProximal'],
  });
  for (const f of FINGERS) {
    const F = f[0].toUpperCase() + f.slice(1), g = (f === 'thumb' ? GODOT_PHAL.thumb : GODOT_PHAL.other);
    for (let n = 1; n <= 3; n++) SEM[`${f}${n}_${s}`] = [`${m}Hand${F}${n}`, `${m}${f === 'pinky' ? 'Little' : F}${g[n - 1]}`];
  }
}
// left / right in a bone's name (Mixamo's Left/Right, Blender's .L / _L, a leading L_)
const SIDE_SWAP = [[/Left/g, 'Right', /Right/g, 'Left'], [/([._])L$/, '$1R', /([._])R$/, '$1L'], [/^L([._])/, 'R$1', /^R([._])/, 'L$1'],
  [/([._])L([._])/, '$1R$2', /([._])R([._])/, '$1L$2']];
function partnerName(nm) {
  for (const [a, ra, b, rb] of SIDE_SWAP) {
    if (a.test(nm)) { a.lastIndex = 0; return nm.replace(a, ra); }
    if (b.test(nm)) { b.lastIndex = 0; return nm.replace(b, rb); }
  }
  return nm;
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
    // the mirror: the body's side axis (a plane through the hips at rest), each joint's partner by its name
    this.side = V.norm(V.cross([0, 1, 0], this.fwd));
    this.mid = this.sem.hips !== undefined ? this.rest.pos[this.sem.hips] : [0, 0, 0];
    this.partner = this.names.map((nm, i) => { const j = this.byName.get(partnerName(nm)); return j !== undefined && this.joints.has(j) ? j : i; });
    this.skin = null;   // (a Skin, when the file has a skinned mesh: the floor, the feet, an arm inside the body)
    this.fist = null;   // (the character's own fist from its markup: landmarks.fist_hand)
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
function mat(p, q, s) {   // column-major 4x4 of place, turn, scale
  const [x, y, z, w] = q, xx = x * x, yy = y * y, zz = z * z;
  return [(1 - 2 * (yy + zz)) * s[0], 2 * (x * y + z * w) * s[0], 2 * (x * z - y * w) * s[0], 0,
    2 * (x * y - z * w) * s[1], (1 - 2 * (xx + zz)) * s[1], 2 * (y * z + x * w) * s[1], 0,
    2 * (x * z + y * w) * s[2], 2 * (y * z - x * w) * s[2], (1 - 2 * (xx + yy)) * s[2], 0, p[0], p[1], p[2], 1];
}
function mmul(a, b, ao = 0, bo = 0) {
  const o = new Array(16);
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) {
    o[c * 4 + r] = a[ao + r] * b[bo + c * 4] + a[ao + 4 + r] * b[bo + c * 4 + 1] + a[ao + 8 + r] * b[bo + c * 4 + 2] + a[ao + 12 + r] * b[bo + c * 4 + 3];
  }
  return o;
}

// ---------------------------------------------------------------- the skin (a few hundred vertices of it, skinned here)
// sets by the bone that leads a vertex most: feet (foot + toes), arms (forearm, hand, fingers), torso (hips .. neck);
// floor = the lowest point of the whole skin in its bind pose (where the soles stand)
export class Skin {
  constructor(g, rig) {
    const J = g.json, N = J.nodes || [];
    this.parts = [];
    const lead = {};   // node -> set key
    const S = rig.sem;
    for (const s of ['L', 'R']) {
      for (const k of ['foot_', 'toe_']) if (S[k + s] !== undefined) lead[S[k + s]] = 'foot_' + s;
      for (const k of ['forearm_', 'hand_']) if (S[k + s] !== undefined) lead[S[k + s]] = 'arm_' + s;
      for (const f of FINGERS) for (let n = 1; n <= 3; n++) if (S[`${f}${n}_${s}`] !== undefined) lead[S[`${f}${n}_${s}`]] = 'arm_' + s;
    }
    for (const k of ['hips', 'spine', 'spine1', 'spine2', 'neck']) if (S[k] !== undefined) lead[S[k]] = 'torso';
    const sets = { foot_L: [], foot_R: [], arm_L: [], arm_R: [], torso: [] };
    let floor = Infinity;
    N.forEach((nd, ni) => {
      if (nd.mesh === undefined || nd.skin === undefined) return;
      const sk = J.skins[nd.skin], joints = sk.joints;
      const ibm = sk.inverseBindMatrices !== undefined ? accessor(g, sk.inverseBindMatrices) : null;
      const meshW = mat(rig.rest.pos[ni], rig.rest.rot[ni], rig.rest.scl[ni]);
      for (const pr of J.meshes[nd.mesh].primitives || []) {
        const at = pr.attributes || {};
        if (at.POSITION === undefined || at.JOINTS_0 === undefined || at.WEIGHTS_0 === undefined) continue;
        const pos = accessor(g, at.POSITION), jn = accessor(g, at.JOINTS_0), wt = accessor(g, at.WEIGHTS_0);
        const part = { joints, ibm, pos, jn, wt };
        const pi = this.parts.length;
        this.parts.push(part);
        const n = pos.length / 3, step = Math.max(1, Math.floor(n / 6000));
        for (let v = 0; v < n; v++) {
          if (v % step === 0) {   // (the bind pose: the mesh node's own place at rest)
            const y = meshW[1] * pos[v * 3] + meshW[5] * pos[v * 3 + 1] + meshW[9] * pos[v * 3 + 2] + meshW[13];
            if (y < floor) floor = y;
          }
          let best = -1, bw = 0;
          for (let k = 0; k < 4; k++) if (wt[v * 4 + k] > bw) { bw = wt[v * 4 + k]; best = jn[v * 4 + k]; }
          const key = best >= 0 ? lead[joints[best]] : undefined;
          if (key && (key !== 'torso' || bw > 0.4)) sets[key].push([pi, v]);
        }
      }
    });
    const cap = { foot_L: 400, foot_R: 400, arm_L: 220, arm_R: 220, torso: 500 };
    this.sets = Object.fromEntries(Object.entries(sets).map(([k, a]) => { const st = Math.max(1, Math.ceil(a.length / cap[k])); return [k, a.filter((_, i) => i % st === 0)]; }));
    this.floor = isFinite(floor) ? floor : 0;
    this.rig = rig;
  }
  get ok() { return this.parts.length > 0; }
  // the skinned places of a set's vertices for the world places of the bones W
  points(W, key) {
    const cache = new Map(), out = [];
    const jm = (part, slot) => {   // joint world x inverse bind
      const id = part.joints[slot], ck = id + ':' + (part.ibm ? 1 : 0);
      if (!cache.has(ck)) cache.set(ck, part.ibm ? mmul(mat(W.pos[id], W.rot[id], W.scl[id]), part.ibm, 0, slot * 16) : mat(W.pos[id], W.rot[id], W.scl[id]));
      return cache.get(ck);
    };
    for (const [pi, v] of this.sets[key] || []) {
      const p = this.parts[pi], x = p.pos[v * 3], y = p.pos[v * 3 + 1], z = p.pos[v * 3 + 2];
      let ox = 0, oy = 0, oz = 0;
      for (let k = 0; k < 4; k++) {
        const w = p.wt[v * 4 + k]; if (w <= 0) continue;
        const m = jm(p, p.jn[v * 4 + k]);
        ox += w * (m[0] * x + m[4] * y + m[8] * z + m[12]); oy += w * (m[1] * x + m[5] * y + m[9] * z + m[13]); oz += w * (m[2] * x + m[6] * y + m[10] * z + m[14]);
      }
      out.push([ox, oy, oz]);
    }
    return out;
  }
  lowest(W, side) { let lo = Infinity; for (const p of this.points(W, 'foot_' + side)) if (p[1] < lo) lo = p[1]; return lo; }
  // arm skin inside the torso: [vertices inside, the deepest (world units), the mean outward direction there]
  inside(W, side) {
    const rig = this.rig, S = rig.sem, H = rig.height;
    const spine = ['hips', 'spine', 'spine1', 'spine2', 'neck'].map((k) => S[k]).filter((i) => i !== undefined);
    const seg = (p) => { let best = null, bd = Infinity;
      for (let k = 0; k + 1 < spine.length; k++) { const a = W.pos[spine[k]], b = W.pos[spine[k + 1]], ab = V.sub(b, a);
        const t = clamp(V.dot(V.sub(p, a), ab) / Math.max(V.dot(ab, ab), 1e-12), 0, 1), q = V.add(a, V.mul(ab, t)), d = V.dist(p, q);
        if (d < bd) { bd = d; best = q; } }
      return best; };
    const tp = this.points(W, 'torso').map((p) => [p, V.norm(V.sub(p, seg(p)))]);
    let n = 0, deep = 0, out = [0, 0, 0];
    for (const p of this.points(W, 'arm_' + side)) {
      let bd = Infinity, bt = null;
      for (const t of tp) { const d = (p[0] - t[0][0]) ** 2 + (p[1] - t[0][1]) ** 2 + (p[2] - t[0][2]) ** 2; if (d < bd) { bd = d; bt = t; } }
      if (!bt) break;
      const s = V.dot(V.sub(p, bt[0]), bt[1]);
      if (s < -0.008 * H && Math.sqrt(bd) < 0.05 * H) { n++; deep = Math.max(deep, -s); out = V.add(out, bt[1]); }
    }
    return [n, deep, V.norm(out)];
  }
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
const fingerBones = (rig, s) => FINGERS.flatMap((f) => [1, 2, 3].map((n) => rig.sem[`${f}${n}_${s}`]).filter((i) => i !== undefined));
// the nodes a layer changes (what the bake writes anew)
export function touched(rig, L) {
  if (L.kind === 'bone') { const i = rig.byName.get(L.bone); return i === undefined ? [] : [i]; }
  if (L.kind === 'fingers') return fingerBones(rig, L.side === 'R' ? 'R' : 'L');
  if (L.kind === 'seam') return [...rig.joints];
  if (L.kind === 'ground') return ['foot_L', 'foot_R'].flatMap((k) => { const c = rig.limbs[k]; return c ? [c.upper, c.lower, c.end] : []; });
  const c = rig.limbs[L.limb]; return c ? [c.upper, c.lower, c.end] : [];
}
// the nodes whose places a layer may move (the hips' shift, the seam's travel, the fist's knuckles)
export function moved(rig, L) {
  if (L.kind === 'bone' && L.pos && V.len(L.pos) > 0) { const i = rig.byName.get(L.bone); return i === undefined ? [] : [i]; }
  if (L.kind === 'seam' || L.kind === 'ground') return rig.sem.hips !== undefined ? [rig.sem.hips] : [];
  if (L.kind === 'fingers') return FINGERS.map((f) => rig.sem[`${f}1_${L.side === 'R' ? 'R' : 'L'}`]).filter((i) => i !== undefined);
  return [];
}
// layers [0, upto) put on the pose P (changed in place) at frame f of the clip; each layer works on what the layers
// before it made (IK on their pose; a lock or a grip reads the pose at its own frame with the layers before it)
export function applyLayers(rig, P, f, layers, upto = layers.length, clip = null) {
  for (let k = 0; k < upto; k++) {
    const L = layers[k], w = weight(L, f);
    if (w <= 0) continue;
    if (L.kind === 'bone') {
      const i = rig.byName.get(L.bone); if (i === undefined) continue;
      if (L.rot) P.r[i] = Q.norm(Q.mul(P.r[i], Q.pow(L.rot, w)));
      if (L.pos) P.t[i] = V.add(P.t[i], V.mul(L.pos, w));
    } else if (L.kind === 'ik') ikLayer(rig, P, L, w);
    else if (L.kind === 'floor') floorLayer(rig, P, L, w);
    else if (L.kind === 'ground') groundLayer(rig, P, L, w);
    else if (L.kind === 'lock' && clip) lockLayer(rig, P, L, w, f, clip, layers, k);
    else if (L.kind === 'grip' && clip) gripLayer(rig, P, L, w, clip, layers, k);
    else if (L.kind === 'fingers') fingersLayer(rig, P, L, w);
    else if (L.kind === 'seam' && clip) seamLayer(rig, P, L, w, clip, layers, k);
  }
  return P;
}
export function evaluate(rig, clip, f, layers, upto) { return applyLayers(rig, pose(rig, clip, f), f, layers || [], upto ?? (layers || []).length, clip); }

// two-bone IK: the end (hand / foot) to the place T, the elbow / knee kept in its plane (swung by tw radians about the
// shoulder-to-target line), the end turned to endRot in the world (null: it keeps its own turn in the world; false:
// it follows the lower bone)
export function ikTo(rig, P, c, T, tw = 0, endRot = null) {
  let W = rig.world(P);
  const keep = endRot === null ? W.rot[c.end] : endRot;
  const A = W.pos[c.upper], B = W.pos[c.lower], C = W.pos[c.end];
  const body = rig.bodyRot(W);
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
  if (keep !== false) { W = rig.world(P); P.r[c.end] = Q.norm(Q.mul(Q.conj(rig.parentRot(W, c.end)), keep)); }
}
// IK layer: the hand / foot pulled by off (scaled by the weight), the elbow / knee swung by twist degrees
function ikLayer(rig, P, L, w) {
  const c = rig.limbs[L.limb]; if (!c) return;
  const off = L.off || [0, 0, 0], tw = (L.twist || 0) * w * DEG;
  if (Math.abs(off[0]) + Math.abs(off[1]) + Math.abs(off[2]) > 1e-9 || Math.abs(tw) > 1e-9) {
    const W = rig.world(P);
    const T = V.add(W.pos[c.end], V.mul(L.space === 'world' ? off : Q.rot(rig.bodyRot(W), off), w));
    ikTo(rig, P, c, T, tw, L.keep === false ? false : null);
  }
  if (L.rot) P.r[c.end] = Q.norm(Q.mul(P.r[c.end], Q.pow(L.rot, w)));
}
// «press to the floor»: the foot lifted (or, within `band` of the height above it, put down) by its skin's lowest
// point, every frame on its own
function floorLayer(rig, P, L, w) {
  const c = rig.limbs[L.limb], sk = rig.skin; if (!c || !sk || !sk.ok || !c.leg) return;
  const W = rig.world(P);
  const lift = sk.floor - sk.lowest(W, L.limb.slice(-1)) + (L.clear || 0) * rig.height;
  if (lift < 0 && -lift > (L.band || 0) * rig.height) return;
  if (Math.abs(lift) < 1e-9) return;
  ikTo(rig, P, c, V.add(W.pos[c.end], [0, lift * w, 0]), 0, null);
}
// «To the ground» (gravity): the body settles - the hips down or up - until the lower foot stands on the floor, as
// long as it is within `band` of the height of it (higher: a jump, left alone); then each foot within `stick` of the
// floor is put onto it by its leg's IK. Last of all the layers: any turn of a foot before it is stood on the ground.
function groundLayer(rig, P, L, w) {
  const sk = rig.skin, h = rig.sem.hips; if (!sk || !sk.ok || h === undefined) return;
  const H = rig.height, band = (L.band ?? 0.05) * H, stick = (L.stick ?? 0.015) * H;
  let W = rig.world(P);
  const dy = sk.floor - Math.min(sk.lowest(W, 'L'), sk.lowest(W, 'R'));   // (+: under the floor, -: above it)
  if (dy < 0 && -dy > band) return;
  if (Math.abs(dy) > 1e-9) {
    const p = rig.parent[h], pr = p < 0 ? [0, 0, 0, 1] : W.rot[p], ps = p < 0 ? [1, 1, 1] : W.scl[p];
    P.t[h] = V.add(P.t[h], V.cmul(Q.rot(Q.conj(pr), [0, dy * w, 0]), ps.map((x) => 1 / x)));
  }
  if (L.feet === false) return;
  for (const s of ['L', 'R']) {
    const c = rig.limbs['foot_' + s]; if (!c) continue;
    W = rig.world(P);
    const lift = sk.floor - sk.lowest(W, s);
    if (Math.abs(lift) < 1e-9 || (lift < 0 && -lift > stick)) continue;
    ikTo(rig, P, c, V.add(W.pos[c.end], [0, lift * w, 0]), 0, null);
  }
}
// «the foot stands»: the foot kept where (and as) it is at frame ref, moved on by vel a frame (the ground's own
// travel in an in-place clip)
function lockLayer(rig, P, L, w, f, clip, layers, k) {
  const c = rig.limbs[L.limb]; if (!c) return;
  const ref = clamp(Math.round(L.ref ?? L.a ?? 0), 0, clip.frames - 1);
  const Wr = rig.world(evaluate(rig, clip, ref, layers, k));
  const pin = V.add(Wr.pos[c.end], V.mul(L.vel || [0, 0, 0], f - ref));
  const W = rig.world(P);
  ikTo(rig, P, c, V.lerp(W.pos[c.end], pin, w), 0, L.turn === false ? null : Q.slerp(W.rot[c.end], Wr.rot[c.end], w));
}
// «the hand holds»: the hand (or foot) kept on a bone (the other hand on a two-handed grip, a hip, a quiver) as it is
// at frame ref - in the bone's own frame, so it goes where the bone goes
function gripLayer(rig, P, L, w, clip, layers, k) {
  const c = rig.limbs[L.limb], li = rig.byName.get(L.to); if (!c || li === undefined) return;
  const ref = clamp(Math.round(L.ref ?? L.a ?? 0), 0, clip.frames - 1);
  const Wr = rig.world(evaluate(rig, clip, ref, layers, k));
  const relP = Q.rot(Q.conj(Wr.rot[li]), V.sub(Wr.pos[c.end], Wr.pos[li])), relR = Q.mul(Q.conj(Wr.rot[li]), Wr.rot[c.end]);
  const W = rig.world(P);
  const T = V.add(W.pos[li], Q.rot(W.rot[li], relP)), R = Q.norm(Q.mul(W.rot[li], relR));
  ikTo(rig, P, c, V.lerp(W.pos[c.end], T, w), 0, Q.slerp(W.rot[c.end], R, w));
}
// the hand's frame now: across (little finger -> index), along (wrist -> knuckles), palm (the thumb's side); the
// knuckles at rest under the hand as it is now
function handFrame(rig, W, s) {
  const S = rig.sem, h = S['hand_' + s], i1 = S['index1_' + s], p1 = S['pinky1_' + s] ?? S['ring1_' + s], t1 = S['thumb1_' + s];
  if (h === undefined || i1 === undefined || p1 === undefined) return null;
  const under = (b) => { const p = rig.parent[b]; return V.add(W.pos[p], Q.rot(W.rot[p], V.cmul(W.scl[p], rig.t[b]))); };
  const H = W.pos[h], I = under(i1), Pk = under(p1), K = V.mul(V.add(I, Pk), 0.5);
  const across = V.norm(V.sub(I, Pk));
  let palm = V.norm(V.cross(across, V.norm(V.sub(K, H))));
  if (t1 !== undefined && V.dot(V.sub(under(t1), H), palm) < 0) palm = V.mul(palm, -1);
  const along = V.norm(V.cross(palm, across));
  return { F: Q.basis(across, along, palm), hl: V.dist(K, H), H, I, Pk, palm };
}
const FIST_DEG = { other: [60, 75, 55], thumb: [25, 35, 35] };   // (SF3DEquip.Grip's own fist, without a remembered one)
// fingers: «fist» (the character's own fist from its markup when there is one, else a plain curl), «open» (straight,
// as at rest); amount x weight of the way from the clip's fingers
function fingersLayer(rig, P, L, w) {
  const s = L.side === 'R' ? 'R' : 'L', amt = clamp(L.amount ?? 1, 0, 1) * w;
  if (amt <= 0) return;
  const W = rig.world(P), hf = handFrame(rig, W, s);
  if (!hf) return;
  const target = new Map();   // bone -> [local turn, local place]
  const own = rig.fist && Object.keys(rig.fist).some((k) => k.endsWith('_' + s));
  if (L.pose === 'open' || (L.pose !== 'curl' && own)) {
    for (const f of FINGERS) {
      let pg = null;   // the parent as just set: {pos, rot, scl}
      let rcRot = null;
      for (let n = 1; n <= 3; n++) {
        const b = rig.sem[`${f}${n}_${s}`]; if (b === undefined) break;
        if (n === 1) { const p = rig.parent[b]; pg = { pos: W.pos[p], rot: W.rot[p], scl: W.scl[p] }; rcRot = Q.mul(pg.rot, rig.r[b]); }
        else rcRot = Q.mul(rcRot, rig.r[b]);
        const e = L.pose === 'open' ? null : rig.fist[`${f}${n}_${s}`];
        const turn = e && e.q ? Q.mul(hf.F, Q.mul(Q.norm(e.q), Q.conj(hf.F))) : [0, 0, 0, 1];
        let origin = V.add(pg.pos, Q.rot(pg.rot, V.cmul(pg.scl, rig.t[b])));
        if (n === 1 && e && e.o) origin = V.add(origin, V.mul(Q.rot(hf.F, e.o), hf.hl));
        const gRot = Q.norm(Q.mul(turn, rcRot));
        const lRot = Q.norm(Q.mul(Q.conj(pg.rot), gRot));
        const lPos = V.cmul(Q.rot(Q.conj(pg.rot), V.sub(origin, pg.pos)), pg.scl.map((x) => 1 / x));
        target.set(b, [lRot, lPos]);
        pg = { pos: origin, rot: gRot, scl: V.cmul(pg.scl, rig.s[b]) };
      }
    }
    for (const [b, [r, t]] of target) { P.r[b] = Q.slerp(P.r[b], r, amt); P.t[b] = V.lerp(P.t[b], t, amt); }
    return;
  }
  // a plain curl on top of the clip's fingers: each bone about its finger's bend axis (all axes taken first)
  const turns = [];
  for (const f of FINGERS) {
    const b1 = rig.sem[`${f}1_${s}`], b2 = rig.sem[`${f}2_${s}`]; if (b1 === undefined || b2 === undefined) continue;
    const to = f === 'thumb' ? V.norm(V.add(V.mul(hf.palm, 0.6), V.mul(V.norm(V.sub(hf.Pk, hf.I)), 0.8))) : hf.palm;
    const axis = V.norm(V.cross(V.sub(W.pos[b2], W.pos[b1]), to));
    const deg = FIST_DEG[f === 'thumb' ? 'thumb' : 'other'];
    for (let n = 1; n <= 3; n++) { const b = rig.sem[`${f}${n}_${s}`]; if (b !== undefined) turns.push([b, Q.rot(Q.conj(W.rot[b]), axis), deg[n - 1] * DEG * amt]); }
  }
  for (const [b, ax, ang] of turns) P.r[b] = Q.norm(Q.mul(P.r[b], Q.axis(ax, ang)));
}
// the loop's seam: the last frames led into the first one (each joint's turn, the hips' height; their travel too when
// the clip runs in place)
function seamLayer(rig, P, L, w, clip, layers, k) {
  const e = clamp(Math.round(L.b ?? clip.frames - 1), 0, clip.frames - 1), s0 = clamp(Math.round(L.from ?? 0), 0, e);
  const P0 = evaluate(rig, clip, s0, layers, k), P1 = evaluate(rig, clip, e, layers, k);
  for (const i of rig.joints) {
    const d = Q.norm(Q.mul(Q.conj(P1.r[i]), P0.r[i]));
    P.r[i] = Q.norm(Q.mul(P.r[i], Q.pow(d[3] < 0 ? d.map((x) => -x) : d, w)));
  }
  const h = rig.sem.hips;
  if (h !== undefined) {
    const dt = V.sub(P0.t[h], P1.t[h]), travel = Math.hypot(dt[0], dt[2]) > 0.05 * rig.height && L.travel !== true;
    P.t[h] = V.add(P.t[h], V.mul(travel ? [0, dt[1], 0] : dt, w));
  }
}

// ---------------------------------------------------------------- the clip's time: trim, speed, mirror
// time = {start, end (source frames), speed (x), mirror (left <-> right), name (the baked clip's name)}
export function timeOf(clip, time) {
  const t = time || {}, s = clamp(Math.round(t.start ?? 0), 0, clip.frames - 1), e = clamp(Math.round(t.end ?? clip.frames - 1), s, clip.frames - 1);
  const sp = clamp(+t.speed || 1, 0.05, 20);
  return { start: s, end: e, speed: sp, mirror: !!t.mirror, frames: Math.floor((e - s) / sp + 1e-6) + 1,
    plain: s === 0 && e === clip.frames - 1 && sp === 1 && !t.mirror };
}
export function srcFrame(clip, time, g) { const t = timeOf(clip, time); return Math.min(t.end, t.start + g * t.speed); }
// the pose mirrored left <-> right across the body's middle plane: each joint takes its partner's turn from rest,
// reflected; the hips' place reflected; the other bones keep their own lengths
export function mirrorPose(rig, P) {
  const W = rig.world(P), n = rig.side, R = rig.rest;
  const refl = (v) => V.sub(v, V.mul(n, 2 * V.dot(v, n)));
  const rq = (q) => { const m = refl([q[0], q[1], q[2]]); return [-m[0], -m[1], -m[2], q[3]]; };
  const out = { t: P.t.map((v) => v.slice()), r: P.r.map((v) => v.slice()), s: P.s.map((v) => v.slice()) };
  const nr = new Array(rig.n), np = new Array(rig.n);
  for (const i of rig.order) {
    const par = rig.parent[i];
    const pr = par < 0 ? [0, 0, 0, 1] : nr[par], pp = par < 0 ? [0, 0, 0] : np[par], ps = par < 0 ? [1, 1, 1] : W.scl[par];
    if (!rig.joints.has(i)) { nr[i] = Q.norm(Q.mul(pr, out.r[i])); np[i] = V.add(pp, Q.rot(pr, V.cmul(ps, out.t[i]))); continue; }
    const p = rig.partner[i];
    const d = Q.norm(Q.mul(W.rot[p], Q.conj(R.rot[p])));
    nr[i] = Q.norm(Q.mul(rq(d), R.rot[i]));
    out.r[i] = Q.norm(Q.mul(Q.conj(pr), nr[i]));
    if (i === rig.sem.hips) {
      const pos = V.add(rig.mid, refl(V.sub(W.pos[p], rig.mid)));
      out.t[i] = V.cmul(Q.rot(Q.conj(pr), V.sub(pos, pp)), ps.map((x) => 1 / x));
    }
    np[i] = V.add(pp, Q.rot(pr, V.cmul(ps, out.t[i])));
  }
  return out;
}
// the baked clip's frame g: its source frame with the layers on, mirrored when asked
export function outPose(rig, clip, g, layers, time) {
  const t = timeOf(clip, time), P = evaluate(rig, clip, srcFrame(clip, time, g), layers);
  return t.mirror ? mirrorPose(rig, P) : P;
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
// every frame of the baked clip with the layers on: new turns / places / scales of the nodes they touch; with the
// clip's time changed (trimmed, sped up, mirrored) every animated node is written anew (full)
export function bake(rig, clip, layers, time) {
  const on = (layers || []).filter((L) => L && L.on !== false);
  const t = timeOf(clip, time);
  const rotN = new Set(), posN = new Set(), sclN = new Set();
  if (t.plain) {
    for (const L of on) { for (const i of touched(rig, L)) rotN.add(i); for (const i of moved(rig, L)) posN.add(i); }
  } else {
    for (const ch of clip.channels) (ch.path === 'rotation' ? rotN : ch.path === 'translation' ? posN : sclN).add(ch.node);
    for (const L of on) { for (const i of touched(rig, L)) rotN.add(i); for (const i of moved(rig, L)) posN.add(i); }
    if (t.mirror) for (const i of rig.joints) rotN.add(i);
  }
  const F = t.frames, times = new Float32Array(F);
  const mk = (set, n) => new Map([...set].map((i) => [i, new Float32Array(F * n)]));
  const rot = mk(rotN, 4), pos = mk(posN, 3), scl = mk(sclN, 3);
  for (let g = 0; g < F; g++) {
    times[g] = clip.t0 + g / clip.fps;
    const P = outPose(rig, clip, g, on, time);
    for (const [i, arr] of rot) {
      let q = P.r[i];
      if (g > 0) { const o = (g - 1) * 4; if (q[0] * arr[o] + q[1] * arr[o + 1] + q[2] * arr[o + 2] + q[3] * arr[o + 3] < 0) q = q.map((x) => -x); }   // (no flips between keys)
      arr.set(q, g * 4);
    }
    for (const [i, arr] of pos) arr.set(P.t[i], g * 3);
    for (const [i, arr] of scl) arr.set(P.s[i], g * 3);
  }
  return { times, rot, pos, scl, full: !t.plain, frames: F };
}

// the ground's travel a frame under the feet: an in-place clip (a treadmill walk) moves both planted feet back alike;
// Ws: per frame world places, low: per frame {L, R} (the foot on the ground); -> [x, 0, z] or zero (root motion,
// turning on the spot, standing)
function groundTravel(rig, Ws, low) {
  const H = rig.height, v = {};
  for (const s of ['L', 'R']) {
    const c = rig.limbs['foot_' + s]; if (!c) return [0, 0, 0];
    const st = [];
    for (let f = 1; f < Ws.length; f++) if (low[f][s] && low[f - 1][s]) { const a = Ws[f].pos[c.end], b = Ws[f - 1].pos[c.end]; st.push([a[0] - b[0], a[2] - b[2]]); }
    if (st.length < 3) return [0, 0, 0];
    const med = (k) => { const x = st.map((y) => y[k]).sort((p, q) => p - q); return x[x.length >> 1]; };
    v[s] = [med(0), med(1)];
  }
  const nl = Math.hypot(...v.L), nr = Math.hypot(...v.R);
  if (Math.min(nl, nr) < 0.005 * H || Math.max(nl, nr) > 1.6 * Math.min(nl, nr)) return [0, 0, 0];
  if ((v.L[0] * v.R[0] + v.L[1] * v.R[1]) / (nl * nr) < Math.cos(30 * DEG)) return [0, 0, 0];
  return [(v.L[0] + v.R[0]) / 2, 0, (v.L[1] + v.R[1]) / 2];
}

// ---------------------------------------------------------------- the clip's check («Check the clip»)
// per frame: joints out of range, how deep the feet are under the floor, arm skin inside the torso, the feet's ground
// contact; then the problems as frame spans, each with the layers that fix it (fixes())
export function analyze(rig, clip, layers, opts = {}) {
  const F = clip.frames, H = rig.height, sk = rig.skin && rig.skin.ok ? rig.skin : null;
  const per = [];
  for (let f = 0; f < F; f++) {
    const W = rig.world(evaluate(rig, clip, f, layers));
    const fr = { joints: joints(rig, W), W };
    if (sk) {
      fr.low = { L: sk.lowest(W, 'L'), R: sk.lowest(W, 'R') };
      if (opts.body !== false) fr.ins = { L: sk.inside(W, 'L'), R: sk.inside(W, 'R') };
    }
    per.push(fr);
  }
  const tm = timeOf(clip, opts.time);   // (only what the game gets: the trimmed range)
  const spans = (flags, gap = 2) => {   // [a, b] runs of true, gaps up to `gap` frames closed
    const out = []; let a = -1, last = -10;
    flags.forEach((v, f) => { if (!v || f < tm.start || f > tm.end) return; if (a >= 0 && f - last <= gap + 1) last = f; else { if (a >= 0) out.push([a, last]); a = f; last = f; } });
    if (a >= 0) out.push([a, last]);
    return out;
  };
  const probs = [];
  // joints
  for (const limb of Object.keys(rig.limbs)) {
    for (const kind of ['elbow', 'knee', 'wrist', 'ankle', 'twist']) {
      const flags = per.map((p) => p.joints.find((j) => j.limb === limb)?.bad.includes(kind));
      for (const [a, b] of spans(flags)) {
        let worst = a, wv = 0;
        for (let f = a; f <= b; f++) { const j = per[f].joints.find((x) => x.limb === limb); const v = kind === 'twist' ? Math.abs(j.twist) : kind === 'wrist' || kind === 'ankle' ? j.swing : Math.max(rig.limbs[limb].leg ? LIM.knee[0] - j.bend : LIM.elbow[0] - j.bend, j.bend - LIM.elbow[1]); if (v > wv) { wv = v; worst = f; } }
        const j = per[worst].joints.find((x) => x.limb === limb);
        probs.push({ type: 'joint', kind, limb, a, b, worst, value: Math.round(kind === 'twist' ? j.twist : kind === 'wrist' || kind === 'ankle' ? j.swing : j.bend) });
      }
    }
  }
  const lowF = sk ? per.map((p) => ({ L: p.low.L - sk.floor < 0.01 * H, R: p.low.R - sk.floor < 0.01 * H })) : null;
  const ground = sk ? groundTravel(rig, per.map((p) => p.W), lowF) : [0, 0, 0];
  if (sk) {
    const tol = 0.006 * H, band = 0.015 * H;
    for (const s of ['L', 'R']) {
      if (!rig.limbs['foot_' + s]) continue;
      // under the floor
      for (const [a, b] of spans(per.map((p) => sk.floor - p.low[s] > tol))) {
        let worst = a, wv = 0; for (let f = a; f <= b; f++) { const d = sk.floor - per[f].low[s]; if (d > wv) { wv = d; worst = f; } }
        probs.push({ type: 'under', limb: 'foot_' + s, a, b, worst, value: +(wv / H * 100).toFixed(2) });
      }
      // sliding: a planted foot (low and nearly still against the ground's own travel - the median step of the low
      // frames: zero in place of root motion, backward in an in-place walk) that still creeps over its stance
      const foot = rig.limbs['foot_' + s].end;
      const low = lowF.map((x) => x[s]);
      const step = (f) => { const d = V.sub(per[f].W.pos[foot], per[f - 1].W.pos[foot]); return [d[0], d[2]]; };
      const vel = ground;
      const still = per.map((_, f) => { if (!low[f]) return false; const a2 = f > 0 ? step(f) : null, b2 = f + 1 < F ? step(f + 1) : null;
        const ok = (d) => !d || Math.hypot(d[0] - vel[0], d[1] - vel[2]) < 0.006 * H; return ok(a2) && ok(b2); });
      for (const [a, b] of spans(still, 1)) {
        if (b - a < 4) continue;
        const p0 = per[a].W.pos[foot];
        let dev = 0, worst = a;
        for (let f = a; f <= b; f++) { const p = per[f].W.pos[foot], e = Math.hypot(p[0] - p0[0] - vel[0] * (f - a), p[2] - p0[2] - vel[2] * (f - a)); if (e > dev) { dev = e; worst = f; } }
        if (dev > 0.015 * H) probs.push({ type: 'slide', limb: 'foot_' + s, a, b, worst, value: +(dev / H * 100).toFixed(2), vel });
      }
    }
    if (opts.body !== false) {
      for (const s of ['L', 'R']) {
        if (!rig.limbs['hand_' + s]) continue;
        for (const [a, b] of spans(per.map((p) => p.ins[s][0] >= 4 && p.ins[s][1] > 0.008 * H))) {
          let worst = a, wv = 0; for (let f = a; f <= b; f++) if (per[f].ins[s][1] > wv) { wv = per[f].ins[s][1]; worst = f; }
          probs.push({ type: 'body', limb: 'hand_' + s, a, b, worst, value: +(wv / H * 100).toFixed(2), dir: per[worst].ins[s][2] });
        }
      }
    }
  }
  // the loop's seam: the jump from the last frame to the first (of the trimmed range) against the clip's usual step
  if (opts.loop && tm.end - tm.start > 4) {
    const ang = (A, B) => { let m = 0; for (const i of rig.joints) { const d = Math.abs(V.dot(A.rot[i], B.rot[i]) + A.rot[i][3] * B.rot[i][3]); m = Math.max(m, 2 * Math.acos(Math.min(1, d)) / DEG); } return m; };
    const usual = []; for (let f = tm.start + 1; f <= tm.end; f++) usual.push(ang(per[f].W, per[f - 1].W));
    usual.sort((x, y) => x - y);
    const step = usual[usual.length >> 1] || 0, jump = ang(per[tm.end].W, per[tm.start].W);
    // (a clip whose last frame repeats the first: no jump; else the jump is one more step)
    if (jump > Math.max(5, 3 * step)) probs.push({ type: 'seam', a: tm.end, b: tm.end, from: tm.start, worst: tm.end, value: Math.round(jump), step: +step.toFixed(1) });
  }
  const order = { joint: 0, body: 1, slide: 2, seam: 3, under: 4 };
  probs.sort((x, y) => order[x.type] - order[y.type] || x.a - y.a);
  return { problems: probs, frames: per.map((p) => ({ bad: p.joints.some((j) => j.bad.length),
    under: sk ? Math.max(0, sk.floor - p.low.L, sk.floor - p.low.R) / H : 0,
    body: p.ins ? Math.max(p.ins.L[1], p.ins.R[1]) / H : 0 })) };
}
// the layers that fix a problem (added at the end of the list): joints -> a bone layer at the worst frame, a foot
// under the floor -> «press to the floor», sliding -> «the foot stands» (with the ground's travel), an arm in the
// body -> its hand pulled out (with the body), the seam -> the loop's seam
export function fixes(rig, clip, layers, pr) {
  const F = clip.frames, H = rig.height, ease = Math.max(2, Math.round(clip.fps / 10));
  const id = () => 'l' + Math.random().toString(36).slice(2, 8);
  const span = { a: pr.a, b: pr.b, ein: ease, eout: ease, on: true, key: pr.worst };
  if (pr.type === 'under') return [{ id: id(), kind: 'floor', limb: pr.limb, band: 0, ...span }];
  if (pr.type === 'slide') return [{ id: id(), kind: 'lock', limb: pr.limb, ref: pr.a, vel: pr.vel, turn: false, ...span, ein: 2, eout: 2 }];   // (where it landed)
  if (pr.type === 'seam') { const n = clamp(Math.round((pr.a - (pr.from || 0)) / 4), 3, 12); return [{ id: id(), kind: 'seam', from: pr.from || 0, a: pr.a, b: pr.a, ein: n, eout: 0, on: true, key: pr.a }]; }
  if (pr.type === 'body') {
    // out of the body along the mean outward direction there (in the body's frame), a little past the deepest point
    const W = rig.world(evaluate(rig, clip, pr.worst, layers));
    const dirB = Q.rot(Q.conj(rig.bodyRot(W)), pr.dir);
    return [{ id: id(), kind: 'ik', limb: pr.limb, off: V.mul(dirB, (pr.value / 100 + 0.015) * H), space: 'body', twist: 0, keep: true, ...span }];
  }
  if (pr.type === 'joint') {
    const c = rig.limbs[pr.limb], f = pr.worst;
    const P = evaluate(rig, clip, f, layers), W = rig.world(P), j = joints(rig, W).find((x) => x.limb === pr.limb);
    let bone, qw;   // the bone and its turn in the world that brings the joint back into range
    if (pr.kind === 'twist') {   // the hand turned back about the forearm's axis, to 60°
      bone = c.end; const ax = Q.rot(W.rot[c.lower], c.axis);
      qw = Q.axis(ax, -(j.twist - Math.sign(j.twist) * 60) * DEG);
    } else if (pr.kind === 'wrist' || pr.kind === 'ankle') {   // the hand / foot bent back toward the forearm / shin
      bone = c.end; const along = V.norm(V.sub(W.pos[c.end], W.pos[c.lower]));   // (the end's own direction: the forearm's at rest, carried by its turn)
      const endDir = V.norm(Q.rot(W.rot[c.end], Q.rot(Q.conj(rig.rest.rot[c.end]), Q.rot(rig.rest.rot[c.lower], c.axis))));
      const target = pr.kind === 'wrist' ? 60 : 50, ax = V.norm(V.cross(endDir, along));
      qw = V.len(ax) > 1e-6 ? Q.axis(ax, (j.swing - target) * DEG) : [0, 0, 0, 1];
    } else {   // elbow / knee: the lower bone about the hinge, into the range by 5°
      bone = c.lower; const lim = c.leg ? LIM.knee : LIM.elbow, n = Q.rot(W.rot[c.upper], c.hinge);
      const want = j.bend < lim[0] ? lim[0] + 5 : lim[1] - 5;
      qw = Q.axis(n, (want - j.bend) * DEG);
    }
    const local = Q.mul(Q.conj(rig.parentRot(W, bone)), Q.mul(qw, W.rot[bone]));
    return [{ id: id(), kind: 'bone', bone: rig.names[bone], rot: Q.norm(Q.mul(Q.conj(P.r[bone]), local)), ...span }];
  }
  return [];
}

// the ground's own travel a frame under a foot: the median step of the frames it is low (0 for root motion, backward in
// an in-place walk)
export function groundVel(rig, clip, layers, side) {
  const sk = rig.skin; if (!sk || !sk.ok || !rig.limbs['foot_' + side]) return [0, 0, 0];
  const H = rig.height, Ws = [], low = [];
  for (let f = 0; f < clip.frames; f++) {
    const W = rig.world(evaluate(rig, clip, f, layers)); Ws.push(W);
    low.push({ L: sk.lowest(W, 'L') - sk.floor < 0.01 * H, R: sk.lowest(W, 'R') - sk.floor < 0.01 * H });
  }
  return groundTravel(rig, Ws, low);
}
// new layers into the list: «press to the floor» stays last (it measures the feet after everything else), the others
// go in before the first of them
export function addLayers(layers, adds) {
  const last = (L) => L.kind === 'floor' || L.kind === 'ground';   // (they measure the feet after everything else)
  const out = layers.slice(), at = () => { const i = out.findIndex(last); return i < 0 ? out.length : i; };
  for (const L of adds) { if (last(L)) out.push(L); else out.splice(at(), 0, L); }
  return out;
}
// «Fix everything»: the fixes of every problem added, the clip checked again, the new ones fixed (a turned foot that
// now goes into the floor...), up to `rounds` times; -> {layers, rounds: [problems before each round], left}
export function fixAll(rig, clip, layers, opts = {}, rounds = 3) {
  let ls = (layers || []).slice();
  const log = [];
  let r = analyze(rig, clip, ls, opts);
  for (let k = 0; k < rounds && r.problems.length; k++) {
    log.push(r.problems.length);
    for (const pr of r.problems) ls = addLayers(ls, fixes(rig, clip, ls, pr));
    const r2 = analyze(rig, clip, ls, opts);
    if (r2.problems.length >= r.problems.length && k > 0) { r = r2; break; }
    r = r2;
  }
  return { layers: ls, rounds: log, left: r.problems };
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
    for (const c of baked.full ? [] : src.channels) {
      const node = c.target.node, path = c.target.path;
      if ((path === 'rotation' && baked.rot.has(node)) || (path === 'translation' && baked.pos.has(node)) || (path === 'scale' && baked.scl && baked.scl.has(node))) continue;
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
    for (const [node, arr] of baked.scl || []) {
      samplers.push({ input: tAcc, output: push(arr, 'VEC3'), interpolation: 'LINEAR' });
      channels.push({ sampler: samplers.length - 1, target: { node, path: 'scale' } });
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

// ---------------------------------------------------------------- one file from two
// the model's glTF (mesh, skin) with the clips of another file of the same skeleton (a gallery block: no mesh, maybe a
// second armature) - channels re-aimed by node name, one buffer; -> {json, bin} as readGLB gives
export function mergeClips(gm, gc) {
  const J = JSON.parse(JSON.stringify(gm.json)), C2 = gc.json;
  const byName = new Map(); (J.nodes || []).forEach((n, i) => { if (!byName.has(n.name)) byName.set(n.name, i); });
  const off = gm.bin.length + ((4 - (gm.bin.length % 4)) % 4);
  const bin = new Uint8Array(off + gc.bin.length); bin.set(gm.bin); bin.set(gc.bin, off);
  J.bufferViews = J.bufferViews || []; J.accessors = J.accessors || [];
  const bvBase = J.bufferViews.length, acBase = J.accessors.length;
  for (const bv of C2.bufferViews || []) J.bufferViews.push({ ...bv, buffer: 0, byteOffset: (bv.byteOffset || 0) + off });
  for (const a of C2.accessors || []) J.accessors.push({ ...a, ...(a.bufferView !== undefined ? { bufferView: a.bufferView + bvBase } : {}) });
  J.animations = (C2.animations || []).map((an) => {
    const seen = new Set(), channels = [];
    for (const c of an.channels || []) {
      const t = byName.get((C2.nodes[c.target.node] || {}).name), key = t + ':' + c.target.path;
      if (t === undefined || seen.has(key)) continue;   // (a node the model lacks; a second armature's twin)
      seen.add(key); channels.push({ sampler: c.sampler, target: { node: t, path: c.target.path } });
    }
    return { name: an.name, channels, samplers: an.samplers.map((s) => ({ ...s, input: s.input + acBase, output: s.output + acBase })) };
  });
  J.buffers = [{ byteLength: bin.length }];
  return { json: J, bin };
}

// the clips of fix (a fixed clips GLB: by node names) put into target (a GLB with the body and its clips): a clip of
// the same name - or that name + «_loop», the importer's looping mark - replaced in place under the target's own name,
// a new one added (+ «_loop» when it loops and the target names its loops so); the rest of the target as it was; the
// buffer rebuilt without the replaced clips' data. loops: the names that loop. -> {glb, replaced, added}
export function injectClips(gt, gf, loops = new Set()) {
  const J = JSON.parse(JSON.stringify(gt.json)), F2 = gf.json;
  const used = (J.extensionsUsed || []).filter((e) => /draco|meshopt|quantization/i.test(e));
  if (used.length) throw new Error('packed GLB (' + used.join(', ') + '): unpack it first');
  const anims = J.animations || [], names = anims.map((a) => a.name);
  const loopMark = names.some((n) => /[_-]loop$/.test(n));
  const slotOf = (n) => { let i = names.indexOf(n); if (i < 0) i = names.indexOf(n + '_loop'); if (i < 0) i = names.indexOf(n + '-loop'); return i; };
  const fixes = (F2.animations || []).map((a) => ({ a, slot: slotOf(a.name) }));
  const dropped = new Set(fixes.map((x) => x.slot).filter((i) => i >= 0));
  // the accessors and views still used (everything but the replaced clips)
  const useAcc = new Set(), useView = new Set();
  for (const m of J.meshes || []) for (const p of m.primitives || []) {
    for (const v of Object.values(p.attributes || {})) useAcc.add(v);
    if (p.indices !== undefined) useAcc.add(p.indices);
    for (const t of p.targets || []) for (const v of Object.values(t)) useAcc.add(v);
  }
  for (const s of J.skins || []) if (s.inverseBindMatrices !== undefined) useAcc.add(s.inverseBindMatrices);
  anims.forEach((a, i) => { if (!dropped.has(i)) for (const s of a.samplers) { useAcc.add(s.input); useAcc.add(s.output); } });
  for (const i of useAcc) {
    const a = J.accessors[i];
    if (a.bufferView !== undefined) useView.add(a.bufferView);
    if (a.sparse) { useView.add(a.sparse.indices.bufferView); useView.add(a.sparse.values.bufferView); }   // (shape keys: Blender writes them sparse)
  }
  for (const im of J.images || []) if (im.bufferView !== undefined) useView.add(im.bufferView);
  // the new buffer: the views kept, then the fixed clips' data
  const parts = [], views = [], viewMap = new Map();
  let size = 0;
  const put = (bytes, extra = {}) => {
    const pad = (4 - (size % 4)) % 4; if (pad) { parts.push(new Uint8Array(pad)); size += pad; }
    views.push({ buffer: 0, byteOffset: size, byteLength: bytes.byteLength, ...extra }); parts.push(bytes); size += bytes.byteLength;
    return views.length - 1;
  };
  [...useView].sort((x, y) => x - y).forEach((v) => {
    const bv = J.bufferViews[v], o = bv.byteOffset || 0;
    const extra = {}; for (const k of ['byteStride', 'target', 'name']) if (bv[k] !== undefined) extra[k] = bv[k];
    viewMap.set(v, put(gt.bin.subarray(o, o + bv.byteLength), extra));
  });
  const accs = [], accMap = new Map();
  [...useAcc].sort((x, y) => x - y).forEach((i) => {
    const a = JSON.parse(JSON.stringify(J.accessors[i]));
    if (a.bufferView !== undefined) a.bufferView = viewMap.get(a.bufferView);
    if (a.sparse) { a.sparse.indices.bufferView = viewMap.get(a.sparse.indices.bufferView); a.sparse.values.bufferView = viewMap.get(a.sparse.values.bufferView); }
    accMap.set(i, accs.length); accs.push(a);
  });
  const re = (i) => accMap.get(i);
  for (const m of J.meshes || []) for (const p of m.primitives || []) {
    for (const k of Object.keys(p.attributes || {})) p.attributes[k] = re(p.attributes[k]);
    if (p.indices !== undefined) p.indices = re(p.indices);
    for (const t of p.targets || []) for (const k of Object.keys(t)) t[k] = re(t[k]);
  }
  for (const s of J.skins || []) if (s.inverseBindMatrices !== undefined) s.inverseBindMatrices = re(s.inverseBindMatrices);
  for (const im of J.images || []) if (im.bufferView !== undefined) im.bufferView = viewMap.get(im.bufferView);
  const outAnims = anims.map((a, i) => (dropped.has(i) ? null : { ...a, samplers: a.samplers.map((s) => ({ ...s, input: re(s.input), output: re(s.output) })) }));
  // the fixed clips, by node names
  const byName = new Map(); (J.nodes || []).forEach((n, i) => { if (!byName.has(n.name)) byName.set(n.name, i); });
  const fixAcc = new Map();
  const addAcc = (i, mm) => {
    if (fixAcc.has(i)) return fixAcc.get(i);
    const a = F2.accessors[i], arr = accessor(gf, i), n = NCOMP[a.type];
    const v = put(new Uint8Array(arr.buffer, arr.byteOffset, arr.byteLength));
    accs.push({ bufferView: v, componentType: 5126, count: arr.length / n, type: a.type, ...(mm ? minmax(arr, n) : {}) });
    fixAcc.set(i, accs.length - 1); return accs.length - 1;
  };
  const replaced = [], added = [];
  for (const { a, slot } of fixes) {
    const samplers = [], channels = [], sMap = new Map(), seen = new Set();
    for (const c of a.channels || []) {
      const t = byName.get((F2.nodes[c.target.node] || {}).name), key = t + ':' + c.target.path;
      if (t === undefined || seen.has(key)) continue;
      seen.add(key);
      if (!sMap.has(c.sampler)) { const s = a.samplers[c.sampler]; samplers.push({ input: addAcc(s.input, true), output: addAcc(s.output, false), interpolation: s.interpolation || 'LINEAR' }); sMap.set(c.sampler, samplers.length - 1); }
      channels.push({ sampler: sMap.get(c.sampler), target: { node: t, path: c.target.path } });
    }
    if (slot >= 0) { outAnims[slot] = { name: names[slot], channels, samplers }; replaced.push(names[slot]); }
    else { const nm = a.name + (loopMark && loops.has(a.name) ? '_loop' : ''); outAnims.push({ name: nm, channels, samplers }); added.push(nm); }
  }
  J.animations = outAnims.filter(Boolean);
  J.accessors = accs; J.bufferViews = views;
  const bin = new Uint8Array(size + ((4 - (size % 4)) % 4)); let o = 0; for (const p of parts) { bin.set(p, o); o += p.byteLength; }
  J.buffers = [{ byteLength: bin.length }];
  return { glb: packGLB(J, bin), replaced, added };
}
