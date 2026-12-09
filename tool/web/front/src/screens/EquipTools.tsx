// Equipment → Workshop, the two other ways to a piece: «A finished piece (GLB)» — the markup editor's armour mode
// («Броня»: place a GLB piece on the character and put it on), and «Off a dressed model» — a dressed model split into
// segments, each given a slot, the set carried onto the character's body in parts.
import { useEffect, useState, type ReactNode } from 'react';
import { Button, Group, Loader, ScrollArea, SegmentedControl, Select, Stack, Text, TextInput, useMantineColorScheme } from '@mantine/core';
import { useLocalStorage } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconArrowRight, IconUpload } from '@tabler/icons-react';
import { get, live, onTaskFinished, post, useStore } from '../api';
import { plain, useT } from '../i18n';
import { asCharacter, useCurrent, useObjects } from '../objects';
import EditorFrame from '../components/EditorFrame';
import { ZoomImage } from '../components/Zoom';
import ModelThumb, { objThumb, thumbOption } from '../components/ModelThumb';
import { pickModel } from '../components/ModelPicker';

export function WearPanel({ ids }: { ids: string[] }) {
  const t = useT();
  const { colorScheme } = useMantineColorScheme();
  const cur = useCurrent();
  const id = asCharacter(cur) ? cur.id : undefined;
  if (!id) return <div className="placeholder"><Text c="ember.3">{t('web.need_character')}</Text></div>;
  return <EditorFrame src={`/editor/wear?id=${encodeURIComponent(id)}&theme=${colorScheme}`} fields={[ids[0], ids[2]]} title={t('web.eq_ready_glb')}
    go={[{ id: ids[1], field: ids[0], onGo: (text) => post('/api/char/wear', JSON.parse(text)) }]} />;
}

interface Seg { name: string; slot: string; title: string }

// «Off a dressed model» splits the model either by Tripo's Smart Segment parts (TripoSegments) or by hand with the knife
// (KnifePanel: tool/knife_editor.html in a frame — discs through three points, the parts kept by a click, the edge
// cleaned, the piece put on the current character or kept as a finished piece).
export function OutfitPanel() {
  const t = useT();
  const [way, setWay] = useLocalStorage<'tripo' | 'knife'>({ key: 'sf3d.outfit_way', defaultValue: 'knife' });
  const pick = (
    <SegmentedControl size="xs" value={way} onChange={(v) => setWay(v as 'tripo' | 'knife')}
      data={[{ value: 'knife', label: t('web.knife_knife') }, { value: 'tripo', label: t('web.knife_tripo') }]} />);
  return way === 'knife' ? <KnifePanel pick={pick} /> : <TripoSegments pick={pick} />;
}

function KnifePanel({ pick }: { pick: ReactNode }) {
  const t = useT();
  const { colorScheme } = useMantineColorScheme();
  const cur = useCurrent();
  const id = asCharacter(cur) ? cur.id : '';
  const [model, setModel] = useLocalStorage<{ name: string; path: string } | null>({ key: 'sf3d.knife_model', defaultValue: null });
  // (the same character bare, rigged by landmarks: the dressed model put onto it, no UniRig - tool/blender_outfit_twin.py)
  const [twin, setTwin] = useLocalStorage<string>({ key: 'sf3d.knife_twin', defaultValue: '' });
  const objs = useObjects();
  const twins = objs.characters.filter((c) => c.landmark);
  const byId = (x: string) => objs.characters.find((o) => o.id === x);
  // the dressed models the knife worked on before: picked again here, with their pictures (no file dialog)
  const [recent, setRecent] = useState<{ name: string; path: string; light: string }[]>([]);
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [n, setN] = useState(0);   // (the frame opened anew after a preparation)
  useEffect(() => { get<typeof recent>('/api/knife/recent').then(setRecent).catch(() => setRecent([])); }, [ready]);
  const prepare = async (m: { name: string; path: string }) => {
    setReady(false); setBusy(true);
    try {
      const r = await post<{ ready?: boolean; task?: { id: string } }>('/api/knife/prepare', { model: m.path, twin: twin || undefined });
      if (r.ready) { setReady(true); setBusy(false); setN((x) => x + 1); }
    } catch (e) { setBusy(false); notifications.show({ color: 'rust', message: String(e) }); }
  };
  useEffect(() => onTaskFinished((tk) => {
    if (tk.meta?.what !== 'knife_prep') return;
    setBusy(false);
    if (tk.status === 'done') { setReady(true); setN((x) => x + 1); }
    if (tk.status === 'error') notifications.show({ color: 'rust', title: tk.title, message: tk.error || '' });
  }), []);
  useEffect(() => { if (model) prepare(model); }, [model?.path, twin]); // eslint-disable-line react-hooks/exhaustive-deps
  const src = model ? `/editor/knife?model=${encodeURIComponent(model.path)}&id=${encodeURIComponent(id)}&theme=${colorScheme}&n=${n}` : '';
  return (
    <div style={{ flex: 1, display: 'flex', flexDirection: 'column', minHeight: 0 }}>
      {/* the three choices as the work goes: what is cut -> its skeleton -> for whom */}
      <div className="kf-flow">
        <div className="kf-way">{pick}</div>
        <div className={'kf-card' + (model ? ' done' : '')}>
          <div className="kf-head"><span className="kf-num">1</span>{t('web.kf_what')}</div>
          <div className="kf-note">{t('web.kf_what_note')}</div>
          <div className="kf-thumb-row">
            {model && <ModelThumb path={model.path} alt={[recent.find((r) => r.path === model.path)?.light]} size={56} zoom />}
            <Button size="xs" variant={model ? 'default' : 'filled'} leftSection={<IconUpload size={14} />} maw="100%" style={{ minWidth: 0 }}
              onClick={async () => { const u = await pickModel({ key: 'knife', title: t('web.knife_upload') }); if (u) setModel(u); }}>
              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{model ? model.name : t('web.knife_upload')}</span></Button>
          </div>
          {recent.filter((r) => r.path !== model?.path).length > 0 && <>
            <div className="kf-note">{t('web.kf_recent')}</div>
            <div className="kf-recent">{recent.filter((r) => r.path !== model?.path).map((r) => (
              <button key={r.path} type="button" title={r.name} onClick={() => setModel({ name: r.name, path: r.path })}>
                <ModelThumb path={r.path} alt={[r.light]} size={40} zoom /></button>))}</div></>}
        </div>
        <IconArrowRight className="kf-arrow" size={18} />
        <div className="kf-card done">
          <div className="kf-head"><span className="kf-num">2</span>{t('web.kf_bones')}</div>
          <div className="kf-note">{t('web.kf_bones_note')}</div>
          {twin && byId(twin) && <ModelThumb {...objThumb(byId(twin))} size={56} zoom />}
          <Select size="xs" value={twin} renderOption={thumbOption(byId)} onChange={(v) => setTwin(v || '')} allowDeselect={false} title={plain(t('web.knife_twin_tip'))}
            aria-label={plain(t('web.knife_twin'))} comboboxProps={{ withinPortal: true, width: 400 }} maxDropdownHeight={520}
            data={[{ value: '', label: plain(t('web.knife_twin_none')) }, ...twins.map((c) => ({ value: c.id, label: `${plain(t('web.knife_twin'))}: ${c.name}` }))]} />
        </div>
        <IconArrowRight className="kf-arrow" size={18} />
        <div className={'kf-card' + (id ? ' done' : '')}>
          <div className="kf-head"><span className="kf-num">3</span>{t('web.kf_for')}</div>
          <div className="kf-note">{t('web.kf_for_note')}</div>
          {id && byId(id) && <ModelThumb {...objThumb(byId(id))} size={56} zoom />}
          <Select size="xs" value={id || null} renderOption={thumbOption(byId, (o) => o.tags)} placeholder={plain(t('web.kf_pick_char'))} onChange={(v) => v && objs.choose(v)} allowDeselect={false}
            comboboxProps={{ withinPortal: true, width: 400 }} maxDropdownHeight={520} data={objs.characters.map((c) => ({ value: c.id, label: c.name }))} searchable />
        </div>
        {busy && <Group gap={6} wrap="nowrap" className="kf-busy"><Loader size="xs" /><Text size="xs" c="dimmed">{t('web.knife_preparing')}</Text></Group>}
      </div>
      {model && ready ? <EditorFrame src={src} title={t('web.knife_knife')} />
        : <div className="placeholder"><Stack align="center" gap="md" maw={760}><KnifeScheme /><Text size="sm" c="dimmed" ta="center">{t('web.knife_note')}</Text></Stack></div>}
    </div>
  );
}

const wrap = (s: string, n: number) => {   // (a caption in lines of about n letters)
  const out: string[] = [];
  for (const w of s.split(' ')) { const last = out[out.length - 1]; if (last && (last + ' ' + w).length <= n) out[out.length - 1] = last + ' ' + w; else out.push(w); }
  return out;
};
// the knife's way as a picture: the dressed model -> a disc through three points cuts it -> the piece kept -> on the
// character (or kept as a finished piece)
function KnifeScheme() {
  const t = useT();
  const fig = (x: number, cloth: boolean) => (   // (a figure: head, body, arms, legs; the dressed one in its tunic)
    <g transform={`translate(${x},0)`}>
      <circle cx="40" cy="22" r="11" fill="var(--kf-skin)" />
      <rect x="26" y="35" width="28" height="42" rx="7" fill={cloth ? 'var(--kf-cloth)' : 'var(--kf-skin)'} />
      <rect x="8" y="38" width="18" height="8" rx="4" fill={cloth ? 'var(--kf-cloth)' : 'var(--kf-skin)'} />
      <rect x="54" y="38" width="18" height="8" rx="4" fill={cloth ? 'var(--kf-cloth)' : 'var(--kf-skin)'} />
      <rect x="28" y="76" width="10" height="36" rx="4" fill="var(--kf-skin)" /><rect x="42" y="76" width="10" height="36" rx="4" fill="var(--kf-skin)" />
    </g>);
  const arrow = (x: number) => <path d={`M${x} 62 h26 m-7 -6 l7 6 l-7 6`} stroke="var(--kf-line)" strokeWidth="2" fill="none" strokeLinecap="round" />;
  return (
    <svg className="kf-scheme" viewBox="0 0 680 168" role="img" aria-label={[t('web.kf_s1'), t('web.kf_s2'), t('web.kf_s3'), t('web.kf_s4')].join(' → ')}>
      {fig(20, true)}
      {arrow(120)}
      {fig(170, true)}
      <ellipse cx="210" cy="72" rx="44" ry="9" fill="none" stroke="var(--kf-knife)" strokeWidth="2.5" strokeDasharray="5 4" />
      {[[168, 70], [210, 81], [252, 70]].map(([x, y]) => <circle key={x} cx={x} cy={y} r="4" fill="var(--kf-knife)" />)}
      {arrow(270)}
      <g transform="translate(330,0)">
        <rect x="26" y="35" width="28" height="38" rx="7" fill="var(--kf-cloth)" />
        <rect x="8" y="38" width="18" height="8" rx="4" fill="var(--kf-cloth)" /><rect x="54" y="38" width="18" height="8" rx="4" fill="var(--kf-cloth)" />
      </g>
      {arrow(430)}
      {fig(480, false)}
      <g transform="translate(480,0)" opacity=".9">
        <rect x="26" y="35" width="28" height="38" rx="7" fill="var(--kf-cloth)" />
        <rect x="8" y="38" width="18" height="8" rx="4" fill="var(--kf-cloth)" /><rect x="54" y="38" width="18" height="8" rx="4" fill="var(--kf-cloth)" />
      </g>
      {[[t('web.kf_s1'), 60], [t('web.kf_s2'), 210], [t('web.kf_s3'), 370], [t('web.kf_s4'), 540]].map(([s, x]) => (
        <text key={x as number} x={x as number} y="134" textAnchor="middle" className="kf-cap">
          {wrap(s as string, 22).map((ln, i) => <tspan key={i} x={x as number} dy={i ? 14 : 0}>{ln}</tspan>)}</text>))}
    </svg>
  );
}

function TripoSegments({ pick }: { pick: ReactNode }) {
  const t = useT();
  const cur = useCurrent();
  const id = asCharacter(cur) ? cur.id : undefined;
  const [model, setModel] = useState<{ name: string; path: string } | null>(null);
  const [scan, setScan] = useState<{ log: string; pics: { path: string; caption: string }[]; segs: Seg[]; set_name: string; slots: string[] } | null>(null);
  const [busyScan, setBusyScan] = useState(false);
  const [result, setResult] = useState<{ path: string; caption: string }[]>([]);
  const running = useStore(live, (s) => Object.values(s.tasks).some((x) => x.meta?.what === 'outfit' && (x.status === 'running' || x.status === 'queued')));
  useEffect(() => onTaskFinished((tk) => {
    if (tk.meta?.what !== 'outfit') return;
    if (tk.status === 'done') { setResult(tk.result?.pics || []); notifications.show({ color: 'patina', message: tk.title }); }
    if (tk.status === 'error') notifications.show({ color: 'rust', title: tk.title, message: tk.error || '' });
  }), []);
  if (!id) return <div className="placeholder"><Text c="ember.3">{t('web.need_character')}</Text></div>;
  const doScan = async (m: { name: string; path: string }) => {
    setBusyScan(true);
    try { setScan(await post('/api/outfit/scan', { model: m.path })); } finally { setBusyScan(false); }
  };
  const pics = result.length ? result : scan?.pics || [];
  return (
    <div className="work two" style={{ flex: 1 }}>
      <ScrollArea className="stage plainstage">
        {pics.length ? <div className="gallery-grid">{pics.map((p) => (
          <div key={p.path} className="gal-item"><ZoomImage src={p.path} group={pics.map((x) => x.path)} captions={pics.map((x) => x.caption)} fit="contain" radius="sm" /><Text size="xs" c="dimmed" ta="center" truncate>{p.caption}</Text></div>))}</div>
          : <Text className="viewer-empty">{plain(t('ui.generate_the_same_character_in_the'))}</Text>}
      </ScrollArea>
      <ScrollArea className="panel"><Stack gap="sm" p="sm">
        <div className="panel-title">{t('web.eq_outfit')}</div>
        {pick}
        <Button variant="default" leftSection={<IconUpload size={16} />} loading={busyScan}
          onClick={async () => { const u = await pickModel({ key: 'outfit', title: t('ui.glb_of_the_dressed_model_with') }); if (!u) return; setModel(u); setScan(null); setResult([]); doScan(u); }}>
          {model ? model.name : t('ui.glb_of_the_dressed_model_with')}</Button>
        {scan && <div className="field-note">{plain(scan.log)}</div>}
        {scan && <TextInput label={t('ui.set_name_folder_in_equipment')} value={scan.set_name} onChange={(e) => setScan({ ...scan, set_name: e.currentTarget.value })} />}
        {scan?.segs.map((s, i) => (
          <Select key={s.name} size="xs" label={s.title} value={s.slot} allowDeselect={false} data={scan.slots}
            onChange={(v) => setScan({ ...scan, segs: scan.segs.map((x, k) => (k === i ? { ...x, slot: v || x.slot } : x)) })} />))}
        {scan && (
          <Group>
            <Button disabled={running || !cur?.parts} onClick={() => post('/api/outfit/run', { id, model: model!.path, set_name: scan.set_name, names: scan.segs.map((s) => s.name), slots: scan.segs.map((s) => s.slot) })}>
              {t('ui.transfer_the_set')}</Button>
          </Group>)}
        {!cur?.parts && <div className="field-note">{t('web.outfit_needs_parts')}</div>}
      </Stack></ScrollArea>
    </div>
  );
}
