// «Split the fingers» (Improve, step 1; model_improve.cut_fingers): a local generator's T-posed hand is a mitten - the
// fingers one lump. Here each gap between two fingers is marked twice: a few points on the back of the hand and a few
// on the palm, from the fingertips to the web. A point goes to the side its surface faces: the side of the gap's
// points there so far (the first one: up is the back, a T-pose's palms face down). The right button turns, the middle
// pans, the wheel zooms; Alt+click takes the nearest point away, Ctrl+Z the last one. Between a gap's two lines the strip
// that will be cut out is shown; «mirrored»: each gap's mate on the other hand, grey. «Cut» sends the marks - the model
// is cut anew from the uncut one each time, so a cut is fixed by moving its points and cutting again.
import { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { Button, Checkbox, Group, Slider, Text, Tooltip } from '@mantine/core';
import { IconArrowLeft, IconPlus, IconScissors, IconTrash } from '@tabler/icons-react';
import { useT } from '../i18n';

type P = number[];   // ([x, y, z, nx, ny, nz]: the point and its surface's normal, the model's own units)
export interface FingerGap { top: P[]; bottom: P[] }
export interface Fingers { cuts: FingerGap[]; gap: number; sym: boolean; round?: boolean }
type Side = 'top' | 'bottom';
const COLLISION = /-(conv)?colonly$/;
const sub = (a: P, b: P) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const len = (a: P) => Math.hypot(a[0], a[1], a[2]);
const dotN = (a: P, b: P) => a[3] * b[0] + a[4] * b[1] + a[5] * b[2];

// a gap's line from the fingertips in (the farthest from the body's middle first), and evened into n points
const order = (pts: P[], c: P) => [...pts].sort((a, b) => len(sub(b, c)) - len(sub(a, c)));
const resample = (pts: P[], n: number): P[] => {
  if (pts.length < 2) return pts;
  const s = [0];
  for (let i = 1; i < pts.length; i++) s.push(s[i - 1] + len(sub(pts[i], pts[i - 1])));
  const out: P[] = [];
  for (let k = 0; k < n; k++) {
    const t = (s[s.length - 1] * k) / (n - 1);
    let i = 1; while (i < s.length - 1 && s[i] < t) i++;
    const f = (t - s[i - 1]) / Math.max(1e-9, s[i] - s[i - 1]);
    out.push([0, 1, 2].map((j) => pts[i - 1][j] + f * (pts[i][j] - pts[i - 1][j])));
  }
  return out;
};
const mirror = (g: FingerGap): FingerGap => ({ top: g.top.map((p) => [-p[0], p[1], p[2], -(p[3] ?? 0), p[4] ?? 0, p[5] ?? 0]),
  bottom: g.bottom.map((p) => [-p[0], p[1], p[2], -(p[3] ?? 0), p[4] ?? 0, p[5] ?? 0]) });
// how far a point is from a line through points: the nearest of its segments, the first and the last carried on past
// the ends (a point further along the same gap is on it; the next gap runs beside it)
const offLine = (p: P, line: P[]) => {
  let best = Infinity;
  for (let i = 0; i + 1 < line.length; i++) {
    const a = line[i], ab = sub(line[i + 1], a), ap = sub(p, a);
    const L2 = ab[0] ** 2 + ab[1] ** 2 + ab[2] ** 2;
    const u0 = L2 ? (ap[0] * ab[0] + ap[1] * ab[1] + ap[2] * ab[2]) / L2 : 0;
    const u = Math.max(i === 0 ? -Infinity : 0, Math.min(i + 2 === line.length ? Infinity : 1, u0));
    best = Math.min(best, len([ap[0] - u * ab[0], ap[1] - u * ab[1], ap[2] - u * ab[2]]));
  }
  return best;
};
const middle = (g: FingerGap) => { const all = [...g.top, ...g.bottom]; return [0, 1, 2].map((j) => all.reduce((a, p) => a + p[j], 0) / Math.max(1, all.length)); };

export default function FingerCut({ url, init, cut, busy, improved, onSave, onCut, onRestore, onClose, pending }: {
  url: string; init?: Partial<Fingers>; cut: boolean; busy: boolean; improved: boolean;
  pending?: React.MutableRefObject<(() => Promise<void>) | null>;   // (the page's handle on unsaved marks, as PinEditor's)
  onSave: (f: Fingers) => Promise<void> | void; onCut: (f: Fingers) => Promise<void> | void;
  onRestore: () => Promise<void> | void; onClose: () => void;
}) {
  const t = useT();
  const host = useRef<HTMLDivElement>(null);
  const ctx = useRef<any>(null);
  const [cuts, setCuts] = useState<FingerGap[]>(() => (init?.cuts?.length ? init.cuts : [{ top: [], bottom: [] }]));
  const [active, setActive] = useState(() => Math.max(0, (init?.cuts?.length || 1) - 1));
  const [gap, setGap] = useState(() => (init?.gap ?? 0.0012) * 1000);   // (‰ of the model's height)
  const [sym, setSym] = useState(init?.sym ?? true);
  const [round, setRound] = useState(init?.round ?? true);   // (the fingers rounded into phalanges after the cut)
  const [dirty, setDirty] = useState(false);
  const [ready, setReady] = useState(false);
  const [lit, setLit] = useState(false);   // (the hand unlit by default: the texture's own colours, the gaps' shading not in the way)
  const hist = useRef<{ cut: number; side: Side }[]>([]);
  const height = useRef(1), centre = useRef<P>([0, 0, 0]), framed = useRef(false);
  const fingers = (): Fingers => ({ cuts, gap: gap / 1000, sym, round });

  // the scene, once
  useEffect(() => {
    const el = host.current!;
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 0.7;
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

  // the marks: points, each side's line, the strip to be cut; the mirrored gaps grey
  useEffect(() => {
    const c = ctx.current; if (!c || !ready) return;
    const g: THREE.Group = c.marks;
    for (const o of [...g.children]) { g.remove(o); (o as any).geometry?.dispose?.(); }
    const r = height.current * 0.0022;
    const ball = new THREE.SphereGeometry(r, 12, 8);
    const draw = (gp: FingerGap, on: boolean, ghost: boolean) => {
      const col: Record<Side, number> = { top: ghost ? 0x868e96 : 0xf08c00, bottom: ghost ? 0x868e96 : 0x4dabf7 };
      const lines: Record<Side, P[]> = { top: order(gp.top, centre.current), bottom: order(gp.bottom, centre.current) };
      (['top', 'bottom'] as Side[]).forEach((s) => {
        if (!ghost) for (const p of gp[s]) {
          const m = new THREE.Mesh(ball, new THREE.MeshBasicMaterial({ color: col[s], depthTest: false, transparent: true, opacity: on ? 1 : 0.55 }));
          m.position.set(p[0], p[1], p[2]); m.renderOrder = 22; g.add(m);
        }
        if (lines[s].length >= 2) {
          const ln = new THREE.Line(new THREE.BufferGeometry().setFromPoints(lines[s].map((p) => new THREE.Vector3(p[0], p[1], p[2]))),
            new THREE.LineBasicMaterial({ color: col[s], depthTest: false, transparent: true, opacity: on ? 1 : 0.6 }));
          ln.renderOrder = 21; g.add(ln);
        }
      });
      if (lines.top.length >= 2 && lines.bottom.length >= 2) {
        const T = resample(lines.top, 12), B = resample(lines.bottom, 12);
        const pos: number[] = [];
        for (let i = 0; i < 11; i++) pos.push(...T[i], ...B[i], ...T[i + 1], ...B[i], ...B[i + 1], ...T[i + 1]);
        const geo = new THREE.BufferGeometry();
        geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
        const strip = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ color: ghost ? 0xadb5bd : on ? 0xff6b6b : 0xffa8a8,
          transparent: true, opacity: ghost ? 0.25 : 0.35, side: THREE.DoubleSide, depthTest: false, depthWrite: false }));
        strip.renderOrder = 20; g.add(strip);
      }
    };
    cuts.forEach((gp, i) => draw(gp, i === active, false));
    if (sym) {
      const have = cuts.filter((x) => x.top.length + x.bottom.length).map(middle);
      for (const gp of cuts) {
        if (gp.top.length < 2 || gp.bottom.length < 2) continue;
        const mg = mirror(gp), mm = middle(mg);
        if (have.every((h) => len(sub(mm, h)) > 0.02 * height.current)) draw(mg, false, true);
      }
    }
  }, [cuts, active, sym, ready]);

  // ---- marking
  const press = useRef<{ x: number; y: number } | null>(null);
  const down = (e: React.PointerEvent) => { if (e.button === 0) press.current = { x: e.clientX, y: e.clientY }; };
  const up = (e: React.PointerEvent) => {
    const p0 = press.current; press.current = null;
    if (e.button !== 0 || !p0 || Math.hypot(e.clientX - p0.x, e.clientY - p0.y) > 5) return;
    const c = ctx.current; if (!c || !ready) return;
    const rect = (host.current as HTMLDivElement).getBoundingClientRect();
    const sx = e.clientX - rect.left, sy = e.clientY - rect.top;
    if (e.altKey) {   // (the nearest point on the screen taken away)
      let best: [number, number, Side, number] | null = null;
      const v = new THREE.Vector3();
      cuts.forEach((gp, ci) => (['top', 'bottom'] as Side[]).forEach((s) => gp[s].forEach((p, pi) => {
        v.set(p[0], p[1], p[2]).project(c.cam);
        const d = Math.hypot((v.x + 1) / 2 * rect.width - sx, (1 - v.y) / 2 * rect.height - sy);
        if (d < 14 && (!best || d < best[3])) best = [ci, pi, s, d];
      })));
      if (best) {
        const [ci, pi, s] = best as [number, number, Side, number];
        setCuts((cs) => cs.map((gp, i) => (i === ci ? { ...gp, [s]: gp[s].filter((_, j) => j !== pi) } : gp)));
        setActive(ci); setDirty(true);
      }
      return;
    }
    c.ray.setFromCamera(new THREE.Vector2(sx / rect.width * 2 - 1, -(sy / rect.height) * 2 + 1), c.cam);
    const hit = c.ray.intersectObjects(c.meshes, false)[0];
    if (!hit || !hit.face) return;
    const n = hit.face.normal.clone().transformDirection(hit.object.matrixWorld).normalize();
    const pt: P = [hit.point.x, hit.point.y, hit.point.z, n.x, n.y, n.z];
    const mean = (ps: P[]) => [3, 4, 5].map((j) => ps.reduce((a, p) => a + (p[j] ?? 0), 0));
    const sideIn = (g: FingerGap): Side => (g.top.length && g.bottom.length ? (dotN(pt, mean(g.top)) >= dotN(pt, mean(g.bottom)) ? 'top' : 'bottom')
      : g.top.length ? (dotN(pt, mean(g.top)) > 0 ? 'top' : 'bottom') : g.bottom.length ? (dotN(pt, mean(g.bottom)) > 0 ? 'bottom' : 'top')
        : n.y >= 0 ? 'top' : 'bottom');
    // which gap the point is for: the one whose line (2+ points, either side) it lies on; a point well off the chosen gap's
    // line on its own side is another gap - the next cut starts by itself (no «+» needed); else the gap chosen
    const thr = 0.007 * height.current;
    let ci = cuts[active] ? active : 0;
    let gp = cuts[ci] || { top: [], bottom: [] };
    let near = -1, nd = thr;
    cuts.forEach((g2, i) => (['top', 'bottom'] as Side[]).forEach((s) => {
      if (g2[s].length < 2) return;
      const d = offLine(pt, order(g2[s], centre.current));
      if (d <= nd) { nd = d; near = i; }
    }));
    let side = sideIn(gp);
    if (near >= 0 && near !== ci) { ci = near; gp = cuts[near]; side = sideIn(gp); setActive(near); }
    else if (near < 0 && gp[side].length >= 2) {
      const empty = cuts.findIndex((x) => !x.top.length && !x.bottom.length);
      ci = empty >= 0 ? empty : cuts.length;
      gp = { top: [], bottom: [] };
      side = sideIn(gp);
      if (empty < 0) setCuts((cs) => [...cs, { top: [], bottom: [] }]);
      setActive(ci);
    }
    setCuts((cs) => (cs.length ? cs : [{ top: [], bottom: [] }]).map((g2, i) => (i === ci ? { ...g2, [side]: [...g2[side], pt] } : g2)));
    hist.current.push({ cut: ci, side });
    setDirty(true);
  };
  useEffect(() => {   // (Ctrl+Z: the last point taken away)
    const key = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.code !== 'KeyZ' || e.shiftKey) return;   // (by the key's place: any layout)
      const h = hist.current.pop(); if (!h) return;
      e.preventDefault();
      setCuts((cs) => cs.map((gp, i) => (i === h.cut ? { ...gp, [h.side]: gp[h.side].slice(0, -1) } : gp)));
      setDirty(true);
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, []);

  const addCut = () => { setCuts((cs) => [...cs, { top: [], bottom: [] }]); setActive(cuts.length); };
  const delCut = () => {
    setCuts((cs) => { const r = cs.filter((_, i) => i !== active); return r.length ? r : [{ top: [], bottom: [] }]; });
    hist.current = hist.current.filter((h) => h.cut !== active).map((h) => ({ ...h, cut: h.cut > active ? h.cut - 1 : h.cut }));
    setActive((a) => Math.max(0, a - 1)); setDirty(true);
  };
  const complete = cuts.filter((g) => g.top.length >= 2 && g.bottom.length >= 2).length;
  // what to do now on the gap chosen: the back first, then the palm, then the next gap
  const cur = cuts[active] || { top: [], bottom: [] };
  const nextHint = cur.top.length < 2 && !cur.bottom.length ? t('web.imp_fg_next_back', active + 1, cur.top.length)
    : cur.top.length < 2 ? t('web.imp_fg_next_back_more', active + 1, cur.top.length)
      : cur.bottom.length < 2 ? t('web.imp_fg_next_palm', active + 1, cur.bottom.length)
        : t('web.imp_fg_next_done', active + 1);
  const save = async () => { await onSave(fingers()); setDirty(false); };
  const latest = useRef(fingers);
  latest.current = fingers;
  useEffect(() => {   // (unsaved marks: the page saves them before it shows something else)
    if (pending) pending.current = dirty ? async () => { await onSave(latest.current()); } : null;
  }, [dirty, pending]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => { if (pending) pending.current = null; }, [pending]);
  const back = async () => { if (dirty) await onSave(fingers()); onClose(); };
  const doCut = async () => { await onCut(fingers()); setDirty(false); };

  return (
    <div className="pin-editor">
      <div className="pin-bar">
        <Button size="compact-sm" variant="default" leftSection={<IconArrowLeft size={14} />} onClick={back}>{t('web.imp_fg_back')}</Button>
        {/* (the cuts on a row of their own under the tools, wrapping: a ninth cut ran off the screen with «+» and the bin) */}
        <Group gap={4} wrap="wrap" style={{ flex: '1 1 100%', minWidth: 0, order: 99 }}>
          {cuts.map((gp, i) => (
            <Button key={i} size="compact-xs" variant={i === active ? 'filled' : 'default'} onClick={() => setActive(i)}>
              {t('web.imp_fg_chip', i + 1, gp.top.length, gp.bottom.length)}</Button>))}
          <Tooltip label={t('web.imp_fg_new')}><Button size="compact-xs" variant="default" onClick={addCut}><IconPlus size={14} /></Button></Tooltip>
          <Tooltip label={t('web.imp_fg_del')}><Button size="compact-xs" variant="default" onClick={delCut}><IconTrash size={14} /></Button></Tooltip>
        </Group>
        <Checkbox size="xs" label={t('web.imp_fg_sym')} checked={sym} onChange={(e) => { setSym(e.currentTarget.checked); setDirty(true); }} />
        <Tooltip label={t('web.imp_fg_round_tip')} multiline w={320}>
          <Checkbox size="xs" label={t('web.imp_fg_round')} checked={round} onChange={(e) => { setRound(e.currentTarget.checked); setDirty(true); }} /></Tooltip>
        <Checkbox size="xs" label={t('web.imp_fg_light')} checked={lit} onChange={(e) => setLit(e.currentTarget.checked)} />
        <Tooltip label={t('web.imp_fg_gap_tip')} multiline w={300}><Text size="xs" c="dimmed">{t('web.imp_fg_gap')}</Text></Tooltip>
        <div style={{ width: 100 }}><Slider size="xs" min={0.5} max={3} step={0.1} value={gap} onChange={(x) => { setGap(x); setDirty(true); }}
          label={(x) => `${(x * height.current).toFixed(1)} ${t('web.imp_fg_mm')}`} /></div>
        <div style={{ flex: 1 }} />
        {cut && <Tooltip label={t('web.imp_fg_restore_tip')} multiline w={300}>
          <Button size="compact-sm" variant="default" disabled={busy} onClick={() => onRestore()}>{t('web.imp_fg_restore')}</Button></Tooltip>}
        <Button size="compact-sm" variant="default" disabled={!dirty} onClick={save}>{t('web.imp_fg_save')}</Button>
        <Tooltip label={complete ? (improved ? t('web.imp_fg_improved_note') : t('web.imp_fg_cut_tip')) : t('web.imp_fg_need')} multiline w={300}>
          <Button size="compact-sm" leftSection={<IconScissors size={14} />} loading={busy} disabled={!complete} onClick={doCut}>
            {t('web.imp_fg_cut', complete * (sym ? 2 : 1))}</Button></Tooltip>
      </div>
      <div className="pin-canvas" ref={host} onPointerDown={down} onPointerUp={up} onContextMenu={(e) => e.preventDefault()}>
        {!ready && <div className="stage-wait"><Text c="dimmed" size="sm">{t('web.imp_fitting')}</Text></div>}
      </div>
      <div className="pin-help">{ready && <div className="fg-next">{nextHint}</div>}{t('web.imp_fg_help')}</div>
    </div>
  );
}
