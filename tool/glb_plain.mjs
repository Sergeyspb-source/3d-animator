// A packed GLB (EXT_meshopt_compression, KHR_mesh_quantization, quantized UVs under KHR_texture_transform: what Tripo
// Studio's model_url and gltfpack write) -> a plain GLB with float attributes in one buffer, which trimesh, the
// app's post-processing and old readers load. Textures, materials, nodes and skins are copied as they are.
//   node tool/glb_plain.mjs <in.glb> <out.glb>
// Prints «GLB_PLAIN {json}» with what was unpacked. The decoder is meshoptimizer's own (the web page's node_modules,
// or SF3D_MESHOPT = the path of meshopt_decoder.js).
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const SIZE = { 5120: 1, 5121: 1, 5122: 2, 5123: 2, 5125: 4, 5126: 4 };
const NCOMP = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4, MAT2: 4, MAT3: 9, MAT4: 16 };
const TO_FLOAT = /^(POSITION|NORMAL|TANGENT|TEXCOORD_\d+)$/;

function readGlb(buf) {
  if (buf.length < 20 || buf.readUInt32LE(0) !== 0x46546c67) throw new Error('not a GLB file');
  let off = 12, json = null, bin = null;
  while (off + 8 <= buf.length) {
    const len = buf.readUInt32LE(off), type = buf.readUInt32LE(off + 4);
    const data = buf.subarray(off + 8, off + 8 + len);
    if (type === 0x4e4f534a) json = JSON.parse(data.toString('utf8'));
    else if (type === 0x004e4942) bin = data;
    off += 8 + len;
  }
  if (!json) throw new Error('GLB without JSON');
  return { json, bin };
}

function component(dv, o, type, normalized) {
  switch (type) {
    case 5126: return dv.getFloat32(o, true);
    case 5120: { const x = dv.getInt8(o); return normalized ? Math.max(x / 127, -1) : x; }
    case 5121: { const x = dv.getUint8(o); return normalized ? x / 255 : x; }
    case 5122: { const x = dv.getInt16(o, true); return normalized ? Math.max(x / 32767, -1) : x; }
    case 5123: { const x = dv.getUint16(o, true); return normalized ? x / 65535 : x; }
    case 5125: return dv.getUint32(o, true);
    default: throw new Error('component type ' + type);
  }
}

async function main() {
  const [src, dst] = process.argv.slice(2);
  if (!src || !dst) { console.error('usage: node glb_plain.mjs <in.glb> <out.glb>'); process.exit(2); }
  const { json, bin } = readGlb(fs.readFileSync(src));
  const used = new Set(json.extensionsUsed || []);
  const report = { meshopt: used.has('EXT_meshopt_compression'), quantized: used.has('KHR_mesh_quantization'),
    views_decoded: 0, accessors_to_float: 0, uv_transforms_baked: 0 };

  let decoder = null;
  if (report.meshopt) {
    decoder = require(process.env.SF3D_MESHOPT || path.join(here, 'web', 'front', 'node_modules', 'meshoptimizer', 'meshopt_decoder.js'));
    decoder = decoder.MeshoptDecoder || decoder;
    await decoder.ready;
  }
  // the buffers' bytes: 0 = the GLB's BIN chunk; data: URIs decoded; a meshopt fallback buffer has no bytes
  const bufs = (json.buffers || []).map((b, i) => {
    if (b.uri && b.uri.startsWith('data:')) return Buffer.from(b.uri.split(',')[1], 'base64');
    if (b.uri) throw new Error('external buffer ' + b.uri + ' (only self-contained GLB files)');
    if (b.extensions && b.extensions.EXT_meshopt_compression && b.extensions.EXT_meshopt_compression.fallback) return null;
    return i === 0 ? bin : null;
  });
  const views = (json.bufferViews || []).map((bv) => {
    const ext = bv.extensions && bv.extensions.EXT_meshopt_compression;
    if (ext) {
      const o = ext.byteOffset || 0;
      const source = new Uint8Array(bufs[ext.buffer].buffer, bufs[ext.buffer].byteOffset + o, ext.byteLength);
      const out = new Uint8Array(ext.count * ext.byteStride);
      decoder.decodeGltfBuffer(out, ext.count, ext.byteStride, source, ext.mode, ext.filter || 'NONE');
      report.views_decoded++;
      return Buffer.from(out.buffer);
    }
    const b = bufs[bv.buffer];
    if (!b) throw new Error('bufferView on a buffer without bytes');
    return b.subarray(bv.byteOffset || 0, (bv.byteOffset || 0) + bv.byteLength);
  });

  // quantized UVs come with KHR_texture_transform on the material's textures: bake it into the coordinates
  const uvXform = new Map();   // accessor index -> {offset, scale}
  for (const mesh of json.meshes || []) for (const p of mesh.primitives || []) {
    const mat = p.material !== undefined ? (json.materials || [])[p.material] : null;
    if (!mat) continue;
    const infos = [];
    const pbr = mat.pbrMetallicRoughness || {};
    for (const t of [pbr.baseColorTexture, pbr.metallicRoughnessTexture, mat.normalTexture, mat.occlusionTexture, mat.emissiveTexture]) if (t) infos.push(t);
    const tr = infos.map((t) => t.extensions && t.extensions.KHR_texture_transform).filter(Boolean);
    if (!tr.length) continue;
    const k = JSON.stringify({ o: tr[0].offset || [0, 0], s: tr[0].scale || [1, 1], r: tr[0].rotation || 0 });
    if (tr.some((x) => JSON.stringify({ o: x.offset || [0, 0], s: x.scale || [1, 1], r: x.rotation || 0 }) !== k) || tr[0].rotation)
      throw new Error('texture transforms differ within a material (not baked)');
    const set = tr[0].texCoord !== undefined ? tr[0].texCoord : (infos[0].texCoord || 0);
    const acc = p.attributes['TEXCOORD_' + set];
    if (acc !== undefined) uvXform.set(acc, { offset: tr[0].offset || [0, 0], scale: tr[0].scale || [1, 1] });
  }

  // accessors of POSITION / NORMAL / TANGENT / TEXCOORD_n (also in morph targets) to float32
  const extra = [];   // new tightly packed views
  const done = new Set();
  const toFloat = (ai) => {
    if (done.has(ai)) return;
    done.add(ai);
    const a = json.accessors[ai];
    const xf = uvXform.get(ai);
    if (a.componentType === 5126 && !xf) return;
    if (a.sparse) throw new Error('sparse quantized accessor');
    const n = NCOMP[a.type], bv = json.bufferViews[a.bufferView], data = views[a.bufferView];
    const stride = bv.byteStride || n * SIZE[a.componentType];
    const dv = new DataView(data.buffer, data.byteOffset, data.byteLength);
    const out = new Float32Array(a.count * n);
    for (let i = 0; i < a.count; i++) for (let c = 0; c < n; c++)
      out[i * n + c] = component(dv, (a.byteOffset || 0) + i * stride + c * SIZE[a.componentType], a.componentType, !!a.normalized);
    if (xf) for (let i = 0; i < a.count; i++) {
      out[i * n] = out[i * n] * xf.scale[0] + xf.offset[0];
      out[i * n + 1] = out[i * n + 1] * xf.scale[1] + xf.offset[1];
    }
    if (a.min || a.max) {
      const lo = new Array(n).fill(Infinity), hi = new Array(n).fill(-Infinity);
      for (let i = 0; i < a.count; i++) for (let c = 0; c < n; c++) { const x = out[i * n + c]; if (x < lo[c]) lo[c] = x; if (x > hi[c]) hi[c] = x; }
      a.min = lo; a.max = hi;
    }
    extra.push(Buffer.from(out.buffer));
    a.bufferView = json.bufferViews.length + extra.length - 1;
    a.byteOffset = 0;
    a.componentType = 5126;
    delete a.normalized;
    report.accessors_to_float++;
  };
  for (const mesh of json.meshes || []) for (const p of mesh.primitives || []) {
    for (const [k, ai] of Object.entries(p.attributes || {})) if (TO_FLOAT.test(k)) toFloat(ai);
    for (const t of p.targets || []) for (const [k, ai] of Object.entries(t)) if (TO_FLOAT.test(k)) toFloat(ai);
  }
  if (uvXform.size) for (const mat of json.materials || []) {
    const pbr = mat.pbrMetallicRoughness || {};
    for (const t of [pbr.baseColorTexture, pbr.metallicRoughnessTexture, mat.normalTexture, mat.occlusionTexture, mat.emissiveTexture]) {
      if (t && t.extensions && t.extensions.KHR_texture_transform) {
        if (t.extensions.KHR_texture_transform.texCoord !== undefined) t.texCoord = t.extensions.KHR_texture_transform.texCoord;
        delete t.extensions.KHR_texture_transform;
        if (!Object.keys(t.extensions).length) delete t.extensions;
        report.uv_transforms_baked++;
      }
    }
  }

  // one BIN: every old view (decoded) and the new float views, 4-byte aligned
  const parts = [];
  let off = 0;
  const place = (b) => { const o = off; parts.push(b); off += b.length; const pad = (4 - (off % 4)) % 4; if (pad) { parts.push(Buffer.alloc(pad)); off += pad; } return o; };
  json.bufferViews.forEach((bv, i) => {
    const o = place(views[i]);
    bv.buffer = 0; bv.byteOffset = o; bv.byteLength = views[i].length;
    if (bv.extensions) { delete bv.extensions.EXT_meshopt_compression; if (!Object.keys(bv.extensions).length) delete bv.extensions; }
  });
  for (const b of extra) json.bufferViews.push({ buffer: 0, byteOffset: place(b), byteLength: b.length, target: 34962 });
  json.buffers = [{ byteLength: off }];
  const drop = new Set(['EXT_meshopt_compression', 'KHR_mesh_quantization']);
  if (report.uv_transforms_baked && !JSON.stringify(json).includes('KHR_texture_transform')) drop.add('KHR_texture_transform');
  for (const key of ['extensionsUsed', 'extensionsRequired']) {
    if (json[key]) { json[key] = json[key].filter((x) => !drop.has(x)); if (!json[key].length) delete json[key]; }
  }
  const binOut = Buffer.concat(parts);
  let js = Buffer.from(JSON.stringify(json), 'utf8');
  js = Buffer.concat([js, Buffer.alloc((4 - (js.length % 4)) % 4, 0x20)]);
  const head = Buffer.alloc(12);
  head.writeUInt32LE(0x46546c67, 0); head.writeUInt32LE(2, 4); head.writeUInt32LE(12 + 8 + js.length + 8 + binOut.length, 8);
  const ch = (len, type) => { const b = Buffer.alloc(8); b.writeUInt32LE(len, 0); b.writeUInt32LE(type, 4); return b; };
  fs.writeFileSync(dst, Buffer.concat([head, ch(js.length, 0x4e4f534a), js, ch(binOut.length, 0x004e4942), binOut]));
  console.log('GLB_PLAIN ' + JSON.stringify(report));
}

main().catch((e) => { console.error('GLB_PLAIN_FAIL ' + (e && e.message || e)); process.exit(1); });
