// Environment (surfaces, effects, dungeons, destructibles), Models → Reference and Models → Model materials: each a
// panel of the former Gradio tab's settings on the right and its pictures (or the model) on the stage; long jobs are tasks.
import { useEffect, useState } from 'react';
import { Anchor, Button, Checkbox, List, ColorInput, FileButton, Group, Image, NumberInput, ScrollArea, Select, Slider, Stack, Switch,
  Text, TextInput, Textarea, Tooltip, CloseButton, ActionIcon, Modal, UnstyledButton } from '@mantine/core';
import { useLocalStorage } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconPhotoPlus, IconRefresh, IconTrash, IconUpload } from '@tabler/icons-react';
import { fileUrl, get, live, onTaskFinished, post, upload, useStore } from '../api';
import { plain, useT } from '../i18n';
import type { Route } from '../nav';
import Viewer3D from '../components/Viewer3D';
import LoadingVeil from '../components/LoadingVeil';
import { ZoomButton, ZoomImage, zoom } from '../components/Zoom';
import ModelThumb, { assetOption } from '../components/ModelThumb';
import { CAT_KEY } from './ModelCheck';
import { pickModel } from '../components/ModelPicker';

// a button waiting for the server's answer: it spins meanwhile (one can see it was pressed), a failure shows
function useWait(): [boolean, (f: () => Promise<void>) => Promise<void>] {
  const [on, setOn] = useState(false);
  const run = async (f: () => Promise<void>) => {
    setOn(true);
    try { await f(); } catch (e) { notifications.show({ color: 'rust', message: String(e) }); } finally { setOn(false); }
  };
  return [on, run];
}

type Pic = { path: string; caption: string };
interface Opts {
  providers: { id: string; key: string; ok: boolean; model: string | null }[]; ref_cats: { id: string; key: string }[]; fx: { id: string; key: string }[]; views: { id: string; key: string }[];
  materials: string[]; kit_sample: string; assets: string[]; mat_assets: string[]; mat_choices: { id: string; label: string }[];
  has_key: boolean; style: { text: string; refs: string[] | null };
  spent: Spent;
}
interface Spent { total: number; n: number; model_total: number; model_n: number; last: number | null; since: string | null }
const usd = (x: number | null | undefined) => (x == null ? '—' : x < 0.01 && x > 0 ? x.toFixed(4) : x.toFixed(2));

// OpenRouter's money: the pictures counted here (each answer's own cost) and the key's total at OpenRouter
function OpenRouterSpent({ o }: { o: Opts }) {
  const t = useT();
  const finished = useStore(live, (s) => s.finished);
  const [k, setK] = useState<{ key: { usage: number | null; limit: number | null; limit_remaining: number | null } | null; key_error: string | null } | null>(null);
  useEffect(() => { get<typeof k>('/api/ref/spent').then(setK).catch(() => setK(null)); }, [finished]); // eslint-disable-line react-hooks/exhaustive-deps
  const s = o.spent;
  const model = o.providers.find((p) => p.id === 'openrouter')?.model || '';
  return (
    <div className="field-note" style={{ marginTop: 4 }}>
      <div>{s.model_n ? t('web.spent_here', model, usd(s.model_total), s.model_n, usd(s.last)) : t('web.spent_here_none', model)}
        {s.since ? ` (${t('web.spent_since', s.since.replace('T', ' ').slice(0, 16))})` : ''}</div>
      {k?.key && k.key.usage != null && <div>{t('web.spent_key', usd(k.key.usage))}
        {k.key.limit != null && k.key.limit_remaining != null ? `, ${t('web.spent_key_left', usd(k.key.limit_remaining), usd(k.key.limit))}` : ''}</div>}
      {k?.key_error && <div style={{ color: 'var(--mantine-color-yellow-5)' }}>{t('web.spent_key_err', k.key_error)}</div>}
    </div>
  );
}

// the «category/name» pickers' files (each name's GLB: thumbnails, the «where» line) and the categories a GLB can be added to
type AssetPaths = { mat: Record<string, string>; export: Record<string, string>; export_dir: string; categories: string[] };
function useAssetPaths(): [AssetPaths | null, () => Promise<AssetPaths>] {
  const finished = useStore(live, (s) => s.finished);
  const [a, setA] = useState<AssetPaths | null>(null);
  const load = () => get<AssetPaths>('/api/models/asset_paths').then((x) => { setA(x); return x; });
  useEffect(() => { load().catch(() => setA(null)); }, [finished]); // eslint-disable-line react-hooks/exhaustive-deps
  return [a, load];
}

function useOpts() {
  const finished = useStore(live, (s) => s.finished);
  const [o, setO] = useState<Opts | null>(null);
  useEffect(() => { get<Opts>('/api/env/options').then(setO); }, [finished]);
  return o;
}

// the pictures the last task of these jobs made (and its extra result)
function useJobResult(jobs: string[]) {
  const [res, setRes] = useState<any>(null);
  useEffect(() => onTaskFinished((tk) => {
    if (tk.kind !== 'env' || !jobs.includes(tk.meta?.job)) return;
    if (tk.status === 'error') notifications.show({ color: 'rust', title: tk.title, message: tk.error || '' });
    if (tk.status === 'done') { setRes({ ...tk.result, job: tk.meta?.job }); notifications.show({ color: 'patina', message: tk.title }); }
  }), [jobs.join()]); // eslint-disable-line react-hooks/exhaustive-deps
  return [res, setRes] as const;
}

// what the step made last (web/env_last.py: the dungeon kit, a surface, flipbooks, a destructible) - on the stage
// until a run brings a new result, so a step that has made something never shows an empty stage; asked again after one
type Last = { name: string; when: string; dir: string; model: string | null; pics: Pic[] };
function useLast(what: string, res: unknown): Last | null {
  const [l, setL] = useState<Last | null>(null);
  useEffect(() => { get<Last>(`/api/env/last?what=${what}`).then((x) => setL(x && x.name ? x : null)).catch(() => setL(null)); }, [what, res]);
  return l;
}
// the step's description and «shown: the last result» as a line over (or above) what is shown, not instead of it
function LastLine({ text, last, over }: { text: string; last: Last; over?: boolean }) {
  const t = useT();
  const first = text.split(/(?<=[.!?])\s/)[0];   // (a small line: the description's first sentence)
  return <div className={over ? 'stage-note' : 'stage-line'}>{first}<br /><b>{t('web.env_last', last.name, last.when)}</b></div>;
}

function useBusy(jobs: string[]) {
  return useStore(live, (s) => Object.values(s.tasks).some((x) => x.kind === 'env' && jobs.includes(x.meta?.job) && (x.status === 'running' || x.status === 'queued')));
}

export function Gallery({ pics, empty, onPick, picked, actions, head }: { pics: Pic[]; empty: string; onPick?: (p: Pic) => void; picked?: string | null;
  actions?: (p: Pic) => React.ReactNode; head?: React.ReactNode }) {
  if (!pics.length) return <Text className="viewer-empty">{empty}</Text>;
  return (
    <ScrollArea className="gallery">
      {head}
      <div className="gallery-grid">
        {pics.map((p, i) => (
          <UnstyledButton key={p.path} className={'gal-item' + (picked === p.path ? ' on' : '')}
            onClick={() => (onPick ? onPick(p) : zoom(pics.map((x) => ({ src: x.path, caption: x.caption })), i))}>
            <Image src={fileUrl(p.path)} fit="contain" radius="sm" className={onPick ? '' : 'zoomable'} />
            {onPick && <ZoomButton list={pics.map((x) => x.path)} at={i} />}
            {actions && <div className="gal-actions" onClick={(e) => e.stopPropagation()}>{actions(p)}</div>}
            {p.caption && <Text size="xs" c="dimmed" ta="center" truncate>{p.caption}</Text>}
          </UnstyledButton>))}
      </div>
    </ScrollArea>
  );
}

// «Settings → Picture providers», opened from a provider list (the section scrolled to and lit)
export const openProviders = () => {
  try { localStorage.setItem('sf3d.settings_focus', 'providers'); } catch { /* (no storage: the settings open at the top) */ }
  location.hash = '#settings';
};

// the picture provider: a list with each one's state (Codex found, the key set, the model), the last item opening the
// providers' settings
const Provider = ({ o, value, onChange }: { o: Opts; value: string; onChange: (v: string) => void }) => {
  const t = useT();
  const cur = o.providers.find((p) => p.id === value) ?? o.providers[0];
  const name = (p: Opts['providers'][number]) => (p.id === 'codex' ? t('web.prov_codex') : t('web.prov_openrouter', p.model || ''))
    + (p.ok ? '' : ` — ${t(p.id === 'codex' ? 'web.prov_no_codex_short' : 'web.prov_no_key_short')}`);
  return (
    <div>
      <Select label={t('ui.generate_with')} value={cur.id} allowDeselect={false} comboboxProps={{ withinPortal: true }}
        data={[...o.providers.map((p) => ({ value: p.id, label: name(p) })), { value: '__add', label: t('web.prov_add') }]}
        onChange={(v) => { if (v === '__add') openProviders(); else if (v) onChange(v); }} />
      {!cur.ok && <Text size="xs" c="yellow.5" mt={4}>{t(cur.id === 'codex' ? 'web.prov_no_codex' : 'web.prov_no_key')}{' '}
        <Anchor size="xs" component="button" type="button" onClick={openProviders}>{t('web.prov_settings')}</Anchor></Text>}
      {cur.id === 'openrouter' && cur.ok && o.spent && <OpenRouterSpent o={o} />}
      <div className="field-note" style={{ marginTop: 4 }}>{t('web.ext_service')}</div>
    </div>
  );
};

function Sl({ label, value, min, max, step, onChange }: { label: string; value: number; min: number; max: number; step: number; onChange: (v: number) => void }) {
  return (<div><Group justify="space-between"><Text size="xs">{label}</Text><Text size="xs" c="dimmed">{value}</Text></Group>
    <Slider size="sm" min={min} max={max} step={step} value={value} onChange={onChange} label={null} /></div>);
}

async function upOne(f: File | null) { if (!f) return null; const [u] = await upload([f]); return u; }

export function Surfaces() {
  const t = useT();
  const o = useOpts();
  const [p, setP] = useLocalStorage({ key: 'sf3d.surface', defaultValue: { provider: 'codex', desc: '', tile: 4, strength: 1, size: '1024', name: '' } });
  const [own, setOwn] = useState<{ name: string; path: string } | null>(null);
  const [res] = useJobResult(['surface']);
  const busy = useBusy(['surface']);
  const last = useLast('surface', res);
  if (!o) return null;
  return (
    <div className="work two">
      <div className="stage plainstage">
        <Gallery pics={res?.pics || last?.pics || []} empty={plain(t('ui.a_seamless_material_for_terrain'))}
          head={!res && last && <LastLine text={plain(t('ui.a_seamless_material_for_terrain'))} last={last} />} /></div>
      <ScrollArea className="panel"><Stack gap="sm" p="sm">
        <div className="panel-title">{t('web.step_surfaces')}</div>
        <Textarea label={t('ui.surface')} placeholder={t('ui.for_example_an_old_cobbled_road_moss')} value={p.desc} autosize minRows={2} onChange={(e) => setP({ ...p, desc: e.currentTarget.value })} />
        <FileButton accept="image/*" onChange={async (f) => setOwn(await upOne(f))}>{(b) => <Button {...b} variant="default" leftSection={<IconPhotoPlus size={16} />}>{own ? own.name : t('ui.or_your_own_picture_top_view')}</Button>}</FileButton>
        {!own && <Provider o={o} value={p.provider} onChange={(v) => setP({ ...p, provider: v })} />}
        <Sl label={t('ui.the_tile_repeats_every_m')} value={p.tile} min={0.5} max={10} step={0.5} onChange={(v) => setP({ ...p, tile: v })} />
        <Sl label={t('ui.relief_strength')} value={p.strength} min={0.2} max={3} step={0.1} onChange={(v) => setP({ ...p, strength: v })} />
        <Select label={t('ui.texture_size_2')} data={['512', '1024', '2048']} value={p.size} allowDeselect={false} onChange={(v) => v && setP({ ...p, size: v })} />
        <TextInput label={t('ui.name_folder_in_materials')} value={p.name} onChange={(e) => setP({ ...p, name: e.currentTarget.value })} />
        <Button disabled={busy || (!p.desc && !own)} onClick={() => post('/api/env/surface', { ...p, own: own?.path })}>{t('ui.make_the_material')}</Button>
      </Stack></ScrollArea>
    </div>
  );
}

export function Effects() {
  const t = useT();
  const o = useOpts();
  const [p, setP] = useLocalStorage({ key: 'sf3d.fx', defaultValue: { kind: 'explosion', color: '#ffffff', grid: '8', size: '128', seed: 1, speed: 1, name: '',
    provider: 'codex', desc: '', sname: '' } });
  const [res] = useJobResult(['fx_flip', 'fx_sprite', 'fx_scenes']);
  const busy = useBusy(['fx_flip', 'fx_sprite', 'fx_scenes']);
  const last = useLast('fx', res);
  if (!o) return null;
  return (
    <div className="work two">
      <div className="stage plainstage">
        <Gallery pics={res?.pics || last?.pics || []} empty={t('web.env_results_here')}
          head={!res && last && <LastLine text={t('web.env_results_here')} last={last} />} /></div>
      <ScrollArea className="panel"><Stack gap="sm" p="sm">
        <div className="panel-title">{t('web.step_fx')}</div>
        <div className="field-note">{plain(t('ui.1_an_animated_sheet_for_godot'))}</div>
        <Select label={t('ui.what_to_draw')} value={p.kind} allowDeselect={false} onChange={(v) => v && setP({ ...p, kind: v })} data={o.fx.map((x) => ({ value: x.id, label: t(x.key) }))} />
        <Group grow>
          <ColorInput label={t('ui.hue')} value={p.color} onChange={(v) => setP({ ...p, color: v })} />
          <Select label={t('ui.frame_grid')} data={['4', '8']} value={p.grid} allowDeselect={false} onChange={(v) => v && setP({ ...p, grid: v })} />
          <Select label={t('ui.frame_size_px')} data={['64', '128', '256']} value={p.size} allowDeselect={false} onChange={(v) => v && setP({ ...p, size: v })} />
        </Group>
        <Group grow>
          <NumberInput label={t('ui.variant_seed')} value={p.seed} min={0} onChange={(v) => setP({ ...p, seed: Number(v) || 0 })} />
          <NumberInput label={t('fbx.speed')} value={p.speed} min={0.5} max={2} step={0.1} decimalScale={1} onChange={(v) => setP({ ...p, speed: Number(v) || 1 })} />
        </Group>
        <TextInput label={t('ui.file_name_empty_by_the_kind')} value={p.name} onChange={(e) => setP({ ...p, name: e.currentTarget.value })} />
        <Button disabled={busy} onClick={() => post('/api/env/fx_flip', p)}>{t('ui.make_the_sheet')}</Button>
        <div className="field-note" style={{ marginTop: 8 }}>{plain(t('ui.2_a_glowing_sprite_from_a'))}</div>
        <Provider o={o} value={p.provider} onChange={(v) => setP({ ...p, provider: v })} />
        <Textarea label={t('ui.description')} placeholder={t('ui.a_summoning_circle_with_runes_blue')} value={p.desc} autosize minRows={2} onChange={(e) => setP({ ...p, desc: e.currentTarget.value })} />
        <TextInput label={t('ui.file_name_magic_circle_for_the')} value={p.sname} onChange={(e) => setP({ ...p, sname: e.currentTarget.value })} />
        <Button variant="default" disabled={busy || !p.desc} onClick={() => post('/api/env/fx_sprite', { provider: p.provider, desc: p.desc, name: p.sname })}>{t('ui.generate_the_sprite')}</Button>
        <div className="field-note" style={{ marginTop: 8 }}>{plain(t('ui.3_godot_scenes_from_the_sheets'))}</div>
        <Button variant="default" disabled={busy} onClick={() => post('/api/env/fx_scenes', {})}>{t('ui.build_the_godot_scenes')}</Button>
      </Stack></ScrollArea>
    </div>
  );
}

export function Dungeons() {
  const t = useT();
  const o = useOpts();
  const [p, setP] = useLocalStorage({ key: 'sf3d.kit', defaultValue: { cell: 4, height: 3, seed: 1, wall: 'proc', floor: '', wood: '', plan: '', ceilings: true } });
  const [res] = useJobResult(['kit_build', 'kit_scene']);
  const busy = useBusy(['kit_build', 'kit_scene']);
  const last = useLast('kit', res);
  const pics: Pic[] = res?.pics?.length ? res.pics : last?.pics || [];
  if (!o) return null;
  const mats = o.materials;
  const floor = p.floor || (mats.includes('dungeon_floor') ? 'dungeon_floor' : mats[0] || '');
  const wood = p.wood || (mats.includes('dungeon_wood') ? 'dungeon_wood' : mats[0] || '');
  return (
    <div className="work two">
      {/* the kit built (its pieces as kit.glb lays them out) and the scene's shots; before any, the description */}
      {last?.model ? <div className="stage">
        <Viewer3D url={fileUrl(last.model, last.when)} empty={plain(t('ui.a_set_of_pieces_that_join_on_a_grid'))} />
        {!res && <LastLine text={plain(t('ui.a_set_of_pieces_that_join_on_a_grid'))} last={last} over />}
        {pics.length > 0 && <Group className="stage-strip one-row" gap={6} wrap="nowrap">{pics.map((x) => <div key={x.path} className="thumb"><ZoomImage src={x.path} group={pics.map((y) => y.path)} caption={x.caption} h={90} w="auto" fit="contain" /></div>)}</Group>}
      </div>
        : <div className="stage plainstage"><Gallery pics={res?.pics || []} empty={plain(t('ui.a_set_of_pieces_that_join_on_a_grid'))} /></div>}
      <ScrollArea className="panel"><Stack gap="sm" p="sm">
        <div className="panel-title">{t('web.step_dungeons')}</div>
        <Text size="sm" fw={600}>{plain(t('ui.1_kit_pieces'))}</Text>
        <Group grow>
          <NumberInput label={t('ui.cell_m')} value={p.cell} min={1} step={0.5} onChange={(v) => setP({ ...p, cell: Number(v) || 4 })} />
          <NumberInput label={t('ui.storey_height_m')} value={p.height} min={2} step={0.5} onChange={(v) => setP({ ...p, height: Number(v) || 3 })} />
          <NumberInput label={t('ui.masonry_variant')} value={p.seed} min={0} onChange={(v) => setP({ ...p, seed: Number(v) || 0 })} />
        </Group>
        <Select label={t('ui.wall_stone')} value={p.wall} allowDeselect={false} onChange={(v) => v && setP({ ...p, wall: v })} data={[{ value: 'proc', label: t('ui.procedural_stone') }, ...mats.map((m) => ({ value: m, label: m }))]} />
        <Group grow>
          <Select label={t('ui.floor_and_stairs')} value={floor} allowDeselect={false} onChange={(v) => v && setP({ ...p, floor: v })} data={mats} />
          <Select label={t('ui.wood_door_beams')} value={wood} allowDeselect={false} onChange={(v) => v && setP({ ...p, wood: v })} data={mats} />
        </Group>
        <Button disabled={busy} onClick={() => post('/api/env/kit_build', { ...p, floor, wood })}>{t('ui.build_the_pieces')}</Button>
        <Text size="sm" fw={600} mt="sm">{plain(t('ui.2_floor_plan_godot_scene_rows_are'))}</Text>
        <Textarea label={t('ui.plan')} value={p.plan || o.kit_sample} autosize minRows={10} maxRows={24} styles={{ input: { fontFamily: 'var(--mantine-font-family-monospace)', fontSize: 12 } }}
          onChange={(e) => setP({ ...p, plan: e.currentTarget.value })} />
        <Switch label={t('ui.ceilings')} checked={p.ceilings} onChange={(e) => setP({ ...p, ceilings: e.currentTarget.checked })} />
        <Button variant="default" disabled={busy} onClick={() => post('/api/env/kit_scene', { plan: p.plan || o.kit_sample, ceilings: p.ceilings })}>{t('ui.build_the_scene')}</Button>
      </Stack></ScrollArea>
    </div>
  );
}

export function Destructibles() {
  const t = useT();
  const o = useOpts();
  const [p, setP] = useLocalStorage({ key: 'sf3d.destr', defaultValue: { asset: '', chunks: 14, seed: 1, auto: true, color: '#6b4a2e', mass: 20, health: 20, burst: 3.5, name: '' } });
  const [model, setModel] = useState<string | null>(null);
  const [res] = useJobResult(['destr']);
  const busy = useBusy(['destr']);
  const [paths] = useAssetPaths();
  const last = useLast('destr', res);
  const showLast = !p.asset && !res && last?.model ? last : null;   // (no model chosen yet: the last destructible made)
  const pics: Pic[] = res?.pics?.length ? res.pics : showLast?.pics || [];
  // a model saved by its old «category/name» (two files could share it: the ids name one file now) - put under its new id
  useEffect(() => {
    if (!o || !paths || !p.asset || o.assets.includes(p.asset)) return;
    const hit = Object.entries(paths.export).find(([, f]) => { const s = f.split('/'); return `${s[s.length - 3]}/${s[s.length - 1].replace(/\.glb$/, '')}` === p.asset; });
    if (hit) setP({ ...p, asset: hit[0] });
  }, [o, paths]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (p.asset) get<{ model: string | null }>(`/api/env/asset_model?asset=${encodeURIComponent(p.asset)}`).then((r) => setModel(r.model)); }, [p.asset]);
  if (!o) return null;
  return (
    <div className="work two">
      <div className="stage">
        <Viewer3D url={model && p.asset ? fileUrl(model) : showLast ? fileUrl(showLast.model!, showLast.when) : null} empty={plain(t('ui.the_model_a_barrel_a_crate_a_vase_a'))} person />
        {showLast && <LastLine text={plain(t('ui.the_model_a_barrel_a_crate_a_vase_a'))} last={showLast} over />}
        {pics.length > 0 && <Group className="stage-strip one-row" gap={6} wrap="nowrap">{pics.map((x) => <div key={x.path} className="thumb"><ZoomImage src={x.path} group={pics.map((y) => y.path)} caption={x.caption} h={90} w="auto" fit="contain" /></div>)}</Group>}
      </div>
      <ScrollArea className="panel"><Stack gap="sm" p="sm">
        <div className="panel-title">{t('web.step_destructibles')}</div>
        <Group gap={8} wrap="nowrap" align="flex-end">
          {p.asset && <ModelThumb path={paths?.export[p.asset]} size={56} zoom />}
          <Select style={{ flex: 1 }} label={t('ui.finished_model_category_name')} searchable value={p.asset || null} data={[...new Set(o.assets)]} onChange={(v) => setP({ ...p, asset: v || '' })}
            renderOption={assetOption(paths?.export)} comboboxProps={{ width: 400 }} maxDropdownHeight={520} />
        </Group>
        <Sl label={t('ui.chunks')} value={p.chunks} min={4} max={40} step={1} onChange={(v) => setP({ ...p, chunks: v })} />
        <NumberInput label={t('ui.fracture_variant')} value={p.seed} min={0} onChange={(v) => setP({ ...p, seed: Number(v) || 0 })} />
        <Switch label={t('ui.fracture_colour_from_the_texture')} checked={p.auto} onChange={(e) => setP({ ...p, auto: e.currentTarget.checked })} />
        {!p.auto && <ColorInput label={t('ui.or_your_own_fracture_colour')} value={p.color} onChange={(v) => setP({ ...p, color: v })} />}
        <Group grow>
          <NumberInput label={t('ui.mass_kg')} value={p.mass} min={0.1} onChange={(v) => setP({ ...p, mass: Number(v) || 20 })} />
          <NumberInput label={t('ui.toughness')} value={p.health} min={1} onChange={(v) => setP({ ...p, health: Number(v) || 20 })} />
          <NumberInput label={t('ui.fly_apart_speed_m_s')} value={p.burst} min={0} step={0.5} decimalScale={1} onChange={(v) => setP({ ...p, burst: Number(v) || 0 })} />
        </Group>
        <TextInput label={t('ui.name_empty_as_the_model_s')} value={p.name} onChange={(e) => setP({ ...p, name: e.currentTarget.value })} />
        <Button disabled={busy || !p.asset} onClick={() => post('/api/env/destr', p)}>{t('ui.make_destructible')}</Button>
      </Stack></ScrollArea>
    </div>
  );
}

export function Reference({ go }: { go: (r: Route) => void }) {
  const t = useT();
  const o = useOpts();
  const [p, setP] = useLocalStorage({ key: 'sf3d.ref', defaultValue: { provider: 'codex', obj: '', cat: 'character_t', n: 1, want: ['back', 'left', 'right'], auto: true, tpose: true } });
  useEffect(() => {   // (once: the A-pose remembered from before the T-pose came becomes the T-pose; the A-pose stays in the list)
    if (!p.tpose) setP({ ...p, cat: p.cat === 'character' ? 'character_t' : p.cat, auto: p.auto ?? true, tpose: true });
  }, [p.tpose]); // eslint-disable-line react-hooks/exhaustive-deps
  const [style, setStyle] = useState<string | null>(null);
  const [refs, setRefs] = useState<{ name: string; path: string }[] | null>(null);
  const [front, setFront] = useState<string | null>(null);
  const [own, setOwn] = useState<{ name: string; path: string } | null>(null);   // (the user's own picture of the object)
  const [describing, describe] = useWait();
  const [saving, save] = useWait();
  const [res, setRes] = useJobResult(['ref', 'ref_views']);
  const [variants, setVariants] = useState<Pic[]>([]);
  const [views, setViews] = useState<Record<string, string>>({});
  const busy = useBusy(['ref', 'ref_views']);
  useEffect(() => {
    if (res?.job === 'ref') {   // (with «make the views at once» the task brings the views of its one picture too)
      const v: Record<string, string> = res.views || {};
      setVariants(v.front ? [{ path: v.front, caption: 'front' }] : res.pics || []);
      setFront(v.front || null);
      setViews(Object.keys(v).length > 1 ? v : {});
    }
    if (res?.job === 'ref_views') {   // (one view made again: put in among the others of the same front)
      const v: Record<string, string> = res.views || {};
      setViews((prev) => (prev.front && prev.front === v.front ? { ...prev, ...v } : v));
    }
  }, [res]);
  const [del, setDel] = useState<Pic | null>(null);
  const dropPic = async (x: Pic) => {   // (the picture into the Recycle Bin, and out of the page)
    const r = await post<{ ok: boolean; log: string }>('/api/ref/delete', { path: x.path });
    notifications.show({ color: r.ok ? 'patina' : 'rust', message: r.log });
    if (!r.ok) return;
    setDel(null);
    setVariants((vs) => vs.filter((y) => y.path !== x.path));
    if (x.path === (views.front || front)) { setFront(null); setViews({}); }
    else setViews((vs) => Object.fromEntries(Object.entries(vs).filter(([, y]) => y !== x.path)));
  };
  useEffect(() => { if (o && style === null) { setStyle(o.style.text || ''); setRefs((o.style.refs || []).map((x) => ({ name: x.split(/[\\/]/).pop() || x, path: x }))); } }, [o]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!o) return null;
  const refPaths = (refs || []).map((r) => r.path);
  const send = () => {   // the views (or the one picture) into «Make a model»
    const all: Record<string, string | null> = { ...views, front: views.front || front };
    const multi = ['back', 'left', 'right'].some((k) => all[k]);
    const cat = ({ item: 'item', armor: 'armor', prop: 'prop', building: 'building', character: 'character', character_t: 'character', vegetation: 'vegetation', creature: 'character' } as Record<string, string>)[p.cat] || 'prop';
    const pic = (x: string) => ({ name: x.split(/[\\/]/).pop() || x, path: x });
    localStorage.setItem('sf3d.create_prefill', JSON.stringify({ engine: multi ? 'hunyuan' : 'sf3d', category: cat, name: p.obj.toLowerCase().replace(/[^a-z0-9_]+/g, '_').slice(0, 40),
      pics: multi ? [] : [pic(all.front!)], views: multi ? Object.fromEntries(Object.entries(all).filter(([, v]) => v).map(([k, v]) => [k, pic(v as string)])) : {} }));
    setRes(null);
    go({ section: 'models', step: 'create' });
  };
  const shown: Pic[] = Object.keys(views).length > 1 ? Object.entries(views).filter(([, v]) => v).map(([k, v]) => ({ path: v, caption: k })) : variants;
  return (
    <div className="work two">
      <div className="stage plainstage">
        <Gallery pics={shown} empty={plain(t('ui.1_what_is_needed_describe_the_object'))} picked={front}
          onPick={Object.keys(views).length > 1 ? undefined : (x) => { setFront(x.path); setViews({}); }}
          actions={(x) => <>
            <Tooltip label={t('web.ref_del')}><ActionIcon size="sm" variant="default" aria-label={t('web.ref_del')} onClick={() => setDel(x)}>
              <IconTrash size={14} /></ActionIcon></Tooltip>
            {['back', 'left', 'right'].includes(x.caption) && views.front && <Tooltip label={t('web.ref_redo')}>
              <ActionIcon size="sm" variant="default" aria-label={t('web.ref_redo')} disabled={busy}
                onClick={() => post('/api/env/ref_views', { ...p, want: [x.caption], front: views.front, style_text: style, style_files: refPaths })}>
                <IconRefresh size={14} /></ActionIcon></Tooltip>}
          </>} />
        <Modal opened={!!del} onClose={() => setDel(null)} title={t('web.ref_del_q')} centered size="sm">
          {del && <Stack gap="sm"><Image src={fileUrl(del.path)} h={220} fit="contain" />
            <Group justify="flex-end"><Button variant="default" onClick={() => setDel(null)}>{t('web.cancel')}</Button>
              <Button color="rust" leftSection={<IconTrash size={14} />} onClick={() => dropPic(del)}>{t('web.ref_del')}</Button></Group></Stack>}
        </Modal>
      </div>
      <ScrollArea className="panel"><Stack gap="sm" p="sm">
        <div className="panel-title">{t('ui.reference')}</div>
        <Textarea label={t('ui.object')} placeholder={t('ui.for_example_a_crooked_wooden_fence')} value={p.obj} autosize minRows={2} onChange={(e) => setP({ ...p, obj: e.currentTarget.value })} />
        {own ? (
          <Group gap="xs" wrap="nowrap" align="flex-start">
            <Image src={fileUrl(own.path)} w={64} h={64} fit="contain" radius="sm" style={{ background: 'var(--lift)', cursor: 'zoom-in', flex: 'none' }}
              onClick={() => zoom([{ src: fileUrl(own.path), caption: own.name }])} />
            <Stack gap={4} style={{ minWidth: 0, flex: 1 }}>
              <Group gap={4} wrap="nowrap"><Text size="xs" truncate style={{ flex: 1 }}>{own.name}</Text>
                <CloseButton size="sm" onClick={() => setOwn(null)} aria-label={t('web.cancel')} /></Group>
              <Tooltip label={t('web.ref_own_take_tip')} multiline w={300}>
                <Button size="compact-xs" variant="default" disabled={busy} onClick={async () => {
                  const r = await post<{ front: string }>('/api/ref/own', { path: own.path, obj: p.obj });
                  setVariants([{ path: r.front, caption: 'front' }]); setFront(r.front); setViews({});
                  if (p.auto && p.want.length) post('/api/env/ref_views', { ...p, front: r.front, style_text: style, style_files: refPaths });
                }}>{t('web.ref_own_take')}</Button></Tooltip>
              {!p.obj.trim() && <Text size="xs" c="dimmed">{t('web.ref_own_note')}</Text>}
            </Stack>
          </Group>
        ) : (
          <FileButton accept="image/*" onChange={async (f) => { const u = await upOne(f); if (u) setOwn(u); }}>
            {(b) => <Tooltip label={t('web.ref_own_tip')} multiline w={300}><Button {...b} size="xs" variant="default" leftSection={<IconPhotoPlus size={14} />}>{t('web.ref_own')}</Button></Tooltip>}
          </FileButton>)}
        <Group grow>
          <Select label={t('ui.type')} value={p.cat} allowDeselect={false} onChange={(v) => v && setP({ ...p, cat: v })} data={o.ref_cats.map((c) => ({ value: c.id, label: t(c.key) }))} />
          <NumberInput label={t('ui.variants')} value={p.n} min={1} max={4} onChange={(v) => setP({ ...p, n: Number(v) || 1 })} />
        </Group>
        <Provider o={o} value={p.provider} onChange={(v) => setP({ ...p, provider: v })} />
        <Button disabled={busy || (!p.obj.trim() && !own)} onClick={() => post('/api/env/ref', { ...p, views: p.auto && p.n === 1 ? p.want : [], subject: own?.path, style_text: style, style_files: refPaths })}>{t('ui.generate')}</Button>
        <details className="files">
          <summary>{t('ui.project_style_shared_by_all')}</summary>
          <Stack gap="xs" mt="xs">
            <div className="field-note">{plain(t('ui.reference_pictures_3_5_good_assets'))}</div>
            <Textarea label={t('ui.style_description_more_precise_in')} value={style || ''} autosize minRows={3} onChange={(e) => setStyle(e.currentTarget.value)} />
            <FileButton multiple accept="image/*" onChange={async (fs) => { if (fs?.length) setRefs(await upload(fs)); }}>
              {(b) => <Button {...b} variant="default" size="xs">{t('ui.style_reference_pictures')}: {refs?.length || 0}</Button>}
            </FileButton>
            <Group grow>
              <Button size="xs" variant="default" disabled={!refs?.length || saving} loading={describing} onClick={() => describe(async () => { const r = await post<{ text?: string; log: string }>('/api/ref/describe', { provider: p.provider, files: refPaths }); if (r.text) setStyle(r.text); notifications.show({ message: r.log }); })}>{t('ui.describe_from_the_pictures')}</Button>
              <Button size="xs" variant="default" disabled={describing} loading={saving} onClick={() => save(async () => { const r = await post<{ log: string }>('/api/ref/style_save', { text: style, files: refPaths }); notifications.show({ message: r.log }); })}>{t('ui.save_the_style')}</Button>
            </Group>
          </Stack>
        </details>
        <Text size="sm" fw={600} mt="sm">{front ? t('web.ref_chosen') : t('ui.variants_click_the_best')}</Text>
        <Checkbox.Group label={t('ui.extra_views_for_hunyuan3d_the_best')} value={p.want} onChange={(v) => setP({ ...p, want: v })}>
          <Group gap="sm" mt={4}>{o.views.map((v) => <Checkbox key={v.id} size="xs" value={v.id} label={t(v.key)} />)}</Group>
        </Checkbox.Group>
        <Checkbox size="xs" label={t('web.ref_auto_views')} checked={!!p.auto} disabled={!p.want.length} onChange={(e) => setP({ ...p, auto: e.currentTarget.checked })} />
        <div className="field-note">{t('web.ref_auto_views_note')}</div>
        <Button variant="default" disabled={busy || !front || !p.want.length} onClick={() => post('/api/env/ref_views', { ...p, front, style_text: style, style_files: refPaths })}>{t('ui.make_views_of_the_chosen_variant')}</Button>
        <Button disabled={!front && !views.front} onClick={send}>{t('ui.send_to_3d')}</Button>
        {(front || views.front) && (() => { const dir = (views.front || front)!.replace(/[\\/][^\\/]*$/, ''); return (
          <Group gap={6} wrap="nowrap"><Text size="xs" c="dimmed" style={{ wordBreak: 'break-all' }}>{t('web.ref_folder', dir)}</Text>
            <Button size="compact-xs" variant="subtle" onClick={() => post('/api/open', { path: dir })}>{t('web.open')}</Button></Group>); })()}
      </Stack></ScrollArea>
    </div>
  );
}

export function ModelMaterials() {
  const t = useT();
  const o = useOpts();
  const [asset, setAsset] = useLocalStorage<string | null>({ key: 'sf3d.mat_asset', defaultValue: null });
  const [model, setModel] = useState<string | null>(null);
  const [an, setAn] = useState<{ overlay: string | null; log: string; groups: { value: string; label: string; color?: string }[]; labels?: string | null } | null>(null);
  const [hover, setHover] = useState<number | null>(null);   // (the group row under the mouse: lit up on the model)
  const [vals, setVals] = useState<string[]>([]);
  const [v, setV] = useState(0);
  const [analyzing, wait] = useWait();
  const [res] = useJobResult(['mat']);
  const busy = useBusy(['mat']);
  const [paths, reload] = useAssetPaths();
  const [cat, setCat] = useLocalStorage({ key: 'sf3d.mat_add_cat', defaultValue: 'prop' });
  const [adding, add] = useWait();
  const chosen = asset ? paths?.mat[asset] : '';
  const dir = chosen ? chosen.slice(0, chosen.lastIndexOf('/')) : '';
  useEffect(() => { setAn(null); setHover(null); if (asset) get<{ model: string | null }>(`/api/env/asset_model?asset=${encodeURIComponent(asset)}`).then((r) => setModel(r.model)); }, [asset]);
  useEffect(() => { if (res) setV(Date.now()); }, [res]);
  if (!o) return null;
  const analyze = () => wait(async () => {
    if (!asset) return;
    const r = await get<typeof an>(`/api/mat/analyze?asset=${encodeURIComponent(asset)}`);
    setAn(r); setVals(r!.groups.map((g) => g.value));
  });
  return (
    <div className="work two">
      <div className="stage">
        <Viewer3D url={model ? fileUrl(model, v) : null} empty={plain(t('ui.1_choose_a_model_2_analyse_the'))}
          tint={an?.labels && hover != null ? { labels: fileUrl(an.labels, v), group: hover + 1, color: an.groups[hover]?.color } : null} />
        {an?.overlay && <div className="stage-strip"><div className="thumb" title={t('web.mat_overlay_note')}>
          <ZoomImage src={an.overlay} url={fileUrl(an.overlay, v)} w={240} fit="contain" />
          <Text size="xs" c="dimmed" maw={240}>{t('web.mat_overlay_note')}</Text></div></div>}
        {analyzing && <LoadingVeil text={t('web.mat_analyzing')} />}
      </div>
      <ScrollArea className="panel"><Stack gap="sm" p="sm">
        <div className="panel-title">{t('web.step_model_materials')}</div>
        {/* the model first (as the other editors' object at the top of their panel), then what the step does */}
        <Group gap={8} wrap="nowrap" align="flex-end">
          {asset && <ModelThumb path={chosen} size={56} zoom />}
          <Select style={{ flex: 1 }} label={t('ui.model_category_name')} searchable value={asset} data={paths ? Object.keys(paths.mat) : o.mat_assets} onChange={setAsset}
            renderOption={assetOption(paths?.mat)} comboboxProps={{ width: 400 }} maxDropdownHeight={520} />
        </Group>
        {/* where the list and the chosen model are */}
        <div className="field-note">{t('web.mat_list_from')}{' '}
          {dir ? <>{dir.replaceAll('/', '\\')}{' '}<Anchor component="button" size="xs" onClick={() => post('/api/open', { path: dir })}>{t('ui.open_the_folder')}</Anchor></> : '—'}</div>
        {/* any GLB: a copy taken in as one of the app's models (Materials writes into the model's own file) */}
        <Group gap={6} wrap="nowrap" align="flex-end">
          <Select size="xs" style={{ flex: 1, minWidth: 0 }} label={t('web.mat_add_cat')} value={cat} allowDeselect={false} onChange={(v) => v && setCat(v)}
            data={(paths?.categories || ['prop']).map((c) => ({ value: c, label: t(CAT_KEY[c] || c) }))} />
          <Button size="xs" variant="default" loading={adding} leftSection={<IconUpload size={14} />} style={{ flex: 'none' }}
            onClick={async () => {   // (a model chosen in our picker: its path, nothing uploaded)
              const u = await pickModel({ key: 'materials', title: t('web.mat_add_glb') });
              if (u) add(async () => {
                const r = await post<{ asset: string; dir: string }>('/api/models/import_glb', { path: u.path, category: cat, name: u.name });
                await reload();
                setAsset(r.asset);
                notifications.show({ message: t('web.mat_added', r.dir.replaceAll('/', '\\')) });
              });
            }}>{t('web.mat_add_glb')}</Button>
        </Group>
        <div className="field-note">{t('web.mat_add_note')}</div>
        <Stack gap={6} className="explain">
          <Text size="sm">{t('web.mat_what')}</Text>
          <List size="sm" type="ordered" spacing={4}>
            <List.Item>{t('web.mat_step_analyze')}</List.Item>
            <List.Item>{t('web.mat_step_fix')}</List.Item>
            <List.Item>{t('web.mat_step_apply')}</List.Item>
          </List>
          <Text size="sm" fw={600}>{t('web.mat_result')}</Text>
        </Stack>
        <Button variant="default" disabled={!asset || busy} loading={analyzing} onClick={analyze}>{t('ui.analyse')}</Button>
        {an && <div className="field-note">{plain(an.log)}</div>}
        {an?.groups.length ? <div className="field-note">{t('web.mat_hover_note')}</div> : null}
        {an?.groups.map((g, i) => (
          <div key={i} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover((h) => (h === i ? null : h))}
            className={'mat-group' + (hover === i ? ' on' : '')}>
            <Select size="xs" value={vals[i]}
              label={<span className="group-label"><i className="swatch" style={{ background: g.color }} />{g.label}</span>} allowDeselect={false} data={o.mat_choices.map((c) => ({ value: c.id, label: c.label }))}
              onChange={(x) => setVals(vals.map((y, k) => (k === i ? x || y : y)))} onDropdownOpen={() => setHover(i)} />
          </div>))}
        <Button disabled={analyzing || !an?.groups.length} loading={busy} onClick={() => post('/api/mat/apply', { asset, values: vals })}>{t('ui.apply_the_materials')}</Button>
        {res?.pics?.length > 0 && <>
          <Text size="sm" fw={600} mt="xs">{t('web.mat_previews')}</Text>
          <div className="field-note">{t('web.mat_previews_note')}</div>
          <Gallery pics={res.pics} empty="" />
        </>}
      </Stack></ScrollArea>
    </div>
  );
}
