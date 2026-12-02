// Equipment → Workshop, the two other ways to a piece: «A finished piece (GLB)» — the markup editor's armour mode
// («Броня»: place a GLB piece on the character and put it on), and «Off a dressed model» — a dressed model split into
// segments, each given a slot, the set carried onto the character's body in parts.
import { useEffect, useState, type ReactNode } from 'react';
import { Button, FileButton, Group, Loader, ScrollArea, SegmentedControl, Select, Stack, Text, TextInput, useMantineColorScheme } from '@mantine/core';
import { useLocalStorage } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconUpload } from '@tabler/icons-react';
import { live, onTaskFinished, post, upload, useStore } from '../api';
import { plain, useT } from '../i18n';
import { asCharacter, useCurrent, useObjects } from '../objects';
import EditorFrame from '../components/EditorFrame';
import { ZoomImage } from '../components/Zoom';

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
  const twins = useObjects().characters.filter((c) => c.landmark);
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [n, setN] = useState(0);   // (the frame opened anew after a preparation)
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
      <Group gap="sm" p="xs" wrap="nowrap" style={{ borderBottom: '1px solid var(--line, #333a42)' }}>
        {pick}
        <FileButton accept=".glb" onChange={async (f) => { if (!f) return; const [u] = await upload([f]); setModel(u); }}>
          {(b) => <Button {...b} size="xs" variant="default" leftSection={<IconUpload size={14} />}>{model ? model.name : t('web.knife_upload')}</Button>}
        </FileButton>
        <Select size="xs" w={240} value={twin} onChange={(v) => setTwin(v || '')} allowDeselect={false} title={plain(t('web.knife_twin_tip'))}
          aria-label={plain(t('web.knife_twin'))} placeholder={plain(t('web.knife_twin'))}
          data={[{ value: '', label: plain(t('web.knife_twin_none')) }, ...twins.map((c) => ({ value: c.id, label: `${plain(t('web.knife_twin'))}: ${c.name}` }))]} />
        {busy && <Group gap={6} wrap="nowrap"><Loader size="xs" /><Text size="xs" c="dimmed">{t('web.knife_preparing')}</Text></Group>}
        {!id && <Text size="xs" c="ember.3">{t('web.need_character')}</Text>}
      </Group>
      {model && ready ? <EditorFrame src={src} title={t('web.knife_knife')} />
        : <div className="placeholder"><Text size="sm" c="dimmed" maw={560} ta="center">{t('web.knife_note')}</Text></div>}
    </div>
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
        <FileButton accept=".glb" onChange={async (f) => { if (!f) return; const [u] = await upload([f]); setModel(u); setScan(null); setResult([]); doScan(u); }}>
          {(b) => <Button {...b} variant="default" leftSection={<IconUpload size={16} />} loading={busyScan}>{model ? model.name : t('ui.glb_of_the_dressed_model_with')}</Button>}
        </FileButton>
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
