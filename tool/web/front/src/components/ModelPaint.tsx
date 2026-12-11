// Painting on the model itself («Improve»): the draft as it is now, turned with the right button (middle: pan, wheel:
// zoom), the left button paints on its surface. The tools of the skins' brush: «only the front / side / back» (there
// that one picture paints the texture: a doubled brow, a seam between two pictures, an ear's imprint painted over),
// «tone from here» (Alt+click takes the colour shown round a point; there the texture gets that tone with its own
// detail kept), «erase». A stroke is points on the surface [x, y, z, r] in the model's own units
// (model_improve.brush3d_apply); with «Mirrored» each stroke gets its mate across x = 0. Shown on the model as painted:
// a tone as its colour over the texture's own detail (a vertex colour: the tone / the texture's blurred colour there),
// «only…» as a tint of that picture's colour; «Improve» lays the real result. The tone is drawn per pixel by the
// material's shader: the tone plus the texture minus its own blur (a mip level) clipped to a few levels, as the
// projection keeps only pores - a scratch, a streak or an ear's imprint goes under it. «Blend»: under the strokes the colour's slow part becomes a membrane stretched from
// the colours just outside them (model_improve.blend_membrane): the skin lightened or darkened from one side's colour
// to the other's, its detail kept - shown per vertex (a Gauss-Seidel solve over the welded vertices, on the texture's
// blurred colour there) in place of the texture's fine-blurred colour (a low mip level, per pixel). «Unlit»: the texture's
// colour alone, no light: what is painted in it (a shadow under the chin) is told from what the light makes.
// «Stamp»: Alt+click the source (a blue ring), then paint: the skin there is copied as it is (model_improve.clone_texels),
// the source walking with the brush - each step along the surface here made along the surface there (their own
// directions, frame()); shown per pixel by the shader reading the texture at each vertex's source place.
import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { Button, Checkbox, Group, Popover, SegmentedControl, Select, Slider, Stack, Text, TextInput, Tooltip } from '@mantine/core';
import { IconArrowLeft, IconSparkles } from '@tabler/icons-react';
import { useT } from '../i18n';
import UndoButtons from './UndoButtons';
import { useUndoKeys } from '../undo';

// (a stamp's point keeps its source: [x, y, z, the source's normal, the point's own normal] - model_improve.clone_texels)
// (heal: the stamp's tone fitted to the skin round the stroke - «blend» laid under it)
export interface Stroke3D { kind: 'only' | 'tone' | 'blend' | 'clone'; view?: string; rgb?: [number, number, number]; pts: [number, number, number, number][];
  src?: number[][]; heal?: boolean }
type Tool = 'front' | 'side' | 'back' | 'tone' | 'blend' | 'clone' | 'erase';
type V3 = [number, number, number];
// a surface point's own directions (across, up) on its tangent plane: the world's up laid on it (its forward where the
// surface faces up or down) - the same as model_improve.surf_frame
const frame = (n: V3): [V3, V3] => {
  const l = Math.hypot(n[0], n[1], n[2]) || 1, nx = n[0] / l, ny = n[1] / l, nz = n[2] / l;
  const ref: V3 = Math.abs(ny) > 0.95 ? [0, 0, 1] : [0, 1, 0];
  const d = ref[0] * nx + ref[1] * ny + ref[2] * nz;
  let t2: V3 = [ref[0] - d * nx, ref[1] - d * ny, ref[2] - d * nz];
  const l2 = Math.hypot(t2[0], t2[1], t2[2]) || 1; t2 = [t2[0] / l2, t2[1] / l2, t2[2] / l2];
  const t1: V3 = [t2[1] * nz - t2[2] * ny, t2[2] * nx - t2[0] * nz, t2[0] * ny - t2[1] * nx];   // (t2 x n)
  return [t1, t2];
};
const dot = (a: V3, b: V3) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const COLLISION = /-(conv)?colonly$/;
const VCODE: Record<string, number> = { front: 0, back: 1, left: 2, right: 3 };
// («only…» shown as a tint: the picture's colour in the skins' brush)
const TINT: [number, number, number][] = [[0.62, 0.82, 1.25], [0.85, 0.7, 1.25], [0.7, 1.2, 0.8], [0.7, 1.2, 0.8]];
const lin = (c: number) => { const x = c / 255; return x <= 0.04045 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); };

interface Mesh { obj: THREE.Mesh; pos: Float32Array; uv: Float32Array | null; low: Float32Array; col: THREE.BufferAttribute;
  toneA: THREE.BufferAttribute; toneSA: THREE.BufferAttribute; blendA: THREE.BufferAttribute; blendSA: THREE.BufferAttribute;
  weld: Int32Array; nbr: Int32Array[]; lit: THREE.Material; flat: THREE.Material;
  onlyC: Int8Array; onlyS: Float32Array; tone: Float32Array; toneS: Float32Array;
  // (the stroke that last touched a vertex, its tone before that stroke and the stroke's strength there so far: a tone
  // over another goes over it softly, as model_improve.brush3d_apply lays it)
  sid: Int32Array; t0: Float32Array; s0: Float32Array; kmax: Float32Array;
  // (the stamp: its layer over the texture; the triangles round each welded vertex and the vertices' normals, to find a
  // point's place on the surface)
  ov: Layer | null; tri: ArrayLike<number>; vtStart: Int32Array; vtList: Int32Array; nrm: Float32Array; stretched: Uint8Array;
  lowW?: Float32Array; broad?: Float32Array; toneMidA: THREE.BufferAttribute }
// the texture as the strokes make it (the stamp's skin laid in, mip levels for «blend» and «tone»), the texture's own
// pixels to copy from, and per pixel the stroke that last laid it with what was there before that stroke and its
// strength so far - a stroke over another goes over it softly, as model_improve.clone_apply lays them
interface Layer { tex: THREE.DataTexture; data: Uint8Array; w: number; h: number; orig: Uint8ClampedArray;
  touched: Map<number, number[]> }
const clearLayer = (L: Layer) => { L.data.set(L.orig); L.touched.clear(); L.tex.needsUpdate = true; };

// the material's shader: «tone from here» per pixel - the tone (linear) plus the skin's own pattern (its mottling per
// vertex, its pores per pixel, their big jumps pressed: model_improve.tone_apply)
const toneShader = (clone: THREE.Texture) => (sh: any) => {
  sh.vertexShader = `attribute vec3 aTone;
attribute float aToneS;
attribute vec3 aToneMid;
varying vec3 vToneMid;
attribute vec3 aBlend;
attribute float aBlendS;
varying vec3 vTone;
varying float vToneS;
varying vec3 vBlend;
varying float vBlendS;
` + sh.vertexShader.replace('#include <begin_vertex>', `#include <begin_vertex>
  vTone = aTone; vToneS = aToneS; vBlend = aBlend; vBlendS = aBlendS; vToneMid = aToneMid;`);
  sh.uniforms.cloneMap = { value: clone };
  sh.fragmentShader = `uniform sampler2D cloneMap;
varying vec3 vToneMid;
varying vec3 vTone;
varying float vToneS;
varying vec3 vBlend;
varying float vBlendS;
` + sh.fragmentShader.replace('#include <map_fragment>', `
#ifdef USE_MAP
  // (the texture as the stamp's strokes made it - then «blend» over it, then the tone, as «Improve» lays them)
  vec4 sampledDiffuseColor = texture2D( cloneMap, vMapUv );
  vec3 lowC = textureLod( cloneMap, vMapUv, 1.5 ).rgb;
  vec3 base = max( sampledDiffuseColor.rgb + ( vBlend - textureLod( cloneMap, vMapUv, 2.0 ).rgb ) * clamp( vBlendS, 0.0, 1.0 ), 0.0 );
  vec3 tone = vTone / max( vToneS, 1e-4 );   // (premultiplied: a stroke's edge fades into the texture, not into black)
  // (the tone keeps the skin's own pattern: its mottling per vertex and its pores per pixel, their big jumps pressed)
  vec3 fineT = 0.03 * tanh( ( sampledDiffuseColor.rgb - lowC ) / 0.03 );
  vec3 tc = mix( base, max( tone + vToneMid + fineT, 0.0 ), clamp( vToneS, 0.0, 1.0 ) );
  diffuseColor *= vec4( tc, sampledDiffuseColor.a );
#endif`);
};

// (a close-up framed here for an AI: the view's direction towards the camera, its middle, the frame's side - all in
// the model's own units; model_improve.codex_closeup)
export interface CloseupSpec { dir: number[]; c: number[]; size: number; task: string; text?: string; color?: string }
// (a ready frame by the body's parts - a hand from above, a sole, an armpit: model_improve.ai_frames)
export interface AiFrame { id: string; part: string; side: string; look: string; dir: number[]; c: number[]; size: number; task: string }
export default function ModelPaint({ url, strokes: initial, onSave, onClose, pending, drop, onAiView, frames }: {
  url: string; strokes: Stroke3D[]; onSave: (s: Stroke3D[]) => Promise<void> | void; onClose: () => void;
  onAiView?: (spec: CloseupSpec) => Promise<void> | void; frames?: AiFrame[];
  pending?: React.MutableRefObject<(() => Promise<void>) | null>;
  drop?: React.MutableRefObject<boolean>;   // (set by the screen: close without saving - «Undo» drops the strokes)
}) {
  const t = useT();
  const host = useRef<HTMLDivElement>(null);
  const ctx = useRef<any>(null);
  const [strokes, setStrokes] = useState<Stroke3D[]>(initial);
  const [tool, setTool] = useState<Tool>('front');
  const [size, setSize] = useState(2);   // (% of the model's height)
  const [sym, setSym] = useState(true);
  const [tone, setTone] = useState<[number, number, number] | null>(null);
  const [csrc, setCsrc] = useState<number[] | null>(null);   // (the stamp's source: [x, y, z, its normal])
  const [heal, setHeal] = useState(true);   // (the stamp's tone fitted to the skin round it)
  const [unlit, setUnlit] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [ready, setReady] = useState(false);
  const undo = useRef<Stroke3D[][]>([]), redo = useRef<Stroke3D[][]>([]);
  const [, bump] = useState(0);
  const height = useRef(1);
  const radius = () => (size / 100) * height.current;

  // the scene, once
  useEffect(() => {
    const el = host.current!;
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 0.62;   // (as Viewer3D: a texture at its own lightness, the room lit as three means it)
    el.appendChild(renderer.domElement);
    const scene = new THREE.Scene();
    const pmrem = new THREE.PMREMGenerator(renderer);
    scene.environment = pmrem.fromScene(new RoomEnvironment(renderer), 0.04).texture;
    const cam = new THREE.PerspectiveCamera(35, 1, 0.01, 500);
    const controls = new OrbitControls(cam, renderer.domElement);
    controls.enableDamping = true;
    controls.mouseButtons = { LEFT: -1 as any, MIDDLE: THREE.MOUSE.PAN, RIGHT: THREE.MOUSE.ROTATE };
    const sun = new THREE.DirectionalLight(0xffffff, 1.4);
    sun.position.set(2, 4, 3);
    scene.add(sun, new THREE.AmbientLight(0xffffff, 0.25));
    const ring = new THREE.Mesh(new THREE.RingGeometry(0.92, 1, 48),
      new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.85, depthTest: false, side: THREE.DoubleSide }));
    ring.renderOrder = 10; ring.visible = false;
    scene.add(ring);
    const srcRing = new THREE.Mesh(new THREE.RingGeometry(0.9, 1, 48),
      new THREE.MeshBasicMaterial({ color: 0x4dabf7, transparent: true, opacity: 0.9, depthTest: false, side: THREE.DoubleSide }));
    srcRing.renderOrder = 11; srcRing.visible = false;
    scene.add(srcRing);
    const resize = () => {
      const w = el.clientWidth, h = el.clientHeight;
      if (!w || !h) return;
      renderer.setSize(w, h, false);
      renderer.domElement.style.width = '100%'; renderer.domElement.style.height = '100%';
      cam.aspect = w / h; cam.updateProjectionMatrix();
    };
    const ro = new ResizeObserver(resize);
    ro.observe(el);
    resize();
    let raf = 0;
    const tick = () => { controls.update(); renderer.render(scene, cam); raf = requestAnimationFrame(tick); };
    tick();
    ctx.current = { renderer, scene, cam, controls, ring, srcRing, meshes: [] as Mesh[], grid: null as any, ray: new THREE.Raycaster() };
    return () => { cancelAnimationFrame(raf); ro.disconnect(); controls.dispose(); renderer.dispose(); pmrem.dispose(); el.removeChild(renderer.domElement); };
  }, []);

  // the model: its meshes with vertex colours (the strokes' look), each vertex's place and the texture's blurred colour
  useEffect(() => {
    const c = ctx.current;
    let alive = true;
    new GLTFLoader().load(url, (g) => {
      if (!alive) return;
      c.scene.add(g.scene);
      g.scene.updateMatrixWorld(true);
      const meshes: Mesh[] = [];
      const lows = new Map<any, { data: Uint8ClampedArray; w: number; h: number } | null>();
      const layers = new Map<any, Layer | null>();
      const layerOf = (map: THREE.Texture | null): Layer | null => {   // (the stamp's layer, one per texture)
        if (!map || !map.image) return null;
        if (layers.has(map)) return layers.get(map)!;
        const im: any = map.image, w = im.width, h = im.height;
        const cv = document.createElement('canvas'); cv.width = w; cv.height = h;
        const x = cv.getContext('2d', { willReadFrequently: true })!;
        x.drawImage(im, 0, 0);
        const data = new Uint8Array(4 * w * h);
        const tex = new THREE.DataTexture(data, w, h, THREE.RGBAFormat);
        tex.colorSpace = map.colorSpace; tex.flipY = map.flipY;
        tex.magFilter = THREE.LinearFilter; tex.minFilter = THREE.LinearMipmapLinearFilter; tex.generateMipmaps = true;
        tex.needsUpdate = true;
        const L: Layer = { tex, data, w, h, orig: x.getImageData(0, 0, w, h).data, touched: new Map() };
        clearLayer(L);
        layers.set(map, L);
        return L;
      };
      const lowOf = (map: THREE.Texture | null) => {
        if (!map || !map.image) return null;
        if (lows.has(map)) return lows.get(map)!;
        const im: any = map.image;
        const w = im.width, h = im.height;
        const cv = document.createElement('canvas'); cv.width = w; cv.height = h;
        const x = cv.getContext('2d', { willReadFrequently: true })!;
        x.filter = `blur(${Math.max(3, Math.round(w / 300))}px)`;
        x.drawImage(im, 0, 0);
        const r = { data: x.getImageData(0, 0, w, h).data, w, h };
        lows.set(map, r);
        return r;
      };
      g.scene.traverse((o: any) => {
        if (!o.isMesh) return;
        if (COLLISION.test(o.name)) { o.visible = false; return; }
        const geo: THREE.BufferGeometry = o.geometry;
        const p = geo.attributes.position, n = p.count;
        const pos = new Float32Array(3 * n);
        const v = new THREE.Vector3();
        for (let i = 0; i < n; i++) { v.fromBufferAttribute(p, i).applyMatrix4(o.matrixWorld); pos[3 * i] = v.x; pos[3 * i + 1] = v.y; pos[3 * i + 2] = v.z; }
        const uv = geo.attributes.uv ? (geo.attributes.uv.array as Float32Array) : null;
        const mat = (Array.isArray(o.material) ? o.material[0] : o.material).clone();
        const ov = layerOf(mat.map);
        const blank = new THREE.DataTexture(new Uint8Array(4), 1, 1);
        blank.needsUpdate = true;
        mat.vertexColors = true; mat.onBeforeCompile = toneShader(ov ? ov.tex : blank); mat.needsUpdate = true;
        o.material = mat;
        const flat = new THREE.MeshBasicMaterial({ map: mat.map, vertexColors: true, toneMapped: false });
        flat.onBeforeCompile = toneShader(ov ? ov.tex : blank);
        const low = new Float32Array(3 * n).fill(0.2);
        const L = lowOf(mat.map);
        if (L && uv) {
          for (let i = 0; i < n; i++) {
            const px = Math.min(L.w - 1, Math.max(0, Math.floor(uv[2 * i] * L.w))), py = Math.min(L.h - 1, Math.max(0, Math.floor(uv[2 * i + 1] * L.h)));
            const k = 4 * (py * L.w + px);
            low[3 * i] = lin(L.data[k]); low[3 * i + 1] = lin(L.data[k + 1]); low[3 * i + 2] = lin(L.data[k + 2]);
          }
        }
        const col = new THREE.BufferAttribute(new Float32Array(3 * n).fill(1), 3);
        geo.setAttribute('color', col);
        const toneA = new THREE.BufferAttribute(new Float32Array(3 * n), 3), toneSA = new THREE.BufferAttribute(new Float32Array(n), 1);
        geo.setAttribute('aTone', toneA); geo.setAttribute('aToneS', toneSA);
        const toneMidA = new THREE.BufferAttribute(new Float32Array(3 * n), 3);
        geo.setAttribute('aToneMid', toneMidA);
        // (blend: off the strokes each vertex holds the texture's own blurred colour, so a stroke's edge fades into it)
        const blendA = new THREE.BufferAttribute(low.slice(), 3), blendSA = new THREE.BufferAttribute(new Float32Array(n), 1);
        geo.setAttribute('aBlend', blendA); geo.setAttribute('aBlendS', blendSA);
        // the welded vertices (a UV seam splits a vertex) and their neighbours, for «blend»'s membrane
        const weld = new Int32Array(n), keyOf = new Map<string, number>();
        const q = 1e5 / Math.max(1e-6, height.current || 1);
        for (let i = 0; i < n; i++) {
          const key = `${Math.round(pos[3 * i] * q)},${Math.round(pos[3 * i + 1] * q)},${Math.round(pos[3 * i + 2] * q)}`;
          let w = keyOf.get(key); if (w === undefined) { w = keyOf.size; keyOf.set(key, w); } weld[i] = w;
        }
        const sets: Set<number>[] = Array.from({ length: keyOf.size }, () => new Set<number>());
        const idx = geo.index ? (geo.index.array as ArrayLike<number>) : null;
        const nt = idx ? idx.length / 3 : n / 3;
        for (let t_ = 0; t_ < nt; t_++) {
          const a = weld[idx ? idx[3 * t_] : 3 * t_], b = weld[idx ? idx[3 * t_ + 1] : 3 * t_ + 1], c2 = weld[idx ? idx[3 * t_ + 2] : 3 * t_ + 2];
          if (a !== b) { sets[a].add(b); sets[b].add(a); }
          if (b !== c2) { sets[b].add(c2); sets[c2].add(b); }
          if (a !== c2) { sets[a].add(c2); sets[c2].add(a); }
        }
        const nbr = sets.map((x) => Int32Array.from(x));
        // (the stamp: the triangles round each welded vertex; the normals)
        const tri: ArrayLike<number> = idx || Int32Array.from({ length: n }, (_, i) => i);
        const nw = keyOf.size;   // (the triangles round each welded vertex)
        const vtStart = new Int32Array(nw + 1);
        for (let j = 0; j < tri.length; j++) vtStart[weld[tri[j]] + 1]++;
        for (let i = 0; i < nw; i++) vtStart[i + 1] += vtStart[i];
        const vtList = new Int32Array(tri.length), fillAt = vtStart.slice(0, nw);
        for (let j = 0; j < tri.length; j++) vtList[fillAt[weld[tri[j]]]++] = Math.floor(j / 3);
        // the triangles the unwrap stretches across the atlas (a seam's sliver: a few mm at the crown, a third of the
        // texture wide over the arm's island): the stamp laid at the crown painted the arm (the user, 2026-12-10). Left
        // out of the stamp's raster - as model_improve._stretched leaves them out of what «Применить» paints.
        const stretched = new Uint8Array(tri.length / 3);
        if (uv) {
          const ntr = tri.length / 3, ratio = new Float64Array(ntr), auv = new Float64Array(ntr);
          for (let t_ = 0; t_ < ntr; t_++) {
            const i0 = tri[3 * t_], i1 = tri[3 * t_ + 1], i2 = tri[3 * t_ + 2];
            const ux = uv[2 * i1] - uv[2 * i0], uy = uv[2 * i1 + 1] - uv[2 * i0 + 1], wx = uv[2 * i2] - uv[2 * i0], wy = uv[2 * i2 + 1] - uv[2 * i0 + 1];
            auv[t_] = 0.5 * Math.abs(ux * wy - uy * wx);
            const e1: V3 = [pos[3 * i1] - pos[3 * i0], pos[3 * i1 + 1] - pos[3 * i0 + 1], pos[3 * i1 + 2] - pos[3 * i0 + 2]];
            const e2: V3 = [pos[3 * i2] - pos[3 * i0], pos[3 * i2 + 1] - pos[3 * i0 + 1], pos[3 * i2 + 2] - pos[3 * i0 + 2]];
            const a3 = 0.5 * Math.hypot(e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]);
            ratio[t_] = a3 > 0 ? auv[t_] / a3 : NaN;
          }
          const ok = Array.from(ratio).filter((x) => Number.isFinite(x)).sort((a, b) => a - b), med = ok.length ? ok[ok.length >> 1] : 0;
          for (let t_ = 0; t_ < ntr; t_++) if (auv[t_] > 2e-3 || !(ratio[t_] <= 20 * med)) stretched[t_] = 1;
        }
        const nrm = new Float32Array(3 * n);
        if (geo.attributes.normal) {
          const nm = new THREE.Matrix3().getNormalMatrix(o.matrixWorld);
          for (let i = 0; i < n; i++) {
            v.fromBufferAttribute(geo.attributes.normal, i).applyMatrix3(nm).normalize(); nrm[3 * i] = v.x; nrm[3 * i + 1] = v.y; nrm[3 * i + 2] = v.z;
          }
        }
        meshes.push({ obj: o, pos, uv, low, col, toneA, toneSA, blendA, blendSA, weld, nbr, lit: mat, flat,
          ov, tri, vtStart, vtList, nrm, toneMidA, stretched,
          onlyC: new Int8Array(n).fill(-1), onlyS: new Float32Array(n),
          tone: new Float32Array(3 * n).fill(NaN), toneS: new Float32Array(n),
          sid: new Int32Array(n).fill(-1), t0: new Float32Array(3 * n), s0: new Float32Array(n), kmax: new Float32Array(n) });
      });
      c.meshes = meshes;
      // a grid of the vertices (cells of 2 % of the height) to find those under a dab fast
      const box = new THREE.Box3().setFromObject(g.scene);
      height.current = box.max.y - box.min.y || 1;
      const cell = height.current * 0.02;
      const grid = new Map<string, [number, number][]>();
      meshes.forEach((m, mi) => {
        for (let i = 0; i < m.pos.length / 3; i++) {
          const key = `${Math.floor(m.pos[3 * i] / cell)},${Math.floor(m.pos[3 * i + 1] / cell)},${Math.floor(m.pos[3 * i + 2] / cell)}`;
          let a = grid.get(key); if (!a) { a = []; grid.set(key, a); } a.push([mi, i]);
        }
      });
      c.grid = { cell, map: grid };
      // the camera: the head in front
      const centre = box.getCenter(new THREE.Vector3());
      const head = new THREE.Vector3(centre.x, box.min.y + 0.85 * height.current, centre.z);
      const d = height.current * 0.55;
      c.cam.position.set(head.x, head.y, head.z + d);
      c.cam.near = d / 200; c.cam.far = d * 50; c.cam.updateProjectionMatrix();
      c.controls.target.copy(head); c.controls.update();
      rebuild(initial);
      setReady(true);
    });
    return () => { alive = false; };
  }, [url]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { showSrc(tool === 'clone' ? csrc : null); }, [tool, csrc, size]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {   // («unlit»: the texture's colour alone)
    for (const m of (ctx.current?.meshes || []) as Mesh[]) m.obj.material = unlit ? m.flat : m.lit;
  }, [unlit, ready]);

  // ---- the strokes' look on the vertices
  const near = (x: number, y: number, z: number, r: number, f: (m: Mesh, i: number, k: number, d: number) => void) => {
    const c = ctx.current; if (!c?.grid) return;
    const { cell, map } = c.grid;
    const n = Math.ceil(r / cell);
    const cx = Math.floor(x / cell), cy = Math.floor(y / cell), cz = Math.floor(z / cell);
    for (let a = -n; a <= n; a++) for (let b = -n; b <= n; b++) for (let e = -n; e <= n; e++) {
      const list = map.get(`${cx + a},${cy + b},${cz + e}`); if (!list) continue;
      for (const [mi, i] of list) {
        const m: Mesh = c.meshes[mi];
        const d = Math.hypot(m.pos[3 * i] - x, m.pos[3 * i + 1] - y, m.pos[3 * i + 2] - z);
        if (d > r) continue;
        f(m, i, Math.min(1, Math.max(0, (r - d) / Math.max(r / 3, 1e-9))), d);
      }
    }
  };
  // a point's place on the surface: the nearest vertex facing about the same way (hint), the nearest point on its
  // triangles -> the point, that triangle's normal, its texture place
  const surfAt = (x: number, y: number, z: number, hint: V3 | null): { p: V3; n: V3; uv: [number, number]; m: Mesh; t: number } | null => {
    const c = ctx.current; if (!c?.grid) return null;
    const { cell, map } = c.grid;
    const cx = Math.floor(x / cell), cy = Math.floor(y / cell), cz = Math.floor(z / cell);
    let best: [Mesh, number] | null = null, bd = Infinity, anyB: [Mesh, number] | null = null, ad = Infinity;
    for (let ring = 1; ring <= 2 && !best; ring++) {
      for (let a = -ring; a <= ring; a++) for (let b = -ring; b <= ring; b++) for (let e = -ring; e <= ring; e++) {
        const list = map.get(`${cx + a},${cy + b},${cz + e}`); if (!list) continue;
        for (const [mi, i] of list) {
          const m: Mesh = c.meshes[mi];
          const d = Math.hypot(m.pos[3 * i] - x, m.pos[3 * i + 1] - y, m.pos[3 * i + 2] - z);
          if (d < ad) { ad = d; anyB = [m, i]; }
          if (hint && m.nrm[3 * i] * hint[0] + m.nrm[3 * i + 1] * hint[1] + m.nrm[3 * i + 2] * hint[2] < 0.2) continue;
          if (d < bd) { bd = d; best = [m, i]; }
        }
      }
    }
    const got = best || anyB; if (!got) return null;
    const [m, i] = got;
    let out: { p: V3; n: V3; uv: [number, number]; m: Mesh; t: number } | null = null, od = Infinity;
    const wi = m.weld[i];   // (the triangles round that place, across a UV seam too)
    for (let q = m.vtStart[wi]; q < m.vtStart[wi + 1]; q++) {
      const t_ = m.vtList[q], ia = m.tri[3 * t_], ib = m.tri[3 * t_ + 1], ic = m.tri[3 * t_ + 2];
      const A: V3 = [m.pos[3 * ia], m.pos[3 * ia + 1], m.pos[3 * ia + 2]], B: V3 = [m.pos[3 * ib], m.pos[3 * ib + 1], m.pos[3 * ib + 2]],
        C: V3 = [m.pos[3 * ic], m.pos[3 * ic + 1], m.pos[3 * ic + 2]];
      const e1: V3 = [B[0] - A[0], B[1] - A[1], B[2] - A[2]], e2: V3 = [C[0] - A[0], C[1] - A[1], C[2] - A[2]];
      const w: V3 = [x - A[0], y - A[1], z - A[2]];
      const d11 = dot(e1, e1), d12 = dot(e1, e2), d22 = dot(e2, e2), w1 = dot(w, e1), w2 = dot(w, e2);
      const den = d11 * d22 - d12 * d12; if (Math.abs(den) < 1e-20) continue;
      let bb = (d22 * w1 - d12 * w2) / den, cc = (d11 * w2 - d12 * w1) / den;
      bb = Math.max(0, bb); cc = Math.max(0, cc); const s_ = bb + cc; if (s_ > 1) { bb /= s_; cc /= s_; }
      const aa = 1 - bb - cc;
      const P: V3 = [A[0] + bb * e1[0] + cc * e2[0], A[1] + bb * e1[1] + cc * e2[1], A[2] + bb * e1[2] + cc * e2[2]];
      const dd = Math.hypot(P[0] - x, P[1] - y, P[2] - z);
      if (dd >= od) continue;
      od = dd;
      let nn: V3 = [e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0]];
      const ln = Math.hypot(nn[0], nn[1], nn[2]) || 1; nn = [nn[0] / ln, nn[1] / ln, nn[2] / ln];
      if (nn[0] * m.nrm[3 * i] + nn[1] * m.nrm[3 * i + 1] + nn[2] * m.nrm[3 * i + 2] < 0) nn = [-nn[0], -nn[1], -nn[2]];
      const uv: [number, number] = m.uv ? [aa * m.uv[2 * ia] + bb * m.uv[2 * ib] + cc * m.uv[2 * ic], aa * m.uv[2 * ia + 1] + bb * m.uv[2 * ib + 1] + cc * m.uv[2 * ic + 1]] : [0, 0];
      out = { p: P, n: nn, uv, m, t: t_ };
    }
    return out;
  };
  const colour = (m: Mesh, i: number) => {
    let r = 1, g = 1, b = 1;
    if (m.onlyC[i] >= 0) {
      const tn = TINT[m.onlyC[i]], s = 0.6 * m.onlyS[i];
      r = 1 + (tn[0] - 1) * s; g = 1 + (tn[1] - 1) * s; b = 1 + (tn[2] - 1) * s;
    }
    const ts = m.toneS[i];
    m.col.setXYZ(i, r * (1 - ts) + ts, g * (1 - ts) + ts, b * (1 - ts) + ts);   // (a tone hides the tint)
    m.toneSA.setX(i, ts);
    // (premultiplied by the strength: between a painted vertex and a bare one the shader fades to the texture)
    if (ts > 0) m.toneA.setXYZ(i, lin(m.tone[3 * i]) * ts, lin(m.tone[3 * i + 1]) * ts, lin(m.tone[3 * i + 2]) * ts);
    else m.toneA.setXYZ(i, 0, 0, 0);
  };
  const dab = (s: Stroke3D, x: number, y: number, z: number, r: number, sid: number, sv?: number[]) => {
    if (s.kind === 'clone') {   // (the stamp: each texture pixel under the dab takes the skin at its source)
      if (!sv) return;
      const [a1, a2] = frame([sv[6], sv[7], sv[8]]), [b1, b2] = frame([sv[3], sv[4], sv[5]]);
      const ns: V3 = [sv[3], sv[4], sv[5]];
      const kOf = (d: number) => (d > r ? 0 : Math.min(1, (r - d) / Math.max(r / 3, 1e-9)));
      const tris = new Map<Mesh, Set<number>>();
      near(x, y, z, r, (m, i) => {
        let st_ = tris.get(m); if (!st_) { st_ = new Set(); tris.set(m, st_); }
        const w = m.weld[i];
        for (let q = m.vtStart[w]; q < m.vtStart[w + 1]; q++) st_.add(m.vtList[q]);
      });
      const done = new Set<Layer>();
      tris.forEach((set, m) => {
        const L = m.ov; if (!L || !m.uv) return;
        const uv = m.uv, P = m.pos, T = m.tri, W = L.w, H = L.h;
        // (the source's triangle, kept from pixel to pixel while the point stays on it)
        let ct = -1, cA: V3 = [0, 0, 0], ce1: V3 = [0, 0, 0], ce2: V3 = [0, 0, 0], cd11 = 0, cd12 = 0, cd22 = 0, cden = 1;
        const setCt = (tt: number) => {
          ct = tt;
          const j0 = T[3 * tt], j1 = T[3 * tt + 1], j2 = T[3 * tt + 2];
          cA = [P[3 * j0], P[3 * j0 + 1], P[3 * j0 + 2]];
          ce1 = [P[3 * j1] - cA[0], P[3 * j1 + 1] - cA[1], P[3 * j1 + 2] - cA[2]];
          ce2 = [P[3 * j2] - cA[0], P[3 * j2 + 1] - cA[1], P[3 * j2 + 2] - cA[2]];
          cd11 = dot(ce1, ce1); cd12 = dot(ce1, ce2); cd22 = dot(ce2, ce2); cden = cd11 * cd22 - cd12 * cd12 || 1e-30;
        };
        set.forEach((tt) => {
          if (m.stretched[tt]) return;   // (its pixels are another island's)
          const i0 = T[3 * tt], i1 = T[3 * tt + 1], i2 = T[3 * tt + 2];
          const x0 = uv[2 * i0] * W - 0.5, y0 = uv[2 * i0 + 1] * H - 0.5, x1 = uv[2 * i1] * W - 0.5, y1 = uv[2 * i1 + 1] * H - 0.5,
            x2 = uv[2 * i2] * W - 0.5, y2 = uv[2 * i2 + 1] * H - 0.5;
          const den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2); if (Math.abs(den) < 1e-12) return;
          const bx0 = Math.max(0, Math.floor(Math.min(x0, x1, x2))), bx1 = Math.min(W - 1, Math.ceil(Math.max(x0, x1, x2)));
          const by0 = Math.max(0, Math.floor(Math.min(y0, y1, y2))), by1 = Math.min(H - 1, Math.ceil(Math.max(y0, y1, y2)));
          // (a pixel within 1.5 px of the triangle is laid too: the filtering at a piece's border reads no bare texture)
          const ad = Math.abs(den), g0 = 1.5 * Math.hypot(x1 - x2, y1 - y2) / ad, g1 = 1.5 * Math.hypot(x2 - x0, y2 - y0) / ad,
            g2 = 1.5 * Math.hypot(x0 - x1, y0 - y1) / ad;
          const ex0 = Math.max(0, bx0 - 2), ex1 = Math.min(W - 1, bx1 + 2), ey0 = Math.max(0, by0 - 2), ey1 = Math.min(H - 1, by1 + 2);
          for (let py = ey0; py <= ey1; py++) for (let px = ex0; px <= ex1; px++) {
            const l0 = ((y1 - y2) * (px - x2) + (x2 - x1) * (py - y2)) / den, l1 = ((y2 - y0) * (px - x2) + (x0 - x2) * (py - y2)) / den, l2 = 1 - l0 - l1;
            if (l0 < -g0 || l1 < -g1 || l2 < -g2) continue;
            const qx = l0 * P[3 * i0] + l1 * P[3 * i1] + l2 * P[3 * i2], qy = l0 * P[3 * i0 + 1] + l1 * P[3 * i1 + 1] + l2 * P[3 * i2 + 1],
              qz = l0 * P[3 * i0 + 2] + l1 * P[3 * i1 + 2] + l2 * P[3 * i2 + 2];
            const k = kOf(Math.hypot(qx - x, qy - y, qz - z)); if (k <= 0) continue;
            const key = py * W + px;
            let st_ = L.touched.get(key);
            if (st_ && st_[0] === sid && k <= st_[5]) continue;
            // the point there: this pixel's offset from the dab's centre along the dab's directions, along the source's
            const u = (qx - x) * a1[0] + (qy - y) * a1[1] + (qz - z) * a1[2], v = (qx - x) * a2[0] + (qy - y) * a2[1] + (qz - z) * a2[2];
            const mx = sv[0] + u * b1[0] + v * b2[0], my = sv[1] + u * b1[1] + v * b2[1], mz = sv[2] + u * b1[2] + v * b2[2];
            let su = 0, sv_ = 0, ok = false;
            if (ct >= 0) {   // (still on the source triangle of the pixel before?)
              const w: V3 = [mx - cA[0], my - cA[1], mz - cA[2]], w1 = dot(w, ce1), w2 = dot(w, ce2);
              const bb = (cd22 * w1 - cd12 * w2) / cden, cc = (cd11 * w2 - cd12 * w1) / cden, aa = 1 - bb - cc;
              if (aa >= -0.01 && bb >= -0.01 && cc >= -0.01) {
                const j0 = T[3 * ct], j1 = T[3 * ct + 1], j2 = T[3 * ct + 2];
                su = aa * uv[2 * j0] + bb * uv[2 * j1] + cc * uv[2 * j2]; sv_ = aa * uv[2 * j0 + 1] + bb * uv[2 * j1 + 1] + cc * uv[2 * j2 + 1]; ok = true;
              }
            }
            if (!ok) {
              const hs = surfAt(mx, my, mz, ns);
              if (!hs || hs.m !== m) continue;
              setCt(hs.t); su = hs.uv[0]; sv_ = hs.uv[1];
            }
            const sx = Math.min(W - 1, Math.max(0, Math.floor(su * W))), sy = Math.min(H - 1, Math.max(0, Math.floor(sv_ * H)));
            const o4 = 4 * (sy * W + sx), k4 = 4 * key;
            if (!st_ || st_[0] !== sid) { st_ = [sid, L.data[k4], L.data[k4 + 1], L.data[k4 + 2], 0, 0]; L.touched.set(key, st_); }
            st_[5] = k;
            // (over what the strokes before this one laid there: by this stroke's strength)
            for (let c = 0; c < 3; c++) L.data[k4 + c] = Math.round(st_[1 + c] * (1 - k) + L.orig[o4 + c] * k);
          }
        });
        done.add(L);
      });
      done.forEach((L) => { L.tex.needsUpdate = true; });
      if (s.heal) near(x, y, z, r, (m, i, k) => { m.blendSA.setX(i, Math.max(m.blendSA.getX(i), k)); });   // («blend» under it)
      for (const m of ctx.current.meshes as Mesh[]) m.blendSA.needsUpdate = true;
      return;
    }
    const code = s.kind === 'only' ? VCODE[s.view || ''] ?? -1 : -1;
    near(x, y, z, r, (m, i, k) => {
      if (s.kind === 'blend') {   // (its strength; the colours: the membrane, solved when the stroke ends)
        m.blendSA.setX(i, Math.max(m.blendSA.getX(i), k));
        return;
      }
      if (s.kind === 'tone' && s.rgb) {
        // the stroke over what was there before it: its strength the most any of its dabs gave, its colour over the
        // earlier tone by that strength (a soft edge over another tone blends into it, it does not cut a ring)
        if (m.sid[i] !== sid) {
          m.sid[i] = sid; m.kmax[i] = 0; m.s0[i] = m.toneS[i];
          m.t0[3 * i] = m.tone[3 * i]; m.t0[3 * i + 1] = m.tone[3 * i + 1]; m.t0[3 * i + 2] = m.tone[3 * i + 2];
        }
        const kk = (m.kmax[i] = Math.max(m.kmax[i], k));
        const b = Number.isNaN(m.t0[3 * i]) ? 0 : m.s0[i] * (1 - kk), sum = kk + b;
        for (let c = 0; c < 3; c++) m.tone[3 * i + c] = sum > 0 ? (s.rgb[c] * kk + (b ? m.t0[3 * i + c] * b : 0)) / sum : s.rgb[c];
        m.toneS[i] = Math.max(m.s0[i], kk);
      } else if (code >= 0) {
        m.onlyS[i] = m.onlyC[i] === code ? Math.max(m.onlyS[i], k) : k;
        m.onlyC[i] = code;
      }
      colour(m, i);
    });
    for (const m of ctx.current.meshes as Mesh[]) {
      m.col.needsUpdate = true; m.toneA.needsUpdate = true; m.toneSA.needsUpdate = true; m.blendA.needsUpdate = true; m.blendSA.needsUpdate = true;
    }
  };
  // «blend»: per mesh, over the welded vertices under the strokes, the membrane from the broad colours just outside
  // (the texture's blurred colour smoothed over the mesh to 1.5 % of the height) plus the skin's middle band (the
  // blurred colour minus the broad one: its mottling) with its big jumps pressed (tanh, 2.5 times its typical size
  // there) - as model_improve.blend_membrane; the shader adds the finest detail per pixel
  const broadOf = (m: Mesh) => {
    const nw = m.nbr.length, n = m.weld.length;
    if (m.broad && m.broad.length === 3 * nw) return m.broad;
    const L = new Float32Array(3 * nw), cnt = new Float32Array(nw), P = new Float32Array(3 * nw);
    for (let i = 0; i < n; i++) {
      const w = m.weld[i];
      L[3 * w] += m.low[3 * i]; L[3 * w + 1] += m.low[3 * i + 1]; L[3 * w + 2] += m.low[3 * i + 2]; cnt[w] += 1;
      P[3 * w] = m.pos[3 * i]; P[3 * w + 1] = m.pos[3 * i + 1]; P[3 * w + 2] = m.pos[3 * i + 2];
    }
    for (let w = 0; w < nw; w++) if (cnt[w]) { L[3 * w] /= cnt[w]; L[3 * w + 1] /= cnt[w]; L[3 * w + 2] /= cnt[w]; }
    let el = 0, ec = 0;   // (the mean edge: how many smoothing passes make 1.5 % of the height)
    for (let w = 0; w < nw; w += 7) for (const u of m.nbr[w]) { el += Math.hypot(P[3 * w] - P[3 * u], P[3 * w + 1] - P[3 * u + 1], P[3 * w + 2] - P[3 * u + 2]); ec++; }
    el = ec ? el / ec : 0.01;
    const iters = Math.max(2, Math.min(80, Math.round(((0.015 * height.current) / Math.max(el, 1e-6)) ** 2)));
    let a = L.slice(), b = new Float32Array(3 * nw);
    for (let it = 0; it < iters; it++) {
      for (let w = 0; w < nw; w++) {
        const nb = m.nbr[w];
        let r = a[3 * w], g = a[3 * w + 1], bl = a[3 * w + 2];
        for (let j = 0; j < nb.length; j++) { const u = nb[j]; r += a[3 * u]; g += a[3 * u + 1]; bl += a[3 * u + 2]; }
        const k = nb.length + 1; b[3 * w] = r / k; b[3 * w + 1] = g / k; b[3 * w + 2] = bl / k;
      }
      [a, b] = [b, a];
    }
    m.lowW = L; m.broad = a;
    return a;
  };
  const solveBlend = () => {
    for (const m of (ctx.current?.meshes || []) as Mesh[]) {
      const nw = m.nbr.length, n = m.weld.length;
      const Lb = broadOf(m), Ls = m.lowW!;
      const inR = new Uint8Array(nw);
      for (let i = 0; i < n; i++) if (m.blendSA.getX(i) > 0) inR[m.weld[i]] = 1;
      const reg: number[] = [];
      for (let w = 0; w < nw; w++) if (inR[w]) reg.push(w);
      if (!reg.length) continue;
      // (the middle band's typical size under the strokes, per colour: its jumps pressed to 2.5 times that)
      const tau = [0, 1, 2].map((c) => {
        const v = reg.map((w) => Math.abs(Ls[3 * w + c] - Lb[3 * w + c])).sort((x, y) => x - y);
        return Math.max(0.006, 2.5 * v[Math.floor(v.length / 2)]);
      });
      const L = Lb;
      const h = L.slice();
      for (let it = 0; it < 400; it++) {
        for (const w of reg) {
          const nb = m.nbr[w]; if (!nb.length) continue;
          let a = 0, b = 0, c = 0;
          for (let j = 0; j < nb.length; j++) { const u = nb[j]; a += h[3 * u]; b += h[3 * u + 1]; c += h[3 * u + 2]; }
          h[3 * w] = a / nb.length; h[3 * w + 1] = b / nb.length; h[3 * w + 2] = c / nb.length;
        }
      }
      const mid = (w: number, c: number) => { const x = Ls[3 * w + c] - Lb[3 * w + c]; return tau[c] * Math.tanh(x / tau[c]); };
      for (let i = 0; i < n; i++) {
        const w = m.weld[i];
        if (inR[w]) m.blendA.setXYZ(i, h[3 * w] + mid(w, 0), h[3 * w + 1] + mid(w, 1), h[3 * w + 2] + mid(w, 2));
      }
      m.blendA.needsUpdate = true;
    }
  };
  // «tone from here» keeps the skin's mottling: per vertex the middle band (the blurred colour minus the broad one)
  // with its big jumps pressed to 2.5 times its typical size under the tone strokes
  const solveTone = () => {
    for (const m of (ctx.current?.meshes || []) as Mesh[]) {
      const n = m.weld.length;
      const Lb = broadOf(m), Ls = m.lowW!;
      const tw: number[] = [];
      for (let i = 0; i < n; i++) if (m.toneS[i] > 0) tw.push(m.weld[i]);
      if (!tw.length) continue;
      const tau = [0, 1, 2].map((c) => {
        const v = tw.map((w) => Math.abs(Ls[3 * w + c] - Lb[3 * w + c])).sort((x, y) => x - y);
        return Math.max(0.006, 2.5 * v[Math.floor(v.length / 2)]);
      });
      for (let i = 0; i < n; i++) {
        const w = m.weld[i];
        m.toneMidA.setXYZ(i, ...([0, 1, 2].map((c) => tau[c] * Math.tanh((Ls[3 * w + c] - Lb[3 * w + c]) / tau[c])) as [number, number, number]));
      }
      m.toneMidA.needsUpdate = true;
    }
  };
  const rebuild = (ss: Stroke3D[]) => {
    for (const m of (ctx.current?.meshes || []) as Mesh[]) {
      m.onlyC.fill(-1); m.onlyS.fill(0); m.tone.fill(NaN); m.toneS.fill(0); m.sid.fill(-1);
      (m.col.array as Float32Array).fill(1); m.col.needsUpdate = true;
      (m.toneA.array as Float32Array).fill(0); m.toneA.needsUpdate = true;
      (m.toneSA.array as Float32Array).fill(0); m.toneSA.needsUpdate = true;
      (m.blendA.array as Float32Array).set(m.low); m.blendA.needsUpdate = true;
      (m.blendSA.array as Float32Array).fill(0); m.blendSA.needsUpdate = true;
      if (m.ov) clearLayer(m.ov);
    }
    ss.forEach((s, si) => { s.pts.forEach(([x, y, z, r], j) => dab(s, x, y, z, r, si, s.src?.[j])); });
    if (ss.some((s) => s.kind === 'blend' || (s.kind === 'clone' && s.heal))) solveBlend();
    if (ss.some((s) => s.kind === 'tone')) solveTone();
  };

  // ---- the mouse
  const hit = (e: { clientX: number; clientY: number }) => {
    const c = ctx.current; if (!c?.meshes.length) return null;
    const rc = host.current!.getBoundingClientRect();
    c.ray.setFromCamera(new THREE.Vector2(((e.clientX - rc.left) / rc.width) * 2 - 1, -((e.clientY - rc.top) / rc.height) * 2 + 1), c.cam);
    const h = c.ray.intersectObjects(c.meshes.map((m: Mesh) => m.obj), false)[0];
    return h || null;
  };
  const toneAt = (h: THREE.Intersection): [number, number, number] | null => {   // (the texture's blurred colour there)
    const m = (ctx.current.meshes as Mesh[]).find((x) => x.obj === h.object);
    const map: any = m && (m.obj.material as any).map;
    if (!m || !map?.image || !h.uv) return null;
    const im = map.image, w = im.width, hh = im.height;
    const cv = document.createElement('canvas'); cv.width = 9; cv.height = 9;
    const x = cv.getContext('2d', { willReadFrequently: true })!;
    const px = h.uv.x * w, py = h.uv.y * hh, rr = Math.max(3, w / 256);
    x.drawImage(im, px - rr, py - rr, 2 * rr, 2 * rr, 0, 0, 9, 9);
    const d = x.getImageData(0, 0, 9, 9).data;
    const med = (c: number) => { const v: number[] = []; for (let i = 0; i < 81; i++) v.push(d[4 * i + c]); v.sort((a, b) => a - b); return v[40]; };
    return [med(0), med(1), med(2)];
  };
  const drag = useRef<{ idx: number[]; last: THREE.Vector3; sv?: number[] } | null>(null);
  const nrmOf = (h: THREE.Intersection): V3 => {
    const n = h.face ? h.face.normal.clone().transformDirection(h.object.matrixWorld) : new THREE.Vector3(0, 0, 1);
    return [n.x, n.y, n.z];
  };
  const mirrorSv = (sv: number[]) => [-sv[0], sv[1], sv[2], -sv[3], sv[4], sv[5], -sv[6], sv[7], sv[8]];
  // (the stamp's source ring: where it copies from now)
  const showSrc = (sv: number[] | null) => {
    const c = ctx.current; if (!c?.srcRing) return;
    if (!sv) { c.srcRing.visible = false; return; }
    c.srcRing.position.set(sv[0] + sv[3] * radius() * 0.02, sv[1] + sv[4] * radius() * 0.02, sv[2] + sv[5] * radius() * 0.02);
    c.srcRing.lookAt(sv[0] + sv[3], sv[1] + sv[4], sv[2] + sv[5]);
    c.srcRing.scale.setScalar(radius());
    c.srcRing.visible = true;
  };
  const erasing = useRef(false);
  const step = (before: Stroke3D[]) => { undo.current.push(before); redo.current = []; bump((x) => x + 1); };
  const viewOf = (x: number) => (tool === 'front' ? 'front' : tool === 'back' ? 'back' : x > 0 ? 'left' : 'right');
  const swapLR = (v?: string) => (v === 'left' ? 'right' : v === 'right' ? 'left' : v);
  const eraseAt = (ss: Stroke3D[], p: THREE.Vector3, r: number) => {
    const at = [p, ...(sym ? [new THREE.Vector3(-p.x, p.y, p.z)] : [])];
    return ss.map((s) => {
      const keep = s.pts.map(([x, y, z]) => at.every((a) => Math.hypot(x - a.x, y - a.y, z - a.z) > r));
      return { ...s, pts: s.pts.filter((_, j) => keep[j]), ...(s.src ? { src: s.src.filter((_, j) => keep[j]) } : {}) };
    }).filter((s) => s.pts.length);
  };
  const down = (e: React.PointerEvent) => {
    if (e.button !== 0) return;
    const h = hit(e); if (!h) return;
    (e.target as Element).setPointerCapture?.(e.pointerId);
    const p = h.point, r = radius();
    if (tool === 'clone' && e.altKey) {   // (the stamp: where it copies from)
      const n = nrmOf(h);
      setCsrc([p.x, p.y, p.z, n[0], n[1], n[2]]);
      showSrc([p.x, p.y, p.z, n[0], n[1], n[2]]);
      return;
    }
    if (e.altKey || (tool === 'tone' && !tone && e.shiftKey)) {   // («tone from here»: the colour there)
      const c_ = toneAt(h); if (c_) { setTone(c_); if (tool !== 'tone') setTool('tone'); }
      return;
    }
    if (tool === 'erase') { step(strokes); const n = eraseAt(strokes, p, r); setStrokes(n); rebuild(n); setDirty(true); erasing.current = true; return; }
    if (tool === 'tone' && !tone) return;
    if (tool === 'clone' && !csrc) return;
    const sv0 = tool === 'clone' ? [...csrc!, ...nrmOf(h)] : undefined;
    const make = (x: number, v?: string): Stroke3D => (tool === 'tone' ? { kind: 'tone', rgb: tone!, pts: [[x, p.y, p.z, r]] }
      : tool === 'blend' ? { kind: 'blend', pts: [[x, p.y, p.z, r]] }
      : tool === 'clone' ? { kind: 'clone', pts: [[x, p.y, p.z, r]], src: [x === p.x ? sv0! : mirrorSv(sv0!)], ...(heal ? { heal: true } : {}) }
      : { kind: 'only', view: v, pts: [[x, p.y, p.z, r]] });
    const add = [make(p.x, viewOf(p.x))];
    if (sym && Math.abs(p.x) > r) add.push(make(-p.x, swapLR(viewOf(p.x))));
    step(strokes);
    const n0 = strokes.length;
    const next = [...strokes, ...add];
    setStrokes(next);
    add.forEach((s, j) => s.pts.forEach(([x, y, z, rr], q) => dab(s, x, y, z, rr, n0 + j, s.src?.[q])));
    setDirty(true);
    drag.current = { idx: add.map((_, i) => n0 + i), last: p.clone(), sv: sv0 };
    if (sv0) showSrc(sv0);
  };
  const move = (e: React.PointerEvent) => {
    const h = hit(e), c = ctx.current;
    if (h && c) {   // (the brush's ring on the surface)
      const nrm = h.face ? h.face.normal.clone().transformDirection(h.object.matrixWorld) : new THREE.Vector3(0, 0, 1);
      c.ring.position.copy(h.point).addScaledVector(nrm, radius() * 0.02);
      c.ring.lookAt(h.point.clone().add(nrm));
      c.ring.scale.setScalar(radius());
      c.ring.visible = true;
    } else if (c) c.ring.visible = false;
    if (erasing.current && h) { const n = eraseAt(strokes, h.point, radius()); setStrokes(n); rebuild(n); return; }
    const d = drag.current; if (!d || !h) return;
    const r = radius();
    if (h.point.distanceTo(d.last) < r / 3) return;
    const p = h.point;
    let sv: number[] | undefined;
    if (d.sv) {   // (the stamp's source walks with the brush: the step along the surface here, made there)
      const [a1, a2] = frame([d.sv[6], d.sv[7], d.sv[8]]), [b1, b2] = frame([d.sv[3], d.sv[4], d.sv[5]]);
      const st: V3 = [p.x - d.last.x, p.y - d.last.y, p.z - d.last.z];
      const u = dot(st, a1), v = dot(st, a2);
      const hs = surfAt(d.sv[0] + u * b1[0] + v * b2[0], d.sv[1] + u * b1[1] + v * b2[1], d.sv[2] + u * b1[2] + v * b2[2], [d.sv[3], d.sv[4], d.sv[5]]);
      if (!hs) return;
      sv = [...hs.p, ...hs.n, ...nrmOf(h)];
      d.sv = sv;
      showSrc(sv);
    }
    d.last = h.point.clone();
    setStrokes((ss) => ss.map((s, i) => {
      if (i === d.idx[0]) {
        const s2 = { ...s, pts: [...s.pts, [p.x, p.y, p.z, r] as [number, number, number, number]], ...(sv ? { src: [...(s.src || []), sv] } : {}) };
        dab(s2, p.x, p.y, p.z, r, i, sv); return s2;
      }
      if (i === d.idx[1]) {
        const mv = sv ? mirrorSv(sv) : undefined;
        const s2 = { ...s, pts: [...s.pts, [-p.x, p.y, p.z, r] as [number, number, number, number]], ...(mv ? { src: [...(s.src || []), mv] } : {}) };
        dab(s2, -p.x, p.y, p.z, r, i, mv); return s2;
      }
      return s;
    }));
  };
  const up = () => {
    if (drag.current && (tool === 'blend' || (tool === 'clone' && heal))) solveBlend();
    if (drag.current && tool === 'tone') solveTone();
    if (drag.current?.sv) showSrc(csrc);
    drag.current = null; erasing.current = false;
  };
  const histStep = (back: boolean) => {
    const from = back ? undo.current : redo.current, to = back ? redo.current : undo.current;
    const x = from.pop(); if (!x) return;
    to.push(strokes); setStrokes(x); rebuild(x); setDirty(true); bump((y) => y + 1);
  };
  useUndoKeys((redo) => { if (!drag.current) histStep(!redo); });   // (Ctrl+Z, Ctrl+Shift+Z / Ctrl+Y by the keys' place: any layout)

  // ---- saving: on «Save», on the way back, before «Improve» (pending), when the screen goes away
  const save = async () => { setSaving(true); try { await onSave(strokes); setDirty(false); } finally { setSaving(false); } };
  const saveNow = useRef(save); saveNow.current = save;
  const dirtyNow = useRef(false); dirtyNow.current = dirty;
  useEffect(() => { if (pending) pending.current = dirty ? () => saveNow.current() : null; }, [dirty, strokes]); // eslint-disable-line react-hooks/exhaustive-deps
  const discarding = useRef(false);   // (left without saving: the strokes since the last save are dropped)
  useEffect(() => () => { if (pending) pending.current = null; if (dirtyNow.current && !discarding.current && !drop?.current) Promise.resolve(saveNow.current()).catch(() => {}); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const back = async () => { if (dirty) await save(); onClose(); };
  const count = useMemo(() => strokes.length, [strokes]);
  // «AI on this view»: the square frame (the view's height) and its middle circle shown over the view while chosen
  const [aiOpen, setAiOpen] = useState(false);
  const [aiTask, setAiTask] = useState('fingers');
  const [aiText, setAiText] = useState('');
  const [aiColour, setAiColour] = useState('model');
  const [aiBusy, setAiBusy] = useState(false);
  const [aiFrame, setAiFrame] = useState<string | null>(null);
  // a ready frame: the camera put on the part from its side, the view's height the frame's side (as «send» measures it)
  const frameTo = (id: string | null) => {
    setAiFrame(id);
    const f = (frames || []).find((x) => x.id === id), c = ctx.current;
    if (!f || !c) return;
    const cam: THREE.PerspectiveCamera = c.cam;
    const dist = f.size / (2 * Math.tan(THREE.MathUtils.degToRad(cam.fov) / 2));
    const tg = new THREE.Vector3(f.c[0], f.c[1], f.c[2]);
    cam.position.set(tg.x + f.dir[0] * dist, tg.y + f.dir[1] * dist, tg.z + f.dir[2] * dist);
    cam.near = Math.min(cam.near, dist / 50); cam.updateProjectionMatrix();
    c.controls.target.copy(tg); c.controls.update();
    setAiTask(f.task);
  };
  const frameLabel = (f: AiFrame) => (f.part === 'chin' ? t('web.imp_fr_chin')
    : `${t('web.imp_fr_' + f.part)} ${t('web.imp_fr_' + f.side)} — ${t('web.imp_fr_' + f.part + '_' + f.look)}`);
  const sendAi = async () => {
    const c = ctx.current; if (!c || !onAiView) return;
    const cam: THREE.PerspectiveCamera = c.cam, tg: THREE.Vector3 = c.controls.target;
    const dv = cam.position.clone().sub(tg);
    const dist = dv.length();
    const size = 2 * dist * Math.tan(THREE.MathUtils.degToRad(cam.fov) / 2);   // (the view's height at its middle)
    dv.normalize();
    setAiBusy(true);
    try {
      if (dirty) await save();
      await onAiView({ dir: [dv.x, dv.y, dv.z], c: [tg.x, tg.y, tg.z], size, task: aiTask, text: aiTask === 'custom' ? aiText : '', color: aiColour });
      setAiOpen(false);
    } finally { setAiBusy(false); }
  };
  // «clear all»: every stroke gone in one step (undo brings them back); «leave without saving»: back to the last save
  const clearAll = () => { if (!strokes.length) return; step(strokes); setStrokes([]); rebuild([]); setDirty(true); };
  const discard = () => {
    if (dirty && !window.confirm(t('web.imp_p3_discard_ask'))) return;
    discarding.current = true;
    if (pending) pending.current = null;
    onClose();
  };

  return (
    <div className="pin-editor">
      <div className="pin-bar">
        <Button size="compact-sm" variant="default" leftSection={<IconArrowLeft size={14} />} onClick={back}>{t(dirty ? 'web.imp_pe_back_save' : 'web.imp_pe_back')}</Button>
        <SegmentedControl size="xs" value={tool} onChange={(x) => setTool(x as Tool)} data={[
          { value: 'front', label: t('web.imp_br_front') }, { value: 'side', label: t('web.imp_br_side') },
          { value: 'back', label: t('web.imp_br_back') }, { value: 'clone', label: t('web.imp_br_clone') },
          { value: 'tone', label: t('web.imp_br_tone') },
          { value: 'blend', label: t('web.imp_br_blend') }, { value: 'erase', label: t('web.imp_br_erase') }]} />
        <Text size="xs" c="dimmed">{t('web.imp_br_size')}</Text>
        <div style={{ width: 110 }}><Slider size="xs" min={0.5} max={8} step={0.25} value={size} onChange={setSize} label={(x) => `${x} %`} /></div>
        <Checkbox size="xs" label={t('web.imp_pe_sym')} checked={sym} onChange={(e) => setSym(e.currentTarget.checked)} />
        <Tooltip label={t('web.imp_p3_unlit_tip')} multiline w={320}>
          <Checkbox size="xs" label={t('web.imp_p3_unlit')} checked={unlit} onChange={(e) => setUnlit(e.currentTarget.checked)} /></Tooltip>
        {tool === 'tone' && (tone
          ? <Group gap={6} wrap="nowrap"><span className="tone-swatch" style={{ background: `rgb(${tone.join(',')})` }} />
              <Text size="xs" c="dimmed">{t('web.imp_br_tone_set')}</Text></Group>
          : <Text size="xs" c="yellow">{t('web.imp_br_tone_need')}</Text>)}
        {tool === 'clone' && <Tooltip label={t('web.imp_br_heal_tip')} multiline w={340}>
          <Checkbox size="xs" label={t('web.imp_br_heal')} checked={heal} onChange={(e) => setHeal(e.currentTarget.checked)} /></Tooltip>}
        {tool === 'clone' && <Text size="xs" c={csrc ? 'dimmed' : 'yellow'}>{t(csrc ? 'web.imp_br_src_set' : 'web.imp_br_need_src')}</Text>}
        <UndoButtons can={[undo.current.length > 0, redo.current.length > 0]} onStep={histStep} />
        {onAiView && <Popover opened={aiOpen} onChange={setAiOpen} position="bottom" withArrow shadow="md" width={340}>
          <Popover.Target><Tooltip label={t('web.imp_cu_tip')} multiline w={320}>
            <Button size="compact-sm" variant="default" leftSection={<IconSparkles size={14} />} onClick={() => setAiOpen((x) => !x)}>{t('web.imp_cu_btn')}</Button></Tooltip></Popover.Target>
          <Popover.Dropdown><Stack gap={8}>
            <Text size="xs" c="dimmed">{t('web.imp_cu_note')}</Text>
            {!!frames?.length && <Tooltip label={t('web.imp_fr_tip')} multiline w={320}>
              <Select size="xs" placeholder={t('web.imp_fr_pick')} value={aiFrame} onChange={frameTo} allowDeselect={false} comboboxProps={{ withinPortal: false }}
                data={frames.map((f) => ({ value: f.id, label: frameLabel(f) }))} /></Tooltip>}
            <SegmentedControl size="xs" orientation="vertical" fullWidth value={aiTask} onChange={setAiTask} data={[
              { value: 'fingers', label: t('web.imp_cu_fingers') }, { value: 'toes', label: t('web.imp_cu_toes') },
              { value: 'light', label: t('web.imp_cu_light') },
              { value: 'dark', label: t('web.imp_cu_dark') }, { value: 'custom', label: t('web.imp_cu_custom') }]} />
            {aiTask === 'custom' && <TextInput size="xs" value={aiText} onChange={(e) => setAiText(e.currentTarget.value)} placeholder={t('web.imp_cu_custom_ph')} />}
            <Tooltip label={t('web.imp_cu_col_note')} multiline w={320}>
              <SegmentedControl size="xs" fullWidth value={aiColour} onChange={setAiColour} data={[
                { value: 'model', label: t('web.imp_cu_col_model') }, { value: 'concept', label: t('web.imp_cu_col_concept') }]} /></Tooltip>
            <Button size="compact-sm" leftSection={<IconSparkles size={14} />} loading={aiBusy} disabled={aiTask === 'custom' && !aiText.trim()} onClick={sendAi}>{t('web.imp_cu_send')}</Button>
          </Stack></Popover.Dropdown></Popover>}
        <Tooltip label={t('web.imp_p3_clear_tip')} multiline w={280}>
          <Button size="compact-sm" variant="default" onClick={clearAll} disabled={!count}>{t('web.imp_p3_clear')}</Button></Tooltip>
        <Tooltip label={t('web.imp_p3_discard_tip')} multiline w={280}>
          <Button size="compact-sm" variant="default" onClick={discard} disabled={!dirty}>{t('web.imp_p3_discard')}</Button></Tooltip>
        <div style={{ flex: 1 }} />
        <Text size="xs" c="dimmed">{t('web.imp_br_count', count)}</Text>
        <Tooltip label={t('web.imp_p3_save_tip')} multiline w={280}>
          <Button size="compact-sm" onClick={save} loading={saving} disabled={!dirty}>{t('web.imp_pe_save')}</Button></Tooltip>
      </div>
      <div className="pin-canvas brushing" ref={host} onPointerDown={down} onPointerMove={move} onPointerUp={up}
        onPointerLeave={() => { if (ctx.current) ctx.current.ring.visible = false; }} onContextMenu={(e) => e.preventDefault()}>
        {!ready && <div className="stage-wait"><Text c="dimmed" size="sm">{t('web.imp_fitting')}</Text></div>}
        {aiOpen && <div style={{ position: 'absolute', inset: 0, pointerEvents: 'none', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
          <div style={{ height: '100%', aspectRatio: '1 / 1', border: '2px dashed rgba(77,171,247,0.9)', position: 'relative' }}>
            <div style={{ position: 'absolute', inset: '8%', borderRadius: '50%', border: '2px solid rgba(77,171,247,0.9)' }} /></div></div>}
      </div>
      <div className="pin-help">{t('web.imp_p3_help')}</div>
    </div>
  );
}
