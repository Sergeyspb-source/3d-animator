// A GLB in three.js (the same library as the app's editors): orbit, views, grid, wireframe, the collision proxy
// (Godot's <name>-colonly / -convcolonly nodes: hidden unless asked), a 1.75 m person beside it for scale (a capsule
// labelled so; the camera looks level from the model's middle, so it stands upright), «Loading… %» while it comes.
import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { Text, Tooltip } from '@mantine/core';
import { IconFocusCentered, IconGridDots, IconBox, IconUser, IconShape, IconBulb, IconBulbOff } from '@tabler/icons-react';
import { useT } from '../i18n';
import LoadingVeil from './LoadingVeil';

const COLLISION = /-(conv)?colonly$/;

// the gauge's label: a sprite over the capsule, its text drawn on a canvas
function drawTag(sprite: THREE.Sprite, text: string) {
  const cv = document.createElement('canvas');
  cv.width = 512; cv.height = 112;
  const g = cv.getContext('2d')!;
  g.fillStyle = 'rgba(20, 24, 28, 0.72)';
  g.beginPath(); g.roundRect(4, 8, 504, 96, 22); g.fill();
  g.fillStyle = '#e8edf2'; g.font = '600 46px "Golos Text", "Segoe UI", sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle';
  g.fillText(text, 256, 58);
  const old = sprite.material.map;
  sprite.material.map = new THREE.CanvasTexture(cv);
  sprite.material.map.colorSpace = THREE.SRGBColorSpace;
  sprite.material.needsUpdate = true;
  old?.dispose();
}
type View = 'front' | 'side' | 'back' | 'top';
export interface Measured { faces: number; size: [number, number, number] }

/** a part of the model's texture lit up: labels - a picture of the texture's size whose red channel is each texel's
 *  group number (0: none), group - the one shown, color - its tint */
export interface Tint { labels: string; group: number; color?: string }
// extras: more GLBs in the same place (the pieces a character wears, in its rest pose as it is: Equipment → Fitting
// room), each loaded once and shown or hidden; the camera frames the model alone
export interface Extra { url: string; visible: boolean }
interface Props { url: string | null; empty?: string; onMeasured?: (m: Measured | null) => void; person?: boolean; tint?: Tint | null; extras?: Extra[] }

const pixelsOf = (src: CanvasImageSource, w: number, h: number) => {
  const c = document.createElement('canvas');
  c.width = w; c.height = h;
  const x = c.getContext('2d', { willReadFrequently: true })!;
  x.imageSmoothingEnabled = false;
  x.drawImage(src, 0, 0, w, h);
  return x.getImageData(0, 0, w, h);
};
const loadImg = (url: string) => new Promise<HTMLImageElement>((ok, bad) => { const i = new Image(); i.onload = () => ok(i); i.onerror = bad; i.src = url; });

export default function Viewer3D({ url, empty, onMeasured, person: personDefault = false, tint = null, extras }: Props) {
  const t = useT();
  const host = useRef<HTMLDivElement>(null);
  const ctx = useRef<any>(null);
  const [busy, setBusy] = useState(false);
  const [pct, setPct] = useState<number | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [view, setView] = useState<View>('front');
  const [grid, setGrid] = useState(true);
  const [wire, setWire] = useState(false);
  const [col, setCol] = useState(false);
  const [person, setPerson] = useState(personDefault);
  const [light, setLight] = useState(true);
  const [info, setInfo] = useState<Measured | null>(null);

  // the scene, once
  useEffect(() => {
    const el = host.current!;
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    // (at 1.0 the room light with the sun washes a texture out: an olive skin read ~8 L lighter than its picture,
    // so it looked yellow; 0.7 brought the lit face back to the picture's own lightness - measured in Lab. With
    // the room lit as three means it (below) the lit face holds the same L at 0.62, the shadows a little filled)
    renderer.toneMappingExposure = 0.62;
    el.appendChild(renderer.domElement);
    const scene = new THREE.Scene();
    const pmrem = new THREE.PMREMGenerator(renderer);
    // (the room is given the renderer: without it its lamp is 5 where r160's lights mean 900 - the room's walls
    // black, polished steel - Tripo's plates, metal 1, roughness 0.25 - mirrored them as black chrome)
    scene.environment = pmrem.fromScene(new RoomEnvironment(renderer), 0.04).texture;
    const cam = new THREE.PerspectiveCamera(35, 1, 0.01, 500);
    const controls = new OrbitControls(cam, renderer.domElement);
    controls.enableDamping = true;
    const sun = new THREE.DirectionalLight(0xffffff, 1.4);
    sun.position.set(2, 4, 3);
    scene.add(sun, new THREE.AmbientLight(0xffffff, 0.25));
    const gridH = new THREE.GridHelper(10, 20, 0x9a8462, 0x55606c);   // (0.5 m cells; brass centre lines)
    (gridH.material as THREE.Material).transparent = true;
    (gridH.material as THREE.Material).opacity = 0.45;
    scene.add(gridH);
    const man = new THREE.Mesh(new THREE.CapsuleGeometry(0.2, 1.75 - 0.4, 6, 16),
      new THREE.MeshStandardMaterial({ color: 0x6f8fb0, transparent: true, opacity: 0.35, roughness: 0.9 }));
    man.visible = false;
    scene.add(man);
    const tag = new THREE.Sprite(new THREE.SpriteMaterial({ transparent: true, depthWrite: false }));
    tag.scale.set(0.82, 0.18, 1);
    tag.position.set(0, 1.75 / 2 + 0.16, 0);   // (over the capsule's top: it moves and hides with it)
    man.add(tag);
    const root = new THREE.Group();
    scene.add(root);
    const extra = new THREE.Group();
    scene.add(extra);
    const resize = () => {
      const w = el.clientWidth, h = el.clientHeight;
      if (!w || !h) return;
      renderer.setSize(w, h, false);
      renderer.domElement.style.width = '100%';
      renderer.domElement.style.height = '100%';
      cam.aspect = w / h;
      cam.updateProjectionMatrix();
    };
    const ro = new ResizeObserver(resize);
    ro.observe(el);
    resize();
    let raf = 0;
    const tick = () => { controls.update(); renderer.render(scene, cam); raf = requestAnimationFrame(tick); };
    tick();
    ctx.current = { renderer, scene, cam, controls, gridH, man, tag, root, extra, extraOf: new Map<string, THREE.Object3D | null>(),
      box: new THREE.Box3(), loader: new GLTFLoader() };
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      controls.dispose();
      renderer.dispose();
      pmrem.dispose();
      el.removeChild(renderer.domElement);
    };
  }, []);

  const frame = (v: View = view) => {
    const c = ctx.current;
    if (!c) return;
    const box: THREE.Box3 = c.box.isEmpty() ? new THREE.Box3(new THREE.Vector3(-0.5, 0, -0.5), new THREE.Vector3(0.5, 1, 0.5)) : c.box.clone();
    if (c.man.visible) box.union(new THREE.Box3().setFromObject(c.man));
    const centre = box.getCenter(new THREE.Vector3());
    const r = box.getSize(new THREE.Vector3()).length() / 2 || 1;
    const d = r / Math.sin(THREE.MathUtils.degToRad(c.cam.fov / 2)) * 1.05;
    // (level from the middle: what stands upright on the screen stands upright, the capsule too)
    const dir = { front: [0, 0, 1], side: [1, 0, 0], back: [0, 0, -1], top: [0, 1, 0.001] }[v];
    c.cam.position.copy(centre).add(new THREE.Vector3(...dir).normalize().multiplyScalar(d));
    c.cam.near = d / 100;
    c.cam.far = d * 20;
    c.cam.updateProjectionMatrix();
    c.controls.target.copy(centre);
    c.controls.update();
  };

  // the model
  useEffect(() => {
    const c = ctx.current;
    if (!c) return;
    c.root.clear();
    c.box.makeEmpty();
    setInfo(null);
    onMeasured?.(null);
    setErr(null);
    if (!url) { frame(); return; }
    let alive = true;
    setBusy(true);
    setPct(null);
    c.loader.load(url, (g: any) => {
      if (!alive) return;
      const scene: THREE.Object3D = g.scene;
      let faces = 0;
      scene.traverse((o: any) => {
        if (COLLISION.test(o.name || '')) { o.userData.collision = true; o.visible = col; return; }
        if (o.isMesh) {
          let inCol = false;
          o.traverseAncestors((a: any) => { if (a.userData.collision) inCol = true; });
          if (inCol) return;
          const gi = o.geometry;
          faces += gi.index ? gi.index.count / 3 : gi.attributes.position.count / 3;
        }
      });
      c.root.add(scene);
      scene.updateMatrixWorld(true);
      const box = new THREE.Box3();
      scene.traverse((o: any) => {
        if (!o.isMesh) return;
        let inCol = false;
        o.traverseAncestors((a: any) => { if (a.userData.collision) inCol = true; });
        if (!inCol) box.expandByObject(o);
      });
      c.box.copy(box);
      const size = box.getSize(new THREE.Vector3());
      c.gridH.position.y = box.min.y;
      c.man.position.set(box.min.x - 0.45, box.min.y + 1.75 / 2, box.getCenter(new THREE.Vector3()).z);
      const m: Measured = { faces: Math.round(faces), size: [size.x, size.y, size.z] };
      setInfo(m);
      onMeasured?.(m);
      applyLook();
      frame();
      setBusy(false);
    }, (e: ProgressEvent) => { if (alive && e.total) setPct(Math.round((100 * e.loaded) / e.total)); },
    (e: any) => { if (alive) { setErr(String(e?.message || e)); setBusy(false); } });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url]);

  // the extras: the ones not loaded yet loaded, the ones gone taken out, each shown as asked
  const extrasKey = (extras || []).map((x) => `${x.url}|${x.visible ? 1 : 0}`).join('\n');
  useEffect(() => {
    const c = ctx.current;
    if (!c) return;
    const want = new Map((extras || []).map((x) => [x.url, x.visible]));
    for (const [u, o] of [...c.extraOf.entries()]) {
      if (!want.has(u)) { if (o) c.extra.remove(o); c.extraOf.delete(u); }
    }
    want.forEach((vis, u) => {
      if (c.extraOf.has(u)) { const o = c.extraOf.get(u); if (o) o.visible = vis; return; }
      c.extraOf.set(u, null);   // (loading)
      c.loader.load(u, (g: any) => {
        if (!c.extraOf.has(u)) return;   // (dropped meanwhile)
        const o: THREE.Object3D = g.scene;
        o.traverse((m: any) => { if (COLLISION.test(m.name || '')) m.visible = false; });
        c.extraOf.set(u, o);
        c.extra.add(o);
        const now = (extrasRef.current || []).find((x) => x.url === u);
        o.visible = now ? now.visible : vis;
        applyLook();
      }, undefined, () => { /* a piece that does not load: the rest are shown */ });
    });
  }, [extrasKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const extrasRef = useRef(extras);
  extrasRef.current = extras;

  const applyLook = () => {
    const c = ctx.current;
    if (!c) return;
    c.gridH.visible = grid;
    c.man.visible = person;
    for (const g of [c.root, c.extra]) g.traverse((o: any) => {
      if (o.userData.collision) {
        o.visible = col;
        o.traverse((m: any) => { if (m.isMesh) m.material = new THREE.MeshBasicMaterial({ color: 0xff8a3d, wireframe: true, transparent: true, opacity: 0.7 }); });
      } else if (o.isMesh && o.material) {
        // (the light off: the colours as the texture holds them, no shading - each material's own unlit twin)
        if (!o.userData.lit) o.userData.lit = o.material;
        if (!light && !o.userData.flat) {
          const flat = (m: any) => new THREE.MeshBasicMaterial({ map: m.userData?.origMap ?? m.map ?? null, color: m.color ?? 0xffffff,
            vertexColors: !!m.vertexColors, transparent: !!m.transparent, opacity: m.opacity ?? 1, alphaTest: m.alphaTest ?? 0,
            alphaMap: m.alphaMap ?? null, side: m.side ?? THREE.FrontSide, name: m.name });
          o.userData.flat = Array.isArray(o.userData.lit) ? o.userData.lit.map(flat) : flat(o.userData.lit);
        }
        o.material = light ? o.userData.lit : o.userData.flat;
        for (const mat of Array.isArray(o.material) ? o.material : [o.material]) mat.wireframe = wire;
      }
    });
  };
  useEffect(() => { if (ctx.current) drawTag(ctx.current.tag, t('web.v_person_tag')); }, [t]);
  useEffect(applyLook, [grid, wire, col, person, light]);

  // a group of the texture lit up on the model (Model materials: the row under the mouse); the textures made once per
  // group and kept, the model's own map back when nothing is pointed at
  const tintCache = useRef<{ url: string | null; labels: ImageData | null; made: Map<string, THREE.Texture> }>({ url: null, labels: null, made: new Map() });
  useEffect(() => {
    const c = ctx.current;
    if (!c) return;
    let alive = true;
    const maps: { o: any; slot: any }[] = [];
    c.root.traverse((o: any) => {
      if (!o.isMesh || o.userData.collision) return;
      for (const m of [o.userData.lit, o.userData.flat, o.material].flat().filter(Boolean)) {
        if (m.map || m.userData?.origMap) maps.push({ o, slot: m });
      }
    });
    const restore = () => { for (const { slot } of maps) if (slot.userData?.origMap) { slot.map = slot.userData.origMap; slot.needsUpdate = true; } };
    if (!tint) { restore(); return; }
    (async () => {
      const tc = tintCache.current;
      for (const { slot } of maps) {
        const orig: THREE.Texture = slot.userData?.origMap || slot.map;
        slot.userData = { ...slot.userData, origMap: orig };
        const img: any = orig.image;
        if (!img?.width) continue;
        const W = img.width, H = img.height;
        if (tc.url !== tint.labels || !tc.labels || tc.labels.width !== W) {
          tc.url = tint.labels; tc.made.clear();
          tc.labels = pixelsOf(await loadImg(tint.labels), W, H);
        }
        const key = `${orig.uuid}/${tint.group}`;
        let tex = tc.made.get(key);
        if (!tex) {
          const base = pixelsOf(img, W, H), lab = tc.labels!.data, px = base.data;
          const col = new THREE.Color(tint.color || '#ff8a3d');
          const cr = col.r * 255, cg = col.g * 255, cb = col.b * 255;
          for (let i = 0; i < px.length; i += 4) {
            if (lab[i] === tint.group) {   // (the group: its own colours, brighter, a little of its tint)
              px[i] = Math.min(255, px[i] * 0.75 + cr * 0.45); px[i + 1] = Math.min(255, px[i + 1] * 0.75 + cg * 0.45); px[i + 2] = Math.min(255, px[i + 2] * 0.75 + cb * 0.45);
            } else {   // (the rest: dark and grey)
              const g = (px[i] + px[i + 1] + px[i + 2]) / 3 * 0.25;
              px[i] = g; px[i + 1] = g; px[i + 2] = g;
            }
          }
          const cv = document.createElement('canvas');
          cv.width = W; cv.height = H;
          cv.getContext('2d')!.putImageData(base, 0, 0);
          tex = new THREE.CanvasTexture(cv);
          tex.flipY = orig.flipY; tex.colorSpace = orig.colorSpace; tex.wrapS = orig.wrapS; tex.wrapT = orig.wrapT;
          tex.channel = orig.channel;
          tc.made.set(key, tex);
        }
        if (!alive) return;
        slot.map = tex; slot.needsUpdate = true;
      }
    })().catch(() => restore());
    return () => { alive = false; };
  }, [tint?.labels, tint?.group, tint?.color, info]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { frame(view); }, [view, person]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {   // F: the model in the frame again
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (e.code === 'KeyF' && !e.ctrlKey && !e.metaKey && !['INPUT', 'TEXTAREA', 'SELECT'].includes(tag)) frame();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  const fmt = (x: number) => x.toFixed(x < 1 ? 2 : 1);
  const views: [View, string][] = [['front', t('ag.view_front')], ['side', t('ag.view_side')], ['back', t('ag.view_back')], ['top', t('web.view_top')]];
  const toggles: [boolean, () => void, string, typeof IconGridDots][] = [
    [grid, () => setGrid(!grid), t('web.v_grid'), IconGridDots], [wire, () => setWire(!wire), t('web.v_wire'), IconShape],
    [col, () => setCol(!col), t('web.v_collision'), IconBox], [person, () => setPerson(!person), t('web.v_person'), IconUser],
    [!light, () => setLight(!light), t(light ? 'web.v_light_off' : 'web.v_light_on'), light ? IconBulb : IconBulbOff]];
  return (
    <div className="viewer">
      <div className="viewer-canvas" ref={host} />
      <div className="viewer-tools" role="toolbar">
        {views.map(([v, label]) => <button key={v} type="button" className={'vt' + (view === v ? ' on' : '')} onClick={() => setView(v)}>{label}</button>)}
        <span className="sep" />
        <Tooltip label={t('web.v_frame')}><button type="button" className="vt icon" onClick={() => frame()} aria-label={t('web.v_frame')}><IconFocusCentered size={16} /></button></Tooltip>
        {toggles.map(([on, act, label, I]) => (
          <Tooltip key={label} label={label}><button type="button" className={'vt icon' + (on ? ' on' : '')} onClick={act} aria-label={label} aria-pressed={on}><I size={16} /></button></Tooltip>))}
      </div>
      {info && (
        <div className="viewer-badge">
          <span>{info.faces.toLocaleString()}<em>{t('web.v_faces_unit')}</em></span>
          <span>{fmt(info.size[0])} × {fmt(info.size[1])} × {fmt(info.size[2])}<em>{t('web.m')}</em></span>
        </div>
      )}
      {!url && empty && <Text className="viewer-empty">{empty}</Text>}
      {busy && <LoadingVeil text={t('web.loading_model')} pct={pct} />}
      {err && <Text className="viewer-empty" c="rust.4">{t('web.v_failed', err)}</Text>}
    </div>
  );
}
