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
import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { Button, Checkbox, Group, SegmentedControl, Slider, Text, Tooltip } from '@mantine/core';
import { IconArrowLeft } from '@tabler/icons-react';
import { useT } from '../i18n';
import UndoButtons from './UndoButtons';

export interface Stroke3D { kind: 'only' | 'tone' | 'blend'; view?: string; rgb?: [number, number, number]; pts: [number, number, number, number][] }
type Tool = 'front' | 'side' | 'back' | 'tone' | 'blend' | 'erase';
const COLLISION = /-(conv)?colonly$/;
const VCODE: Record<string, number> = { front: 0, back: 1, left: 2, right: 3 };
// («only…» shown as a tint: the picture's colour in the skins' brush)
const TINT: [number, number, number][] = [[0.62, 0.82, 1.25], [0.85, 0.7, 1.25], [0.7, 1.2, 0.8], [0.7, 1.2, 0.8]];
const lin = (c: number) => { const x = c / 255; return x <= 0.04045 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); };

interface Mesh { obj: THREE.Mesh; pos: Float32Array; uv: Float32Array | null; low: Float32Array; col: THREE.BufferAttribute;
  toneA: THREE.BufferAttribute; toneSA: THREE.BufferAttribute; blendA: THREE.BufferAttribute; blendSA: THREE.BufferAttribute;
  weld: Int32Array; nbr: Int32Array[]; lit: THREE.Material; flat: THREE.Material;
  onlyC: Int8Array; onlyS: Float32Array; tone: Float32Array; toneS: Float32Array }

// the material's shader: «tone from here» per pixel - the tone (linear) plus the texture's finest detail
const toneShader = (sh: any) => {
  sh.vertexShader = `attribute vec3 aTone;
attribute float aToneS;
attribute vec3 aBlend;
attribute float aBlendS;
varying vec3 vTone;
varying float vToneS;
varying vec3 vBlend;
varying float vBlendS;
` + sh.vertexShader.replace('#include <begin_vertex>', `#include <begin_vertex>
  vTone = aTone; vToneS = aToneS; vBlend = aBlend; vBlendS = aBlendS;`);
  sh.fragmentShader = `varying vec3 vTone;
varying float vToneS;
varying vec3 vBlend;
varying float vBlendS;
` + sh.fragmentShader.replace('#include <map_fragment>', `
#ifdef USE_MAP
  vec4 sampledDiffuseColor = texture2D( map, vMapUv );
  vec3 lowC = textureLod( map, vMapUv, 1.5 ).rgb;
  vec3 base = max( sampledDiffuseColor.rgb + ( vBlend - textureLod( map, vMapUv, 2.0 ).rgb ) * clamp( vBlendS, 0.0, 1.0 ), 0.0 );
  vec3 tc = mix( base, max( vTone + clamp( sampledDiffuseColor.rgb - lowC, -0.03, 0.03 ), 0.0 ), clamp( vToneS, 0.0, 1.0 ) );
  diffuseColor *= vec4( tc, sampledDiffuseColor.a );
#endif`);
};

export default function ModelPaint({ url, strokes: initial, onSave, onClose, pending }: {
  url: string; strokes: Stroke3D[]; onSave: (s: Stroke3D[]) => Promise<void> | void; onClose: () => void;
  pending?: React.MutableRefObject<(() => Promise<void>) | null>;
}) {
  const t = useT();
  const host = useRef<HTMLDivElement>(null);
  const ctx = useRef<any>(null);
  const [strokes, setStrokes] = useState<Stroke3D[]>(initial);
  const [tool, setTool] = useState<Tool>('front');
  const [size, setSize] = useState(2);   // (% of the model's height)
  const [sym, setSym] = useState(true);
  const [tone, setTone] = useState<[number, number, number] | null>(null);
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
    renderer.toneMappingExposure = 0.7;   // (as Viewer3D: a texture at its own lightness)
    el.appendChild(renderer.domElement);
    const scene = new THREE.Scene();
    const pmrem = new THREE.PMREMGenerator(renderer);
    scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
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
    ctx.current = { renderer, scene, cam, controls, ring, meshes: [] as Mesh[], grid: null as any, ray: new THREE.Raycaster() };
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
        mat.vertexColors = true; mat.onBeforeCompile = toneShader; mat.needsUpdate = true;
        o.material = mat;
        const flat = new THREE.MeshBasicMaterial({ map: mat.map, vertexColors: true, toneMapped: false });
        flat.onBeforeCompile = toneShader;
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
        const blendA = new THREE.BufferAttribute(new Float32Array(3 * n), 3), blendSA = new THREE.BufferAttribute(new Float32Array(n), 1);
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
        meshes.push({ obj: o, pos, uv, low, col, toneA, toneSA, blendA, blendSA, weld, nbr, lit: mat, flat,
          onlyC: new Int8Array(n).fill(-1), onlyS: new Float32Array(n),
          tone: new Float32Array(3 * n).fill(NaN), toneS: new Float32Array(n) });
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

  useEffect(() => {   // («unlit»: the texture's colour alone)
    for (const m of (ctx.current?.meshes || []) as Mesh[]) m.obj.material = unlit ? m.flat : m.lit;
  }, [unlit, ready]);

  // ---- the strokes' look on the vertices
  const near = (x: number, y: number, z: number, r: number, f: (m: Mesh, i: number, k: number) => void) => {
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
        f(m, i, Math.min(1, Math.max(0, (r - d) / Math.max(r / 3, 1e-9))));
      }
    }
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
    if (ts > 0) m.toneA.setXYZ(i, lin(m.tone[3 * i]), lin(m.tone[3 * i + 1]), lin(m.tone[3 * i + 2]));
  };
  const dab = (s: Stroke3D, x: number, y: number, z: number, r: number) => {
    const code = s.kind === 'only' ? VCODE[s.view || ''] ?? -1 : -1;
    near(x, y, z, r, (m, i, k) => {
      if (s.kind === 'blend') {   // (its strength; the colours: the membrane, solved when the stroke ends)
        m.blendSA.setX(i, Math.max(m.blendSA.getX(i), k));
        return;
      }
      if (s.kind === 'tone' && s.rgb) {
        const same = m.tone[3 * i] === s.rgb[0] && m.tone[3 * i + 1] === s.rgb[1] && m.tone[3 * i + 2] === s.rgb[2];
        m.toneS[i] = same ? Math.max(m.toneS[i], k) : k;
        m.tone[3 * i] = s.rgb[0]; m.tone[3 * i + 1] = s.rgb[1]; m.tone[3 * i + 2] = s.rgb[2];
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
  // «blend»: per mesh, over the welded vertices under the strokes, the membrane from the blurred colours just outside
  const solveBlend = () => {
    for (const m of (ctx.current?.meshes || []) as Mesh[]) {
      const nw = m.nbr.length, n = m.weld.length;
      const L = new Float32Array(3 * nw), cnt = new Float32Array(nw), inR = new Uint8Array(nw);
      for (let i = 0; i < n; i++) {
        const w = m.weld[i];
        L[3 * w] += m.low[3 * i]; L[3 * w + 1] += m.low[3 * i + 1]; L[3 * w + 2] += m.low[3 * i + 2]; cnt[w] += 1;
        if (m.blendSA.getX(i) > 0) inR[w] = 1;
      }
      for (let w = 0; w < nw; w++) if (cnt[w]) { L[3 * w] /= cnt[w]; L[3 * w + 1] /= cnt[w]; L[3 * w + 2] /= cnt[w]; }
      const reg: number[] = [];
      for (let w = 0; w < nw; w++) if (inR[w]) reg.push(w);
      if (!reg.length) continue;
      const h = L.slice();
      for (let it = 0; it < 400; it++) {
        for (const w of reg) {
          const nb = m.nbr[w]; if (!nb.length) continue;
          let a = 0, b = 0, c = 0;
          for (let j = 0; j < nb.length; j++) { const u = nb[j]; a += h[3 * u]; b += h[3 * u + 1]; c += h[3 * u + 2]; }
          h[3 * w] = a / nb.length; h[3 * w + 1] = b / nb.length; h[3 * w + 2] = c / nb.length;
        }
      }
      for (let i = 0; i < n; i++) {
        const w = m.weld[i];
        if (inR[w]) m.blendA.setXYZ(i, h[3 * w], h[3 * w + 1], h[3 * w + 2]);
      }
      m.blendA.needsUpdate = true;
    }
  };
  const rebuild = (ss: Stroke3D[]) => {
    for (const m of (ctx.current?.meshes || []) as Mesh[]) {
      m.onlyC.fill(-1); m.onlyS.fill(0); m.tone.fill(NaN); m.toneS.fill(0);
      (m.col.array as Float32Array).fill(1); m.col.needsUpdate = true;
      (m.toneSA.array as Float32Array).fill(0); m.toneSA.needsUpdate = true;
      (m.blendSA.array as Float32Array).fill(0); m.blendSA.needsUpdate = true;
    }
    for (const s of ss) for (const [x, y, z, r] of s.pts) dab(s, x, y, z, r);
    if (ss.some((s) => s.kind === 'blend')) solveBlend();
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
  const drag = useRef<{ idx: number[]; last: THREE.Vector3 } | null>(null);
  const erasing = useRef(false);
  const step = (before: Stroke3D[]) => { undo.current.push(before); redo.current = []; bump((x) => x + 1); };
  const viewOf = (x: number) => (tool === 'front' ? 'front' : tool === 'back' ? 'back' : x > 0 ? 'left' : 'right');
  const swapLR = (v?: string) => (v === 'left' ? 'right' : v === 'right' ? 'left' : v);
  const eraseAt = (ss: Stroke3D[], p: THREE.Vector3, r: number) => {
    const at = [p, ...(sym ? [new THREE.Vector3(-p.x, p.y, p.z)] : [])];
    return ss.map((s) => ({ ...s, pts: s.pts.filter(([x, y, z]) => at.every((a) => Math.hypot(x - a.x, y - a.y, z - a.z) > r)) })).filter((s) => s.pts.length);
  };
  const down = (e: React.PointerEvent) => {
    if (e.button !== 0) return;
    const h = hit(e); if (!h) return;
    (e.target as Element).setPointerCapture?.(e.pointerId);
    const p = h.point, r = radius();
    if (e.altKey || (tool === 'tone' && !tone && e.shiftKey)) {   // («tone from here»: the colour there)
      const c_ = toneAt(h); if (c_) { setTone(c_); if (tool !== 'tone') setTool('tone'); }
      return;
    }
    if (tool === 'erase') { step(strokes); const n = eraseAt(strokes, p, r); setStrokes(n); rebuild(n); setDirty(true); erasing.current = true; return; }
    if (tool === 'tone' && !tone) return;
    const make = (x: number, v?: string): Stroke3D => (tool === 'tone' ? { kind: 'tone', rgb: tone!, pts: [[x, p.y, p.z, r]] }
      : tool === 'blend' ? { kind: 'blend', pts: [[x, p.y, p.z, r]] } : { kind: 'only', view: v, pts: [[x, p.y, p.z, r]] });
    const add = [make(p.x, viewOf(p.x))];
    if (sym && Math.abs(p.x) > r) add.push(make(-p.x, swapLR(viewOf(p.x))));
    step(strokes);
    const n0 = strokes.length;
    const next = [...strokes, ...add];
    setStrokes(next);
    add.forEach((s) => s.pts.forEach(([x, y, z, rr]) => dab(s, x, y, z, rr)));
    setDirty(true);
    drag.current = { idx: add.map((_, i) => n0 + i), last: p.clone() };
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
    d.last = h.point.clone();
    const p = h.point;
    setStrokes((ss) => ss.map((s, i) => {
      if (i === d.idx[0]) { const s2 = { ...s, pts: [...s.pts, [p.x, p.y, p.z, r] as [number, number, number, number]] }; dab(s2, p.x, p.y, p.z, r); return s2; }
      if (i === d.idx[1]) { const s2 = { ...s, pts: [...s.pts, [-p.x, p.y, p.z, r] as [number, number, number, number]] }; dab(s2, -p.x, p.y, p.z, r); return s2; }
      return s;
    }));
  };
  const up = () => {
    if (drag.current && tool === 'blend') solveBlend();
    drag.current = null; erasing.current = false;
  };
  const histStep = (back: boolean) => {
    const from = back ? undo.current : redo.current, to = back ? redo.current : undo.current;
    const x = from.pop(); if (!x) return;
    to.push(strokes); setStrokes(x); rebuild(x); setDirty(true); bump((y) => y + 1);
  };

  // ---- saving: on «Save», on the way back, before «Improve» (pending), when the screen goes away
  const save = async () => { setSaving(true); try { await onSave(strokes); setDirty(false); } finally { setSaving(false); } };
  const saveNow = useRef(save); saveNow.current = save;
  const dirtyNow = useRef(false); dirtyNow.current = dirty;
  useEffect(() => { if (pending) pending.current = dirty ? () => saveNow.current() : null; }, [dirty, strokes]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => { if (pending) pending.current = null; if (dirtyNow.current) Promise.resolve(saveNow.current()).catch(() => {}); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const back = async () => { if (dirty) await save(); onClose(); };
  const count = useMemo(() => strokes.length, [strokes]);

  return (
    <div className="pin-editor">
      <div className="pin-bar">
        <Button size="compact-sm" variant="default" leftSection={<IconArrowLeft size={14} />} onClick={back}>{t(dirty ? 'web.imp_pe_back_save' : 'web.imp_pe_back')}</Button>
        <SegmentedControl size="xs" value={tool} onChange={(x) => setTool(x as Tool)} data={[
          { value: 'front', label: t('web.imp_br_front') }, { value: 'side', label: t('web.imp_br_side') },
          { value: 'back', label: t('web.imp_br_back') }, { value: 'tone', label: t('web.imp_br_tone') },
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
        <UndoButtons can={[undo.current.length > 0, redo.current.length > 0]} onStep={histStep} />
        <div style={{ flex: 1 }} />
        <Text size="xs" c="dimmed">{t('web.imp_br_count', count)}</Text>
        <Tooltip label={t('web.imp_p3_save_tip')} multiline w={280}>
          <Button size="compact-sm" onClick={save} loading={saving} disabled={!dirty}>{t('web.imp_pe_save')}</Button></Tooltip>
      </div>
      <div className="pin-canvas brushing" ref={host} onPointerDown={down} onPointerMove={move} onPointerUp={up}
        onPointerLeave={() => { if (ctx.current) ctx.current.ring.visible = false; }} onContextMenu={(e) => e.preventDefault()}>
        {!ready && <div className="stage-wait"><Text c="dimmed" size="sm">{t('web.imp_fitting')}</Text></div>}
      </div>
      <div className="pin-help">{t('web.imp_p3_help')}</div>
    </div>
  );
}
