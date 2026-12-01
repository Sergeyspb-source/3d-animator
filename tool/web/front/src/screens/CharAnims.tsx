// Character → Animations: watch the character's clips (own procedural ones, Mixamo's), with a weapon in hand and the
// clip check; make the 12 procedural clips in a chosen manner; carry Mixamo FBX motions onto the skeleton; make a clip
// of a FreeMoCap recording (an FBX beside them, carried on the same way); edit a clip with fix layers (the clip
// editor anim_fix_editor.html: the clip itself untouched, the fixed copy baked for the fitting room).
import { useEffect, useState } from 'react';
import { Button, Checkbox, Group, NumberInput, ScrollArea, SegmentedControl, Select, Stack, Table, Text, TextInput,
  useMantineColorScheme } from '@mantine/core';
import { useLocalStorage } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { get, live, onTaskFinished, post, useStore } from '../api';
import { useT } from '../i18n';
import { asCharacter, useCurrent } from '../objects';
import EditorFrame from '../components/EditorFrame';
import { ZoomImage } from '../components/Zoom';

type Mode = 'watch' | 'procedural' | 'mixamo' | 'fix';
interface Opts { clips: { id: string; label: string }[]; manners: { id: string; key: string }[]; deaths: { id: string; key: string }[]; weapons: string[]; fbx_dir: string }
interface ClipFile { path: string; when: number; clips: string[] }
interface Rec { path: string; name: string; frames: number; seconds: number; fps: number; when: number; single_camera?: boolean }
type Row = [string, string, boolean, number, boolean, string];

export default function CharAnims() {
  const t = useT();
  const { colorScheme } = useMantineColorScheme();
  const cur = useCurrent();
  const id = asCharacter(cur) ? cur.id : undefined;
  const finished = useStore(live, (s) => s.finished);
  const running = useStore(live, (s) => Object.values(s.tasks).some((x) => x.kind === 'char' && x.meta?.char === id && (x.status === 'running' || x.status === 'queued')));
  const [mode, setMode] = useLocalStorage<Mode>({ key: 'sf3d.anim_mode', defaultValue: 'watch' });
  const [kind, setKind] = useLocalStorage({ key: 'sf3d.anim_kind', defaultValue: 'fbx' });
  const [weapon, setWeapon] = useState<string | null>(null);
  const [opt, setOpt] = useState<Opts | null>(null);
  const [st, setSt] = useState<{ anim: ClipFile | null; fbx: ClipFile | null } | null>(null);
  const [picked, setPicked] = useLocalStorage<string[] | null>({ key: 'sf3d.anim_clips', defaultValue: null });
  const [manner, setManner] = useLocalStorage({ key: 'sf3d.anim_manner', defaultValue: 'normal' });
  const [death, setDeath] = useLocalStorage({ key: 'sf3d.anim_death', defaultValue: 'back' });
  const [seed, setSeed] = useState('');
  const [shots, setShots] = useState<string[]>([]);
  const [check, setCheck] = useState<string>('');
  const [folder, setFolder] = useState('');
  const [rows, setRows] = useState<Row[]>([]);
  const [tableLog, setTableLog] = useState('');
  const [recs, setRecs] = useState<Rec[]>([]);
  const [fmcDir, setFmcDir] = useState('');
  const [rec, setRec] = useLocalStorage<string | null>({ key: 'sf3d.fmc_rec', defaultValue: null });
  const [fname, setFname] = useState('');
  const [fStart, setFStart] = useState<number | string>('');
  const [fEnd, setFEnd] = useState<number | string>('');
  const [smooth, setSmooth] = useLocalStorage<number>({ key: 'sf3d.fmc_smooth', defaultValue: 2 });
  const [playing, setPlaying] = useState<string>('');   // the clip the viewer plays now (its message sf3d-clip)
  const [fixClip, setFixClip] = useLocalStorage<string>({ key: 'sf3d.fix_clip', defaultValue: '' });
  const [openClip, setOpenClip] = useState<string | null>(null);   // the clip the editor opens with (its own switches do not reload it)
  const [fixed, setFixed] = useState<Record<string, { clips: Record<string, { layers: number; baked: boolean }>; file: string | null }>>({});
  // «Edit» on the gallery: a group's block (its clips carried onto this character) - made here when it is not yet
  const [fixSrc, setFixSrc] = useLocalStorage<string>({ key: 'sf3d.fix_src', defaultValue: 'clips' });
  const [galGroup, setGalGroup] = useLocalStorage<string | null>({ key: 'sf3d.fix_gal', defaultValue: null });
  const [groups, setGroups] = useState<{ key: string; label: string; clips: number; made: boolean; fresh: boolean; fixed: number }[]>([]);

  useEffect(() => { get<Opts>('/api/anim/options').then((o) => { setOpt(o); setFolder((f) => f || o.fbx_dir); setWeapon((w) => w ?? o.weapons[0]); }); }, []);
  useEffect(() => { if (id) get<typeof st>(`/api/anim/state?id=${encodeURIComponent(id)}`).then(setSt).catch(() => setSt(null)); }, [id, finished]);
  useEffect(() => { setShots([]); setCheck(''); setPlaying(''); }, [id]);
  useEffect(() => {
    const h = (e: MessageEvent) => {
      if (e.origin !== location.origin || !e.data) return;
      if (e.data.type === 'sf3d-clip' && typeof e.data.id === 'string') setPlaying(e.data.id);
      if (e.data.type === 'sf3d-animfix-clip' && typeof e.data.clip === 'string') setFixClip(e.data.clip);
    };
    addEventListener('message', h);
    return () => removeEventListener('message', h);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (mode === 'fix' && openClip === null) setOpenClip(fixClip || ''); }, [mode]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (id) get<typeof fixed>(`/api/animfix/state?id=${encodeURIComponent(id)}`).then(setFixed).catch(() => setFixed({})); }, [id, finished, mode]);
  useEffect(() => { if (id && mode === 'fix') get<{ groups: typeof groups }>(`/api/animfix/gallery?id=${encodeURIComponent(id)}`).then((r) => setGroups(r.groups)).catch(() => setGroups([])); }, [id, finished, mode]);
  useEffect(() => onTaskFinished((tk) => {
    if (tk.kind !== 'char' || tk.meta?.char !== id) return;
    if (tk.status === 'error') { notifications.show({ color: 'rust', title: tk.title, message: tk.error || '' }); return; }
    if (tk.status !== 'done') return;
    if (tk.meta?.what === 'anim') { setShots(tk.result?.shots || []); }
    if (tk.meta?.what === 'fbx') { setKind('fbx'); setMode('watch'); }
    if (tk.meta?.what === 'clipcheck') setCheck(tk.result?.md || '');
    if (tk.meta?.what === 'freemocap' && tk.result?.folder) { setFolder(tk.result.folder); readFolder(tk.result.folder); }
    notifications.show({ color: 'patina', message: tk.title });
  }), [id]); // eslint-disable-line react-hooks/exhaustive-deps

  const readFolder = async (dir?: string) => {
    const r = await get<{ rows: Row[]; log: string }>(`/api/anim/fbx_table?folder=${encodeURIComponent(dir ?? folder)}`);
    setRows(r.rows); setTableLog(r.log);
  };
  const readRecs = () => get<{ recordings: Rec[]; clips_dir: string }>('/api/anim/freemocap_list')
    .then((r) => { setRecs(r.recordings); setFmcDir(r.clips_dir); }).catch(() => setRecs([]));
  useEffect(() => { if (mode === 'mixamo' && opt && !rows.length) readFolder(); }, [mode, opt]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (mode === 'mixamo') readRecs(); }, [mode]);
  const recNow = recs.find((r) => r.path === rec) || null;
  const setCell = (i: number, j: number, v: unknown) => setRows(rows.map((r, k) => (k === i ? (r.map((c, m) => (m === j ? v : c)) as Row) : r)));

  if (!id) return <div className="placeholder"><Text c="ember.3">{t('web.need_character')}</Text></div>;
  if (!opt) return null;
  const has = (k: string) => !!(st && (st as any)[k]);
  const fixedN = (k: string) => Object.keys(fixed[k]?.clips || {}).length;
  const clips = picked ?? opt.clips.map((c) => c.id);
  const head = (
    <Group className="equip-head" gap="md" wrap="nowrap">
      <SegmentedControl size="xs" value={mode} onChange={(m) => setMode(m as Mode)} data={[
        { value: 'watch', label: t('web.anim_watch') }, { value: 'fix', label: t('web.anim_fix') }, { value: 'procedural', label: t('web.anim_proc') }, { value: 'mixamo', label: t('web.anim_mixamo') }]} />
      {(mode === 'watch' || mode === 'fix') && <>
        {!(mode === 'fix' && fixSrc === 'gal') && <SegmentedControl size="xs" value={kind} onChange={setKind} data={[
          { value: 'anim', label: `${t('web.anim_kind_anim')} (${st?.anim?.clips.length ?? 0})`, disabled: !has('anim') },
          { value: 'fbx', label: `${t('web.anim_kind_fbx')} (${st?.fbx?.clips.length ?? 0})`, disabled: !has('fbx') }]} />}
        {mode === 'watch' && <Select size="xs" w={240} data={opt.weapons} value={weapon} onChange={setWeapon} allowDeselect={false} aria-label={t('ui.weapons_in_hand_only_for_viewing')} />}
        {mode === 'fix' && <SegmentedControl size="xs" value={fixSrc} onChange={setFixSrc} data={[
          { value: 'clips', label: t('web.af_char_clips') }, { value: 'gal', label: t('web.af_gallery'), disabled: !groups.length }]} />}
        {mode === 'fix' && fixSrc === 'gal' && <Select size="xs" w={260} aria-label={t('web.af_gal_pick')} value={galGroup} onChange={setGalGroup} allowDeselect={false}
          data={groups.map((g) => ({ value: g.key, label: `${g.label} (${g.clips})${g.fixed ? ` ✎${g.fixed}` : ''}${g.made ? '' : ' ·'}` }))} />}
        {mode === 'fix' && fixSrc !== 'gal' && fixedN(kind) > 0 && <Text size="xs" c="dimmed">{t('web.af_fixed', fixedN(kind))}</Text>}
        <div style={{ flex: 1 }} />
        {mode === 'watch' && <Button size="compact-sm" variant="default" disabled={!has(kind)} title={t('web.af_edit_tip')}
          onClick={() => { if (playing) setFixClip(playing); setOpenClip(playing || fixClip); setMode('fix'); }}>{t('web.af_edit')}</Button>}
        {!(mode === 'fix' && fixSrc === 'gal') && <Button size="compact-sm" variant="default" disabled={!has(kind) || running} onClick={() => post('/api/anim/check', { id, kind })}>{t('cc.button')}</Button>}
      </>}
      {mode !== 'watch' && mode !== 'fix' && <Text size="xs" c="dimmed" truncate style={{ flex: 1 }}>{t(mode === 'procedural' ? 'ui.a_set_of_ready_clips_for_a_humanoid' : 'ui.animations_from_mixamo_fbx_without')}</Text>}
    </Group>
  );

  if (mode === 'watch') {
    const k = has(kind) ? kind : has('fbx') ? 'fbx' : has('anim') ? 'anim' : null;
    return (
      <div className="equip">
        {head}
        {check && <div className="checkbar"><pre>{check}</pre><Button size="compact-xs" variant="subtle" color="gray" onClick={() => setCheck('')}>×</Button></div>}
        {k ? <EditorFrame src={`/editor/clips?id=${encodeURIComponent(id)}&kind=${k}&weapon=${encodeURIComponent(weapon || '')}&theme=${colorScheme}&v=${(st as any)?.[k]?.when ?? 0}`} title={t('cr.anim_tab')} />
          : <div className="placeholder"><Text c="dimmed">{t('web.anim_none')}</Text></div>}
      </div>
    );
  }
  if (mode === 'fix' && fixSrc === 'gal') {
    const g = groups.find((x) => x.key === galGroup) || null;
    return (
      <div className="equip">
        {head}
        {g && g.made ? <EditorFrame src={`/editor/animfix?id=${encodeURIComponent(id)}&kind=${encodeURIComponent('gal:' + g.key)}&clip=&theme=${colorScheme}`} title={t('web.anim_fix')} />
          : <div className="placeholder"><Stack align="center" gap="sm" maw={520}>
            <Text c="dimmed" ta="center">{g ? t('web.af_gal_not_made') : t('web.af_gal_pick')}</Text>
            {g && <Button disabled={running} onClick={() => post('/api/animfix/build_block', { id, group: g.key })}>{t('web.af_gal_build')}</Button>}
          </Stack></div>}
        {g && g.made && !g.fresh && <Text size="xs" c="dimmed" px="sm">{t('web.af_gal_stale')}</Text>}
      </div>
    );
  }
  if (mode === 'fix') {
    const k = has(kind) ? kind : has('fbx') ? 'fbx' : has('anim') ? 'anim' : null;
    return (
      <div className="equip">
        {head}
        {check && <div className="checkbar"><pre>{check}</pre><Button size="compact-xs" variant="subtle" color="gray" onClick={() => setCheck('')}>×</Button></div>}
        {k && openClip !== null ? <EditorFrame src={`/editor/animfix?id=${encodeURIComponent(id)}&kind=${k}&clip=${encodeURIComponent(openClip ?? '')}&theme=${colorScheme}&v=${(st as any)?.[k]?.when ?? 0}`} title={t('web.anim_fix')} />
          : <div className="placeholder"><Text c="dimmed">{t('web.anim_none')}</Text></div>}
      </div>
    );
  }
  if (mode === 'procedural') {
    return (
      <div className="equip">
        {head}
        <div className="work two" style={{ flex: 1 }}>
          <ScrollArea className="stage sheets">
            {shots.length ? <Stack gap="xs" p="sm">{shots.map((s) => <ZoomImage key={s} src={s} group={shots} radius="sm" />)}</Stack>
              : <Text className="viewer-empty">{has('anim') ? t('web.anim_has', st!.anim!.clips.length) : t('web.anim_none')}</Text>}
          </ScrollArea>
          <ScrollArea className="panel">
            <Stack gap="sm" p="sm">
              <div className="panel-title">{t('web.anim_proc')}</div>
              <Text size="sm" fw={500}>{t('ui.which_clips_to_add')}</Text>
              <Checkbox.Group value={clips} onChange={setPicked}>
                <Stack gap={4}>{opt.clips.map((c) => <Checkbox key={c.id} size="xs" value={c.id} label={c.label} />)}</Stack>
              </Checkbox.Group>
              <Select size="sm" label={t('hanim.manner')} description={t('hanim.manner_info')} value={manner} allowDeselect={false} onChange={(v) => v && setManner(v)}
                data={opt.manners.map((m) => ({ value: m.id, label: t(m.key) }))} />
              <TextInput size="sm" label={t('hanim.seed')} description={t('hanim.seed_info')} value={seed} onChange={(e) => setSeed(e.currentTarget.value)} />
              <Select size="sm" label={t('hanim.death_kind')} value={death} allowDeselect={false} onChange={(v) => v && setDeath(v)}
                data={opt.deaths.map((m) => ({ value: m.id, label: t(m.key) }))} />
              <Button disabled={running || !clips.length || !cur?.rigged} onClick={() => post('/api/anim/procedural', { id, clips, manner, seed, death })}>{t('ui.add_the_animations')}</Button>
            </Stack>
          </ScrollArea>
        </div>
      </div>
    );
  }
  return (
    <div className="equip">
      {head}
      <div className="work two" style={{ flex: 1 }}>
        <ScrollArea className="stage table-stage">
          <Table stickyHeader highlightOnHover verticalSpacing={3} fz="xs">
            <Table.Thead><Table.Tr>{['fbx.file', 'fbx.clip_name', 'fbx.loop', 'fbx.speed', 'fbx.in_place', 'fbx.group'].map((k) => <Table.Th key={k}>{t(k)}</Table.Th>)}</Table.Tr></Table.Thead>
            <Table.Tbody>{rows.map((r, i) => (
              <Table.Tr key={r[0]}>
                <Table.Td style={{ maxWidth: 260, overflowWrap: 'anywhere' }}>{r[0]}</Table.Td>
                <Table.Td><TextInput size="xs" value={r[1]} onChange={(e) => setCell(i, 1, e.currentTarget.value)} /></Table.Td>
                <Table.Td><Checkbox size="xs" checked={r[2]} onChange={(e) => setCell(i, 2, e.currentTarget.checked)} /></Table.Td>
                <Table.Td><NumberInput size="xs" w={70} value={r[3]} step={0.05} min={0.1} onChange={(v) => setCell(i, 3, Number(v) || 1)} /></Table.Td>
                <Table.Td><Checkbox size="xs" checked={r[4]} onChange={(e) => setCell(i, 4, e.currentTarget.checked)} /></Table.Td>
                <Table.Td><TextInput size="xs" value={r[5]} onChange={(e) => setCell(i, 5, e.currentTarget.value)} /></Table.Td>
              </Table.Tr>))}
            </Table.Tbody>
          </Table>
          {!rows.length && <Text c="dimmed" p="md">{tableLog}</Text>}
        </ScrollArea>
        <ScrollArea className="panel">
          <Stack gap="sm" p="sm">
            <div className="panel-title">{t('web.anim_mixamo')}</div>
            <TextInput size="sm" label={t('ui.folder_with_fbx')} value={folder} onChange={(e) => setFolder(e.currentTarget.value)} />
            <Group grow>
              <Button variant="default" onClick={() => readFolder()}>{t('ui.read_the_folder')}</Button>
              <Button variant="default" disabled={!rows.length} onClick={async () => { const r = await post<{ log: string }>('/api/anim/fbx_save', { folder, rows }); notifications.show({ message: r.log }); }}>{t('ui.save_the_settings')}</Button>
            </Group>
            <div className="field-note">{tableLog}</div>
            <Select size="sm" label={t('ui.weapons_in_hand_only_for_viewing')} data={opt.weapons} value={weapon} onChange={setWeapon} allowDeselect={false} />
            <Button disabled={running || !rows.length || !cur?.rigged} onClick={() => post('/api/anim/fbx', { id, folder, rows, weapon })}>{t('ui.retarget_onto_the_model')}</Button>
            <div className="panel-title" style={{ marginTop: 12 }}>{t('web.fmc_title')}</div>
            <div className="field-note">{t('web.fmc_note')}</div>
            <Group gap="xs" align="flex-end" wrap="nowrap">
              <Select size="sm" style={{ flex: 1 }} label={t('web.fmc_recording')} placeholder={t(recs.length ? 'web.fmc_pick' : 'web.fmc_none')} value={rec} onChange={setRec}
                data={recs.map((r) => ({ value: r.path, label: `${r.name} · ${r.seconds} ${t('web.fmc_sec')}${r.single_camera ? ' · ' + t('web.fmc_one_cam') : ''}` }))} nothingFoundMessage={t('web.fmc_none')} />
              <Button size="sm" variant="default" onClick={readRecs}>↻</Button>
            </Group>
            {recNow && <div className="field-note">{recNow.path} · {recNow.frames} · {recNow.fps} fps</div>}
            <TextInput size="sm" label={t('web.fmc_name')} placeholder={recNow?.name || ''} value={fname} onChange={(e) => setFname(e.currentTarget.value)} />
            <Group grow>
              <NumberInput size="sm" label={t('web.fmc_start')} min={0} step={0.5} decimalScale={2} value={fStart} onChange={setFStart} />
              <NumberInput size="sm" label={t('web.fmc_end')} min={0} step={0.5} decimalScale={2} value={fEnd} onChange={setFEnd} placeholder={recNow ? String(recNow.seconds) : ''} />
            </Group>
            <NumberInput size="sm" label={t('web.fmc_smooth')} description={t('web.fmc_smooth_info')} min={0} max={6} step={0.5} decimalScale={1} value={smooth} onChange={(v) => setSmooth(Number(v) || 0)} />
            <Button disabled={running || !rec} onClick={() => post('/api/anim/freemocap', { id, recording: rec, name: fname || recNow?.name || '', start: fStart, end: fEnd, smooth })}>{t('web.fmc_make')}</Button>
            {fmcDir && <div className="field-note">{t('web.fmc_where', fmcDir)}</div>}
          </Stack>
        </ScrollArea>
      </div>
    </div>
  );
}
