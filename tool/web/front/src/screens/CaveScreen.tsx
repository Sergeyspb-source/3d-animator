// «Environment → Caves»: a cave drawn from above (tunnels as points with a radius and a floor height, chambers as
// circles, the entrance on a tunnel's end with the ground's slope there), built by tool/cave.py into a GLB, a Godot
// scene and shots on a sample ground. The plan is kept in the browser; the built caves list their plans to reopen.
import { useEffect, useMemo, useRef, useState } from 'react';
import { ActionIcon, Badge, Button, ColorInput, Group, NumberInput, ScrollArea, SegmentedControl, Select, Slider, Stack, Switch, Text,
  TextInput, Tooltip } from '@mantine/core';
import { useLocalStorage } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconFocusCentered, IconTrash } from '@tabler/icons-react';
import { fileUrl, get, live, onTaskFinished, post, useStore } from '../api';
import { plain, useT } from '../i18n';
import Viewer3D from '../components/Viewer3D';
import { ZoomImage } from '../components/Zoom';
import UndoButtons from '../components/UndoButtons';
import { Snapshots, isTyping, useUndoKeys } from '../undo';
import './CaveScreen.css';

type Pt = [number, number, number];
interface Tunnel { points: Pt[]; radius: number[] }
interface Chamber { center: Pt; radius: number; height: number }
interface Furnish { portals: boolean; fronts: number; houses: number; gallery: boolean; chasm: boolean; chasm_depth: number }
interface Hall { center: Pt; size: [number, number]; height: number; yaw: number; shape: 'box' | 'round'; columns: number; furnish?: Furnish }
const FURNISH: Furnish = { portals: true, fronts: 1, houses: 0, gallery: false, chasm: false, chasm_depth: 4 };
interface Ramp { center: Pt; bottom: number; radius: number; R: number; angle: number; dir: number }
interface Shaft { x: number; z: number; top: number; bottom: number; radius: number }
interface Level { name: string; y: number }
interface Plan {
  name: string; seed: number; roughness: number; size: number; detail: number; material: string; scatter: number; skirt: number; ground?: string;
  masonry?: string; wood?: string;
  dress?: { moss: number; mushrooms: number; bones: number; moss_color: string; mush_color: string; lair: boolean };
  tunnels: Tunnel[]; chambers: Chamber[]; entrance: { point: Pt; slope: number; facing: number | null };
  levels?: Level[]; halls?: Hall[]; ramps?: Ramp[]; shafts?: Shaft[];
}
interface Built { name: string; plan: Plan; glb: string | null; preview: string | null; preview_side?: string | null; shots: string[]; walk: any; made: string; tris: number; kind: string; folder: string; when: number }
interface Rand { kind: string; length: number; chambers: number; branches: number; twist: number; depth: number; width: number; chamber_size: number; seed: number; slope: number }
interface City { kind: string; levels: number; spacing: number; halls: number; hall_size: number; street: number; columns: number; twist: number; seed: number; slope: number; furnish: boolean }
interface Opts { materials: string[]; rocky: string[]; samples: Record<string, Plan>; random: Rand; city: City; caves: Built[] }
type Sel = { k: 'pt'; t: number; i: number } | { k: 'ch'; i: number } | { k: 'en' } | { k: 'hall'; i: number } | { k: 'ramp'; i: number } | { k: 'shaft'; i: number } | null;
type Tool = 'select' | 'tunnel' | 'chamber' | 'hall' | 'ramp' | 'shaft' | 'entrance';
const TOOLS: Tool[] = ['select', 'tunnel', 'chamber', 'hall', 'ramp', 'shaft', 'entrance'];

const DRESS = { moss: 1, mushrooms: 1, bones: 1, moss_color: '#5dffa8', mush_color: '#76c8ff', lair: true };
const EMPTY: Plan = { name: 'cave', seed: 1, roughness: 0.5, size: 1, detail: 0.25, material: 'home_rock', scatter: 1, skirt: 1.3, dress: DRESS,
  tunnels: [], chambers: [], entrance: { point: [0, 0, 0], slope: 45, facing: null } };
const clone = <T,>(x: T): T => JSON.parse(JSON.stringify(x));
const r1 = (x: number) => Math.round(x * 10) / 10;
const dist2 = (a: Pt, x: number, z: number) => Math.hypot(a[0] - x, a[2] - z);

// a spiral ramp unrolled into floor points, as tool/cave.py ramp_points (the same helix radius rule)
function rampPoints(r: Ramp): { pts: Pt[]; R: number } {
  const [cx, top, cz] = r.center;
  const pr = r.radius || 1.6;
  const tan22 = Math.tan(22 * Math.PI / 180);
  const R = Math.max(r.R || 0, pr + 1.3, (1.55 * pr + 0.9) / (2 * Math.PI * tan22));
  const pitch = 2 * Math.PI * R * tan22, drop = Math.max(top - r.bottom, 0.5), thMax = 2 * Math.PI * drop / pitch;
  const n = Math.max(3, Math.ceil(thMax / (Math.PI / 6)) + 1), a0 = (r.angle || 0) * Math.PI / 180, sg = r.dir < 0 ? -1 : 1;
  const pts: Pt[] = [];
  for (let i = 0; i < n; i++) { const th = thMax * i / (n - 1), a = a0 + sg * th; pts.push([cx + R * Math.cos(a), top - drop * i / (n - 1), cz + R * Math.sin(a)]); }
  return { pts, R };
}
const levelsOf = (p: Plan): Level[] => (p.levels && p.levels.length ? [...p.levels].sort((a, b) => b.y - a.y) : [{ name: '0', y: p.entrance.point[1] || 0 }]);

// the direction (x, z) the mouth looks to: the facing angle, or out along the tunnel whose end is nearest
function mouthDir(p: Plan): [number, number] {
  if (p.entrance.facing != null) { const a = p.entrance.facing * Math.PI / 180; return [Math.sin(a), Math.cos(a)]; }
  let best: [number, number] = [0, 1], bd = 1e9;
  for (const t of p.tunnels) for (const [i, j] of [[0, 1], [t.points.length - 1, t.points.length - 2]]) {
    const q = t.points[i], n = t.points[j]; if (!q || !n) continue;
    const d = dist2(q, p.entrance.point[0], p.entrance.point[2]);
    if (d < bd) { const dx = q[0] - n[0], dz = q[2] - n[2], l = Math.hypot(dx, dz) || 1; bd = d; best = [dx / l, dz / l]; }
  }
  return best;
}

function stats(p: Plan) {
  let pts = 0, len = 0, steep = 0;
  for (const t of p.tunnels) {
    pts += t.points.length;
    for (let i = 1; i < t.points.length; i++) {
      const a = t.points[i - 1], b = t.points[i], h = Math.hypot(b[0] - a[0], b[2] - a[2]);
      len += Math.hypot(h, b[1] - a[1]);
      steep = Math.max(steep, Math.atan2(Math.abs(b[1] - a[1]), Math.max(h, 1e-6)) * 180 / Math.PI);
    }
  }
  let onEnd = false;
  for (const t of p.tunnels) for (const q of [t.points[0], t.points[t.points.length - 1]]) if (q && dist2(q, p.entrance.point[0], p.entrance.point[2]) < 0.6) onEnd = true;
  return { pts, len: Math.round(len), steep: Math.round(steep), onEnd };
}

// ------------------------------------------------------------------ the plan from above (SVG)
function PlanView({ plan, sel, tool, active, newR, fitKey, level, below, band, onPick, onChange, onMark, setActive }: {
  plan: Plan; sel: Sel; tool: Tool; active: number | null; newR: number; fitKey: number; level: number; below: number; band: number;
  onPick: (s: Sel) => void; onChange: (p: Plan) => void; onMark: () => void; setActive: (i: number | null) => void;
}) {
  const t = useT();
  const svg = useRef<SVGSVGElement>(null);
  const [view, setView] = useState({ cx: 0, cz: -10, s: 14 });   // centre (m) and pixels per metre
  const [size, setSize] = useState({ w: 800, h: 600 });
  const drag = useRef<null | { kind: 'pan' | 'move' | 'face'; sx: number; sy: number; v0: typeof view; sel?: Sel; moved?: boolean }>(null);
  const [hover, setHover] = useState<[number, number] | null>(null);

  useEffect(() => {
    const el = svg.current!; const ro = new ResizeObserver(() => setSize({ w: el.clientWidth, h: el.clientHeight }));
    ro.observe(el); return () => ro.disconnect();
  }, []);
  const fit = () => {
    const xs: number[] = [], zs: number[] = [];
    plan.tunnels.forEach((tt) => tt.points.forEach((q, i) => { xs.push(q[0] - tt.radius[i], q[0] + tt.radius[i]); zs.push(q[2] - tt.radius[i], q[2] + tt.radius[i]); }));
    plan.chambers.forEach((c) => { xs.push(c.center[0] - c.radius, c.center[0] + c.radius); zs.push(c.center[2] - c.radius, c.center[2] + c.radius); });
    (plan.halls || []).forEach((h) => { const e = Math.max(...h.size) * 0.7; xs.push(h.center[0] - e, h.center[0] + e); zs.push(h.center[2] - e, h.center[2] + e); });
    (plan.ramps || []).forEach((r) => { const e = rampPoints(r).R + r.radius; xs.push(r.center[0] - e, r.center[0] + e); zs.push(r.center[2] - e, r.center[2] + e); });
    xs.push(plan.entrance.point[0]); zs.push(plan.entrance.point[2]);
    const w = Math.max(...xs) - Math.min(...xs) + 8, h = Math.max(...zs) - Math.min(...zs) + 8;
    setView({ cx: (Math.max(...xs) + Math.min(...xs)) / 2, cz: (Math.max(...zs) + Math.min(...zs)) / 2, s: Math.max(3, Math.min(60, Math.min(size.w / w, size.h / h))) });
  };
  const fitted = useRef(-1);   // (the plan is fitted on screen once it is loaded, and on each new plan opened)
  useEffect(() => { if (fitted.current !== fitKey && size.w > 100 && plan.tunnels.length) { fitted.current = fitKey; fit(); } }); // eslint-disable-line react-hooks/exhaustive-deps

  const toW = (px: number, py: number): [number, number] => [view.cx + (px - size.w / 2) / view.s, view.cz + (py - size.h / 2) / view.s];
  const toS = (x: number, z: number): [number, number] => [size.w / 2 + (x - view.cx) * view.s, size.h / 2 + (z - view.cz) * view.s];
  const local = (e: React.PointerEvent | React.WheelEvent | React.MouseEvent): [number, number] => {
    const b = svg.current!.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top];
  };
  const snap = (v: number) => Math.round(v * 2) / 2;   // half a metre

  // the floor being edited: things on it are drawn full and take clicks, the others are faint
  const on = (y: number) => Math.abs(y - level) <= band;
  const inHall = (h: Hall, x: number, z: number) => {
    const a = h.yaw * Math.PI / 180, dx = x - h.center[0], dz = z - h.center[2];
    const lx = dx * Math.cos(a) + dz * Math.sin(a), lz = -dx * Math.sin(a) + dz * Math.cos(a);
    return h.shape === 'round' ? Math.hypot(lx, lz) < h.size[0] / 2 : Math.abs(lx) < h.size[0] / 2 && Math.abs(lz) < h.size[1] / 2;
  };
  // the ends of the ramps on this floor: a tunnel starts from them or ends on them
  const rampEnd = (x: number, z: number, tol: number): Pt | null => {
    for (const r of plan.ramps || []) { const { pts } = rampPoints(r); for (const q of [pts[0], pts[pts.length - 1]]) if (on(q[1]) && dist2(q, x, z) < tol) return clone(q); }
    return null;
  };
  // what is under the pointer on this floor: a tunnel point, the entrance, a ramp, a shaft, a chamber, a hall
  const hit = (x: number, z: number): Sel => {
    const tol = Math.max(0.5, 9 / view.s);
    if (dist2(plan.entrance.point, x, z) < tol) return { k: 'en' };
    for (let ti = 0; ti < plan.tunnels.length; ti++) for (let i = 0; i < plan.tunnels[ti].points.length; i++)
      if (on(plan.tunnels[ti].points[i][1]) && dist2(plan.tunnels[ti].points[i], x, z) < tol) return { k: 'pt', t: ti, i };
    const sh = plan.shafts || [];
    for (let i = 0; i < sh.length; i++) if ((on(sh[i].top) || on(sh[i].bottom)) && Math.hypot(sh[i].x - x, sh[i].z - z) < Math.max(tol, sh[i].radius)) return { k: 'shaft', i };
    const rp = plan.ramps || [];
    for (let i = 0; i < rp.length; i++) if ((on(rp[i].center[1]) || on(rp[i].bottom)) && dist2(rp[i].center, x, z) < Math.max(tol, rampPoints(rp[i]).R * 0.6)) return { k: 'ramp', i };
    for (let i = 0; i < plan.chambers.length; i++) if (on(plan.chambers[i].center[1]) && dist2(plan.chambers[i].center, x, z) < Math.max(tol, plan.chambers[i].radius * 0.5)) return { k: 'ch', i };
    const hl = plan.halls || [];
    for (let i = 0; i < hl.length; i++) if (on(hl[i].center[1]) && inHall(hl[i], x, z)) return { k: 'hall', i };
    return null;
  };

  const down = (e: React.PointerEvent) => {
    const [px, py] = local(e); const [x, z] = toW(px, py);
    (e.target as Element).setPointerCapture?.(e.pointerId);
    if (e.button === 2 || e.button === 1) { drag.current = { kind: 'pan', sx: px, sy: py, v0: view }; return; }
    const h = hit(x, z);
    if (tool === 'select') {
      onPick(h);
      if (h) { onMark(); drag.current = { kind: 'move', sx: px, sy: py, v0: view, sel: h }; }
      else drag.current = { kind: 'pan', sx: px, sy: py, v0: view };
      return;
    }
    if (tool === 'entrance') {
      onMark();
      const p = clone(plan);
      // on a tunnel's end: snapped onto it, the floor height taken from it
      let q: Pt = [snap(x), 0, snap(z)];
      if (h && h.k === 'pt') q = clone(plan.tunnels[h.t].points[h.i]);
      p.entrance.point = q;
      onChange(p); onPick({ k: 'en' });
      drag.current = { kind: 'face', sx: px, sy: py, v0: view };
      return;
    }
    if (tool === 'chamber') {
      onMark();
      const p = clone(plan);
      p.chambers.push({ center: [snap(x), level, snap(z)], radius: 4, height: 4 });
      onChange(p); onPick({ k: 'ch', i: p.chambers.length - 1 });
      return;
    }
    if (tool === 'hall') {
      onMark();
      const p = clone(plan);
      p.halls = [...(p.halls || []), { center: [snap(x), level, snap(z)], size: [16, 10], height: 6, yaw: 0, shape: 'box', columns: 4, furnish: { ...FURNISH } }];
      onChange(p); onPick({ k: 'hall', i: p.halls.length - 1 });
      return;
    }
    if (tool === 'ramp') {
      onMark();
      const p = clone(plan);
      p.ramps = [...(p.ramps || []), { center: [snap(x), level, snap(z)], bottom: below, radius: newR, R: 0, angle: 0, dir: 1 }];
      onChange(p); onPick({ k: 'ramp', i: p.ramps.length - 1 });
      return;
    }
    if (tool === 'shaft') {
      onMark();
      const p = clone(plan);
      p.shafts = [...(p.shafts || []), { x: snap(x), z: snap(z), top: level, bottom: below, radius: 1.2 }];
      onChange(p); onPick({ k: 'shaft', i: p.shafts.length - 1 });
      return;
    }
    // tunnel
    onMark();
    const p = clone(plan);
    const re = rampEnd(x, z, Math.max(0.8, 10 / view.s));
    if (active == null || !p.tunnels[active]) {
      if (re) {                                                    // a new tunnel from a ramp's end
        p.tunnels.push({ points: [re], radius: [newR] });
        const ti = p.tunnels.length - 1;
        onChange(p); setActive(ti); onPick({ k: 'pt', t: ti, i: 0 });
        return;
      }
      if (h && h.k === 'pt') {
        const tt = p.tunnels[h.t];
        if (h.i === tt.points.length - 1) { setActive(h.t); onPick(h); return; }      // continue from its end
        if (h.i === 0) { tt.points.reverse(); tt.radius.reverse(); onChange(p); setActive(h.t); onPick({ k: 'pt', t: h.t, i: tt.points.length - 1 }); return; }
        p.tunnels.push({ points: [clone(tt.points[h.i])], radius: [tt.radius[h.i]] });   // a branch from a middle point
      } else {
        const y = level;
        p.tunnels.push({ points: [[snap(x), y, snap(z)]], radius: [newR] });
        if (!plan.tunnels.length) p.entrance.point = [snap(x), y, snap(z)];          // the first point is the mouth
      }
      const ti = p.tunnels.length - 1;
      onChange(p); setActive(ti); onPick({ k: 'pt', t: ti, i: 0 });
      return;
    }
    const tt = p.tunnels[active];
    if (re) {                                                      // ended on a ramp's end
      tt.points.push(re); tt.radius.push(newR);
      onChange(p); setActive(null); onPick({ k: 'pt', t: active, i: tt.points.length - 1 });
      return;
    }
    if (h && h.k === 'pt' && !(h.t === active && h.i === tt.points.length - 1)) {       // joined onto another point: ends it
      tt.points.push(clone(plan.tunnels[h.t].points[h.i])); tt.radius.push(plan.tunnels[h.t].radius[h.i]);
      onChange(p); setActive(null); onPick({ k: 'pt', t: active, i: tt.points.length - 1 });
      return;
    }
    tt.points.push([snap(x), level, snap(z)]); tt.radius.push(newR);
    onChange(p); onPick({ k: 'pt', t: active, i: tt.points.length - 1 });
  };
  const move = (e: React.PointerEvent) => {
    const [px, py] = local(e);
    setHover(toW(px, py));
    const d = drag.current; if (!d) return;
    if (d.kind === 'pan') { setView({ ...d.v0, cx: d.v0.cx - (px - d.sx) / view.s, cz: d.v0.cz - (py - d.sy) / view.s }); return; }
    const [x, z] = toW(px, py);
    const p = clone(plan);
    if (d.kind === 'face') {
      const dx = x - p.entrance.point[0], dz = z - p.entrance.point[2];
      if (Math.hypot(dx, dz) < 1) return;
      p.entrance.facing = Math.round(Math.atan2(dx, dz) * 180 / Math.PI / 5) * 5;
      onChange(p); return;
    }
    const s = d.sel!; const nx = snap(x), nz = snap(z);
    if (s.k === 'pt') {
      const old = plan.tunnels[s.t].points[s.i];
      // a point shared by tunnels (a junction) and the entrance on it move together
      p.tunnels.forEach((tt) => tt.points.forEach((q) => { if (dist2(q, old[0], old[2]) < 0.01 && Math.abs(q[1] - old[1]) < 0.01) { q[0] = nx; q[2] = nz; } }));
      if (dist2(p.entrance.point, old[0], old[2]) < 0.01) { p.entrance.point[0] = nx; p.entrance.point[2] = nz; }
    } else if (s.k === 'ch') { p.chambers[s.i].center[0] = nx; p.chambers[s.i].center[2] = nz; }
    else if (s.k === 'hall') { p.halls![s.i].center[0] = nx; p.halls![s.i].center[2] = nz; }
    else if (s.k === 'ramp') { p.ramps![s.i].center[0] = nx; p.ramps![s.i].center[2] = nz; }
    else if (s.k === 'shaft') { p.shafts![s.i].x = nx; p.shafts![s.i].z = nz; }
    else { p.entrance.point[0] = nx; p.entrance.point[2] = nz; }
    onChange(p);
  };
  const up = () => { drag.current = null; };
  const wheel = (e: React.WheelEvent) => {
    const [px, py] = local(e); const [x, z] = toW(px, py);
    const s = Math.max(2, Math.min(80, view.s * (e.deltaY < 0 ? 1.15 : 1 / 1.15)));
    setView({ s, cx: x - (px - size.w / 2) / s, cz: z - (py - size.h / 2) / s });
  };

  // floor heights shown by colour: high = sand, low = deep blue
  const ys = plan.tunnels.flatMap((tt) => tt.points.map((q) => q[1])).concat(plan.chambers.map((c) => c.center[1]), [plan.entrance.point[1]],
    (plan.halls || []).map((h) => h.center[1]), (plan.ramps || []).map((r) => r.bottom));
  const ylo = Math.min(...ys), yhi = Math.max(...ys);
  const col = (y: number) => { const k = yhi - ylo > 0.1 ? (y - ylo) / (yhi - ylo) : 1; return `hsl(${210 - 170 * k} 45% ${38 + 18 * k}%)`; };
  const grid = useMemo(() => {
    const out: JSX.Element[] = [];
    const step = view.s > 9 ? 1 : 5;
    const [x0, z0] = toW(0, 0), [x1, z1] = toW(size.w, size.h);
    for (let x = Math.floor(x0 / step) * step; x <= x1; x += step) { const [sx] = toS(x, 0); out.push(<line key={'x' + x} x1={sx} y1={0} x2={sx} y2={size.h} className={x % 5 === 0 ? 'cv-grid5' : 'cv-grid'} />); }
    for (let z = Math.floor(z0 / step) * step; z <= z1; z += step) { const [, sy] = toS(0, z); out.push(<line key={'z' + z} x1={0} y1={sy} x2={size.w} y2={sy} className={z % 5 === 0 ? 'cv-grid5' : 'cv-grid'} />); }
    return out;
  }, [view, size]); // eslint-disable-line react-hooks/exhaustive-deps
  const [fx, fz] = mouthDir(plan);
  const [ex, ez] = toS(plan.entrance.point[0], plan.entrance.point[2]);
  const isSel = (s: Sel) => JSON.stringify(s) === JSON.stringify(sel);
  const hint = 'web.cave_hint_' + tool;
  const off = (y: number) => (on(y) ? '' : ' cv-off');

  return (
    <div className="cv-plan">
      <svg ref={svg} className={'cv-svg tool-' + tool} onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerLeave={() => setHover(null)}
        onWheel={wheel} onContextMenu={(e) => e.preventDefault()} onDoubleClick={() => setActive(null)}>
        {grid}
        {(plan.halls || []).map((h, i) => { const [sx, sy] = toS(h.center[0], h.center[2]); const w = h.size[0] * view.s, d = h.size[1] * view.s; return (
          <g key={'h' + i} className={'cv-hall' + (isSel({ k: 'hall', i }) ? ' sel' : '') + off(h.center[1])} transform={`translate(${sx} ${sy}) rotate(${h.yaw})`}>
            {h.shape === 'round' ? <circle r={w / 2} style={{ fill: col(h.center[1]) }} /> : <rect x={-w / 2} y={-d / 2} width={w} height={d} rx={4} style={{ fill: col(h.center[1]) }} />}
            <text y={4} textAnchor="middle" transform={`rotate(${-h.yaw})`}>▦ {r1(h.center[1])}</text>
          </g>); })}
        {plan.chambers.map((c, i) => { const [sx, sy] = toS(c.center[0], c.center[2]); return (
          <g key={'c' + i} className={'cv-ch' + (isSel({ k: 'ch', i }) ? ' sel' : '') + off(c.center[1])}>
            <circle cx={sx} cy={sy} r={c.radius * view.s} style={{ fill: col(c.center[1]) }} />
            <text x={sx} y={sy + 4} textAnchor="middle">{r1(c.center[1])}</text>
          </g>); })}
        {plan.tunnels.map((tt, ti) => (
          <g key={'t' + ti} className={'cv-tun' + (active === ti ? ' active' : '') + (tt.points.some((q) => on(q[1])) ? '' : ' cv-off')}>
            {tt.points.slice(1).map((q, i) => { const a = tt.points[i], [x1, y1] = toS(a[0], a[2]), [x2, y2] = toS(q[0], q[2]);
              return <line key={i} x1={x1} y1={y1} x2={x2} y2={y2} strokeWidth={(tt.radius[i] + tt.radius[i + 1]) * view.s} style={{ stroke: col((a[1] + q[1]) / 2) }} className="cv-body" />; })}
            {tt.points.map((q, i) => { const [sx, sy] = toS(q[0], q[2]); return <circle key={'b' + i} cx={sx} cy={sy} r={tt.radius[i] * view.s} className="cv-body-dot" style={{ fill: col(q[1]) }} />; })}
            <polyline points={tt.points.map((q) => toS(q[0], q[2]).join(',')).join(' ')} className="cv-axis" />
            {tt.points.map((q, i) => { const [sx, sy] = toS(q[0], q[2]); const s = isSel({ k: 'pt', t: ti, i });
              return <g key={'p' + i} className={'cv-pt' + (s ? ' sel' : '')}><circle cx={sx} cy={sy} r={s ? 6 : 4.5} />
                {view.s > 6 && <text x={sx + 8} y={sy - 6}>{r1(q[1])}</text>}</g>; })}
          </g>))}
        {(plan.ramps || []).map((r, i) => { const { pts, R } = rampPoints(r); const [cx, cy] = toS(r.center[0], r.center[2]);
          const top = toS(pts[0][0], pts[0][2]), bot = toS(pts[pts.length - 1][0], pts[pts.length - 1][2]); return (
          <g key={'r' + i} className={'cv-ramp' + (isSel({ k: 'ramp', i }) ? ' sel' : '') + (on(r.center[1]) || on(r.bottom) ? '' : ' cv-off')}>
            <circle cx={cx} cy={cy} r={(R + r.radius) * view.s} className="cv-ramp-disc" />
            <polyline points={pts.map((q) => toS(q[0], q[2]).join(',')).join(' ')} className="cv-ramp-path" style={{ strokeWidth: Math.max(2, r.radius * 2 * view.s * 0.5) }} />
            <circle cx={top[0]} cy={top[1]} r={6} className="cv-ramp-end" /><text x={top[0] + 8} y={top[1] - 6}>▲ {r1(r.center[1])}</text>
            <circle cx={bot[0]} cy={bot[1]} r={6} className="cv-ramp-end" /><text x={bot[0] + 8} y={bot[1] + 14}>▼ {r1(r.bottom)}</text>
          </g>); })}
        {(plan.shafts || []).map((h, i) => { const [cx, cy] = toS(h.x, h.z); const rr = h.radius * view.s; return (
          <g key={'s' + i} className={'cv-shaft' + (isSel({ k: 'shaft', i }) ? ' sel' : '') + (on(h.top) || on(h.bottom) ? '' : ' cv-off')}>
            <circle cx={cx} cy={cy} r={rr} /><line x1={cx - rr} y1={cy - rr} x2={cx + rr} y2={cy + rr} /><line x1={cx - rr} y1={cy + rr} x2={cx + rr} y2={cy - rr} />
            <text x={cx + rr + 4} y={cy + 4}>{r1(h.top)} → {r1(h.bottom)}</text>
          </g>); })}
        {(plan.tunnels.length > 0) && <g className={'cv-en' + (isSel({ k: 'en' }) ? ' sel' : '')}>
          <line x1={ex} y1={ez} x2={ex + fx * 34} y2={ez + fz * 34} markerEnd="url(#cv-arrow)" />
          <circle cx={ex} cy={ez} r={8} />
          <text x={ex + fx * 34 + 6} y={ez + fz * 34 + 4}>{plan.entrance.slope < 20 ? '↓' : '⛰'} {plan.entrance.slope}°</text>
        </g>}
        <defs><marker id="cv-arrow" viewBox="0 0 10 10" refX="6" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" className="cv-arrowhead" /></marker></defs>
      </svg>
      <div className="cv-hud">
        <span>{t(hint)}</span>
        {hover && <span className="cv-xy">x {r1(hover[0])} · z {r1(hover[1])}</span>}
        <Tooltip label="⌖"><ActionIcon size="sm" variant="default" onClick={fit}><IconFocusCentered size={14} /></ActionIcon></Tooltip>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ the screen
export default function CaveScreen() {
  const t = useT();
  const finished = useStore(live, (s) => s.finished);
  const [o, setO] = useState<Opts | null>(null);
  const [plan, setPlanRaw] = useLocalStorage<Plan>({ key: 'sf3d.cave.plan', defaultValue: EMPTY });
  const [sel, setSel] = useState<Sel>(null);
  const [tool, setTool] = useState<Tool>('tunnel');
  const [active, setActive] = useState<number | null>(null);
  const [newR, setNewR] = useState(1.7);
  const [view, setView] = useState<'plan' | '3d'>('plan');
  const [shown, setShown] = useState<Built | null>(null);   // the built cave on the stage
  const [busy, setBusy] = useState(false);
  const [fitKey, setFitKey] = useState(0);
  const [, redraw] = useState(0);
  const hist = useRef(new Snapshots<Plan>()).current;
  const [rand, setRand] = useLocalStorage<Rand | null>({ key: 'sf3d.cave.random', defaultValue: null });
  const [city, setCity] = useLocalStorage<City | null>({ key: 'sf3d.cave.city', defaultValue: null });
  const [lvIdx, setLvIdx] = useState(0);

  useEffect(() => { get<Opts>('/api/caves/options').then((x) => { setO(x); setShown((s) => s ? x.caves.find((c) => c.name === s.name) || s : x.caves[0] || null); }); }, [finished]);
  useEffect(() => onTaskFinished((tk) => {
    if (tk.kind !== 'env' || tk.meta?.job !== 'cave') return;
    setBusy(false);
    if (tk.status === 'error') notifications.show({ color: 'rust', title: tk.title, message: tk.error || '' });
    if (tk.status === 'done') {
      notifications.show({ color: 'patina', message: tk.title });
      get<Opts>('/api/caves/options').then((x) => { setO(x); const c = x.caves.find((y) => y.name === tk.meta?.name); if (c) { setShown(c); setView('3d'); } });
    }
  }), []);
  const running = useStore(live, (s) => Object.values(s.tasks).some((x) => x.kind === 'env' && x.meta?.job === 'cave' && (x.status === 'running' || x.status === 'queued')));

  const setPlan = (p: Plan) => setPlanRaw(p);
  const mark = () => { hist.mark(clone(plan)); redraw((x) => x + 1); };
  const histStep = (back: boolean) => { const x = hist.step(back, clone(plan)); if (x) { setPlanRaw(x); setSel(null); setActive(null); } redraw((y) => y + 1); };
  useUndoKeys((redo) => histStep(!redo));
  const change = (f: (p: Plan) => void, step = true) => { if (step) mark(); const p = clone(plan); f(p); setPlan(p); };

  const remove = () => {
    if (!sel) return;
    change((p) => {
      if (sel.k === 'ch') p.chambers.splice(sel.i, 1);
      else if (sel.k === 'hall') p.halls!.splice(sel.i, 1);
      else if (sel.k === 'ramp') p.ramps!.splice(sel.i, 1);
      else if (sel.k === 'shaft') p.shafts!.splice(sel.i, 1);
      else if (sel.k === 'pt') {
        const tt = p.tunnels[sel.t]; tt.points.splice(sel.i, 1); tt.radius.splice(sel.i, 1);
        if (tt.points.length < 2) p.tunnels.splice(sel.t, 1);
      }
    });
    setSel(null); setActive(null);
  };
  useEffect(() => {
    const kd = (e: KeyboardEvent) => {
      if (isTyping(e.target) || view !== 'plan') return;
      if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); remove(); }
      if (e.key === 'Enter' || e.key === 'Escape') setActive(null);
    };
    window.addEventListener('keydown', kd); return () => window.removeEventListener('keydown', kd);
  });

  const load = (p: Plan) => { mark(); setPlan({ ...EMPTY, ...clone(p), dress: { ...DRESS, ...(p.dress || {}) } }); setSel(null); setActive(null); setView('plan'); setFitKey((k) => k + 1); setLvIdx(0); };
  const rollCity = async (c: City) => {
    setCity(c);
    try {
      const x = await post<{ plan: Plan }>('/api/caves/random_city', c);
      load({ ...x.plan, ground: plan.ground, dress: plan.dress, material: plan.material, roughness: plan.roughness, masonry: plan.masonry, wood: plan.wood });
    } catch (e) { notifications.show({ color: 'rust', message: String(e) }); }
  };
  // a plan made by chance from a few settings: into the editor (one undo step), to adjust or build as it is
  const roll = async (r: Rand) => {
    setRand(r);
    try {
      const x = await post<{ plan: Plan }>('/api/caves/random', r);
      load({ ...x.plan, ground: plan.ground, dress: plan.dress, material: plan.material, roughness: plan.roughness, scatter: plan.scatter, skirt: plan.skirt });
    } catch (e) { notifications.show({ color: 'rust', message: String(e) }); }
  };
  const build = async () => {
    setBusy(true);
    try { await post('/api/caves/build', { plan }); } catch (e) { setBusy(false); notifications.show({ color: 'rust', message: String(e) }); }
  };
  if (!o) return null;
  const st = stats(plan);
  const pics = shown ? [...(shown.preview ? [shown.preview] : []), ...(shown.preview_side ? [shown.preview_side] : []), ...shown.shots] : [];
  const levels = levelsOf(plan);
  const li = Math.min(lvIdx, levels.length - 1);
  const level = levels[li].y;
  const below = li + 1 < levels.length ? levels[li + 1].y : level - 10;
  const gaps = levels.slice(1).map((x, i) => levels[i].y - x.y);
  const band = levels.length > 1 ? Math.max(1.5, Math.min(...gaps) / 2 - 0.01) : 1e9;
  const setLevels = (lv: Level[]) => setPlan({ ...plan, levels: [...lv].sort((a, b) => b.y - a.y) });
  const selHall = sel?.k === 'hall' ? (plan.halls || [])[sel.i] : null;
  const selRamp = sel?.k === 'ramp' ? (plan.ramps || [])[sel.i] : null;
  const selShaft = sel?.k === 'shaft' ? (plan.shafts || [])[sel.i] : null;
  const C: City = { ...o.city, ...(city || {}) };
  const cnum = (k: keyof City, label: string, min: number, max: number, step: number, fmt = (v: number) => String(v)) => (<>
    <Text size="xs">{label}: {fmt(C[k] as number)}</Text>
    <Slider min={min} max={max} step={step} value={C[k] as number} label={fmt} onChange={(v) => setCity({ ...C, [k]: v })} />
  </>);
  const lvOpts = levels.map((x) => ({ value: String(x.y), label: t('web.cave_level_name', x.name || '', r1(x.y)) }));
  const selPt = sel?.k === 'pt' ? plan.tunnels[sel.t]?.points[sel.i] : null;
  const selCh = sel?.k === 'ch' ? plan.chambers[sel.i] : null;
  const mats = o.materials.map((m) => ({ value: m, label: o.rocky.includes(m) ? '⛰ ' + m : m }));
  const R: Rand = { ...o.random, ...(rand || {}) };
  const D = { ...DRESS, ...(plan.dress || {}) };
  const num = (k: keyof Rand, label: string, min: number, max: number, step: number, fmt = (v: number) => String(v)) => (<>
    <Text size="xs">{label}: {fmt(R[k] as number)}</Text>
    <Slider min={min} max={max} step={step} value={R[k] as number} label={fmt} onChange={(v) => setRand({ ...R, [k]: v })} />
  </>);

  return (
    <div className="work two">
      <div className="stage cv-stage">
        <SegmentedControl className="cv-viewswitch" size="xs" value={view} onChange={(v) => setView(v as 'plan' | '3d')}
          data={[{ value: 'plan', label: t('web.cave_view_plan') }, { value: '3d', label: t('web.cave_view_3d') + (shown ? ' · ' + shown.name : '') }]} />
        {view === 'plan'
          ? <PlanView plan={plan} sel={sel} tool={tool} active={active} newR={newR} fitKey={fitKey} level={level} below={below} band={band} onPick={setSel} onMark={mark}
              onChange={setPlan} setActive={setActive} />
          : <Viewer3D url={shown?.glb ? fileUrl(shown.glb, shown.when) : null} empty={plain(t('web.about_caves'))} person />}
        {view === '3d' && pics.length > 0 && <Group className="stage-strip one-row" gap={6} wrap="nowrap">{pics.map((x) => <div key={x} className="thumb">
          <ZoomImage src={x} group={pics} h={90} w="auto" fit="contain" /></div>)}</Group>}
      </div>
      <ScrollArea className="panel"><Stack gap="sm" p="sm">
        <Group justify="space-between" wrap="nowrap">
          <div className="panel-title">{t('web.step_caves')}</div>
          <UndoButtons can={[hist.undo.length > 0, hist.redo.length > 0]} onStep={histStep} />
        </Group>
        <Group gap={6}>
          <Button size="compact-xs" variant="default" onClick={() => load(o.samples.slope)}>{t('web.cave_sample_slope')}</Button>
          <Button size="compact-xs" variant="default" onClick={() => load(o.samples.sinkhole)}>{t('web.cave_sample_sink')}</Button>
          <Button size="compact-xs" variant="subtle" onClick={() => load({ ...EMPTY, name: plan.name })}>{t('web.cave_clear')}</Button>
        </Group>
        <details className="cv-rand" open={!!rand}>
          <summary>{t('web.cave_rand')}</summary>
          <Stack gap={6} mt={6}>
            <SegmentedControl fullWidth size="xs" value={R.kind} onChange={(v) => setRand({ ...R, kind: v, depth: v === 'sinkhole' ? Math.max(R.depth, 6) : Math.min(R.depth, 3) })}
              data={[{ value: 'slope', label: t('web.cave_kind_slope') }, { value: 'sinkhole', label: t('web.cave_kind_sinkhole') }]} />
            {num('length', t('web.cave_rand_length'), 10, 160, 5)}
            {num('chambers', t('web.cave_rand_chambers'), 0, 8, 1)}
            {num('branches', t('web.cave_rand_branches'), 0, 6, 1)}
            {num('twist', t('web.cave_rand_twist'), 0, 1, 0.05, (v) => v.toFixed(2))}
            {num('depth', t('web.cave_rand_depth'), 0, 30, 0.5)}
            {num('width', t('web.cave_rand_width'), 1, 3, 0.1, (v) => v.toFixed(1))}
            {num('chamber_size', t('web.cave_rand_chsize'), 2.5, 12, 0.5)}
            <NumberInput size="xs" label={t('web.cave_seed')} value={R.seed} min={0} onChange={(v) => setRand({ ...R, seed: Number(v) || 0 })} />
            <Group gap={6} grow>
              <Button size="xs" onClick={() => roll(R)}>{t('web.cave_rand_make')}</Button>
              <Button size="xs" variant="default" onClick={() => roll({ ...R, seed: R.seed + 1 })}>{t('web.cave_rand_next')}</Button>
            </Group>
            <Text size="xs" c="dimmed">{t('web.cave_rand_note')}</Text>
          </Stack>
        </details>
        <details className="cv-rand" open={!!city}>
          <summary>{t('web.cave_city')}</summary>
          <Stack gap={6} mt={6}>
            <SegmentedControl fullWidth size="xs" value={C.kind} onChange={(v) => setCity({ ...C, kind: v })}
              data={[{ value: 'slope', label: t('web.cave_kind_slope') }, { value: 'sinkhole', label: t('web.cave_kind_sinkhole') }]} />
            {cnum('levels', t('web.cave_city_levels'), 1, 6, 1)}
            {cnum('spacing', t('web.cave_city_spacing'), 7, 20, 0.5)}
            {cnum('halls', t('web.cave_city_halls'), 1, 8, 1)}
            {cnum('hall_size', t('web.cave_city_hsize'), 6, 40, 1)}
            {cnum('street', t('web.cave_city_street'), 1.2, 3, 0.1, (v) => v.toFixed(1))}
            {cnum('columns', t('web.cave_city_cols'), 0, 8, 0.5)}
            {cnum('twist', t('web.cave_rand_twist'), 0, 1, 0.05, (v) => v.toFixed(2))}
            <Switch size="xs" label={t('web.cave_city_furnish')} checked={C.furnish !== false} onChange={(e) => setCity({ ...C, furnish: e.currentTarget.checked })} />
            <NumberInput size="xs" label={t('web.cave_seed')} value={C.seed} min={0} onChange={(v) => setCity({ ...C, seed: Number(v) || 0 })} />
            <Group gap={6} grow>
              <Button size="xs" onClick={() => rollCity(C)}>{t('web.cave_rand_make')}</Button>
              <Button size="xs" variant="default" onClick={() => rollCity({ ...C, seed: C.seed + 1 })}>{t('web.cave_rand_next')}</Button>
            </Group>
            <Text size="xs" c="dimmed">{t('web.cave_city_note')}</Text>
          </Stack>
        </details>
        <TextInput label={t('web.cave_name')} value={plan.name} onChange={(e) => setPlan({ ...plan, name: e.currentTarget.value.replace(/[^\w-]/g, '_') })} />
        <div className="cv-levels">
          <Text size="xs" fw={600}>{t('web.cave_levels')}</Text>
          <Group gap={4}>
            {levels.map((x, i) => <Button key={i} size="compact-xs" variant={i === li ? 'filled' : 'default'} onClick={() => { setLvIdx(i); setActive(null); }}>{x.name || i} · {r1(x.y)}</Button>)}
            <Tooltip label={t('web.cave_level_add')}><Button size="compact-xs" variant="subtle"
              onClick={() => { const y = levels[levels.length - 1].y - 10; setLevels([...levels, { name: String(levels.length), y }]); setLvIdx(levels.length); }}>＋</Button></Tooltip>
          </Group>
          <Group gap={6} wrap="nowrap" align="flex-end">
            <NumberInput size="xs" style={{ flex: 1 }} label={t('web.cave_level_y')} value={level} step={0.5} decimalScale={2}
              onChange={(v) => { const ny = Number(v); if (Number.isNaN(ny)) return; const lv = clone(levels); lv[li].y = ny; setPlan({ ...plan, levels: lv }); }} />
            {levels.length > 1 && <Tooltip label={t('web.cave_level_del')}><ActionIcon size="md" variant="subtle" color="rust"
              onClick={() => { setLevels(levels.filter((_, i) => i !== li)); setLvIdx(0); }}><IconTrash size={14} /></ActionIcon></Tooltip>}
          </Group>
        </div>
        <SegmentedControl fullWidth size="xs" value={tool} onChange={(v) => { setTool(v as Tool); setActive(null); setView('plan'); }} className="cv-tools"
          data={TOOLS.slice(0, 4).map((k) => ({ value: k, label: t('web.cave_tool_' + k) }))} />
        <SegmentedControl fullWidth size="xs" value={TOOLS.slice(4).includes(tool) ? tool : ''} onChange={(v) => { setTool(v as Tool); setActive(null); setView('plan'); }}
          data={TOOLS.slice(4).map((k) => ({ value: k, label: t('web.cave_tool_' + k) }))} />
        {(tool === 'tunnel' || tool === 'ramp') && <>
          <Text size="xs">{t('web.cave_new_radius')}: {newR.toFixed(1)}</Text>
          <Slider min={0.9} max={3.5} step={0.1} value={newR} onChange={setNewR} label={(v) => v.toFixed(1)} />
          {active != null && <Button size="compact-xs" variant="default" onClick={() => setActive(null)}>{t('web.cave_finish')}</Button>}
        </>}

        {/* the selected thing's sizes */}
        <div className="cv-selbox">
          {selPt && sel?.k === 'pt' && <Stack gap={6}>
            <Group justify="space-between"><Text size="sm" fw={600}>{t('web.cave_point', sel.i + 1, sel.t + 1)}</Text>
              <ActionIcon size="sm" variant="subtle" color="rust" onClick={remove}><IconTrash size={14} /></ActionIcon></Group>
            <Text size="xs">{t('web.cave_radius')}: {plan.tunnels[sel.t].radius[sel.i].toFixed(1)}</Text>
            <Slider min={0.9} max={3.5} step={0.1} value={plan.tunnels[sel.t].radius[sel.i]} label={(v) => v.toFixed(1)}
              onChangeEnd={() => undefined} onChange={(v) => change((p) => { p.tunnels[sel.t].radius[sel.i] = v; }, false)}
              onPointerDown={mark} />
            <Tooltip label={t('web.cave_floor_y_tip')} multiline w={260}>
              <NumberInput label={t('web.cave_floor_y')} value={selPt[1]} step={0.5} decimalScale={2}
                onChange={(v) => change((p) => {
                  const old = plan.tunnels[sel.t].points[sel.i];
                  p.tunnels.forEach((tt) => tt.points.forEach((q) => { if (dist2(q, old[0], old[2]) < 0.01 && Math.abs(q[1] - old[1]) < 0.01) q[1] = Number(v) || 0; }));
                  if (dist2(p.entrance.point, old[0], old[2]) < 0.01) p.entrance.point[1] = Number(v) || 0;
                })} />
            </Tooltip>
          </Stack>}
          {selCh && sel?.k === 'ch' && <Stack gap={6}>
            <Group justify="space-between"><Text size="sm" fw={600}>{t('web.cave_chamber', sel.i + 1)}</Text>
              <ActionIcon size="sm" variant="subtle" color="rust" onClick={remove}><IconTrash size={14} /></ActionIcon></Group>
            <Text size="xs">{t('web.cave_chamber_r')}: {selCh.radius.toFixed(1)}</Text>
            <Slider min={1.5} max={12} step={0.5} value={selCh.radius} onPointerDown={mark} onChange={(v) => change((p) => { p.chambers[sel.i].radius = v; }, false)} />
            <Text size="xs">{t('web.cave_chamber_h')}: {selCh.height.toFixed(1)}</Text>
            <Slider min={2.2} max={12} step={0.2} value={selCh.height} onPointerDown={mark} onChange={(v) => change((p) => { p.chambers[sel.i].height = v; }, false)} />
            <NumberInput label={t('web.cave_floor_y')} value={selCh.center[1]} step={0.5} decimalScale={2} onChange={(v) => change((p) => { p.chambers[sel.i].center[1] = Number(v) || 0; })} />
          </Stack>}
          {(sel?.k === 'en' || tool === 'entrance') && <Stack gap={6}>
            <Text size="sm" fw={600}>{t('web.cave_entrance')} · {plan.entrance.slope < 20 ? t('web.cave_kind_sinkhole') : t('web.cave_kind_slope')}</Text>
            <Tooltip label={t('web.cave_slope_tip')} multiline w={260}><Text size="xs">{t('web.cave_slope')}: {plan.entrance.slope}</Text></Tooltip>
            <Slider min={0} max={80} step={5} value={plan.entrance.slope} onPointerDown={mark} onChange={(v) => change((p) => { p.entrance.slope = v; }, false)}
              marks={[{ value: 0, label: '0' }, { value: 45, label: '45' }, { value: 80, label: '80' }]} mb="md" />
            <Switch size="xs" label={t('web.cave_facing_auto')} checked={plan.entrance.facing == null}
              onChange={(e) => change((p) => { p.entrance.facing = e.currentTarget.checked ? null : Math.round(Math.atan2(...mouthDir(plan)) * 180 / Math.PI); })} />
            {plan.entrance.facing != null && <NumberInput size="xs" label={t('web.cave_facing')} value={plan.entrance.facing} step={5}
              onChange={(v) => change((p) => { p.entrance.facing = Number(v) || 0; })} />}
          </Stack>}
          {selHall && sel?.k === 'hall' && <Stack gap={6}>
            <Group justify="space-between"><Text size="sm" fw={600}>{t('web.cave_hall', sel.i + 1)}</Text>
              <ActionIcon size="sm" variant="subtle" color="rust" onClick={remove}><IconTrash size={14} /></ActionIcon></Group>
            <SegmentedControl size="xs" value={selHall.shape} onChange={(v) => change((p) => { p.halls![sel.i].shape = v as 'box' | 'round'; })}
              data={[{ value: 'box', label: t('web.cave_hall_box') }, { value: 'round', label: t('web.cave_hall_round') }]} />
            <Group grow>
              <NumberInput size="xs" label={t(selHall.shape === 'round' ? 'web.cave_hall_diam' : 'web.cave_hall_w')} value={selHall.size[0]} min={3} step={0.5} onChange={(v) => change((p) => { p.halls![sel.i].size[0] = Number(v) || 3; })} />
              {selHall.shape !== 'round' && <NumberInput size="xs" label={t('web.cave_hall_d')} value={selHall.size[1]} min={3} step={0.5} onChange={(v) => change((p) => { p.halls![sel.i].size[1] = Number(v) || 3; })} />}
            </Group>
            <Group grow>
              <NumberInput size="xs" label={t('web.cave_hall_h')} value={selHall.height} min={2.6} step={0.5} onChange={(v) => change((p) => { p.halls![sel.i].height = Number(v) || 2.6; })} />
              <NumberInput size="xs" label={t('web.cave_hall_yaw')} value={selHall.yaw} step={15} onChange={(v) => change((p) => { p.halls![sel.i].yaw = Number(v) || 0; })} />
            </Group>
            <Group grow>
              <NumberInput size="xs" label={t('web.cave_hall_cols')} value={selHall.columns} min={0} step={0.5} onChange={(v) => change((p) => { p.halls![sel.i].columns = Number(v) || 0; })} />
              <Select size="xs" label={t('web.cave_floor_y')} value={String(selHall.center[1])} data={lvOpts.some((x) => x.value === String(selHall.center[1])) ? lvOpts : [...lvOpts, { value: String(selHall.center[1]), label: String(selHall.center[1]) }]}
                onChange={(v) => v && change((p) => { p.halls![sel.i].center[1] = Number(v); })} />
            </Group>
            {(() => { const F = { ...FURNISH, ...(selHall.furnish || { portals: false, fronts: 0 }) };
              const setF = (f: Partial<Furnish>) => change((p) => { p.halls![sel.i].furnish = { ...F, ...f }; });
              return <Stack gap={4} className="cv-furnish">
                <Text size="xs" fw={600}>{t('web.cave_furnish')}</Text>
                <Switch size="xs" label={t('web.cave_furn_portals')} checked={F.portals} onChange={(e) => setF({ portals: e.currentTarget.checked })} />
                <Text size="xs">{t('web.cave_furn_fronts')}: {F.fronts.toFixed(1)}</Text>
                <Slider min={0} max={2} step={0.1} value={F.fronts} onChange={(v) => setF({ fronts: v })} />
                <NumberInput size="xs" label={t('web.cave_furn_houses')} value={F.houses} min={0} max={6} onChange={(v) => setF({ houses: Number(v) || 0 })} />
                <Tooltip label={t('web.cave_furn_gallery_tip')} multiline w={260}>
                  <Switch size="xs" label={t('web.cave_furn_gallery')} checked={F.gallery} disabled={selHall.shape === 'round' || selHall.height < 7}
                    onChange={(e) => setF({ gallery: e.currentTarget.checked })} /></Tooltip>
                <Tooltip label={t('web.cave_furn_chasm_tip')} multiline w={260}>
                  <Switch size="xs" label={t('web.cave_furn_chasm')} checked={F.chasm} onChange={(e) => setF({ chasm: e.currentTarget.checked })} /></Tooltip>
                {F.chasm && <NumberInput size="xs" label={t('web.cave_furn_chasm_depth')} value={F.chasm_depth} min={2} max={20} step={0.5} onChange={(v) => setF({ chasm_depth: Number(v) || 4 })} />}
              </Stack>; })()}
          </Stack>}
          {selRamp && sel?.k === 'ramp' && <Stack gap={6}>
            <Group justify="space-between"><Text size="sm" fw={600}>{t('web.cave_ramp', sel.i + 1)}</Text>
              <ActionIcon size="sm" variant="subtle" color="rust" onClick={remove}><IconTrash size={14} /></ActionIcon></Group>
            <Group grow>
              <Select size="xs" label={t('web.cave_ramp_top')} value={String(selRamp.center[1])} data={lvOpts.some((x) => x.value === String(selRamp.center[1])) ? lvOpts : [...lvOpts, { value: String(selRamp.center[1]), label: String(selRamp.center[1]) }]}
                onChange={(v) => v && change((p) => { p.ramps![sel.i].center[1] = Number(v); })} />
              <Select size="xs" label={t('web.cave_ramp_bottom')} value={String(selRamp.bottom)} data={lvOpts.some((x) => x.value === String(selRamp.bottom)) ? lvOpts : [...lvOpts, { value: String(selRamp.bottom), label: String(selRamp.bottom) }]}
                onChange={(v) => v && change((p) => { p.ramps![sel.i].bottom = Number(v); })} />
            </Group>
            <Group grow>
              <NumberInput size="xs" label={t('web.cave_radius')} value={selRamp.radius} min={1} max={3} step={0.1} onChange={(v) => change((p) => { p.ramps![sel.i].radius = Number(v) || 1.6; })} />
              <Tooltip label={t('web.cave_ramp_R_tip')} multiline w={240}><NumberInput size="xs" label={t('web.cave_ramp_R')} value={selRamp.R} min={0} step={0.5} onChange={(v) => change((p) => { p.ramps![sel.i].R = Number(v) || 0; })} /></Tooltip>
            </Group>
            <Group grow>
              <NumberInput size="xs" label={t('web.cave_ramp_angle')} value={selRamp.angle} step={15} onChange={(v) => change((p) => { p.ramps![sel.i].angle = Number(v) || 0; })} />
              <Select size="xs" label={t('web.cave_ramp_dir')} value={String(selRamp.dir)} data={[{ value: '1', label: '↻' }, { value: '-1', label: '↺' }]}
                onChange={(v) => v && change((p) => { p.ramps![sel.i].dir = Number(v); })} />
            </Group>
            <Text size="xs" c="dimmed">{t('web.cave_ramp_note')}</Text>
          </Stack>}
          {selShaft && sel?.k === 'shaft' && <Stack gap={6}>
            <Group justify="space-between"><Text size="sm" fw={600}>{t('web.cave_shaft', sel.i + 1)}</Text>
              <ActionIcon size="sm" variant="subtle" color="rust" onClick={remove}><IconTrash size={14} /></ActionIcon></Group>
            <Group grow>
              <Select size="xs" label={t('web.cave_ramp_top')} value={String(selShaft.top)} data={lvOpts.some((x) => x.value === String(selShaft.top)) ? lvOpts : [...lvOpts, { value: String(selShaft.top), label: String(selShaft.top) }]}
                onChange={(v) => v && change((p) => { p.shafts![sel.i].top = Number(v); })} />
              <Select size="xs" label={t('web.cave_ramp_bottom')} value={String(selShaft.bottom)} data={lvOpts.some((x) => x.value === String(selShaft.bottom)) ? lvOpts : [...lvOpts, { value: String(selShaft.bottom), label: String(selShaft.bottom) }]}
                onChange={(v) => v && change((p) => { p.shafts![sel.i].bottom = Number(v); })} />
            </Group>
            <NumberInput size="xs" label={t('web.cave_shaft_r')} value={selShaft.radius} min={0.6} step={0.1} onChange={(v) => change((p) => { p.shafts![sel.i].radius = Number(v) || 1.2; })} />
            <Text size="xs" c="dimmed">{t('web.cave_shaft_note')}</Text>
          </Stack>}
          {!sel && tool !== 'entrance' && <Text size="xs" c="dimmed">{t('web.cave_nothing')}</Text>}
        </div>

        <Text size="xs" c="dimmed">{t('web.cave_stats', plan.tunnels.length, st.pts, plan.chambers.length, st.len)}</Text>
        {(levels.length > 1 || (plan.halls || []).length + (plan.ramps || []).length + (plan.shafts || []).length > 0) &&
          <Text size="xs" c="dimmed">{t('web.cave_stats2', levels.length, (plan.halls || []).length, (plan.ramps || []).length, (plan.shafts || []).length)}</Text>}
        {st.steep > 40 && <Badge color="yellow" variant="light">{t('web.cave_steep', st.steep)}</Badge>}
        {plan.tunnels.length > 0 && !st.onEnd && <Badge color="yellow" variant="light" style={{ whiteSpace: 'normal', height: 'auto' }}>{t('web.cave_no_entrance')}</Badge>}

        <Text size="xs">{t('web.cave_roughness')}: {plan.roughness.toFixed(2)}</Text>
        <Slider min={0} max={1} step={0.05} value={plan.roughness} onChange={(v) => setPlan({ ...plan, roughness: v })} />
        <Text size="xs">{t('web.cave_size')}: ×{plan.size.toFixed(2)}</Text>
        <Slider min={0.5} max={2} step={0.05} value={plan.size} onChange={(v) => setPlan({ ...plan, size: v })} />
        <Text size="xs">{t('web.cave_scatter')}: ×{plan.scatter.toFixed(1)}</Text>
        <Slider min={0} max={2.5} step={0.1} value={plan.scatter} onChange={(v) => setPlan({ ...plan, scatter: v })} />
        <Tooltip label={t('web.cave_skirt_tip')} multiline w={280}><Text size="xs">{t('web.cave_skirt')}: {plan.skirt.toFixed(1)}</Text></Tooltip>
        <Slider min={0.6} max={2.5} step={0.1} value={plan.skirt} onChange={(v) => setPlan({ ...plan, skirt: v })} />
        <Group grow>
          <NumberInput label={t('web.cave_seed')} value={plan.seed} min={0} onChange={(v) => setPlan({ ...plan, seed: Number(v) || 0 })} />
          <Select label={t('web.cave_detail')} value={String(plan.detail)} allowDeselect={false} onChange={(v) => v && setPlan({ ...plan, detail: Number(v) })}
            data={[{ value: '0.2', label: t('web.cave_detail_fine') }, { value: '0.25', label: t('web.cave_detail_normal') }, { value: '0.35', label: t('web.cave_detail_coarse') }]} />
        </Group>
        <Tooltip label={t('web.cave_ground_tip')} multiline w={300}>
          <Select label={t('web.cave_ground')} value={plan.ground || 'mesh'} allowDeselect={false} onChange={(v) => v && setPlan({ ...plan, ground: v })}
            data={[{ value: 'mesh', label: t('web.cave_ground_mesh') }, { value: 'heightmap', label: t('web.cave_ground_hm') }]} />
        </Tooltip>
        <Select label={t('web.cave_material')} value={plan.material} searchable allowDeselect={false} data={mats} onChange={(v) => v && setPlan({ ...plan, material: v })} />
        {(plan.halls || []).some((h) => h.furnish && (h.furnish.portals || h.furnish.fronts || h.furnish.houses || h.furnish.gallery || h.furnish.chasm)) && <Group grow>
          <Select size="xs" label={t('web.cave_masonry')} value={plan.masonry || 'dungeon_block'} searchable allowDeselect={false} data={o.materials} onChange={(v) => v && setPlan({ ...plan, masonry: v })} />
          <Select size="xs" label={t('web.cave_wood')} value={plan.wood || 'dungeon_wood'} searchable allowDeselect={false} data={o.materials} onChange={(v) => v && setPlan({ ...plan, wood: v })} />
        </Group>}
        <details className="cv-rand" open>
          <summary>{t('web.cave_dress')}</summary>
          <Stack gap={6} mt={6}>
            {([['moss', 'web.cave_dress_moss'], ['mushrooms', 'web.cave_dress_mush'], ['bones', 'web.cave_dress_bones']] as const).map(([k, key]) => (
              <div key={k}>
                <Text size="xs">{t(key)}: {(D[k] as number).toFixed(1)}</Text>
                <Slider min={0} max={2} step={0.1} value={D[k] as number} onChange={(v) => setPlan({ ...plan, dress: { ...D, [k]: v } })} />
              </div>))}
            <Group grow>
              <ColorInput size="xs" label={t('web.cave_dress_moss_col')} value={D.moss_color} onChange={(v) => setPlan({ ...plan, dress: { ...D, moss_color: v } })} />
              <ColorInput size="xs" label={t('web.cave_dress_mush_col')} value={D.mush_color} onChange={(v) => setPlan({ ...plan, dress: { ...D, mush_color: v } })} />
            </Group>
            <Switch size="xs" label={t('web.cave_dress_lair')} checked={D.lair} onChange={(e) => setPlan({ ...plan, dress: { ...D, lair: e.currentTarget.checked } })} />
            <Text size="xs" c="dimmed">{t('web.cave_dress_note')}</Text>
          </Stack>
        </details>
        <Button className="main-action" loading={busy || running} disabled={!plan.tunnels.length} onClick={build}>{t('web.cave_build')}</Button>
        <Text size="xs" c="dimmed">{t('web.cave_outputs')}</Text>

        <Text size="sm" fw={600} mt="sm">{t('web.cave_built')}</Text>
        {o.caves.length === 0 && <Text size="xs" c="dimmed">{t('web.cave_none_built')}</Text>}
        {o.caves.map((c) => (
          <div key={c.name} className={'cv-built' + (shown?.name === c.name ? ' on' : '')} onClick={() => { setShown(c); setView('3d'); }}>
            {c.preview && <img src={fileUrl(c.preview, c.when)} alt="" />}
            <div>
              <Text size="sm" fw={600}>{c.name}</Text>
              <Text size="xs" c="dimmed">{c.kind === 'sinkhole' ? t('web.cave_kind_sinkhole') : t('web.cave_kind_slope')} · {c.tris} △ · {c.made}</Text>
              {c.walk && <Text size="xs" c={c.walk.inside && !c.walk.fell ? 'patina' : 'rust'}>{c.walk.inside && !c.walk.fell ? t('web.cave_walk_ok') : t('web.cave_walk_bad')}</Text>}
              {c.plan && <Button size="compact-xs" variant="subtle" onClick={(e) => { e.stopPropagation(); load(c.plan); }}>{t('web.cave_open')}</Button>}
            </div>
          </div>))}
      </Stack></ScrollArea>
    </div>
  );
}
