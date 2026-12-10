// Models -> Take a kit apart: one GLB holding several separate objects (a Tripo kit sheet: mugs, bread and a platter
// laid out apart; ten relics) split into a model per object (web/kit_split.py: Blender in the heavy lane). The stage:
// the kit before it is split, then the numbered overview and a card per part - its name (the item's prompt.txt «Kit
// parts» suggests them), keep or drop it, «Join with...» for a stray piece (the kit split again with that join). The
// panel: the kit (the models folder's GLBs and the export's props, or any GLB - picked in Windows' own dialog, so its
// folder is known), the split, and saving the parts kept beside the source (<folder>/<the kit's file name>/<name>.glb) or in another
// folder chosen for the kit, each with its own small texture, and into export as items if asked.
import { useEffect, useRef, useState } from 'react';
import { Autocomplete, Button, Checkbox, Group, NumberInput, ScrollArea, SegmentedControl, Select, Stack, Text } from '@mantine/core';
import { useLocalStorage } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconCut, IconDeviceFloppy, IconUpload } from '@tabler/icons-react';
import { fileUrl, get, live, onTaskFinished, post, useStore } from '../api';
import { plain, useT } from '../i18n';
import Viewer3D from '../components/Viewer3D';
import LoadingVeil from '../components/LoadingVeil';
import ModelThumb from '../components/ModelThumb';
import { ZoomImage } from '../components/Zoom';
import { CAT_KEY } from './ModelCheck';
import { pickModel } from '../components/ModelPicker';

type Part = { part: string; glb: string; verts: number; size: number[]; kb: number; name: string; apart?: number };
// (saved: the parts taken out of this kit before, in its parts folder - a kit taken apart already is marked, so it is not
// split again by mistake)
type KitState = { src: string; out: string; out_default?: string; uploaded?: boolean; names: string[]; parts: Part[]; overview: string | null; work?: string; min_verts?: number; joins: string[][]; apart?: string[]; saved?: string[] };
type Src = { path: string; label: string; group: 'models' | 'export'; saved?: number };
type Edit = { name: string; keep: boolean };

const m2 = (x: number) => x.toFixed(2).replace('.', ',');

export default function KitSplit() {
  const t = useT();
  const [src, setSrc] = useLocalStorage<string | null>({ key: 'sf3d.kit_src', defaultValue: null });
  const [list, setList] = useState<{ models_dir: string | null; list: Src[] } | null>(null);
  const [st, setSt] = useState<KitState | null>(null);
  const [edits, setEdits] = useState<Record<string, Edit>>({});
  const [minVerts, setMinVerts] = useState<number | string>(40);
  const [ownTex, setOwnTex] = useLocalStorage({ key: 'sf3d.kit_own_tex', defaultValue: true });
  const [toExport, setToExport] = useLocalStorage({ key: 'sf3d.kit_export', defaultValue: false });
  const [cat, setCat] = useLocalStorage({ key: 'sf3d.kit_cat', defaultValue: 'prop' });
  const [saving, setSaving] = useState(false);
  // the armour's names, Russian -> English (web/armour_names.py): typed in Russian, a suggestion «наруч — bracer»
  // writes the English name - a file name keeps Latin letters only, and the fitting knows the body part by it
  const [dict, setDict] = useState<{ en: string; ru: string; alt: string[] }[]>([]);
  useEffect(() => { get<{ en: string; ru: string; alt: string[] }[]>('/api/kit/names').then(setDict).catch(() => setDict([])); }, []);
  const dictLabel = (d: { en: string; ru: string }) => `${d.ru} — ${d.en}`;
  const finished = useStore(live, (s) => s.finished);
  const busy = useStore(live, (s) => Object.values(s.tasks).some((x) => x.kind === 'kit' && x.meta?.src === st?.src && (x.status === 'running' || x.status === 'queued')));

  const loadList = () => get<{ models_dir: string | null; list: Src[] }>('/api/kit/sources').then(setList).catch(() => setList(null));
  // (a join or «Take apart» keeps the other parts' numbers: the names typed and «Keep» stay; a split anew starts over)
  const keepEdits = useRef(false);
  const load = (s: string | null, keep = false) => {
    if (!s) { setSt(null); return; }
    get<KitState>(`/api/kit/state?src=${encodeURIComponent(s)}`).then((x) => {
      setSt(x);
      setEdits((old) => Object.fromEntries(x.parts.map((p) => [p.part, (keep && old[p.part]) || { name: p.name, keep: true }])));
      if (x.min_verts) setMinVerts(x.min_verts);
    }).catch(() => setSt(null));
  };
  useEffect(() => { loadList(); }, [finished]);
  useEffect(() => { load(src); }, [src]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => onTaskFinished((tk) => {
    if (tk.kind !== 'kit') return;
    if (tk.status === 'error') notifications.show({ color: 'rust', title: tk.title, message: tk.error || '', autoClose: false });
    if (tk.status === 'done' && tk.meta?.src === st?.src) load(src, keepEdits.current);
  }), [st?.src, src]); // eslint-disable-line react-hooks/exhaustive-deps

  // (apart: the items whose pieces the rules joined are taken apart again - «Разделить на N» on a card)
  const split = (joins: string[][], apart: string[] = [], keep = true) => {
    keepEdits.current = keep;
    return src && post('/api/kit/split', { src, min_verts: Number(minVerts) || 40, joins, apart })
      .catch((e) => notifications.show({ color: 'rust', message: String(e) }));
  };
  // «Выбрать GLB…»: our picker (folders, the models as pictures, the chosen one in 3D) - the kit's real path, its parts
  // go beside it; its «С компьютера…» is Windows' own dialog for a file outside the app's folders
  const pickNative = async () => {
    const u = await pickModel({ key: 'kit', title: t('web.kit_pick_title') });
    if (u) setSrc(u.path);
  };
  // where the parts go: beside the kit (default) or a folder chosen in Windows' dialog, kept for this kit
  const setOut = (out: string | null) => src && post<KitState>('/api/kit/out', { src, out }).then((x) => setSt((o) => (o ? { ...o, out: x.out, out_default: x.out_default, saved: x.saved } : x)))
    .catch((e) => notifications.show({ color: 'rust', message: String(e) }));
  const chooseOut = async () => {
    try {
      const r = await post<{ path: string | null }>('/api/pick', { kind: 'dir', initial: st?.out || '', title: t('web.kit_out_pick') });
      if (r.path) setOut(r.path);
    } catch (e) { notifications.show({ color: 'rust', message: String(e) }); }
  };
  const save = async () => {
    if (!st || !src) return;
    setSaving(true);
    try {
      const parts = st.parts.map((p) => ({ part: p.part, name: edits[p.part]?.name || p.part, keep: edits[p.part]?.keep ?? true }));
      const r = await post<{ ok: boolean; out: string; saved: { name: string; kb: number }[]; exported: string[]; errors: string[] }>('/api/kit/save',
        { src, parts, own_tex: ownTex, to_export: toExport, category: cat });
      notifications.show({ color: r.ok ? 'patina' : 'rust', autoClose: r.errors.length ? false : 10000,
        message: [t('web.kit_saved', r.saved.length, r.out.replaceAll('/', '\\')), r.saved.map((x) => `${x.name} (${x.kb} КБ)`).join(', '),
          r.exported.length ? t('web.kit_exported', r.exported.join(', ')) : '', ...r.errors].filter(Boolean).join('\n') });
    } catch (e) { notifications.show({ color: 'rust', message: String(e) }); }
    setSaving(false);
    loadList();
    if (src) get<KitState>(`/api/kit/state?src=${encodeURIComponent(src)}`).then((x) => setSt((o) => (o ? { ...o, saved: x.saved } : x))).catch(() => {});
  };

  const all = list?.list || [];
  const item = (x: Src) => ({ value: x.path, label: x.label });
  const byPath = Object.fromEntries(all.map((x) => [x.path, x]));
  // (a kit's line: its picture, its path and, when it was taken apart already, a mark under the path - the path is
  // long and cut short, a mark after it was cut off)
  const kitOption = ({ option }: { option: { value: string; label: string } }) => {
    const x = byPath[option.value];
    return (
      <Group gap={10} wrap="nowrap" w="100%">
        <ModelThumb path={option.value} size={64} zoom />
        <Stack gap={2} style={{ minWidth: 0, flex: 1 }}>
          <Text size="sm" truncate title={option.label}>{option.label}</Text>
          {x?.saved ? <Text size="xs" fw={600} c="patina.4">✓ {t('web.kit_done_mark', x.saved)}</Text> : null}
        </Stack>
      </Group>);
  };
  const data = [
    { group: list?.models_dir ? list.models_dir.replaceAll('/', '\\') : t('web.kit_models'), items: all.filter((x) => x.group === 'models').map(item) },
    { group: 'export', items: all.filter((x) => x.group === 'export').map(item) },
  ].filter((g) => g.items.length);
  const done = st?.src === src ? st?.saved || [] : [];
  const custom = !!st && !!st.out_default && st.out !== st.out_default;
  const known = all.some((x) => x.path === src);
  if (src && !known) data.unshift({ group: t('web.kit_uploaded'), items: [{ value: src, label: src.split('/').pop() || src }] });
  const parts = st?.parts || [];
  const kept = parts.filter((p) => edits[p.part]?.keep ?? true).length;

  return (
    <div className="work two">
      <div className="stage plainstage kit-stage">
        {parts.length > 0 && st ? (
          <ScrollArea className="gallery">
            <div className="stage-line">{t('web.kit_parts_here')}</div>
            {st.overview && <div className="kit-overview"><ZoomImage src={st.overview} url={fileUrl(st.overview, st.work)} caption={t('web.kit_overview')} fit="contain" /></div>}
            <div className="kit-grid">
              {parts.map((p) => {
                const e = edits[p.part] || { name: p.name, keep: true };
                const set = (x: Partial<Edit>) => setEdits({ ...edits, [p.part]: { ...e, ...x } });
                return (
                  <div key={p.part} className={'kit-card' + (e.keep ? '' : ' off')}>
                    <Group gap={8} wrap="nowrap" align="flex-start">
                      <ModelThumb path={p.glb} size={110} zoom />
                      <Stack gap={4} style={{ flex: 1, minWidth: 0 }}>
                        <Group gap={6} wrap="nowrap" justify="space-between">
                          <Text size="sm" fw={700}>{p.part.slice(-2)}</Text>
                          <Checkbox size="xs" label={t('web.kit_keep')} checked={e.keep} onChange={(ev) => set({ keep: ev.currentTarget.checked })} />
                        </Group>
                        <Autocomplete size="xs" aria-label={t('web.kit_name')} value={e.name} onChange={(v) => { const d = dict.find((x) => dictLabel(x) === v); set({ name: d ? d.en : v }); }}
                          data={dict.map(dictLabel)} limit={8} comboboxProps={{ width: 260 }}
                          filter={({ options, search }) => { const q = search.trim().toLowerCase(); if (!q) return options;
                            return (options as { value: string; label: string }[]).filter((o) => { const d = dict.find((x) => dictLabel(x) === o.value);
                              return !!d && [d.ru, d.en, ...d.alt].some((w) => w.startsWith(q) || q.startsWith(w)); }); }} />
                        <Text size="xs" c="dimmed">{t('web.kit_info', p.verts, m2(p.size[0]), m2(p.size[1]), m2(p.size[2]), p.kb)}</Text>
                        <Select size="xs" placeholder={t('web.kit_join')} value={null} disabled={busy} clearable={false} comboboxProps={{ withinPortal: true }}
                          data={parts.filter((x) => x.part !== p.part).map((x) => ({ value: x.part, label: `${x.part.slice(-2)} · ${edits[x.part]?.name || x.name}` }))}
                          onChange={(v) => v && split([...(st.joins || []), [p.part, v]], st.apart || [])} />
                        {(p.apart || 0) > 0 && <Button size="compact-xs" variant="light" leftSection={<IconCut size={12} />} disabled={busy} title={t('web.kit_apart_tip')}
                          onClick={() => split(st.joins || [], [...(st.apart || []), p.part])}>{t('web.kit_apart', (p.apart || 0) + 1)}</Button>}
                      </Stack>
                    </Group>
                  </div>);
              })}
            </div>
          </ScrollArea>
        ) : (
          <div className="stage">
            <Viewer3D url={src ? fileUrl(src) : null} empty={t('web.kit_none_src')} />
            {src && <div className="stage-note">{plain(t('web.kit_what')).split(/(?<=[.!?])\s/)[0]}</div>}
          </div>)}
        {busy && <LoadingVeil text={t('web.kit_busy')} />}
      </div>
      <ScrollArea className="panel"><Stack gap="sm" p="sm">
        <div className="panel-title">{t('web.step_kit')}</div>
        <Group gap={8} wrap="nowrap" align="flex-end">
          {src && <ModelThumb path={src} size={56} zoom />}
          <Select style={{ flex: 1 }} label={t('web.kit_src')} placeholder={t('web.kit_pick_ph')} searchable value={src} data={data}
            onChange={(v) => setSrc(v)} renderOption={kitOption} comboboxProps={{ width: 420, position: 'bottom-end' }} maxDropdownHeight={520}
            nothingFoundMessage={t('web.nothing_found')} />
        </Group>
        <Button size="xs" variant="default" leftSection={<IconUpload size={14} />} onClick={pickNative}>{t('web.kit_upload')}</Button>
        <div className="field-note">{t('web.kit_what')}</div>
        {done.length > 0 && st && (
          <div className="kit-done">
            <Text size="sm" fw={600} c="patina.4">✓ {t('web.kit_done', done.length)}</Text>
            <Text size="xs" c="dimmed">{st.out.replaceAll('/', '\\')}: {done.join(', ')}</Text>
          </div>)}
        <Button leftSection={<IconCut size={16} />} disabled={!src || busy} loading={busy} onClick={() => split([], [], false)}>{parts.length ? t('web.kit_again') : t('web.kit_go')}</Button>
        <details className="files">
          <summary>{t('web.kit_adv')}</summary>
          <NumberInput mt={6} size="xs" label={t('web.kit_min')} value={minVerts} min={1} max={5000} step={10} onChange={setMinVerts} />
          {st?.joins?.length ? <Text size="xs" c="dimmed" mt={4}>{t('web.kit_joins', st.joins.map((j) => `${j[0].slice(-2)}→${j[1].slice(-2)}`).join(', '))}</Text> : null}
        </details>
        {parts.length > 0 && st && <>
          <Text size="sm" fw={600} mt="xs">{t('web.kit_out_title')}</Text>
          <SegmentedControl size="xs" fullWidth value={custom ? 'other' : 'beside'} onChange={(v) => (v === 'beside' ? setOut(null) : chooseOut())}
            data={[{ value: 'beside', label: st.uploaded ? t('web.kit_out_work') : t('web.kit_out_beside') }, { value: 'other', label: t('web.kit_out_other') }]} />
          <div className="field-note">{t('web.kit_out', st.out.replaceAll('/', '\\'))}{st.uploaded && !custom ? ' ' + t('web.kit_out_uploaded') : ''}</div>
          {custom && <Button size="compact-xs" variant="subtle" onClick={chooseOut}>{t('web.kit_out_change')}</Button>}
          <Checkbox size="sm" label={t('web.kit_own_tex')} checked={ownTex} onChange={(e) => setOwnTex(e.currentTarget.checked)} />
          <Checkbox size="sm" label={t('web.kit_export')} checked={toExport} onChange={(e) => { setToExport(e.currentTarget.checked); if (e.currentTarget.checked) setOwnTex(true); }} />
          {toExport && <Select size="xs" label={t('web.mat_add_cat')} value={cat} allowDeselect={false} onChange={(v) => v && setCat(v)}
            data={['prop', 'item', 'armor', 'building', 'vegetation'].map((c) => ({ value: c, label: t(CAT_KEY[c] || c) }))} />}
          <Button leftSection={<IconDeviceFloppy size={16} />} disabled={busy || !kept} loading={saving} onClick={save}>{t('web.kit_save', kept)}</Button>
        </>}
      </Stack></ScrollArea>
    </div>
  );
}
