// Models -> Mechanisms: the tech world's working units (web/mech_api.py, tool/mech_units.py) - a class and a seed
// give a unit with its own small skeleton and clip (gears that mesh, a chain round its sprockets, a piston, a rotor,
// a core that pulses...). «Show» makes it in Blender (a task) and plays it here; «Into the model» puts the units on
// the chosen bones of a mechanical robot (made in Skeleton -> Mechanical): their motion goes into every clip, a span
// unit (a piston, a strut, a spring) from one bone to another follows the joint; «To export» keeps one as a prop.
import { useEffect, useState } from 'react';
import { ActionIcon, Button, Group, NumberInput, ScrollArea, Select, Slider, Stack, Text, TextInput, Tooltip } from '@mantine/core';
import { useLocalStorage } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconDice5, IconDeviceFloppy, IconEye, IconPlus, IconRobot, IconX } from '@tabler/icons-react';
import { fileUrl, get, live, onTaskFinished, post, useStore } from '../api';
import { useT } from '../i18n';
import MechViewer from '../components/MechViewer';

type Cls = { id: string; label: string; about: string; span: boolean; joint: boolean; params: Record<string, unknown>; clips: string[]; kind: string };
type Made = { glb?: string; info?: { params: Record<string, unknown>; clips: Record<string, { seconds: number; loop: boolean }>; faces: number; info: { size?: number } } };
type Target = { id: string; label: string; mech: string };
type MechState = { id: string; kind: string; bones: string[]; mech: string | null; mech_clips: string | null; units_glb: string | null; units: { cls: string; seed: number; bone: string; bone2?: string }[] };
type Plan = { cls: string; seed: number; bone: string; bone2?: string | null; at: number; at2?: number; size?: number; turn?: number };

export default function MechUnits() {
  const t = useT();
  const [classes, setClasses] = useState<Cls[]>([]);
  const [cls, setCls] = useLocalStorage({ key: 'sf3d.mech_cls', defaultValue: 'rotor' });
  const [seed, setSeed] = useLocalStorage<number>({ key: 'sf3d.mech_seed', defaultValue: 1 });
  const [made, setMade] = useState<Made>({});
  const [clip, setClip] = useState<string | null>(null);
  const [clips, setClips] = useState<string[]>([]);
  const [name, setName] = useState('');
  const [targets, setTargets] = useState<Target[]>([]);
  const [target, setTarget] = useLocalStorage<string | null>({ key: 'sf3d.mech_target', defaultValue: null });
  const [ms, setMs] = useState<MechState | null>(null);
  const [bone, setBone] = useState<string | null>(null);
  const [bone2, setBone2] = useState<string | null>(null);
  const [at, setAt] = useState(0.5);
  const [size, setSize] = useState<number | string>('');
  const [turn, setTurn] = useState<number | string>(0);
  const [plan, setPlan] = useState<Plan[]>([]);
  const [show, setShow] = useState<'unit' | 'robot'>('unit');
  const finished = useStore(live, (s) => s.finished);
  // (this step's own jobs only: a robot's mechanical rig being made elsewhere does not hold the previews)
  const busy = useStore(live, (s) => Object.values(s.tasks).some((x) => x.kind === 'mech' && (x.meta?.job === 'unit' || x.meta?.job === 'attach') && (x.status === 'running' || x.status === 'queued')));

  const c = classes.find((x) => x.id === cls);
  const loadUnit = () => get<Made>(`/api/mech/unit?cls=${cls}&seed=${seed}`).then(setMade).catch(() => setMade({}));
  const loadState = (id: string | null) => {
    if (!id) { setMs(null); return; }
    get<MechState>(`/api/mech/state?id=${encodeURIComponent(id)}`).then(setMs).catch(() => setMs(null));
  };
  useEffect(() => { get<{ classes: Cls[] }>('/api/mech/classes').then((r) => setClasses(r.classes)).catch(() => setClasses([])); }, []);
  useEffect(() => { get<{ list: Target[] }>('/api/mech/targets').then((r) => setTargets(r.list)).catch(() => setTargets([])); }, [finished]);
  useEffect(() => { loadUnit(); setName(`${cls}_${seed}`); }, [cls, seed]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { loadState(target); }, [target]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => onTaskFinished((tk) => {
    if (tk.kind !== 'mech') return;
    if (tk.status === 'error') notifications.show({ color: 'rust', title: tk.title, message: tk.error || '', autoClose: false });
    if (tk.status === 'done' && tk.meta?.job === 'unit') { loadUnit(); setShow('unit'); }
    if (tk.status === 'done' && tk.meta?.job === 'attach') { loadState(target); setShow('robot'); }
  }), [cls, seed, target]); // eslint-disable-line react-hooks/exhaustive-deps

  const make = () => post('/api/mech/unit', { cls, seed }).catch((e) => notifications.show({ color: 'rust', message: String(e) }));
  const exportIt = () => post<{ glb: string }>('/api/mech/unit_export', { cls, seed, name })
    .then((r) => notifications.show({ color: 'patina', message: t('mech.exported', r.glb.replaceAll('/', '\\')) }))
    .catch((e) => notifications.show({ color: 'rust', message: String(e) }));
  const add = () => {
    if (!bone || !c) return;
    setPlan([...plan, { cls, seed, bone, bone2: c.span ? bone2 : null, at, at2: 0.5, size: size === '' ? undefined : Number(size), turn: Number(turn) || 0 }]);
  };
  const attach = () => target && post('/api/mech/attach', { id: target, units: plan.map((p) => ({ ...p, bone2: p.bone2 || undefined })) })
    .catch((e) => notifications.show({ color: 'rust', message: String(e) }));

  const url = show === 'robot' && ms?.units_glb ? fileUrl(ms.units_glb) : made.glb ? fileUrl(made.glb) : null;
  const bones = (ms?.bones || []).filter((b) => !b.startsWith('mech'));
  const label = (id: string) => classes.find((x) => x.id === id)?.label || id;

  return (
    <div className="work two">
      <div className="stage">
        <MechViewer url={url} clip={clip} empty={t('mech.empty')} onClips={(n) => { setClips(n); if (!n.includes(clip || '')) setClip(n[0] || null); }} />
        {c && show === 'unit' && <div className="stage-note">{c.about}</div>}
      </div>
      <ScrollArea className="panel"><Stack gap="sm" p="sm">
        <div className="panel-title">{t('web.step_mech')}</div>
        <Select label={t('mech.class')} value={cls} allowDeselect={false} onChange={(v) => v && setCls(v)} maxDropdownHeight={480}
          data={[{ group: t('mech.group_units'), items: classes.filter((x) => !x.joint).map((x) => ({ value: x.id, label: x.label })) },
            { group: t('mech.group_joints'), items: classes.filter((x) => x.joint).map((x) => ({ value: x.id, label: x.label })) }].filter((g) => g.items.length)} />
        <Group gap={6} align="flex-end" wrap="nowrap">
          <NumberInput style={{ flex: 1 }} label={t('mech.seed')} value={seed} min={1} max={99999} onChange={(v) => setSeed(Number(v) || 1)} />
          <Tooltip label={t('mech.seed_random')}>
            <ActionIcon size="lg" variant="default" onClick={() => setSeed(1 + Math.floor(Math.random() * 9999))} aria-label={t('mech.seed_random')}><IconDice5 size={18} /></ActionIcon>
          </Tooltip>
        </Group>
        <Button leftSection={<IconEye size={16} />} loading={busy} disabled={busy} onClick={make}>{made.glb ? t('mech.remake') : t('mech.make')}</Button>
        {made.info && <>
          <Text size="xs" c="dimmed">{t('mech.made_info', made.info.faces, Object.keys(made.info.clips).join(', '))}</Text>
          <Text size="xs" c="dimmed" style={{ whiteSpace: 'pre-wrap' }}>{Object.entries(made.info.params).map(([k, v]) => `${k}: ${v}`).join(' · ')}</Text>
        </>}
        {clips.length > 1 && <Select size="xs" label={t('mech.clip')} value={clip} allowDeselect={false} onChange={setClip} data={clips} />}
        {ms?.units_glb && <Group gap={6}>
          <Button size="xs" variant={show === 'unit' ? 'filled' : 'default'} onClick={() => setShow('unit')}>{t('mech.show_unit')}</Button>
          <Button size="xs" variant={show === 'robot' ? 'filled' : 'default'} onClick={() => setShow('robot')}>{t('mech.show_robot')}</Button>
        </Group>}

        <Text size="sm" fw={600} mt="xs">{t('mech.export_title')}</Text>
        <Group gap={6} align="flex-end" wrap="nowrap">
          <TextInput style={{ flex: 1 }} size="xs" label={t('mech.name')} value={name} onChange={(e) => setName(e.currentTarget.value)} />
          <Button size="xs" leftSection={<IconDeviceFloppy size={14} />} disabled={!made.glb} onClick={exportIt}>{t('mech.export')}</Button>
        </Group>

        <Text size="sm" fw={600} mt="xs">{t('mech.attach_title')}</Text>
        <div className="field-note">{t('mech.attach_note')}</div>
        <Select size="xs" label={t('mech.target')} placeholder={t('mech.target_ph')} value={target} onChange={setTarget}
          data={targets.map((x) => ({ value: x.id, label: x.label }))} nothingFoundMessage={t('mech.no_targets')} />
        {ms && <>
          <Select size="xs" searchable label={c?.span ? t('mech.bone_from') : t('mech.bone')} value={bone} onChange={setBone} data={bones} />
          {c?.span && <Select size="xs" searchable label={t('mech.bone_to')} value={bone2} onChange={setBone2} data={bones} />}
          <Text size="xs">{t('mech.at')}</Text>
          <Slider size="sm" min={0} max={1} step={0.05} value={at} onChange={setAt} marks={[{ value: 0, label: '0' }, { value: 1, label: '1' }]} />
          {!c?.span && <Group gap={6} grow>
            <NumberInput size="xs" label={t('mech.size')} value={size} min={0.02} max={5} step={0.05} decimalScale={2} onChange={setSize} placeholder={made.info?.info?.size ? String(Math.round(made.info.info.size * 100) / 100) : ''} />
            <NumberInput size="xs" label={t('mech.turn')} value={turn} min={-180} max={180} step={15} onChange={setTurn} />
          </Group>}
          <Button size="xs" variant="default" leftSection={<IconPlus size={14} />} disabled={!bone || (c?.span && !bone2)} onClick={add}>{t('mech.add', label(cls), seed)}</Button>
          {plan.map((p, i) => (
            <Group key={i} gap={6} wrap="nowrap" justify="space-between">
              <Text size="xs" truncate>{label(p.cls)} #{p.seed} → {p.bone}{p.bone2 ? ` → ${p.bone2}` : ''}</Text>
              <ActionIcon size="sm" variant="subtle" onClick={() => setPlan(plan.filter((_, k) => k !== i))} aria-label="✕"><IconX size={14} /></ActionIcon>
            </Group>))}
          <Button leftSection={<IconRobot size={16} />} disabled={!plan.length || busy} loading={busy} onClick={attach}>{t('mech.attach', plan.length)}</Button>
          {ms.units.length > 0 && <Text size="xs" c="dimmed">{t('mech.attached', ms.units.map((u) => `${label(u.cls)} → ${u.bone}${u.bone2 ? '→' + u.bone2 : ''}`).join(', '))}</Text>}
        </>}
      </Stack></ScrollArea>
    </div>
  );
}
