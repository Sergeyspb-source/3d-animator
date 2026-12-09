// Character → Overview: what the current character has (skeleton, face, looks, clips, pieces, the fitting room),
// each with the step that makes it; the character in 3D; add another from a GLB, open its folder, delete it.
import { useEffect, useState } from 'react';
import { Button, Group, Modal, NumberInput, ScrollArea, Stack, Text, UnstyledButton } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconFolder, IconPlus, IconRuler2, IconTrash } from '@tabler/icons-react';
import { fileUrl, get, live, post, useStore } from '../api';
import { useT } from '../i18n';
import { asCharacter, PickList, useCurrent, useObjects } from '../objects';
import type { Route } from '../nav';
import Viewer3D from '../components/Viewer3D';
import { askRemove, ObjectsChecklist } from '../components/RemoveModels';
import { pickModel, type Picked } from '../components/ModelPicker';

export interface Overview {
  id: string; name: string; dir: string; source: string | null; rigged: string | null; parts: string | null;
  rig: { kind: 'landmark' | 'auto'; file: string; when: string; bones: number; mouth: string | null; retopo: boolean; eyes: boolean; face_edits: boolean } | null;
  speech: number; worn: number; clips: Record<string, { file: string; when: string; count: number | null }>; hair: string[];
  files: { name: string; when: string; kb: number }[]; height: number | null; unit_factor?: number | null;
}

export function useOverview(id: string | null | undefined, again = 0) {
  const finished = useStore(live, (s) => s.finished);
  const [o, setO] = useState<Overview | null>(null);
  useEffect(() => { if (!id) { setO(null); return; } get<Overview>(`/api/char/overview?id=${encodeURIComponent(id)}`).then(setO).catch(() => setO(null)); }, [id, finished, again]);
  return o;
}

const m2 = (x: number) => x.toFixed(2).replace('.', ',');

/** «Model height»: the whole character made as tall as asked (rescale_character), after a question saying what changes */
// a height a figure cannot have (a model made in centimetres or millimetres read as metres, 84.5 «m»): what to say
export const oddHeight = (t: ReturnType<typeof useT>, h: number, f: number) =>
  t(f < 1 ? 'web.ov_h_odd_big' : 'web.ov_h_odd_small', m2(h));

// (a character's overview and a creature's: the same block - rescale_character scales a creature's passport too)
export function Height({ o, done }: { o: Pick<Overview, 'id' | 'name' | 'height' | 'unit_factor'>; done: () => void }) {
  const t = useT();
  const [want, setWant] = useState<number | string>(1.8);
  const [ask, setAsk] = useState(false);
  const [busy, setBusy] = useState(false);
  const [fac, setFac] = useState<number | null>(null);   // («Make it metres»: a factor, not a height)
  const h = o.height ?? 0;
  const typed = typeof want === 'number' ? want : parseFloat(String(want).replace(',', '.'));
  const n = fac ? h * fac : typed;
  const ok = Number.isFinite(typed) && typed >= 0.05 && typed <= 100 && Math.abs(typed - h) > 0.005;
  const go = async () => {
    setBusy(true);
    try {
      const r = await post<{ ok: boolean; log: string }>('/api/char/rescale', fac ? { id: o.id, factor: fac } : { id: o.id, height: n });
      notifications.show({ color: r.ok ? 'patina' : 'rust', message: r.log, autoClose: r.ok ? 8000 : false });
      if (r.ok) { setAsk(false); setFac(null); done(); }
    } catch (e) { notifications.show({ color: 'rust', message: String(e) }); }
    setBusy(false);
  };
  return (
    <div className="ov-row">
      <Group justify="space-between" wrap="nowrap" align="baseline">
        <Text size="sm" fw={600}>{t('web.ov_h_title')}</Text>
        <Text size="sm" c="dimmed">{o.height != null ? t('web.ov_h_now', m2(h)) : '—'}</Text>
      </Group>
      {o.unit_factor && h > 0 && (
        <div className="unit-warn">
          <Text size="sm">{oddHeight(t, h, o.unit_factor)}</Text>
          <Button size="xs" mt={6} leftSection={<IconRuler2 size={14} />} onClick={() => { setFac(o.unit_factor!); setAsk(true); }}>
            {t('web.ov_h_to_m', m2(h * o.unit_factor))}</Button>
        </div>)}
      <Group gap="xs" mt={6} wrap="nowrap" align="flex-end">
        <NumberInput size="xs" label={t('web.ov_h_new')} value={want} onChange={setWant} min={0.05} max={100} step={0.05}
          decimalScale={2} decimalSeparator="," style={{ flex: 1 }} />
        <Button size="xs" variant="default" leftSection={<IconRuler2 size={14} />} disabled={!ok || o.height == null}
          onClick={() => { setFac(null); setAsk(true); }}>{t('web.ov_h_fit')}</Button>
      </Group>
      <Text size="xs" c="dimmed" mt={6}>{t('web.ov_h_note')}</Text>
      <Modal opened={ask} onClose={() => !busy && setAsk(false)} title={t('web.ov_h_title')} centered>
        <Stack gap="sm">
          <Text size="sm" fw={600}>{t('web.ov_h_ask', o.name, m2(n || 0), m2(h))}</Text>
          <Text size="sm">{t('web.ov_h_ask_what')}</Text>
          <Text size="sm" c="dimmed">{t('web.ov_h_ask_backup')}</Text>
          <Text size="sm" c="dimmed">{t('web.ov_h_ask_game')}</Text>
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setAsk(false)} disabled={busy}>{t('web.cancel')}</Button>
            <Button onClick={go} loading={busy}>{t('web.ov_h_go')}</Button>
          </Group>
        </Stack>
      </Modal>
    </div>
  );
}

function Row({ title, state, note, ok, onOpen }: { title: string; state: string; note?: string; ok?: boolean; onOpen: () => void }) {
  const t = useT();
  return (
    <UnstyledButton className="ov-row" onClick={onOpen}>
      <Group justify="space-between" wrap="nowrap" align="flex-start">
        <div style={{ minWidth: 0 }}>
          <Text size="sm" fw={600}>{title}</Text>
          <Text size="sm" c={ok ? 'patina.4' : 'dimmed'}>{state}</Text>
          {note && <Text size="xs" c="dimmed">{note}</Text>}
        </div>
        <Text size="xs" c="dimmed" style={{ whiteSpace: 'nowrap' }}>{t('web.open')}</Text>
      </Group>
    </UnstyledButton>
  );
}

export default function CharOverview({ go }: { go: (r: Route) => void }) {
  const t = useT();
  const cur = useCurrent();
  const objs = useObjects();
  const [again, setAgain] = useState(0);
  const o = useOverview(asCharacter(cur) ? cur.id : null, again);
  const model = o ? o.rigged || o.source : null;

  const add = async (up: Picked | null) => {   // (a model chosen in our picker: its path, nothing uploaded)
    if (!up) return;
    try {
      const r = await post<{ ok: boolean; id?: string; log: string; height?: number | null; unit_factor?: number | null }>('/api/char/add', { path: up.path });
      if (!r.ok || !r.id) { notifications.show({ color: 'rust', message: r.log }); return; }
      objs.refresh();
      objs.choose(r.id);
      notifications.show({ color: 'patina', message: t('web.char_added', r.id.split('/')[1]) });
      if (r.unit_factor && r.height) notifications.show({ color: 'yellow', autoClose: false, message: t('web.ov_h_odd_added', r.id.split('/')[1], oddHeight(t, r.height, r.unit_factor)) });
    } catch (e) { notifications.show({ color: 'rust', message: String(e) }); }
  };

  const rig = o?.rig;
  const mouth = rig?.mouth === 'cut' ? t('web.ov_mouth_cut') : rig?.mouth === 'plate' ? t('web.ov_mouth_plate') : '';
  const clipText = o ? [o.clips.procedural && t('web.ov_clips_proc', o.clips.procedural.count ?? '✓'), o.clips.mixamo && t('web.ov_clips_mixamo', o.clips.mixamo.count ?? '✓')].filter(Boolean).join(', ') : '';
  const step = (section: string, s: string) => () => go({ section, step: s });

  return (
    <div className="work two">
      <div className="stage">
        <Viewer3D url={model ? fileUrl(model, `${o?.files.find((x) => model.endsWith(x.name))?.when}/${o?.height}`) : null} empty={t(asCharacter(cur) ? 'web.ov_no_model' : 'web.need_character')} person />
      </div>
      <ScrollArea className="panel">
        <Stack gap="sm" p="sm">
          <div>
            <div className="panel-title">{o?.name || t('web.sec_character')}</div>
            {o && <div className="field-note">{o.dir}</div>}
          </div>
          {/* at the top: under «Model height» the user did not find it */}
          <Group grow>
            <Button variant="default" leftSection={<IconPlus size={16} />} onClick={async () => add(await pickModel({ key: 'char', title: t('ui.char_add') }))}>{t('ui.char_add')}</Button>
            {o && <Button variant="default" leftSection={<IconFolder size={16} />} onClick={() => post('/api/open', { path: o.dir })}>{t('ui.char_open_folder')}</Button>}
          </Group>
          {!(asCharacter(cur)) && <PickList />}
          {o && <>
            <Row title={t('ui.skeleton')} ok={!!rig} onOpen={step('character', 'skeleton')}
              state={rig ? `${t(rig.kind === 'landmark' ? 'web.ov_landmark' : 'web.ov_auto')}, ${t('web.ov_bones', rig.bones)}` : t('web.ov_none')}
              note={rig ? `${rig.file}, ${rig.when}` : t('web.ov_skeleton_hint')} />
            {o.source && (   // the character's own model in «Models → Improve» (the fingers split apart, its texture); its skeleton built again after
              <Row title={t('web.step_improve')} onOpen={() => {
                localStorage.setItem('sf3d.improve_sel', `export:${o.id}`);
                localStorage.setItem('sf3d.imp_step', JSON.stringify('uv'));
                go({ section: 'models', step: 'improve' });
              }} state={t('web.ov_improve')} note={t('web.ov_improve_note')} />)}
            <Row title={t('web.step_face')} ok={!!(rig && (rig.mouth || rig.eyes))} onOpen={step('character', 'face')}
              state={rig && (rig.mouth || rig.eyes) ? [mouth, rig.eyes && t('web.ov_eyes'), rig.retopo && t('web.ov_retopo')].filter(Boolean).join(', ') : t('web.ov_none')}
              note={o.speech ? t('web.ov_speech', o.speech) : undefined} />
            <Row title={t('web.step_look')} ok={o.hair.length > 0} onOpen={step('character', 'look')}
              state={o.hair.length ? o.hair.map((x) => x.replace(/\.glb$/, '')).join(', ') : t('web.ov_none')} />
            <Row title={t('cr.anim_tab')} ok={!!clipText} onOpen={step('character', 'anim')} state={clipText || t('web.ov_none')} />
            <Row title={t('web.sec_equipment')} ok={o.worn > 0} onOpen={step('equipment', o.worn ? 'release' : 'catalog')} state={o.worn ? t('web.ov_worn', o.worn) : t('web.ov_none')} />
            <Row title={t('web.step_game')} onOpen={step('character', 'game')} state={t('ed.fitting_room_in_godot')} />
            <Height o={o} done={() => setAgain((x) => x + 1)} />
          </>}
          {o && (
            <details className="files">
              <summary>{t('web.files', o.files.length)}</summary>
              {o.files.map((f) => <div key={f.name} className="file-row"><span>{f.name}</span><span>{f.when}</span></div>)}
            </details>)}
          {o && <Button variant="subtle" color="rust" leftSection={<IconTrash size={16} />} onClick={() => askRemove([{ id: o.id, draft: false }])}>{t('ui.char_delete')}</Button>}
          {objs.characters.length > 0 && (
            <details className="files">
              <summary>{t('web.rm_manage', objs.characters.length)}</summary>
              <ObjectsChecklist list={objs.characters} />
            </details>)}
        </Stack>
      </ScrollArea>
    </div>
  );
}
