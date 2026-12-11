// Equipment: a finished piece | the procedural catalogue and its Workshop (shape, fit, materials: one step since
// 2026-12-11) | armour off a model → Check → Fitting room → Release, and Character → Looks. One procedural editor
// (tool/armour_gen_editor.html) stays loaded under all of them, on the current character: the Workshop and Looks show it
// with their part of its rail, Check shows its stage beside the shell's report, the catalogue's tiles, the Fitting room
// and Release cover it with pages of their own (EquipSteps). It talks to the shell by messages (adapters/armour_editor.js): the piece on and its
// catalogue come from it; the shell asks it to take a piece, to open one made before, to press its buttons. Its
// requests reach the server through the hidden field and button below (the editor's own way to talk to its page).
import { useEffect, useMemo, useRef, useState } from 'react';
import { Button, Group, SegmentedControl, Text, useMantineColorScheme } from '@mantine/core';
import { useLocalStorage } from '@mantine/hooks';
import { notifications } from '@mantine/notifications';
import { IconPhoto } from '@tabler/icons-react';
import { WearPanel, OutfitPanel } from './EquipTools';
import { CatalogPage, CheckPanel, FittingPage, ReleasePage, type CatBlock, type Made, type PieceOn } from './EquipSteps';
import { get, onTaskFinished } from '../api';
import { useI18n } from '../i18n';
import { asCharacter, useCurrent } from '../objects';
import LoadingVeil, { useFrameLoading } from '../components/LoadingVeil';
import type { Route, Step } from '../nav';
import { ZoomImage } from '../components/Zoom';

interface Shot { path: string; caption: string }
type Tab = 'shape' | 'fit' | 'materials';
const TABS: Tab[] = ['shape', 'fit', 'materials'];
// the three ways to a piece, each a step of its own in the menu (once one «Catalog» with a switch: hard to find):
// a finished GLB put on (WearPanel), a procedural piece from the catalogue, armour cut off a dressed model (OutfitPanel)
const PICK = ['ready', 'catalog', 'outfit'];

export default function EquipWorkspace({ step, info, bridge, wear, go }:
  { step: string; info?: Step; bridge: [string, string]; wear: string[]; go: (r: Route) => void }) {
  const { t, lang } = useI18n();
  const { colorScheme } = useMantineColorScheme();
  const cur = useCurrent();
  const frame = useRef<HTMLIFrameElement>(null);
  const [tab, setTab] = useLocalStorage<Tab>({ key: 'sf3d.eq_tab', defaultValue: 'shape' });
  const [catalog, setCatalog] = useLocalStorage<CatBlock[]>({ key: 'sf3d.eq_catalog', defaultValue: [] });
  const [piece, setPiece] = useState<PieceOn | null>(null);
  const [made, setMade] = useState<Made | null>(null);
  const [shots, setShots] = useState<Shot[]>([]);
  const [showShots, setShowShots] = useState(false);
  const rigged = asCharacter(cur) ? cur.rigged : null;
  // «Процедурная генерация брони» is one step with the Workshop (the user saw them as one thing, 2026-12-11): its tiles
  // while no piece is open, the editor (shape, fit, materials) once one is - picked, opened from a list, or still open
  // from before; «Сменить вещь» shows the tiles again (browse) without closing it
  const [browse, setBrowse] = useState(false);
  const [picking, setPicking] = useState(false);
  const editing = step === 'catalog' && !browse && (!!piece?.piece || picking);
  // (what the editor shows: under the three ways to a piece, its catalogue)
  // (the Fitting room covers it as Release does: its rail as there)
  const editorStep = editing ? (TABS.includes(tab) ? tab : 'shape') : PICK.includes(step) ? 'catalog' : step === 'fitting' ? 'release' : step;
  const stepNow = useRef(editorStep);
  stepNow.current = editorStep;
  // a new page only for another character, theme or language (the step it opens on is the one shown then)
  const src = useMemo(() => (rigged ? `/editor/equip?rigged=${encodeURIComponent(rigged)}&step=${stepNow.current}&theme=${colorScheme}&lang=${lang}` : null),
    [rigged, colorScheme, lang]);
  const loading = useFrameLoading(frame, src);
  const toEditor = (msg: object) => frame.current?.contentWindow?.postMessage(msg, location.origin);

  useEffect(() => { toEditor({ type: 'sf3d-step', step: editorStep }); }, [editorStep]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const on = (e: MessageEvent) => {
      if (e.origin !== location.origin || e.source !== frame.current?.contentWindow) return;
      if (e.data?.type === 'sf3d-piece') { setPiece(e.data); if (e.data.piece) setPicking(false); }
      else if (e.data?.type === 'sf3d-catalog' && Array.isArray(e.data.blocks) && e.data.blocks.length) setCatalog(e.data.blocks);
    };
    window.addEventListener('message', on);
    return () => window.removeEventListener('message', on);
  }, [setCatalog]);
  useEffect(() => { setPiece(null); }, [rigged]);
  // (the hair and beards too, for the Fitting room: Release lists the armour alone)
  const [hairMade, setHairMade] = useState<Made | null>(null);
  const loadMade = () => {
    if (!rigged) return;
    get<Made>(`/api/equip/made?rigged=${encodeURIComponent(rigged)}`).then(setMade).catch(() => setMade(null));
    get<Made>(`/api/equip/made?rigged=${encodeURIComponent(rigged)}&hair=1`).then(setHairMade).catch(() => setHairMade(null));
  };
  useEffect(() => { setMade(null); setHairMade(null); setBrowse(false); setPicking(false); loadMade(); }, [rigged]); // eslint-disable-line react-hooks/exhaustive-deps
  const goStep = (s: string) => go({ section: 'equipment', step: s });
  useEffect(() => onTaskFinished((tk) => {
    if (tk.kind !== 'equip') return;
    loadMade();
    if (tk.result?.shots?.length && tk.meta?.action !== 'qa') { setShots(tk.result.shots); setShowShots(true); }
    if (tk.status === 'error') notifications.show({ color: 'rust', title: tk.title, message: tk.error || '' });
    else if (tk.status === 'done' && tk.meta?.action === 'generate')   // the bake made: the check is next
      notifications.show({ color: 'patina', title: tk.title, message: (
        <Group gap="xs" justify="space-between"><Text size="sm">{t('web.eq_baked_next')}</Text>
          <Button size="compact-xs" onClick={() => goStep('check')}>{t('web.eq_to_check')}</Button></Group>) });
  }), []); // eslint-disable-line react-hooks/exhaustive-deps

  // (a tile or a piece made: the editor in this step; from Release, Check or the Fitting room too)
  const pick = (p: string, style: string | null) => { toEditor({ type: 'sf3d-pick', piece: p, style }); setBrowse(false); setPicking(true); if (step !== 'catalog') goStep('catalog'); };
  const open = (item: string) => { toEditor({ type: 'sf3d-open', item }); setBrowse(false); setPicking(true); goStep('catalog'); };
  const check = (item: string) => { toEditor({ type: 'sf3d-open', item }); goStep('check'); };
  const press = (id: string) => toEditor({ type: 'sf3d-click', id });

  const send = async () => {   // the editor wrote its request into the field and «clicked» the button
    const ta = document.querySelector<HTMLTextAreaElement>(`#${bridge[0]} textarea`);
    if (!ta || !ta.value) return;
    try {
      const r = await fetch('/api/equip/action', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: ta.value });
      const js = await r.json();
      if (!r.ok) throw new Error(js.detail || r.statusText);
      if (js.shots?.length) { setShots(js.shots); setShowShots(true); }
    } catch (e) {
      notifications.show({ color: 'rust', message: String(e) });
    }
  };

  const pieceName = <Text size="sm" fw={600} style={{ whiteSpace: 'nowrap' }}>{t('web.piece')}: <Text span c={piece?.label ? undefined : 'dimmed'} fw={600}>{piece?.label || t('web.no_piece')}</Text></Text>;
  const about = editing ? t(`web.eq_tab_${editorStep}_about`) : info ? t(info.about) : '';
  const cover = (PICK.includes(step) && !editing) || step === 'release' || step === 'fitting';
  return (
    <div className="equip">
      <Group className="equip-head" gap="md" wrap="nowrap">
        {(editing || !PICK.includes(step)) && step !== 'release' && step !== 'fitting' && pieceName}
        {editing && <SegmentedControl size="xs" value={editorStep} onChange={(v) => setTab(v as Tab)}
          data={TABS.map((k) => ({ value: k, label: t(`web.eq_tab_${k}`) }))} />}
        <Text size="xs" c="dimmed" truncate style={{ flex: 1 }}>{about}</Text>
        {editing && piece?.piece && <Button size="compact-sm" variant="subtle" color="gray" onClick={() => setBrowse(true)}>{t('web.eq_change_piece')}</Button>}
        {(editing || step === 'look') && shots.length > 0 && <Button size="compact-sm" variant={showShots ? 'light' : 'subtle'} color="gray"
          leftSection={<IconPhoto size={14} />} onClick={() => setShowShots(!showShots)}>{t('web.shots', shots.length)}</Button>}
      </Group>
      {(editing || step === 'look') && showShots && shots.length > 0 && (
        <div className="shots">{shots.map((s) => (
          <ZoomImage key={s.path} src={s.path} group={shots.map((x) => x.path)} captions={shots.map((x) => x.caption)} title={s.caption} h={150} w="auto" fit="contain" />))}
        </div>)}
      <div className={'eq-body' + (step === 'check' ? ' check' : '')}>
        <div className="eq-editor">
          {src ? <div className="frame-box">
            <iframe ref={frame} key={src} src={src} className="equip-frame" title={t('web.editor_title')} onLoad={() => toEditor({ type: 'sf3d-hello' })} />
            {loading && !cover && <LoadingVeil text={t('web.loading_model')} />}
          </div>
            : <div className="placeholder"><Text c="ember.3">{asCharacter(cur) ? t('web.need_rig', cur.name) : t('web.need_character')}</Text></div>}
        </div>
        {step === 'check' && rigged && <CheckPanel rigged={rigged} piece={piece} press={press} />}
        {src && cover && (
          <div className="eq-cover">
            {step === 'ready' && <WearPanel ids={wear} />}
            {step === 'outfit' && <OutfitPanel />}
            {step === 'catalog' && <CatalogPage catalog={catalog} made={made} current={piece} pick={pick} open={open} back={() => setBrowse(false)} />}
            {step === 'release' && <ReleasePage made={made} reload={loadMade} open={open} check={check} press={press} toCatalog={() => { setBrowse(true); goStep('catalog'); }} />}
            {step === 'fitting' && rigged && <FittingPage rigged={rigged} made={made} hair={hairMade} press={press} open={open} />}
          </div>)}
      </div>
      <div id={bridge[0]} hidden><textarea defaultValue="" /></div>
      <button id={bridge[1]} type="button" hidden onClick={send} />
    </div>
  );
}
