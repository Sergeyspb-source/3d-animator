// «Split the fingers» (Improve, step 1; model_improve.cut_fingers): a local generator's T-posed hand is a mitten - the
// fingers one lump. Here each finger is marked as a tube: a click on its tip, a click at its base (where it leaves the
// palm) - the tube's axis is put inside the finger (the click's ray through the finger: its middle), its radius the
// finger's half thickness there; Shift+wheel over an end makes that end thicker or thinner (as the eyes' spheres), an
// end is dragged to move it, the sliders set the chosen finger's two radii. Fingers next to each other on a hand are
// marked one after the other (thumb, index ... little): between two such tubes everything is cut out from the tips to
// the line of the bases, the tubes themselves kept - so each finger comes out rounded to its tube. The right button
// turns, the middle pans, the wheel zooms (about what is under the cursor); Alt+click takes the nearest finger away,
// Ctrl+Z the last change. «Mirrored»: the other hand gets the same tubes (grey here; fitted to that hand when cut).
// The model is cut anew from the uncut one each time, so a cut is fixed by moving the tubes and cutting again.
// (The earlier marking - each gap's lines on the back and the palm, «cuts» - is kept in the state and still cut while
// no tube is marked.)
import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { Button, Checkbox, Group, Slider, Text, Tooltip } from '@mantine/core';
import { IconArrowLeft, IconScissors, IconTrash } from '@tabler/icons-react';
import { useT } from '../i18n';

type P = number[];   // ([x, y, z, nx, ny, nz]: a point and its surface's normal, the model's own units)
export interface FingerGap { top: P[]; bottom: P[] }
// (the axis's ends inside the finger; fit: radii set by the app, not by hand; joints, rj: the two knuckles' spheres -
// jfit: still where the app puts them, on the axis at JOINTS and a little thicker, following the ends)
export interface FingerTube { tip: P | null; base: P | null; rt: number; rb: number; fit?: boolean; joints?: P[]; rj?: number[]; jfit?: boolean; thumb?: boolean }
type NodeKey = 'base' | 'j0' | 'j1' | 'tip';
const JOINTS = [0.45, 0.75];   // (as model_improve.JOINTS)
const JOINTS_THUMB = [0.5];   // (a thumb: a phalanx fewer - one joint; its third bone is in the palm)
export interface Fingers { cuts: FingerGap[]; tubes?: FingerTube[]; gap: number; sym: boolean; round?: boolean }
const COLLISION = /-(conv)?colonly$/;
const FINGER = ['web.imp_ft_thumb', 'web.imp_ft_index', 'web.imp_ft_middle', 'web.imp_ft_ring', 'web.imp_ft_little'];
const COLOUR = [0xf08c00, 0x37b24d, 0x1c7ed6, 0xae3ec9, 0xe03131];
const css = (c: number) => `#${c.toString(16).padStart(6, '0')}`;
const v3 = (p: P) => new THREE.Vector3(p[0], p[1], p[2]);
const done = (tb: FingerTube) => !!(tb.tip && tb.base);
const len3 = (a: P, b: P) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
// a finger's nodes from its base to its tip: the base, the two joints, the tip (a finger half marked: its tip only)
const nodesOf = (tb: FingerTube): { key: NodeKey; p: P; r: number }[] => {
  const out: { key: NodeKey; p: P; r: number }[] = [];
  if (tb.base) out.push({ key: 'base', p: tb.base, r: tb.rb });
  const fr = tb.thumb ? JOINTS_THUMB : JOINTS;
  if (tb.tip && tb.base) fr.forEach((f, k) => {
    const own = tb.jfit === false && tb.joints?.length === fr.length && tb.joints?.[k];
    const p = own ? tb.joints![k] : [0, 1, 2].map((j) => tb.base![j] + (tb.tip![j] - tb.base![j]) * f);
    const r = own && tb.rj?.[k] ? tb.rj[k] : (tb.rb + (tb.rt - tb.rb) * f) * 1.08;
    out.push({ key: k ? 'j1' : 'j0', p, r });
  });
  if (tb.tip) out.push({ key: 'tip', p: tb.tip, r: tb.rt });
  return out;
};
// one node moved or made thicker: an end - its point / radius (a radius by hand then); a joint - both joints taken as
// they are now and kept so (jfit off: they no longer follow the ends)
const setNode = (tb: FingerTube, key: NodeKey, p?: P, r?: number): FingerTube => {
  if (key === 'tip') return { ...tb, tip: p ?? tb.tip, rt: r ?? tb.rt, fit: r !== undefined ? false : tb.fit };
  if (key === 'base') return { ...tb, base: p ?? tb.base, rb: r ?? tb.rb, fit: r !== undefined ? false : tb.fit };
  const ns = nodesOf(tb).filter((x) => x.key === 'j0' || x.key === 'j1'), k = key === 'j0' ? 0 : 1;
  const joints = ns.map((x) => x.p), rj = ns.map((x) => x.r);
  if (p) joints[k] = p;
  if (r !== undefined) rj[k] = r;
  return { ...tb, joints, rj, jfit: false };
};

export default function FingerCut({ url, init, cut, busy, improved, onSave, onCut, onRestore, onClose, pending }: {
  url: string; init?: Partial<Fingers>; cut: boolean; busy: boolean; improved: boolean;
  pending?: React.MutableRefObject<(() => Promise<void>) | null>;   // (the page's handle on unsaved marks, as PinEditor's)
  onSave: (f: Fingers) => Promise<void> | void; onCut: (f: Fingers) => Promise<void> | void;
  onRestore: () => Promise<void> | void; onClose: () => void;
}) {
  const t = useT();
  const host = useRef<HTMLDivElement>(null);
  const ctx = useRef<any>(null);
  const [tubes, setTubes] = useState<FingerTube[]>(() => (init?.tubes?.length ? init.tubes : []));
  const [active, setActive] = useState(() => Math.max(0, (init?.tubes?.length || 1) - 1));
  const [sym, setSym] = useState(init?.sym ?? true);
  const [round, setRound] = useState(init?.round ?? true);   // (the fingers evened out after the cut)
  const [dirty, setDirty] = useState(false);
  const [ready, setReady] = useState(false);
  const [lit, setLit] = useState(false);   // (the hand unlit by default: the texture's own colours)
  const hist = useRef<FingerTube[][]>([]);
  const height = useRef(1), centre = useRef<P>([0, 0, 0]), framed = useRef(false);
  const tubesRef = useRef(tubes);
  tubesRef.current = tubes;
  const fingers = (): Fingers => ({ cuts: init?.cuts || [], gap: init?.gap ?? 0.0012, sym, round,
    tubes: roled(tubes).filter(done).map((tb) => {
      const js = nodesOf(tb).filter((x) => x.key === 'j0' || x.key === 'j1');
      return { ...tb, joints: js.map((x) => x.p), rj: js.map((x) => x.r) };
    }) });
  const change = (next: FingerTube[]) => { hist.current.push(tubesRef.current); setTubes(next); setDirty(true); };
  // which finger of its hand a tube is (the hands told apart by the body's middle): thumb, index ...
  const sideOf = (tb: FingerTube) => { const p = tb.tip || tb.base; return p ? p[0] > centre.current[0] : false; };
  const nth = (i: number) => tubes.slice(0, i).filter((x) => sideOf(x) === sideOf(tubes[i])).length;
  // (a hand's first finger is its thumb: one joint, not two)
  const roled = (ts: FingerTube[]) => ts.map((tb, i) => ({ ...tb, thumb: !ts.slice(0, i).some((x) => sideOf(x) === sideOf(tb)) }));

  useEffect(() => {
    const el = host.current!;
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 0.62;   // (as Viewer3D, its room lit as three means it)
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
    const marks = new THREE.Group();
    scene.add(marks);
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
    ctx.current = { renderer, scene, cam, controls, marks, model: null as THREE.Object3D | null, meshes: [] as THREE.Mesh[], ray: new THREE.Raycaster() };
    // the turn, the pan and the wheel go about what is under the cursor: the pivot is put at that point's depth on the
    // view's axis (the view does not jump). It stayed on the first hand: by the other hand the pivot was beside the
    // camera, and the wheel and the pan, which go by the distance to it, moved millimetres a step
    controls.zoomToCursor = true;
    const ray = new THREE.Raycaster();
    const pivot = (e: PointerEvent | WheelEvent) => {
      const c = ctx.current;
      if (!c?.meshes.length) return;
      const r = renderer.domElement.getBoundingClientRect();
      ray.setFromCamera(new THREE.Vector2((e.clientX - r.left) / r.width * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), cam);
      const hit = ray.intersectObjects(c.meshes, false)[0];
      if (!hit) return;
      const fwd = cam.getWorldDirection(new THREE.Vector3());
      const depth = hit.point.clone().sub(cam.position).dot(fwd);
      if (depth > cam.near * 2) controls.target.copy(cam.position).addScaledVector(fwd, depth);
    };
    const onDown = (e: PointerEvent) => { if (e.button === 1 || e.button === 2) pivot(e); };
    renderer.domElement.addEventListener('pointerdown', onDown, { capture: true });
    renderer.domElement.addEventListener('wheel', pivot, { capture: true, passive: true });
    return () => {
      cancelAnimationFrame(raf); ro.disconnect();
      renderer.domElement.removeEventListener('pointerdown', onDown, { capture: true });
      renderer.domElement.removeEventListener('wheel', pivot, { capture: true });
      controls.dispose(); renderer.dispose(); pmrem.dispose(); el.removeChild(renderer.domElement);
    };
  }, []);

  // the model (again after each cut: the url changes); the camera on the character's right hand the first time
  useEffect(() => {
    const c = ctx.current;
    let alive = true;
    setReady(false);
    new GLTFLoader().load(url, (g) => {
      if (!alive) return;
      if (c.model) c.scene.remove(c.model);
      c.model = g.scene;
      c.scene.add(g.scene);
      g.scene.updateMatrixWorld(true);
      const meshes: THREE.Mesh[] = [];
      g.scene.traverse((o: any) => { if (o.isMesh) { if (COLLISION.test(o.name)) o.visible = false; else meshes.push(o); } });
      for (const m of meshes as any[]) {   // (each material's unlit twin, for the light off)
        const flat = (x: any) => new THREE.MeshBasicMaterial({ map: x.map ?? null, color: x.color ?? 0xffffff, vertexColors: !!x.vertexColors,
          transparent: !!x.transparent, opacity: x.opacity ?? 1, alphaTest: x.alphaTest ?? 0, side: x.side ?? THREE.FrontSide });
        m.userData.lit = m.material;
        m.userData.flat = Array.isArray(m.material) ? m.material.map(flat) : flat(m.material);
      }
      c.meshes = meshes;
      const box = new THREE.Box3().setFromObject(g.scene);
      height.current = box.max.y - box.min.y || 1;
      const ctr = box.getCenter(new THREE.Vector3());
      centre.current = [ctr.x, ctr.y, ctr.z];
      if (!framed.current) {
        framed.current = true;
        // (the hand at the model's -x end: its points' mean height there)
        const v = new THREE.Vector3();
        let sy = 0, n = 0;
        const x0 = box.min.x + 0.06 * (box.max.x - box.min.x);
        for (const m of meshes) {
          const p = m.geometry.attributes.position;
          for (let i = 0; i < p.count; i += 3) { v.fromBufferAttribute(p, i).applyMatrix4(m.matrixWorld); if (v.x < x0) { sy += v.y; n++; } }
        }
        const target = new THREE.Vector3(box.min.x + 0.04 * (box.max.x - box.min.x), n ? sy / n : ctr.y, ctr.z);
        const d = height.current * 0.22;
        c.cam.position.set(target.x - d * 0.2, target.y + d * 0.75, target.z + d * 0.65);
        c.cam.near = d / 200; c.cam.far = d * 200; c.cam.updateProjectionMatrix();
        c.controls.target.copy(target); c.controls.update();
      }
      setReady(true);
    });
    return () => { alive = false; };
  }, [url]);

  useEffect(() => {   // the light on / off
    const c = ctx.current; if (!c || !ready) return;
    for (const m of c.meshes as any[]) if (m.userData.lit) m.material = lit ? m.userData.lit : m.userData.flat;
  }, [lit, ready]);

  // a click's point on the skin -> the tube's axis point inside the finger: the ray from there inwards to the finger's
  // other side, its middle; the radius half that thickness (a little under: the tube lies within the skin)
  const axisAt = (pt: THREE.Vector3, n: THREE.Vector3): { p: P; r: number } => {
    const c = ctx.current, h = height.current;
    const ray = new THREE.Raycaster(pt.clone().addScaledVector(n, -h * 1e-4), n.clone().negate(), 0, 0.06 * h);
    const q = ray.intersectObjects(c.meshes, false).find((x) => x.distance > h * 0.0015);
    const d = q ? q.distance : 0.012 * h;
    const r = Math.min(0.03 * h, Math.max(0.0015 * h, (d / 2) * 0.92));
    const m = pt.clone().addScaledVector(n, -d / 2);
    return { p: [m.x, m.y, m.z, n.x, n.y, n.z], r };
  };
  // a finger just marked next to another on its hand: both tubes as wide as half the room between their axes, at the
  // tips and at the bases (a mitten's finger is far wider than it is thick: a radius by its thickness pared it to a
  // stick), no more than 1.8 times the thickness there (the thumb's wide room to the index); a radius set by hand stays
  const fitRadii = (ts: FingerTube[], i: number): FingerTube[] => {
    const me = ts[i];
    if (!done(me)) return ts;
    const prev = [...ts.slice(0, i)].reverse().find((x) => done(x) && sideOf(x) === sideOf(me));
    if (!prev) return ts.map((x, k) => (k === i ? { ...x, fit: x.fit ?? true } : x));
    const half = (a: P, b: P) => len3(a, b) / 2 * 0.94;
    const ht = half(me.tip!, prev.tip!), hb = half(me.base!, prev.base!);
    return ts.map((x, k) => {
      if (k === i && (x.fit ?? true)) return { ...x, rt: Math.min(ht, x.rt * 1.8), rb: Math.min(hb, x.rb * 1.8), fit: true };
      if (x === prev && (x.fit ?? true)) return { ...x, rt: Math.min(ht, x.rt * 1.8), rb: Math.min(hb, x.rb * 1.8) };
      return x;
    });
  };
  const mirrorT = (tb: FingerTube): FingerTube => {
    const mp = (p: P | null) => (p ? [-p[0], p[1], p[2], -(p[3] ?? 0), p[4] ?? 0, p[5] ?? 0] : null);
    return { ...tb, tip: mp(tb.tip), base: mp(tb.base), joints: tb.joints?.map((j) => mp(j)!) };
  };

  // the tubes (the chosen one brighter), the slot between fingers next to each other (red), the mirrored hand (grey)
  useEffect(() => {
    const c = ctx.current; if (!c || !ready) return;
    const g: THREE.Group = c.marks;
    for (const o of [...g.children]) { g.remove(o); (o as any).geometry?.dispose?.(); }
    const draw = (tb: FingerTube, i: number, ghost: boolean) => {
      const col = ghost ? 0x868e96 : COLOUR[nth(i) % 5];
      const on = i === active && !ghost;
      const mat = (op: number) => new THREE.MeshBasicMaterial({ color: col, transparent: true, opacity: op, depthTest: false, depthWrite: false });
      const ns = nodesOf(tb);
      for (const nd of ns) {   // (the ends and the joints: each a sphere, grabbed and scaled the same way)
        const joint = nd.key === 'j0' || nd.key === 'j1';
        const s = new THREE.Mesh(new THREE.SphereGeometry(nd.r, 20, 14), mat(on ? (joint ? 0.42 : 0.5) : (joint ? 0.22 : 0.3)));
        s.position.copy(v3(nd.p)); s.renderOrder = 22;
        if (!ghost) s.userData = { ti: i, end: nd.key };
        g.add(s);
      }
      for (let k = 0; k + 1 < ns.length; k++) {   // (the tube from node to node: it bends with the finger)
        const a = v3(ns[k].p), b = v3(ns[k + 1].p), L = a.distanceTo(b);
        if (L < 1e-6) continue;
        const cyl = new THREE.Mesh(new THREE.CylinderGeometry(ns[k + 1].r, ns[k].r, L, 28, 1, true), mat(on ? 0.4 : 0.24));
        cyl.position.copy(a.clone().add(b).multiplyScalar(0.5));
        cyl.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), b.clone().sub(a).normalize());
        cyl.renderOrder = 21; g.add(cyl);
      }
      if (ns.length > 1) {
        const ln = new THREE.Line(new THREE.BufferGeometry().setFromPoints(ns.map((nd) => v3(nd.p))),
          new THREE.LineBasicMaterial({ color: col, depthTest: false, transparent: true, opacity: 0.9 }));
        ln.renderOrder = 23; g.add(ln);
      }
    };
    // (along both tubes at the same fractions of their length - a thumb has a node fewer - as it is cut)
    const along = (ns: { p: P }[], n: number) => {
      const P3 = ns.map((nd) => v3(nd.p)), cum = [0];
      for (let k = 1; k < P3.length; k++) cum.push(cum[k - 1] + P3[k].distanceTo(P3[k - 1]));
      const L = cum[cum.length - 1] || 1;
      return Array.from({ length: n }, (_, q) => {
        const t = (q / (n - 1)) * L;
        let k = 1; while (k < cum.length - 1 && cum[k] < t) k++;
        const f = (t - cum[k - 1]) / Math.max(1e-9, cum[k] - cum[k - 1]);
        return P3[k - 1].clone().lerp(P3[k], f);
      });
    };
    const strip = (A: FingerTube, B: FingerTube, ghost: boolean) => {
      const a = along(nodesOf(A), 9), b = along(nodesOf(B), 9);
      const pts: THREE.Vector3[] = [];
      for (let k = 0; k + 1 < a.length; k++) pts.push(a[k], a[k + 1], b[k + 1], a[k], b[k + 1], b[k]);
      const m = new THREE.Mesh(new THREE.BufferGeometry().setFromPoints(pts), new THREE.MeshBasicMaterial({ color: ghost ? 0xadb5bd : 0xff6b6b,
        transparent: true, opacity: ghost ? 0.2 : 0.3, side: THREE.DoubleSide, depthTest: false, depthWrite: false }));
      m.renderOrder = 20; g.add(m);
    };
    const rts = roled(tubes);
    rts.forEach((tb, i) => draw(tb, i, false));
    for (const sd of [false, true]) {
      const hand = rts.filter((tb) => done(tb) && sideOf(tb) === sd);
      hand.forEach((A, k) => { if (hand[k + 1]) strip(A, hand[k + 1], false); });
      if (sym && hand.length && !tubes.some((tb) => sideOf(tb) === !sd)) {   // (the other hand: the same, mirrored)
        const m = hand.map(mirrorT);
        m.forEach((tb) => draw(tb, -1, true));
        m.forEach((A, k) => { if (m[k + 1]) strip(A, m[k + 1], true); });
      }
    }
  }, [tubes, active, sym, ready]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---- marking: a click - the tip, then the base, then the next finger's tip; an end dragged; Shift+wheel - its radius
  const press = useRef<{ x: number; y: number } | null>(null);
  const drag = useRef<{ ti: number; end: NodeKey } | null>(null);
  const rayAt = (e: { clientX: number; clientY: number }) => {
    const c = ctx.current;
    const rect = (host.current as HTMLDivElement).getBoundingClientRect();
    c.ray.setFromCamera(new THREE.Vector2((e.clientX - rect.left) / rect.width * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1), c.cam);
    return c.ray as THREE.Raycaster;
  };
  // the end of a tube nearest the cursor on the screen (within px), the chosen finger's first
  const nearEnd = (e: { clientX: number; clientY: number }, px: number) => {
    const c = ctx.current;
    const rect = (host.current as HTMLDivElement).getBoundingClientRect();
    let best: { ti: number; end: NodeKey; d: number } | null = null;
    roled(tubesRef.current).forEach((tb, ti) => nodesOf(tb).forEach((nd) => {
      const v = v3(nd.p).project(c.cam);
      const d = Math.hypot((v.x + 1) / 2 * rect.width - (e.clientX - rect.left), (1 - v.y) / 2 * rect.height - (e.clientY - rect.top)) - (ti === active ? 6 : 0);
      if (d < px && (!best || d < best.d)) best = { ti, end: nd.key, d };
    }));
    return best as { ti: number; end: NodeKey; d: number } | null;
  };
  const down = (e: React.PointerEvent) => {
    if (e.button !== 0 || !ready) return;
    const c = ctx.current;
    const rect = (host.current as HTMLDivElement).getBoundingClientRect();
    // (an end grabbed by its middle only - within half its radius on the screen: at the knuckles the ends lie close
    // together, and a click for the next finger's base by the rim of another's sphere places a point)
    const hit = rayAt(e).intersectObjects(c.marks.children.filter((o: any) => o.userData?.ti !== undefined), false).find((h) => {
      const o = h.object as THREE.Mesh, ctr = o.position.clone().project(c.cam);
      const rim = o.position.clone().addScaledVector(new THREE.Vector3(0, 1, 0).applyQuaternion(c.cam.quaternion), (o.geometry as any).parameters.radius).project(c.cam);
      const R = Math.hypot((rim.x - ctr.x) * rect.width / 2, (rim.y - ctr.y) * rect.height / 2);
      const d = Math.hypot((ctr.x + 1) / 2 * rect.width - (e.clientX - rect.left), (1 - ctr.y) / 2 * rect.height - (e.clientY - rect.top));
      return d < Math.max(5, R * 0.5);
    });
    if (hit && !e.altKey) {   // (an end grabbed: dragged over the skin)
      drag.current = hit.object.userData as { ti: number; end: NodeKey };
      hist.current.push(tubesRef.current);
      setActive(drag.current.ti);
      (e.target as Element).setPointerCapture?.(e.pointerId);
      return;
    }
    press.current = { x: e.clientX, y: e.clientY };
  };
  const move = (e: React.PointerEvent) => {
    const dg = drag.current; if (!dg) return;
    const c = ctx.current;
    const hit = rayAt(e).intersectObjects(c.meshes, false)[0];
    if (!hit || !hit.face) return;
    const n = hit.face.normal.clone().transformDirection(hit.object.matrixWorld).normalize();
    const { p } = axisAt(hit.point, n);
    setTubes((ts) => roled(ts).map((tb, i) => (i === dg.ti ? setNode(tb, dg.end, p) : tb)));
    setDirty(true);
  };
  const up = (e: React.PointerEvent) => {
    if (drag.current) { drag.current = null; return; }
    const p0 = press.current; press.current = null;
    if (e.button !== 0 || !p0 || Math.hypot(e.clientX - p0.x, e.clientY - p0.y) > 5) return;
    const c = ctx.current; if (!c || !ready) return;
    if (e.altKey) {   // (the finger whose end is nearest taken away)
      const best = nearEnd(e, 24);
      if (best) { change(tubes.filter((_, i) => i !== best.ti)); setActive((a) => Math.max(0, Math.min(a, tubes.length - 2))); }
      return;
    }
    const hit = rayAt(e).intersectObjects(c.meshes, false)[0];
    if (!hit || !hit.face) return;
    const n = hit.face.normal.clone().transformDirection(hit.object.matrixWorld).normalize();
    const { p, r } = axisAt(hit.point, n);
    const cur = tubes[active];
    if (!cur || done(cur)) { change([...tubes, { tip: p, rt: r, base: null, rb: r * 1.1 }]); setActive(tubes.length); }
    else if (!cur.tip) change(tubes.map((tb, i) => (i === active ? { ...tb, tip: p, rt: r } : tb)));
    // (at the base the ray goes through the palm, far thicker than the finger: the base's radius the tip's, a little more)
    else change(fitRadii(tubes.map((tb, i) => (i === active ? { ...tb, base: p, rb: Math.min(r, tb.rt * 1.2) } : tb)), active));
  };
  useEffect(() => {   // (Shift+wheel over an end: that end thicker / thinner; the camera does not zoom then)
    const el = host.current; if (!el) return;
    const wheel = (e: WheelEvent) => {
      if (!e.shiftKey) return;
      const best = nearEnd(e, 70);
      if (!best) return;
      e.preventDefault(); e.stopPropagation();
      const k = (e.deltaY || e.deltaX) < 0 ? 1.06 : 1 / 1.06;
      const h = height.current;
      setTubes((ts) => roled(ts).map((tb, i) => {
        if (i !== best.ti) return tb;
        const nd = nodesOf(tb).find((x) => x.key === best.end);
        return nd ? setNode(tb, best.end, undefined, Math.min(0.04 * h, Math.max(0.001 * h, nd.r * k))) : tb;
      }));
      setActive(best.ti); setDirty(true);
    };
    el.addEventListener('wheel', wheel, { capture: true, passive: false });
    return () => el.removeEventListener('wheel', wheel, { capture: true });
  }); // (every render: it reads the tubes and the chosen one as they are)
  useEffect(() => {   // (Ctrl+Z: the last change undone)
    const key = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.code !== 'KeyZ' || e.shiftKey) return;   // (by the key's place: any layout)
      const prev = hist.current.pop(); if (!prev) return;
      e.preventDefault();
      setTubes(prev); setDirty(true);
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, []);

  const delTube = () => { change(tubes.filter((_, i) => i !== active)); setActive((a) => Math.max(0, a - 1)); };
  // the slots to cut: fingers next to each other on a hand; «mirrored» doubles a hand the other has no tubes of
  const sides = [false, true].map((sd) => tubes.filter((tb) => done(tb) && sideOf(tb) === sd).length);
  const slots = sides.reduce((a, n, k) => a + Math.max(0, n - 1) * (sym && n && !sides[1 - k] ? 2 : 1), 0);
  const cur = tubes[active];
  const name = (i: number) => t(FINGER[nth(i) % 5]);
  const nextHint = !cur || done(cur)
    ? (cur ? t('web.imp_ft_next_done', active + 1, name(active)) + ' ' : '') + t('web.imp_ft_next_tip', tubes.length + 1)
    : !cur.tip ? t('web.imp_ft_next_tip', active + 1) : t('web.imp_ft_next_base', active + 1, name(active));
  const mm = (r: number) => r * 1000;   // (the model in metres: the radius in millimetres)
  const setR = (key: 'rt' | 'rb', x: number) => { setTubes((ts) => ts.map((tb, i) => (i === active ? { ...tb, [key]: x / 1000, fit: false } : tb))); setDirty(true); };
  const save = async () => { await onSave(fingers()); setDirty(false); };
  const latest = useRef(fingers);
  latest.current = fingers;
  useEffect(() => {   // (unsaved marks: the page saves them before it shows something else)
    if (pending) pending.current = dirty ? async () => { await onSave(latest.current()); } : null;
  }, [dirty, pending]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => { if (pending) pending.current = null; }, [pending]);
  const back = async () => { if (dirty) await onSave(fingers()); onClose(); };
  const doCut = async () => { await onCut(fingers()); setDirty(false); };
  const maxR = 0.03 * height.current * 1000;

  return (
    <div className="pin-editor">
      <div className="pin-bar">
        <Button size="compact-sm" variant="default" leftSection={<IconArrowLeft size={14} />} onClick={back}>{t('web.imp_fg_back')}</Button>
        <Checkbox size="xs" label={t('web.imp_fg_sym')} checked={sym} onChange={(e) => { setSym(e.currentTarget.checked); setDirty(true); }} />
        <Tooltip label={t('web.imp_fg_round_tip')} multiline w={320}>
          <Checkbox size="xs" label={t('web.imp_fg_round')} checked={round} onChange={(e) => { setRound(e.currentTarget.checked); setDirty(true); }} /></Tooltip>
        <Checkbox size="xs" label={t('web.imp_fg_light')} checked={lit} onChange={(e) => setLit(e.currentTarget.checked)} />
        {/* (always there, idle without a finger: the canvas does not jump down when the first one is marked) */}
        <Text size="xs" c="dimmed">{t('web.imp_ft_r_tip')}</Text>
        <div style={{ width: 90 }}><Slider size="xs" min={1} max={maxR} step={0.25} value={cur ? mm(cur.rt) : 1} disabled={!cur?.tip}
          onChange={(x) => setR('rt', x)} label={(x) => `${x.toFixed(1)} ${t('web.imp_fg_mm')}`} /></div>
        <Text size="xs" c="dimmed">{t('web.imp_ft_r_base')}</Text>
        <div style={{ width: 90 }}><Slider size="xs" min={1} max={maxR} step={0.25} value={cur ? mm(cur.rb) : 1} disabled={!cur?.base}
          onChange={(x) => setR('rb', x)} label={(x) => `${x.toFixed(1)} ${t('web.imp_fg_mm')}`} /></div>
        <div style={{ flex: 1 }} />
        {cut && <Tooltip label={t('web.imp_fg_restore_tip')} multiline w={300}>
          <Button size="compact-sm" variant="default" disabled={busy} onClick={() => onRestore()}>{t('web.imp_fg_restore')}</Button></Tooltip>}
        <Button size="compact-sm" variant="default" disabled={!dirty} onClick={save}>{t('web.imp_fg_save')}</Button>
        <Tooltip label={slots ? (improved ? t('web.imp_fg_improved_note') : t('web.imp_ft_cut_tip')) : t('web.imp_ft_need')} multiline w={300}>
          <Button size="compact-sm" leftSection={<IconScissors size={14} />} loading={busy} disabled={!slots} onClick={doCut}>
            {t('web.imp_fg_cut', slots)}</Button></Tooltip>
        {/* (the fingers on a row of their own under the tools, wrapping) */}
        <Group gap={4} wrap="wrap" style={{ flex: '1 1 100%', minWidth: 0, order: 99, minHeight: 22 }}>
          {tubes.map((tb, i) => (
            <Button key={i} size="compact-xs" variant={i === active ? 'filled' : 'default'} onClick={() => setActive(i)}
              leftSection={<span className="ft-dot" style={{ background: css(COLOUR[nth(i) % 5]) }} />}>
              {`${i + 1} · ${name(i)}${done(tb) ? '' : ' …'}`}</Button>))}
          {tubes.length > 0 && <Tooltip label={t('web.imp_ft_del')}><Button size="compact-xs" variant="default" onClick={delTube}><IconTrash size={14} /></Button></Tooltip>}
          {(init?.cuts || []).length > 0 && !tubes.length && <Text size="xs" c="yellow.5">{t('web.imp_ft_old', (init?.cuts || []).length)}</Text>}
        </Group>
      </div>
      <div className="pin-canvas" ref={host} onPointerDown={down} onPointerMove={move} onPointerUp={up} onContextMenu={(e) => e.preventDefault()}>
        {!ready && <div className="stage-wait"><Text c="dimmed" size="sm">{t('web.imp_fitting')}</Text></div>}
      </div>
      <div className="pin-help">{ready && <div className="fg-next">{nextHint}</div>}{t('web.imp_ft_help')}</div>
    </div>
  );
}
