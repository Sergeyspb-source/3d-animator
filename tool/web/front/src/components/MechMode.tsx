// Skeleton -> «Mechanical» (a character's or a creature's): the robot's skeleton made a mechanical rig
// (web/mech_api.py -> tool/mech_rig.py): every plate on one bone, the joints cut along the model's grooves and given
// a ball / hinge / sleeve (or kept whole with a narrow flexible band where they hardly turn), its clips put on the new
// body, the stretched triangles counted before and after. The stage plays the mechanical clips; the panel says per
// joint what was done and why, with the parts coloured (front, side, three-quarter).
import { useEffect, useState } from 'react';
import { Badge, Button, Group, ScrollArea, Select, Stack, Table, Text } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconSettingsAutomation } from '@tabler/icons-react';
import { fileUrl, get, live, onTaskFinished, post, useStore } from '../api';
import { useT } from '../i18n';
import MechViewer from './MechViewer';
import { ZoomImage } from './Zoom';

type Count = { triangles: number; border: number; stretched_any: number; bent_any: number; stretched_border: number; worst: number };
type Joint = { mode: string; piece: string; deg: number; why: string; parent: string; radius: number; crease: number; cut: string };
type Report = { kind?: string; before?: Count; after?: Count; rig?: { splits: number; bands: number; pieces: number; caps: number };
  joints?: Record<string, Joint>; previews?: string[] };
type State = { id: string; kind: string; rigged: string; clips: string | null; mech: string | null; mech_clips: string | null; report: Report };

export default function MechMode({ id }: { id: string }) {
  const t = useT();
  const [st, setSt] = useState<State | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [clip, setClip] = useState<string | null>(null);
  const [clips, setClips] = useState<string[]>([]);
  const busy = useStore(live, (s) => Object.values(s.tasks).some((x) => x.kind === 'mech' && x.meta?.char === id && (x.status === 'running' || x.status === 'queued')));
  const load = () => get<State>(`/api/mech/state?id=${encodeURIComponent(id)}`).then((x) => { setSt(x); setErr(null); }).catch((e) => { setSt(null); setErr(String(e)); });
  useEffect(() => { load(); }, [id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => onTaskFinished((tk) => {
    if (tk.kind !== 'mech' || tk.meta?.char !== id) return;
    if (tk.status === 'error') notifications.show({ color: 'rust', title: tk.title, message: tk.error || '', autoClose: false });
    load();
  }), [id]); // eslint-disable-line react-hooks/exhaustive-deps
  const run = () => post('/api/mech/rig', { id }).catch((e) => notifications.show({ color: 'rust', message: String(e) }));

  const r = st?.report || {};
  const model = st?.mech_clips || st?.mech;
  const joints = Object.entries(r.joints || {});
  const n = (x?: number) => (x == null ? '—' : String(x));
  return (
    <div className="work two" style={{ flex: 1 }}>
      <div className="stage">
        <MechViewer url={model ? fileUrl(model, st?.report?.rig ? JSON.stringify(st.report.rig).length : 0) : null} clip={clip}
          empty={err || t('mech.rig_empty')} onClips={(c) => { setClips(c); if (!c.includes(clip || '')) setClip(c.find((x) => x.startsWith('walk')) || c[0] || null); }} />
      </div>
      <ScrollArea className="panel"><Stack gap="sm" p="sm">
        <div className="panel-title">{t('mech.mode')}</div>
        <div className="field-note">{t('mech.mode_note')}</div>
        {st && <Group gap={6}><Badge variant="light">{t(`mech.kind_${st.kind}`)}</Badge>{st.clips ? <Badge variant="outline">{t('mech.has_clips')}</Badge> : <Badge color="rust" variant="outline">{t('mech.no_clips')}</Badge>}</Group>}
        <Button leftSection={<IconSettingsAutomation size={16} />} disabled={!st || busy} loading={busy} onClick={run}>{st?.mech ? t('mech.rig_again') : t('mech.rig_go')}</Button>
        {clips.length > 1 && <Select size="xs" label={t('mech.clip')} value={clip} allowDeselect={false} onChange={setClip} data={clips} />}
        {r.rig && <Text size="sm">{t('mech.rig_summary', r.rig.splits, r.rig.bands, r.rig.pieces, r.rig.caps)}</Text>}
        {(r.before || r.after) && (
          <Table withTableBorder fz="xs" verticalSpacing={2}>
            <Table.Thead><Table.Tr><Table.Th /><Table.Th>{t('mech.before')}</Table.Th><Table.Th>{t('mech.after')}</Table.Th></Table.Tr></Table.Thead>
            <Table.Tbody>
              <Table.Tr><Table.Td>{t('mech.c_stretched')}</Table.Td><Table.Td>{n(r.before?.stretched_any)}</Table.Td><Table.Td>{n(r.after?.stretched_any)}</Table.Td></Table.Tr>
              <Table.Tr><Table.Td>{t('mech.c_bent')}</Table.Td><Table.Td>{n(r.before?.bent_any)}</Table.Td><Table.Td>{n(r.after?.bent_any)}</Table.Td></Table.Tr>
              <Table.Tr><Table.Td>{t('mech.c_border')}</Table.Td><Table.Td>{n(r.before?.border)}</Table.Td><Table.Td>{n(r.after?.border)}</Table.Td></Table.Tr>
              <Table.Tr><Table.Td>{t('mech.c_worst')}</Table.Td><Table.Td>{n(r.before?.worst)}</Table.Td><Table.Td>{n(r.after?.worst)}</Table.Td></Table.Tr>
            </Table.Tbody>
          </Table>)}
        {(r.previews || []).length > 0 && <Group gap={6} grow>{(r.previews || []).map((p) => <ZoomImage key={p} src={p} group={r.previews} />)}</Group>}
        {joints.length > 0 && <>
          <Text size="sm" fw={600}>{t('mech.joints')}</Text>
          <Table fz="xs" verticalSpacing={2} striped>
            <Table.Tbody>
              {joints.map(([b, j]) => (
                <Table.Tr key={b} title={j.why}>
                  <Table.Td>{b}</Table.Td>
                  <Table.Td>{t(`mech.m_${j.mode}`)}</Table.Td>
                  <Table.Td>{j.mode === 'split' ? t(`mech.p_${j.piece}`) : ''}</Table.Td>
                  <Table.Td>{Math.round(j.deg)}°</Table.Td>
                </Table.Tr>))}
            </Table.Tbody>
          </Table>
          <div className="field-note">{t('mech.joints_note')}</div>
        </>}
      </Stack></ScrollArea>
    </div>
  );
}
