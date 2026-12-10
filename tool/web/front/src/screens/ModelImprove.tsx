// Models → Improve: a draft made closer to its pictures before release (tool/model_improve.py). The list: the drafts
// (as in Check); the stage: the draft in 3D (after / before), or the pins editor of one view; the panel: the pictures by
// side (the draft's own, uploaded, drawn by ChatGPT), the missing sides to draw, the steps (texture from the pictures,
// mirrored side, symmetry, relief), «Improve» (a queued task) and «Undo».
import { useEffect, useRef, useState } from 'react';
import { Button, Checkbox, FileButton, Group, ScrollArea, SegmentedControl, Slider, Stack, Switch, Text, Tooltip } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { useLocalStorage } from '@mantine/hooks';
import { IconPin, IconPhotoUp, IconX, IconCheck, IconArrowBackUp, IconSparkles, IconDownload, IconBrush, IconScissors } from '@tabler/icons-react';
import { fileUrl, get, live, post, upload, useStore, type ModelInfo } from '../api';
import { useT } from '../i18n';
import type { Route } from '../nav';
import Viewer3D from '../components/Viewer3D';
import PinEditor, { type AlignData, type Pin, type Stroke } from '../components/PinEditor';
import ModelPaint, { type AiFrame, type CloseupSpec, type Stroke3D } from '../components/ModelPaint';
import FingerCut, { type Fingers } from '../components/FingerCut';
import { CAT_KEY, ModelList } from './ModelCheck';
import { useObjects } from '../objects';
import './ModelImprove.css';
import { ZoomImage } from '../components/Zoom';

const VIEWS = ['front', 'back', 'left', 'right', 'top'] as const;
const IMP_STEPS: [string, string][] = [['uv', 'web.imp_step_uv'], ['pics', 'web.imp_step_pics'], ['tex', 'web.imp_step_tex'], ['run', 'web.imp_step_run']];
type ViewName = typeof VIEWS[number];
const VIEW_KEY: Record<ViewName, string> = { front: 'web.imp_front', back: 'web.imp_back', left: 'web.imp_left', right: 'web.imp_right', top: 'web.imp_top' };
// the head close up, repainted by an AI from the model's own render (model_improve.codex_head)
const HEAD_VIEWS = ['head_front', 'head_left', 'head_right', 'head_back'] as const;
const CU_TASK: Record<string, string> = { fingers: 'web.imp_cu_fingers', toes: 'web.imp_cu_toes', light: 'web.imp_cu_light', dark: 'web.imp_cu_dark', custom: 'web.imp_cu_custom' };
const LABEL: Record<string, string> = { ...VIEW_KEY, head_front: 'web.imp_head_front', head_left: 'web.imp_head_left', head_right: 'web.imp_head_right', head_back: 'web.imp_head_back' };
const KIND_KEY: Record<string, string> = { concept: 'web.imp_kind_concept', codex: 'web.imp_kind_codex', upload: 'web.imp_kind_upload' };
// the skins laid flat (a character's): the view the pins editor opens, the texts' key (web.imp_<key>, _note, _tip)
const SKINS = [['skin_head', 'skin'], ['skin_ears', 'ears'], ['skin_torso', 'torso'], ['skin_arms', 'arms'], ['skin_legs', 'legs']] as const;
type SkinView = typeof SKINS[number][0];
interface Opts { project: boolean; mirror: boolean; sharp: number; delight: number; sym: string; relief: boolean; face?: boolean; seam?: number; level?: boolean; unshade?: number; uv?: boolean; matte?: number }
interface Status {
  engine: string; category: string; pictures: Record<string, { path: string; kind: string }>;
  codex: Record<string, { path: string; render: string; accepted: boolean; seconds?: number }>; brush3d_head?: number; pins: Record<string, number>; marks?: Record<string, number>;
  options: Opts & { codex_missing?: string[] }; defaults: Opts & { codex_missing: string[] }; has_raw: boolean;
  improved: null | { steps: string[]; seconds: Record<string, number>; when: string; fit?: Record<string, number | null> };
  can_undo: boolean; before: string | null; fit: Record<string, number | null>; brush3d?: number;
  face?: { available: boolean; found?: boolean; on_picture?: boolean; on_model?: boolean };
  fingers?: Partial<Fingers> & { cut: boolean; applied?: { cuts: number; when: string } }; before_time?: number | null;
  // «Детализация формы (Direct3D-V3)»: installed or why not; the dense mesh made last (its relief baked by «relief»)
  d3?: { ok: boolean; why?: string }; detail?: null | { when: string; faces: number; seconds: number; torch_peak_gb?: number; applied?: string };
  detail_undo?: boolean; detail_draft?: boolean;
  // «Текстурировать готовую модель» (trellis2.c): installed or why not; the variants made last and the one kept
  rt?: { ok: boolean; why?: string };
  rt_picture?: string | null;   // (the colour variants' own picture, apart from the projected ones)
  retexture?: null | { when: string; seconds: number; variants: Record<string, { glb: string; seconds: number }>;
    renders: Record<string, Record<string, string>>; kept?: { choice: string; files: string[]; skipped?: string[]; when: string } };
  // a released character (export/character/<name>): its model changed in place, the original kept, its skeleton to rebuild
  released?: { dir: string; glb: string; backup: string | null; changed: boolean; rigged: string | null; rig_kind: 'landmark' | 'auto' | null;
    rig_old: boolean; markup: boolean; face_edits: boolean; clips: string[]; worn: number };
}

// sub: the part of Improve the left menu's item opened (nav.ts: uv, fingers, holes, pics, tex, run) - its step taken
// and its block scrolled to and lit for a moment
export default function ModelImprove({ go, sub }: { go: (r: Route) => void; sub?: string }) {
  const t = useT();
  const finished = useStore(live, (s) => s.finished);
  const liveTasks = useStore(live, (s) => s.tasks);
  const [items, setItems] = useState<ModelInfo[]>([]);
  const [sel, setSel] = useState<string | null>(() => localStorage.getItem('sf3d.improve_sel') || localStorage.getItem('sf3d.check_sel'));
  const [st, setSt] = useState<Status | null>(null);
  const [opts, setOpts] = useState<Opts | null>(null);
  const [look, setLook] = useState<'after' | 'before'>('after');
  const [pinView, setPinView] = useState<ViewName | SkinView | string | null>(null);   // (a head close-up too)
  const [paint, setPaint] = useState<Stroke3D[] | null>(null);   // (the brush on the model: its strokes while open)
  const [fcut, setFcut] = useState(false);   // (the fingers' gaps marked on the model)
  const [align, setAlign] = useState<AlignData | null>(null);
  const [aligning, setAligning] = useState(false);
  const [draw, setDraw] = useState<string[]>([]);
  // (who draws the sides: ChatGPT through Codex, or the OpenRouter key's picture model - as Reference has them)
  const [ai, setAi] = useLocalStorage<string>({ key: 'sf3d.imp_ai', defaultValue: 'codex' });
  // (the panel in the order of the work: the unwrap, the pictures, the texture, then «Improve» takes it all)
  const [step, setStep] = useLocalStorage<string>({ key: 'sf3d.imp_step', defaultValue: 'pics' });
  const [prov, setProv] = useState<{ id: string; ok: boolean; model: string | null }[]>([]);
  useEffect(() => { get<{ providers: { id: string; ok: boolean; model: string | null }[] }>('/api/env/options').then((o) => setProv(o.providers)).catch(() => setProv([])); }, []);
  const aiNow = prov.find((x) => x.id === ai);
  const pinsUnsaved = useRef<(() => Promise<void>) | null>(null);   // (the pins editor's unsaved work: saved before leaving it)
  const paintDrop = useRef(false);   // («Undo»: the brush on the model closes without saving)
  const savePending = async () => { const f = pinsUnsaved.current; if (f) { pinsUnsaved.current = null; await f(); } };
  // the brush on the model (3D): its strokes read when it opens, saved through «Save», on the way back, before «Improve»
  const [aiFrames, setAiFrames] = useState<AiFrame[]>([]);
  const openPaint = async () => {
    if (!m) return;
    await savePending();
    const r = await get<{ strokes: Stroke3D[] }>(`/api/models/improve/brush3d?category=${encodeURIComponent(m.category)}&stem=${encodeURIComponent(m.stem)}`);
    setPinView(null); setAlign(null); setLook('after'); setFcut(false);
    paintDrop.current = false;
    setPaint(r.strokes || []);
    // (the ready frames for «AI on this view»: by the body's parts; none for a model that is not a T / A-posed body)
    get<{ frames: AiFrame[] }>(`/api/models/improve/ai_frames?category=${encodeURIComponent(m.category)}&stem=${encodeURIComponent(m.stem)}`)
      .then((x) => setAiFrames(x.frames || [])).catch(() => setAiFrames([]));
  };
  const savePaint = async (strokes: Stroke3D[]) => {
    if (!m) return;
    setSt(await post<Status>('/api/models/improve/brush3d', { category: m.category, stem: m.stem, strokes }));
    notifications.show({ color: 'patina', message: t('web.imp_p3_saved') });
  };
  const m = items.find((x) => `${x.category}/${x.stem}` === sel);
  const q = m ? `category=${encodeURIComponent(m.category)}&stem=${encodeURIComponent(m.stem)}` : '';

  // the drafts, then the released characters (category export:character: «Improve» changes their model in place);
  // first open on the character in focus (Персонаж's current one), if it is among them
  const objs = useObjects();
  const focus = objs.current ? `export:${objs.current}` : null;
  const loadList = () => Promise.all([get<ModelInfo[]>('/api/models/drafts'), get<ModelInfo[]>('/api/models/improve/characters').catch(() => [] as ModelInfo[])]).then(([dr, ch]) => {
    const d = [...dr, ...ch];
    const has = (k: string | null) => !!k && d.some((x) => `${x.category}/${x.stem}` === k);
    setItems(d);
    setSel((s) => (has(s) ? s : has(focus) ? focus : d[0] ? `${d[0].category}/${d[0].stem}` : null));
  });
  // another character chosen in focus (the bar above any editor): «Improve» takes it too
  useEffect(() => { if (focus && items.some((x) => `${x.category}/${x.stem}` === focus)) setSel(focus); }, [focus]); // eslint-disable-line react-hooks/exhaustive-deps
  const loadStatus = () => (m ? get<Status>(`/api/models/improve/status?${q}`).then((s) => {
    setSt(s);
    setOpts((o) => o ?? { ...s.defaults, ...s.options });
    setDraw((d) => (d.length ? d.filter((v) => !s.pictures[v]) : s.defaults.codex_missing || []));
  }) : Promise.resolve());
  useEffect(() => { loadList(); }, [finished]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { setOpts(null); setDraw([]); setPinView(null); setLook('after'); }, [sel]);
  useEffect(() => { loadStatus(); }, [sel, finished, m?.time]); // eslint-disable-line react-hooks/exhaustive-deps
  // a skin open: a task finished (ChatGPT painting its holes) -> its pictures again (the editor keeps what is placed)
  useEffect(() => {
    if (!m || !pinView || !pinView.startsWith('skin_') || !align) return;
    get<AlignData & { ok: boolean }>(`/api/models/improve/align?${q}&view=${pinView}`).then((a) => { if (a.ok) setAlign(a); }).catch(() => {});
  }, [finished]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---- a skin's holes (where no picture paints) painted by an AI: ChatGPT here, or any AI by hand (download, upload)
  const aiDownload = async () => {
    if (!m || !pinView) return;
    await savePending();
    const r = await get<{ ok: boolean; image: string; holes: string; guide: string; holes_share: number }>(`/api/models/improve/skin_export?${q}&view=${pinView}`);
    if (!r.ok) return;
    for (const [path, name] of [[r.image, `${m.stem}_${pinView}_for_ai.png`], [r.holes, `${m.stem}_${pinView}_holes.png`]]) {
      const a = document.createElement('a'); a.href = fileUrl(path, Date.now()); a.download = name; document.body.appendChild(a); a.click(); a.remove();
    }
    notifications.show({ color: 'patina', message: t('web.imp_ai_downloaded', Math.round(r.holes_share * 100)) });
  };
  const aiSet = async (f: File | null) => {
    if (!m || !pinView) return;
    await savePending();
    const path = f ? (await upload([f]))[0].path : null;
    const a = await post<AlignData & { ok: boolean; accepted?: { aspect?: number } }>('/api/models/improve/skin_ai', { category: m.category, stem: m.stem, view: pinView, path });
    if (a.ok) setAlign(a);
    const bad = a.accepted?.aspect && Math.abs(a.accepted.aspect - 1) > 0.05;
    notifications.show({ color: bad ? 'yellow' : 'patina', message: t(!f ? 'web.imp_ai_dropped' : bad ? 'web.imp_ai_aspect' : 'web.imp_ai_taken') });
  };
  const aiCodex = async () => {
    if (!m || !pinView) return;
    await savePending();
    const r = await post<{ ok: boolean; log?: string }>('/api/models/improve/skin_ai_codex', { category: m.category, stem: m.stem, view: pinView, provider: ai });
    notifications.show({ color: r.ok ? 'patina' : 'red', message: r.ok ? t('web.imp_ai_queued') : r.log || '' });
  };
  const skinTools = pinView && pinView.startsWith('skin_') ? (
    <Group gap={4} wrap="nowrap" style={{ marginLeft: 'auto' }}>
      <SegmentedControl size="xs" value={ai} onChange={setAi} data={[{ value: 'codex', label: 'ChatGPT' }, { value: 'openrouter', label: 'OpenRouter' }]} />
      <Tooltip label={aiNow && !aiNow.ok ? t('web.imp_sides_missing', ai === 'codex' ? 'ChatGPT (Codex)' : 'OpenRouter') : t('web.imp_ai_codex_tip')} multiline w={320}>
        <Button size="compact-xs" variant="default" leftSection={<IconSparkles size={14} />} disabled={!!aiNow && !aiNow.ok} onClick={aiCodex}>{t('web.imp_ai_codex')}</Button></Tooltip>
      <Tooltip label={t('web.imp_ai_download_tip')} multiline w={320}>
        <Button size="compact-xs" variant="default" leftSection={<IconDownload size={14} />} onClick={aiDownload}>{t('web.imp_ai_download')}</Button></Tooltip>
      <FileButton accept="image/png,image/jpeg,image/webp" onChange={(f) => f && aiSet(f)}>
        {(props) => <Tooltip label={t('web.imp_ai_upload_tip')} multiline w={320}>
          <Button size="compact-xs" variant="default" leftSection={<IconPhotoUp size={14} />} {...props}>{t('web.imp_ai_upload')}</Button></Tooltip>}
      </FileButton>
      {align?.ai && <Button size="compact-xs" variant="subtle" color="gray" onClick={() => aiSet(null)}>{t('web.imp_ai_drop')}</Button>}
    </Group>) : null;
  const pick = async (x: ModelInfo) => { await savePending(); setPinView(null); setAlign(null); setPaint(null); setFcut(false); const id = `${x.category}/${x.stem}`; setSel(id); localStorage.setItem('sf3d.improve_sel', id); };

  const openPins = async (v: ViewName | SkinView | string) => {
    if (!m) return;
    if (paint || fcut) { await savePending(); setPaint(null); setFcut(false); }   // (the pins in place of the brush or the finger cut)
    setAligning(true); setPinView(v); setAlign(null);
    try {
      const a = await get<AlignData & { ok: boolean }>(`/api/models/improve/align?${q}&view=${v}`);
      if (a.ok) setAlign(a);
      else {
        setPinView(null);
        if ((a as any).error) notifications.show({ color: 'yellow', message: t(v === 'skin_ears' ? 'web.imp_ears_none' : 'web.imp_body_none') });
      }
    } catch (e: any) { notifications.show({ color: 'red', message: String(e.message || e) }); setPinView(null); }
    finally { setAligning(false); }
  };
  const savePins = async (pins: Pin[], marks: Record<string, [number, number]>, brush?: Stroke[]) => {
    if (!m || !pinView) return;
    setSt(await post<Status>('/api/models/improve/pins', { category: m.category, stem: m.stem, view: pinView, pins, marks, brush }));
    notifications.show({ color: 'patina', message: t('web.imp_pins_saved') });
    if (brush) {   // (a skin: its picture layer drawn again with the strokes, as the projection will take them)
      try {
        const a = await get<AlignData & { ok: boolean }>(`/api/models/improve/align?${q}&view=${pinView}`);
        if (a.ok) setAlign(a);
      } catch { /* the old layer stays */ }
    }
  };
  // a landmark's model point moved: the server puts it back onto the model (3D) and draws the view's marks again
  const moveMark3d = async (name: string, x: number, y: number, mirror: boolean) => {
    if (!m || !pinView) return null;
    try {
      return await post<AlignData>('/api/models/improve/mark3d', { category: m.category, stem: m.stem, view: pinView, name, x, y, mirror });
    } catch (e: any) { notifications.show({ color: 'red', message: String(e.message || e) }); return null; }
  };
  const setPicture = async (v: string, f: File | null) => {
    if (!m) return;
    let path: string | null = null;
    if (f) path = (await upload([f]))[0].path;
    setSt(await post<Status>('/api/models/improve/picture', { category: m.category, stem: m.stem, view: v, path }));
  };
  const accept = async (v: string, yes: boolean) => {
    if (!m) return;
    setSt(await post<Status>('/api/models/improve/codex_accept', { category: m.category, stem: m.stem, view: v, accept: yes }));
  };
  const runDetail = async () => {   // Direct3D-V3: the dense mesh, then Improve's run with the relief baked from it
    if (!m) return;
    await savePending();
    const r = await post<{ ok: boolean; log?: string }>('/api/models/improve/detail', { category: m.category, stem: m.stem });
    notifications.show({ color: r.ok ? 'patina' : 'red', message: r.ok ? t('web.imp_queued') : r.log || '' });
  };
  const runRetex = async () => {   // trellis2.c: colour variants made aside; the model changes only when one is kept
    if (!m) return;
    await savePending();
    const r = await post<{ ok: boolean; log?: string }>('/api/models/improve/retexture', { category: m.category, stem: m.stem });
    notifications.show({ color: r.ok ? 'patina' : 'red', message: r.ok ? t('web.imp_queued') : r.log || '' });
  };
  const keepRetex = async (choice: string) => {
    if (!m) return;
    const r = await post<Status & { ok: boolean; changed?: string[]; skipped?: string[] }>('/api/models/improve/retexture_keep', { category: m.category, stem: m.stem, choice });
    setSt(r);
    if (r.skipped?.length) notifications.show({ color: 'yellow', message: t('web.rt_skipped', r.skipped.map((x) => x.split(/[\\/]/).pop()).join(', ')) });
  };
  const restoreRetex = async () => {
    if (!m) return;
    setSt(await post<Status>('/api/models/improve/retexture_restore', { category: m.category, stem: m.stem }));
  };
  const undoDetail = async () => {
    if (!m) return;
    setSt(await post<Status>('/api/models/improve/detail_undo', { category: m.category, stem: m.stem }));
  };
  const runImprove = async () => {
    if (!m || !opts) return;
    await savePending();   // (the pins being placed count)
    const r = await post<{ ok: boolean; log?: string }>('/api/models/improve/run', { category: m.category, stem: m.stem, ...opts });
    notifications.show({ color: r.ok ? 'patina' : 'red', message: r.ok ? t('web.imp_queued') : r.log || '' });
  };
  const [heads, setHeads] = useState<string[]>(['head_front']);
  const [headColour, setHeadColour] = useState('concept');   // (the head: the concept's hair and skin colours)
  // the fingers cut apart: the gaps marked on the model, saved, cut (a task), the uncut model back
  const fBusy = !!m && Object.values(liveTasks).some((x) => x.kind === 'improve_fingers' && (x.status === 'queued' || x.status === 'running')
    && x.meta?.stem === m.stem && x.meta?.category === m.category);
  // another step: the stage shows what that step works on - the finger cut belongs to the unwrap, the pins and the
  // brush to the pictures and the texture (what is unsaved there is saved first)
  const goStep = async (s: string) => {
    if (s !== step) {
      await savePending();
      if (s !== 'uv') setFcut(false);
      if (s === 'uv' || s === 'run') { setPinView(null); setAlign(null); setPaint(null); }
    }
    setStep(s);
  };
  // the menu's item -> the step and the block; the step's own buttons -> the menu's item (one place says where one is)
  const holesRef = useRef<HTMLDivElement>(null), fingersRef = useRef<HTMLDivElement>(null), stepsRef = useRef<HTMLDivElement>(null);
  const detailRef = useRef<HTMLDivElement>(null), retexRef = useRef<HTMLDivElement>(null);   // (in the run step: options of their own)
  const toStep = (s: string) => { goStep(s); go({ section: 'models', step: 'improve', sub: s }); };
  useEffect(() => {
    if (!sub || !st) return;
    const s = ({ fingers: 'uv', holes: null, detail: 'run', retex: 'run' } as Record<string, string | null>)[sub] ?? sub;
    if (s && s !== step) goStep(s);
    const el = () => ({ holes: holesRef, fingers: fingersRef, detail: detailRef, retex: retexRef } as Record<string, typeof stepsRef>)[sub]?.current
      ?? stepsRef.current;
    const id = window.setTimeout(() => {
      const e = el(); if (!e) return;
      e.scrollIntoView({ behavior: 'smooth', block: 'start' });
      e.classList.add('imp-lit'); window.setTimeout(() => e.classList.remove('imp-lit'), 1400);
    }, 120);
    return () => window.clearTimeout(id);
  }, [sub, !!st]); // eslint-disable-line react-hooks/exhaustive-deps
  // a menu item shows its own part alone (nav.ts's Improve items): the steps' buttons, the holes and the other blocks
  // hidden - with all of them on the page, «what is this for» was not clear; with no item, all of it as before
  const only = sub;
  const show = (part: string) => !only || only === part;
  const detailEl = () => st && (
              <div ref={detailRef}><Group gap={6}><Button size="xs" variant="light" onClick={runDetail} disabled={!st.d3?.ok || !st.detail_draft}>{t('web.d3_button')}</Button>
                  {st.detail_undo && <Button size="xs" variant="subtle" onClick={undoDetail}>{t('web.d3_undo')}</Button>}</Group>
                <div className="field-note">{!st.detail_draft ? t('web.d3_draft_only') : st.d3?.ok ? t('web.d3_button_info') : st.d3?.why}</div>
                {st.detail && <div className="field-note">{t('web.d3_have', st.detail.when, (st.detail.faces || 0).toLocaleString())}</div>}</div>);
  const rtPic = st ? st.rt_picture || st.pictures.front?.path || null : null;
  const retexEl = () => st && (
              <div ref={retexRef}><Text size="sm">{t('web.rt_title')}</Text>
                {/* the picture the colour comes from: its own (st.rt_picture), else the projection's «front». Its own and
                    not the projection's: one given here as «front» was also projected by «Применить» and laid the
                    picture's parting as a pale stripe over the hair */}
                <div className="field-note">{t(rtPic ? 'web.rt_front' : 'web.rt_front_none')}</div>
                <div className="imp-view">
                  <div className="imp-thumb">{rtPic ? <ZoomImage src={rtPic} fit="contain" h={64} w={52} /> : <span className="imp-none">—</span>}</div>
                  <div style={{ flex: 1, minWidth: 0 }}><Group gap={6} wrap="nowrap"><Text size="sm" fw={600}>{t('web.rt_pic')}</Text>
                    <span className="tag">{st.rt_picture ? t('web.imp_kind_upload') : rtPic ? t('web.rt_pic_from_front') : t('web.imp_kind_none')}</span></Group></div>
                  <Group gap={4} wrap="nowrap">
                    <FileButton accept="image/png,image/jpeg,image/webp" onChange={(f) => f && setPicture('rt', f)}>
                      {(props) => <Tooltip label={t('web.rt_pic_upload')}><Button size="compact-xs" variant="default" {...props}><IconPhotoUp size={14} /></Button></Tooltip>}
                    </FileButton>
                    {st.rt_picture && <Tooltip label={t('web.imp_drop')}><Button size="compact-xs" variant="subtle" color="gray" onClick={() => setPicture('rt', null)}><IconX size={14} /></Button></Tooltip>}
                  </Group>
                </div>
                <Button size="xs" variant="light" mt={4} onClick={runRetex} disabled={!st.rt?.ok || !rtPic}>{t('web.rt_button')}</Button>
                <div className="field-note">{st.rt?.ok ? t('web.rt_button_info') : st.rt?.why}</div>
                {st.retexture && <div style={{ display: 'flex', gap: 6, marginTop: 6, overflowX: 'auto' }}>
                  {['before', 'A', 'B'].filter((k) => st.retexture!.renders[k]).map((k) => (
                    <div key={k} style={{ flex: '0 0 auto', textAlign: 'center' }}>
                      <div className="field-note">{t(k === 'before' ? 'web.rt_before' : k === 'A' ? 'web.rt_var_a' : 'web.rt_var_b')}</div>
                      <div style={{ display: 'flex', gap: 2 }}>{['front', 'left', 'back'].map((v) => st.retexture!.renders[k][v] &&
                        // (src the file's path, url the address: the address passed as src was made an address again - broken pictures)
                        <ZoomImage key={v} src={st.retexture!.renders[k][v]} url={fileUrl(st.retexture!.renders[k][v], st.retexture!.when)}
                          group={['front', 'left', 'back'].map((x) => st.retexture!.renders[k][x]).filter(Boolean)} style={{ width: 64 }} />)}</div>
                      {k !== 'before' && <Button size="compact-xs" mt={4} variant={st.retexture!.kept?.choice === k ? 'filled' : 'default'}
                        onClick={() => keepRetex(k)}>{t('web.rt_keep')}</Button>}
                    </div>))}
                </div>}
                {st.retexture?.kept && <div className="field-note">{t('web.rt_kept', st.retexture.kept.choice, st.retexture.kept.when, st.retexture.kept.files.length)}
                  {' '}<Button size="compact-xs" variant="subtle" onClick={restoreRetex}>{t('web.rt_restore')}</Button></div>}</div>);
  // the run step's options, each with the item it belongs to (and all of them on the page with no item): the pictures'
  // projection with «Texture by pins», the relief with «Shape detail», the symmetry and the texture's light in «Other».
  // «Apply» in every item runs the one improvement (it starts from the model as it came, every item's settings
  // together - one item's run alone would undo the others')
  const projEl = () => st && opts && (<>
              <Switch label={t('web.imp_project')} description={t('web.imp_project_note')} checked={opts.project} onChange={(e) => set('project', e.currentTarget.checked)} />
              {char && <Switch label={t('web.imp_mirror')} checked={opts.mirror} disabled={!opts.project} onChange={(e) => set('mirror', e.currentTarget.checked)} />}
              {char && st.pictures.front && (   // the front picture's face fitted by its points (MediaPipe)
                <Switch label={t('web.imp_face')} checked={!!opts.face && !!st.face?.available} disabled={!opts.project || !st.face?.available}
                  onChange={(e) => set('face', e.currentTarget.checked)}
                  description={!st.face?.available ? t('web.imp_face_na') : st.face?.found === false ? t('web.imp_face_none')
                    : st.face?.found ? `${t('web.imp_face_found')} · ${t('web.imp_face_note')}` : t('web.imp_face_note')} />)}
              <div><Text size="sm">{t('web.imp_sharp')}</Text><div className="field-note">{t('web.imp_sharp_note')}</div>
                <Slider size="sm" min={1} max={8} step={0.5} value={opts.sharp} onChange={(x) => set('sharp', x)} disabled={!opts.project} /></div>
              <Switch label={t('web.imp_level')} description={t('web.imp_level_note')} checked={opts.level ?? true} disabled={!opts.project}
                onChange={(e) => set('level', e.currentTarget.checked)} />
              <div><Text size="sm">{t('web.imp_seam')}</Text><div className="field-note">{t('web.imp_seam_note')}</div>
                <Slider size="sm" min={0} max={0.1} step={0.01} value={opts.seam ?? 0.06} onChange={(x) => set('seam', x)} disabled={!opts.project}
                  label={(x) => `${Math.round(x * 100)} %`} /></div>
              <div><Text size="sm">{t('web.imp_delight')}</Text><div className="field-note">{t('web.imp_delight_note')}</div>
                <Slider size="sm" min={0} max={1} step={0.05} value={opts.delight} onChange={(x) => set('delight', x)} disabled={!opts.project} /></div>
            </>);
  const symEl = () => opts && (
              <div><Text size="sm">{t('web.imp_sym')}</Text><div className="field-note">{t('web.imp_sym_note')}</div>
                <SegmentedControl size="xs" mt={4} value={opts.sym} onChange={(x) => set('sym', x)} data={[
                  { value: 'off', label: t('web.imp_sym_off') }, { value: 'auto', label: t('web.imp_sym_auto') },
                  { value: 'pos', label: t('web.imp_sym_left') }, { value: 'neg', label: t('web.imp_sym_right') }]} /></div>);
  const reliefEl = () => st && opts && (
              <Switch label={t('web.imp_relief')} description={st.has_raw ? t('web.imp_relief_note') : t('web.imp_relief_none')} checked={opts.relief && st.has_raw}
                disabled={!st.has_raw} onChange={(e) => set('relief', e.currentTarget.checked)} />);
  const unshadeEl = () => opts && (
              <div><Text size="sm">{t('web.imp_unshade')}</Text><div className="field-note">{t('web.imp_unshade_note')}</div>
                <Slider size="sm" min={0} max={1} step={0.05} value={opts.unshade ?? 0} onChange={(x) => set('unshade', x)}
                  label={(x) => `${Math.round(x * 100)} %`} />
                {/* the generator's normal map, glossy islands and darkening (model_improve.matte): under light the model
                    looked cheaply textured, its colour alone right */}
                <Text size="sm" mt="sm">{t('web.imp_matte')}</Text><div className="field-note">{t('web.imp_matte_note')}</div>
                <Slider size="sm" min={0} max={1} step={0.05} value={opts.matte ?? 0} onChange={(x) => set('matte', x)}
                  label={(x) => `${Math.round(x * 100)} %`} /></div>);
  const waitingEl = () => st && waiting.length > 0 && (   // (an AI's picture not taken yet: «Improve» leaves it out)
              <div className="imp-block">
                <Text size="sm" c="yellow.5">{t('web.imp_waiting', waiting.length)}</Text>
                <Button size="compact-sm" variant="default" onClick={() => toStep(waiting.some((v) => v.startsWith('cu') || v.startsWith('head_')) ? 'tex' : 'pics')}>
                  {t('web.imp_waiting_go')}</Button>
              </div>);
  const applyEl = (full = false) => st && opts && (
              <div className="imp-block">
                {!full && <div className="field-note">{t('web.imp_apply_note')}</div>}
                <Button onClick={runImprove} disabled={!opts.project && opts.sym === 'off' && !(opts.relief && st.has_raw) && !opts.uv}>
                  {t('web.imp_apply')}</Button>
                <Button variant="default" leftSection={<IconArrowBackUp size={16} />} disabled={!st.can_undo} onClick={undo}>{t('web.imp_undo')}</Button>
                <div className="field-note">{t('web.imp_time_note')}</div>
                {st.improved && <div className="field-note">{t('web.imp_last', st.improved.when, st.improved.seconds?.total ?? '—', st.improved.steps.join(', '))}</div>}
                {!rel && <Button variant="subtle" color="gray" onClick={() => go({ section: 'models', step: 'check' })}>{t('web.imp_to_check')}</Button>}
              </div>);
  const openFingers = async () => { await savePending(); setPaint(null); setPinView(null); setAlign(null); setFcut(true); };
  const saveFingers = async (f: Fingers) => {
    if (!m) return;
    setSt(await post<Status>('/api/models/improve/fingers', { category: m.category, stem: m.stem, fingers: f }));
    notifications.show({ color: 'patina', message: t('web.imp_fg_saved') });
  };
  // an improved model cut: «Improve» runs again by itself once the cut is done (the view shows the cut fingers then)
  const reimprove = useRef<{ task: string; category: string; stem: string; opts: Opts } | null>(null);
  const cutFingers = async (f: Fingers) => {
    if (!m) return;
    const r = await post<{ ok: boolean; log?: string; task?: { id: string } }>('/api/models/improve/fingers_cut', { category: m.category, stem: m.stem, fingers: f });
    notifications.show({ color: r.ok ? 'patina' : 'red', message: r.ok ? t(st?.improved ? 'web.imp_fg_queued_re' : 'web.imp_fg_queued') : r.log || '' });
    if (r.ok && r.task && st?.improved && opts) reimprove.current = { task: r.task.id, category: m.category, stem: m.stem, opts };
  };
  useEffect(() => {
    const re = reimprove.current; if (!re) return;
    const tk = liveTasks[re.task]; if (!tk) return;
    if (tk.status === 'done') {
      reimprove.current = null;
      post<{ ok: boolean; log?: string }>('/api/models/improve/run', { category: re.category, stem: re.stem, ...re.opts })
        .then((r) => notifications.show({ color: r.ok ? 'patina' : 'red', message: r.ok ? t('web.imp_fg_reimprove') : r.log || '' }));
    } else if (tk.status === 'error' || tk.status === 'cancelled') reimprove.current = null;
  }, [liveTasks]); // eslint-disable-line react-hooks/exhaustive-deps
  const restoreFingers = async () => {
    if (!m || !window.confirm(t('web.imp_fg_restore_ask'))) return;
    setSt(await post<Status & { ok: boolean }>('/api/models/improve/fingers_restore', { category: m.category, stem: m.stem }));
  };
  const aiView = async (spec: CloseupSpec) => {   // (a close-up framed in the brush on the model, for an AI)
    if (!m) return;
    const r = await post<{ ok: boolean; log?: string }>('/api/models/improve/codex_view', { category: m.category, stem: m.stem, provider: ai, ...spec });
    notifications.show({ color: r.ok ? 'patina' : 'red', message: r.ok ? t('web.imp_codex_queued') : r.log || '' });
  };
  const dropHeadStrokes = async () => {
    if (!m || !st?.brush3d_head || !window.confirm(t('web.imp_heads_drop_ask', st.brush3d_head))) return;
    setSt(await post<Status>('/api/models/improve/brush3d_drop_head', { category: m.category, stem: m.stem }));
  };
  const runHeads = async () => {
    if (!m || !heads.length) return;
    await savePending();
    const r = await post<{ ok: boolean; log?: string }>('/api/models/improve/codex', { category: m.category, stem: m.stem, views: heads, provider: ai, color: headColour });
    notifications.show({ color: r.ok ? 'patina' : 'red', message: r.ok ? t('web.imp_codex_queued') : r.log || '' });
  };
  const runCodex = async () => {
    if (!m || !drawNow.length) return;
    const r = await post<{ ok: boolean; log?: string }>('/api/models/improve/codex', { category: m.category, stem: m.stem, views: drawNow, provider: ai });
    notifications.show({ color: r.ok ? 'patina' : 'red', message: r.ok ? t('web.imp_codex_queued') : r.log || '' });
  };
  const undo = async () => {
    if (!m) return;
    // (the model as it was before «Improve» - and the strokes on the model go too, the open brush's unsaved ones as well)
    if ((paint || st?.brush3d) && !window.confirm(t('web.imp_undo_ask'))) return;
    if (paint) { paintDrop.current = true; pinsUnsaved.current = null; setPaint(null); }
    const r = await post<Status & { ok: boolean }>('/api/models/improve/undo', { category: m.category, stem: m.stem });
    setSt(r); loadList();
    notifications.show({ color: r.ok ? 'gray' : 'red', message: t(r.ok ? 'web.imp_undone' : 'web.imp_nothing_to_undo') });
  };
  // a released character: its model as it was before «Improve» back in place; its skeleton built again on the new model
  const rel = st?.released;
  const restoreOriginal = async () => {
    if (!m || !rel?.backup || !window.confirm(t('web.imp_rel_restore_ask'))) return;
    const r = await post<Status & { ok: boolean }>('/api/models/improve/original', { category: m.category, stem: m.stem });
    setSt(r); loadList();
    notifications.show({ color: r.ok ? 'gray' : 'red', message: t(r.ok ? 'web.imp_rel_restored' : 'web.imp_nothing_to_undo') });
  };
  const toSkeleton = () => { if (!m) return; objs.choose(`character/${m.stem}`); go({ section: 'character', step: 'skeleton' }); };
  // «Заделать дыры»: the model's small holes closed by their own edge (a released one kept first, as every change here)
  const [holesBusy, setHolesBusy] = useState(false);
  const mendHoles = async () => {
    if (!m) return;
    setHolesBusy(true);
    try {
      const r = await post<Status & { ok: boolean; holes: number; tris: number; flakes?: number; turned?: number }>('/api/models/improve/holes', { category: m.category, stem: m.stem });
      setSt(r); loadList();
      // (the loose scraps lying on the hair taken out too: dark and light slivers, the inside seen through them; the
      // faces turned inside out put back: the floor seen through a whole surface)
      const any = r.holes || r.flakes || r.turned;
      notifications.show({ color: any ? 'patina' : 'gray', autoClose: 12000,
        message: [r.holes ? t('web.imp_holes_done', r.holes, r.tris) : '', r.flakes ? t('web.imp_flakes_done', r.flakes) : '',
          r.turned ? t('web.imp_turned_done', r.turned) : '', !any ? t('web.imp_holes_none') : ''].filter(Boolean).join(' ') });
    } catch (e) {
      notifications.show({ color: 'red', message: String((e as Error).message || e) });
    } finally { setHolesBusy(false); }
  };
  const set = (k: keyof Opts, v: any) => setOpts((o) => (o ? { ...o, [k]: v } : o));
  const missing = st ? VIEWS.filter((v) => !st.pictures[v]) : [];
  const waiting = st ? Object.entries(st.codex).filter(([v, c]) => !c.accepted && !st.pictures[v]).map(([v]) => v) : [];   // (the AI's pictures not judged yet)
  // (the ticks remembered, but only of sides still missing: a picture put in since takes its side out of the count)
  const drawNow = draw.filter((v) => (missing as string[]).includes(v));
  const setColour = async (v: string, color: string) => {
    if (!m) return;
    setSt(await post<Status>('/api/models/improve/codex_colour', { category: m.category, stem: m.stem, view: v, color }));
    notifications.show({ color: 'patina', message: t('web.imp_cu_col_done') });
  };
  // pins: the «Булавки» button (the projection's fit by hand); not in «Текстура по картинке» - trellis2.c paints by the
  // picture's look, nothing is fitted point to point there
  const viewRow = (v: string, pins = true) => {
    if (!st || !opts) return null;
    const p = st.pictures[v], c = st.codex[v];
    const mirrored = !p && opts.mirror && ((v === 'right' && st.pictures.left) || (v === 'left' && st.pictures.right));
    return (
      <div key={v} className="imp-view">
        <div className="imp-thumb">{p ? <ZoomImage src={p.path} group={VIEWS.map((x) => st.pictures[x]?.path).filter(Boolean) as string[]} caption={t(LABEL[v] || v)} fit="contain" h={64} w={52} />
          : c ? <ZoomImage src={c.path} fit="contain" h={64} w={52} style={{ opacity: 0.7 }} /> : <span className="imp-none">—</span>}</div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <Group gap={6} wrap="nowrap"><Text size="sm" fw={600}>{LABEL[v] ? t(LABEL[v]) : v.startsWith('cu') ? t('web.imp_cu_row', CU_TASK[(st.codex[v] as any)?.task] ? t(CU_TASK[(st.codex[v] as any).task]) : '') : v}</Text>
            <span className={'tag' + (p?.kind === 'codex' ? ' warm' : '')}>{p ? t(KIND_KEY[p.kind] || p.kind) : mirrored ? t('web.imp_kind_mirror') : c ? t('web.imp_kind_candidate') : t('web.imp_kind_none')}</span></Group>
          <Text size="xs" c="dimmed">{[st.fit[v] != null ? t('web.imp_fit', Math.round((st.fit[v] as number) * 100)) : null,
            st.pins[v] ? t('web.imp_pins_n', st.pins[v]) : null, st.marks?.[v] ? t('web.imp_marks_n', st.marks[v]) : null].filter(Boolean).join(' · ') || ' '}</Text>
          {c && (v.startsWith('head_') || v.startsWith('cu')) && (   // (an AI close-up's colour, switched without asking the AI again)
            <Tooltip label={t('web.imp_cu_col_note')} multiline w={320}>
              <SegmentedControl size="xs" mt={2} value={(c as any).color || 'model'} onChange={(x) => setColour(v, x)} data={[
                { value: 'concept', label: t('web.imp_cu_col_concept_s') }, { value: 'model', label: t('web.imp_cu_col_model_s') }]} /></Tooltip>)}
        </div>
        <Group gap={4} wrap="nowrap">
          {p && pins && <Tooltip label={t('web.imp_fit_by_hand')}><Button size="compact-xs" variant="default" onClick={() => openPins(v)} leftSection={<IconPin size={14} />}>{t('web.imp_pins')}</Button></Tooltip>}
          {!p && c && <>
            <Tooltip label={t('web.imp_accept')}><Button size="compact-xs" color="patina" variant="light" onClick={() => accept(v, true)}><IconCheck size={14} /></Button></Tooltip>
            <Tooltip label={t('web.imp_reject')}><Button size="compact-xs" variant="default" onClick={() => accept(v, false)}><IconX size={14} /></Button></Tooltip></>}
          <FileButton accept="image/png,image/jpeg,image/webp" onChange={(f) => f && setPicture(v, f)}>
            {(props) => <Tooltip label={t('web.imp_upload')}><Button size="compact-xs" variant="default" {...props}><IconPhotoUp size={14} /></Button></Tooltip>}
          </FileButton>
          {p && <Tooltip label={t('web.imp_drop')}><Button size="compact-xs" variant="subtle" color="gray" onClick={() => setPicture(v, null)}><IconX size={14} /></Button></Tooltip>}
        </Group>
      </div>
    );
  };
  const char = st?.category === 'character' || st?.category === 'creature';

  return (
    <div className="work three">
      <div className="side">
        <div className="side-title">{t('web.drafts')}</div>
        <ModelList items={items.filter((x) => !x.category.startsWith('export:'))} sel={sel} onPick={pick} empty={t('web.no_drafts')} />
        {/* the released characters: a skeleton built on them is built again after the change (the panel says so) */}
        <div className="side-title">{t('web.imp_rel_list')}</div>
        <ModelList items={items.filter((x) => x.category.startsWith('export:'))} sel={sel} onPick={pick} empty={t('web.imp_rel_none')} />
      </div>
      <div className="stage">
        {fcut && m && st ? <FingerCut key={`${sel}/fingers`} url={fileUrl(st.before || m.glb, st.before_time || m.time)} init={st.fingers}
          cut={!!st.fingers?.cut} busy={fBusy} improved={!!st.improved} onSave={saveFingers} onCut={cutFingers} onRestore={restoreFingers}
          onClose={() => setFcut(false)} pending={pinsUnsaved} />
        : paint && m ? <ModelPaint key={`${sel}/paint`} url={fileUrl(m.glb, m.time)} strokes={paint} pending={pinsUnsaved}
          onSave={savePaint} onClose={() => setPaint(null)} drop={paintDrop} onAiView={aiView} frames={aiFrames} /> : pinView ? (align ? <PinEditor key={`${sel}/${pinView}`} data={align} onSave={savePins} onMark3d={moveMark3d} pending={pinsUnsaved} tools={skinTools} onClose={() => { setPinView(null); setAlign(null); }} />
          : <div className="stage-wait"><Text c="dimmed" size="sm">{aligning ? t('web.imp_fitting') : ''}</Text></div>) : (
          <>
            <Viewer3D url={m ? fileUrl(look === 'before' && st?.before ? st.before : m.glb, m.time) : null} empty={t('web.check_empty')} />
            <div className="stage-look">
              {m && <Tooltip label={t('web.imp_p3_tip')} multiline w={320}>
                <Button size="compact-xs" variant="default" leftSection={<IconBrush size={14} />} onClick={openPaint}>
                  {t('web.imp_p3')}{st?.brush3d ? ` · ${st.brush3d}` : ''}</Button></Tooltip>}
              {st?.can_undo && <SegmentedControl size="xs" value={look} onChange={(x) => setLook(x as any)}
                data={[{ value: 'after', label: t('web.imp_after') }, { value: 'before', label: t('web.imp_before') }]} />}
            </div>
          </>)}
      </div>
      <ScrollArea className="panel">
        {m && st && opts ? (
          <Stack gap="sm" p="sm">
            <div><div className="panel-title">{m.stem}</div>
              <div className="field-note">{t(CAT_KEY[m.category] || m.category)}{rel && !m.engine ? '' : ` · ${({ hunyuan: 'Hunyuan3D', trellis: 'TRELLIS.2', pixal3d: 'Pixal3D', tripo: 'Tripo' } as Record<string, string>)[st.engine] || 'SF3D'}`}</div></div>
            {rel && <div className="imp-block">   {/* a released character: where the change goes, the original, the skeleton */}
              <div className="imp-head">{t('web.imp_rel')}</div>
              <div className="field-note">{t('web.imp_rel_note', `${m.stem}.glb`, `${m.stem}_backup/`)}</div>
              {rel.rig_old ? <>
                <Text size="sm" c="yellow.5">{t(rel.rig_kind === 'auto' ? 'web.imp_rel_rebuild_auto' : 'web.imp_rel_rebuild')}</Text>
                {rel.markup && <Text size="xs" c="dimmed">{t('web.imp_rel_keep_markup')}</Text>}
                {rel.face_edits && <Text size="xs" c="dimmed">{t('web.imp_rel_keep_face')}</Text>}
                {rel.clips.length > 0 && <Text size="xs" c="yellow.5">{t('web.imp_rel_clips', rel.clips.join(', '))}</Text>}
                {rel.worn > 0 && <Text size="xs" c="dimmed">{t('web.imp_rel_worn', rel.worn)}</Text>}
                <Text size="xs" c="dimmed">{t('web.imp_rel_weights')}</Text>
                <Button variant="light" onClick={toSkeleton}>{t('web.imp_rel_to_skeleton')}</Button>
              </> : rel.changed && rel.rigged ? <Text size="xs" c="dimmed">{t('web.imp_rel_rig_fresh')}</Text>
                : !rel.rigged ? <Text size="xs" c="dimmed">{t('web.imp_rel_norig')}</Text> : null}
              {rel.backup && <Tooltip label={t('web.imp_rel_restore_tip')} multiline w={300}>
                <Button variant="subtle" color="gray" size="compact-sm" leftSection={<IconArrowBackUp size={14} />} onClick={restoreOriginal}>{t('web.imp_rel_restore')}</Button></Tooltip>}
            </div>}
            {show('holes') && <div className="imp-block" ref={holesRef}>   {/* «Заделать дыры»: the see-through holes Tripo leaves (hair, seams) */}
              <div className="imp-head">{t('web.imp_holes')}</div>
              <div className="field-note">{t('web.imp_holes_note')}</div>
              <Button variant="default" size="compact-sm" loading={holesBusy} onClick={mendHoles}>{t('web.imp_holes_btn')}</Button>
            </div>}
            {!only && <Group gap={4} className="imp-steps" ref={stepsRef}>{IMP_STEPS.map(([id, key], i) => (
              <Button key={id} size="compact-sm" variant={step === id ? 'filled' : 'default'} onClick={() => toStep(id)}
                style={{ flex: '1 1 auto' }}>{`${i + 1}. ${t(key)}`}</Button>))}</Group>}

            {step === 'uv' && show('uv') && <div className="imp-block">
              <div className="imp-head">{t('web.imp_step_uv')}</div>
              <div className="field-note">{t('web.imp_step_uv_note')}</div>
              {char ? <Switch label={t('web.imp_uv')} description={t('web.imp_uv_note')} checked={!!opts.uv}
                onChange={(e) => set('uv', e.currentTarget.checked)} />
                : <Text size="sm" c="dimmed">{t('web.imp_step_uv_char_only')}</Text>}
            </div>}

            {step === 'uv' && !char && sub === 'fingers' && <Text size="sm" c="dimmed">{t('web.imp_sub_fingers_char')}</Text>}
            {step === 'uv' && char && show('fingers') && <div className="imp-block" ref={fingersRef}>   {/* the fingers cut apart: before the pictures and the rig */}
              <div className="imp-head">{t('web.imp_fg')}</div>
              <div className="field-note">{t('web.imp_fg_note')}</div>
              <Text size="xs" c="dimmed">{st.fingers?.cut ? t('web.imp_fg_state_cut', st.fingers.applied?.cuts ?? '', st.fingers.applied?.when ?? '')
                : (st.fingers?.tubes || []).length ? t('web.imp_ft_state', (st.fingers?.tubes || []).length)
                : (st.fingers?.cuts || []).length ? t('web.imp_fg_state', (st.fingers?.cuts || []).filter((g) => g.top.length >= 2 && g.bottom.length >= 2).length)
                : t('web.imp_fg_none')}</Text>
              {st.fingers?.cut && st.improved && <Text size="xs" c="yellow.5">{t('web.imp_fg_improved_note')}</Text>}
              <Group gap="sm">
                <Button variant="default" leftSection={<IconScissors size={16} />} loading={fBusy} onClick={openFingers}>{t('web.imp_fg_open')}</Button>
                {st.fingers?.cut && <Tooltip label={t('web.imp_fg_restore_tip')} multiline w={300}>
                  <Button variant="subtle" color="gray" size="compact-sm" disabled={fBusy} onClick={restoreFingers}>{t('web.imp_fg_restore')}</Button></Tooltip>}
              </Group>
            </div>}

            {step === 'pics' && <div className="imp-block">
              <div className="imp-head">{t('web.imp_pictures')}</div>
              <div className="field-note">{t('web.imp_pictures_note')}</div>
              {VIEWS.map((v) => viewRow(v))}
              {Object.entries(st.codex).filter(([v, c]) => !c.accepted && !st.pictures[v]).length > 0 && (
                <div className="field-note">{t('web.imp_candidates_note')}</div>)}
            </div>}

            {step === 'tex' && <div className="imp-block">
              <div className="imp-head">{t('web.imp_step_tex')}</div>
              <div className="field-note">{t('web.imp_step_tex_note')}</div>
              <Tooltip label={t('web.imp_p3_tip')} multiline w={320}>
                <Button variant="default" leftSection={<IconBrush size={16} />} onClick={openPaint}>
                  {t('web.imp_p3')}{st?.brush3d ? ` · ${st.brush3d}` : ''}</Button></Tooltip>
              {char && Object.keys(st.pictures).length > 0 && SKINS.map(([v, key]) => (   // the head, the ears, the body laid flat
                <div key={v} className="imp-view">
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <Text size="sm" fw={600}>{t(`web.imp_${key}`)}</Text>
                    <Text size="xs" c="dimmed">{st.pins[v] ? t('web.imp_pins_n', st.pins[v]) : t(`web.imp_${key}_note`)}</Text>
                  </div>
                  <Tooltip label={t(`web.imp_${key}_tip`)} multiline w={300}><Button size="compact-xs" variant="default" onClick={() => openPins(v)}
                    leftSection={<IconPin size={14} />}>{t('web.imp_pins')}</Button></Tooltip>
                </div>))}
              {char && !Object.keys(st.pictures).length && <Text size="xs" c="dimmed">{t('web.imp_step_tex_need_pics')}</Text>}
            </div>}

            {step === 'pics' && missing.length > 0 && st.pictures.front && (
              <div className="imp-block">
                <div className="imp-head">{t('web.imp_codex')}</div>
                <div className="field-note">{t('web.imp_codex_note')}</div>
                <SegmentedControl size="xs" fullWidth value={ai} onChange={setAi} data={[
                  { value: 'codex', label: t('web.imp_sides_codex') },
                  { value: 'openrouter', label: t('web.imp_sides_or') }]} />
                {ai === 'openrouter' && <div className="field-note">{t('web.imp_sides_or_model', prov.find((x) => x.id === 'openrouter')?.model || '')}</div>}
                {aiNow && !aiNow.ok && <Text size="xs" c="yellow.5">{t('web.imp_sides_missing', ai === 'codex' ? 'ChatGPT (Codex)' : 'OpenRouter')}</Text>}
                <Group gap="sm">{missing.map((v) => <Checkbox key={v} size="xs" label={t(VIEW_KEY[v])} checked={draw.includes(v)}
                  onChange={(e) => setDraw((d) => (e.currentTarget.checked ? [...d, v] : d.filter((x) => x !== v)))} />)}</Group>
                <Button variant="default" leftSection={<IconSparkles size={16} />} disabled={!drawNow.length || (!!aiNow && !aiNow.ok)} onClick={runCodex}>{t('web.imp_codex_btn', drawNow.length)}</Button>
              </div>)}

            {step === 'tex' && char && st.pictures.front && (   // the head close up through an AI
              <div className="imp-block">
                <div className="imp-head">{t('web.imp_heads')}</div>
                <div className="field-note">{t('web.imp_heads_note')}</div>
                {HEAD_VIEWS.map((v) => viewRow(v))}
                <Group gap="sm">{HEAD_VIEWS.map((v) => <Checkbox key={v} size="xs" label={t(LABEL[v])} checked={heads.includes(v)}
                  onChange={(e) => setHeads((d) => (e.currentTarget.checked ? [...d, v] : d.filter((x) => x !== v)))} />)}</Group>
                <Tooltip label={t('web.imp_cu_col_note')} multiline w={320}>
                  <SegmentedControl size="xs" fullWidth value={headColour} onChange={setHeadColour} data={[
                    { value: 'model', label: t('web.imp_cu_col_model') }, { value: 'concept', label: t('web.imp_cu_col_concept') }]} /></Tooltip>
                <Button variant="default" leftSection={<IconSparkles size={16} />} disabled={!heads.length || (!!aiNow && !aiNow.ok)} onClick={runHeads}>
                  {t('web.imp_heads_btn', heads.length)}</Button>
                {!!st.brush3d_head && (   // (strokes on the head would paint over an accepted close-up again)
                  <Tooltip label={t('web.imp_heads_drop_tip')} multiline w={320}>
                    <Button variant="default" size="compact-sm" onClick={dropHeadStrokes}>{t('web.imp_heads_drop', st.brush3d_head)}</Button></Tooltip>)}
              </div>)}

            {step === 'tex' && Object.keys(st.codex).some((v) => v.startsWith('cu')) && (   // the AI's close-ups framed in the brush
              <div className="imp-block">
                <div className="imp-head">{t('web.imp_cu_block')}</div>
                <div className="field-note">{t('web.imp_cu_block_note')}</div>
                {Object.keys(st.codex).filter((v) => v.startsWith('cu')).sort().map((v) => viewRow(v))}
              </div>)}

            {only === 'detail' && <div className="imp-block"><div className="imp-head">{t('web.imp_sub_detail')}</div>{detailEl()}{reliefEl()}</div>}
            {only === 'retex' && <div className="imp-block">{retexEl()}</div>}
            {only === 'pics' && <>{waitingEl()}<div className="imp-block"><div className="imp-head">{t('web.imp_proj_head')}</div>{projEl()}</div></>}
            {only === 'tex' && waitingEl()}
            {only === 'run' && <div className="imp-block"><div className="imp-head">{t('web.imp_sub_run')}</div>
              <div className="field-note">{t('web.imp_other_note')}</div>{symEl()}{unshadeEl()}</div>}
            {only && ['uv', 'pics', 'tex', 'detail', 'run'].includes(only) && applyEl()}
            {step === 'run' && !only && <>
            {waitingEl()}
            <div className="imp-block">
              <div className="imp-head">{t('web.imp_steps')}</div>
              <div className="field-note">{t('web.imp_step_run_note', Object.keys(st.pictures).length, st.brush3d || 0,
                t(opts.uv && char ? 'web.imp_step_run_uv_on' : 'web.imp_step_run_uv_off'))}</div>
              {projEl()}{symEl()}{reliefEl()}{detailEl()}{retexEl()}{unshadeEl()}
            </div>
            {applyEl(true)}
            </>}
            {step !== 'run' && !only && (() => {   // (on to the next step)
              const i = IMP_STEPS.findIndex(([id]) => id === step), next = IMP_STEPS[i + 1];
              return next ? <Button variant="light" onClick={() => toStep(next[0])}>{t('web.imp_next', t(next[1]))}</Button> : null;
            })()}
          </Stack>
        ) : <Text p="md" c="dimmed" size="sm">{t('web.no_drafts')}</Text>}
      </ScrollArea>
    </div>
  );
}
