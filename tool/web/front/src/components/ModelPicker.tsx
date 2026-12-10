// Our own «Open» window for GLB models (the user, 2026-12-09: «а можно сделать чтобы был предпросмотр 3д моделей
// справа» - Windows' own dialog has no GLB preview). Left the places (the models' folder G:/Models, export, work, the
// folders chosen in Windows' dialog) and a path field; in the middle the folder's subfolders and models as pictures
// (/api/thumb); right the chosen model in 3D (turn, zoom) with its faces, size and file size. «Открыть» or a double
// click takes it - by its path on this machine, nothing uploaded; «С компьютера…»: Windows' own dialog (a file
// outside those folders; its folder may be read from then on), an upload when that cannot open.
// pickModel({key}) from anywhere: one window for the page (<ModelPickerHost/> in main.tsx); key: whose last folder
// to open on (each picker remembers its own).
import { useEffect, useRef, useState } from 'react';
import { Button, Group, Loader, Modal, NavLink, ScrollArea, Stack, Text, TextInput, UnstyledButton } from '@mantine/core';
import { IconArrowUp, IconDeviceDesktop, IconFolder, IconFolderOpen } from '@tabler/icons-react';
import { createStore, fileUrl, get, post, upload, useStore } from '../api';
import { useT } from '../i18n';
import ModelThumb from './ModelThumb';
import Viewer3D, { type Measured } from './Viewer3D';

export interface Picked { name: string; path: string }
interface Ask { key: string; title?: string; resolve: (p: Picked | null) => void }
const ask = createStore<Ask | null>(null);

export function pickModel(o: { key: string; title?: string } = { key: 'any' }): Promise<Picked | null> {
  return new Promise((resolve) => {
    const prev = ask.get();
    if (prev) prev.resolve(null);
    ask.set(() => ({ ...o, resolve }));
  });
}

interface Root { kind: string; path: string }
interface Entry { name: string; path: string; size?: number; mtime?: number }
interface Listing { dir: string; parent: string | null; dirs: Entry[]; files: Entry[] }

const lastKey = (key: string) => `sf3d.pick.${key}`;
const mb = (n?: number) => (n == null ? '' : n >= 1 << 20 ? `${(n / (1 << 20)).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

export function ModelPickerHost() {
  const t = useT();
  const cur = useStore(ask, (s) => s);
  const [roots, setRoots] = useState<Root[]>([]);
  const [ls, setLs] = useState<Listing | null>(null);
  const [path, setPath] = useState('');
  const [sel, setSel] = useState<Entry | null>(null);
  const [meas, setMeas] = useState<Measured | null>(null);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const go = async (dir: string) => {
    setErr(''); setBusy(true);
    try {
      const l = await get<Listing>(`/api/browse?dir=${encodeURIComponent(dir)}`);
      setLs(l); setPath(l.dir); setSel(null); setMeas(null);
      if (cur) try { localStorage.setItem(lastKey(cur.key), l.dir); } catch { /* */ }
    } catch (e) { setErr(String((e as Error).message || e)); setPath(dir); }
    finally { setBusy(false); }
  };
  useEffect(() => {   // opened: the places, then this picker's last folder (else the models' folder)
    if (!cur) return;
    get<Root[]>('/api/browse/roots').then((r) => {
      setRoots(r);
      let last = ''; try { last = localStorage.getItem(lastKey(cur.key)) || ''; } catch { /* */ }
      go(last || r[0]?.path || '').catch(() => {});
    }).catch((e) => setErr(String(e)));
  }, [cur]); // eslint-disable-line react-hooks/exhaustive-deps

  const done = (p: Picked | null) => { cur?.resolve(p); ask.set(() => null); };
  const open = (e: Entry | null) => { if (e) done({ name: e.name, path: e.path }); };
  const native = async () => {   // Windows' own dialog on this machine; an upload when it cannot open
    try {
      const r = await post<{ path: string | null }>('/api/pick', { kind: 'glb', initial: ls?.dir || '', title: cur?.title || t('web.mp_title') });
      if (r.path) done({ name: r.path.split('/').pop() || r.path, path: r.path });
    } catch { fileRef.current?.click(); }
  };
  const rootName = (r: Root) => t(`web.mp_root_${r.kind}`);

  return (
    <Modal opened={!!cur} onClose={() => done(null)} title={cur?.title || t('web.mp_title')} size="92vw" centered
      styles={{ body: { paddingTop: 4 } }} zIndex={400}>
      <div className="mpick">
        <div className="mpick-side">
          <ScrollArea h="100%">
            {roots.map((r) => (
              <NavLink key={r.path} label={rootName(r)} description={r.path} leftSection={<IconDeviceDesktop size={16} />}
                active={!!ls && (ls.dir === r.path || ls.dir.startsWith(r.path + '/'))} onClick={() => go(r.path)} />
            ))}
          </ScrollArea>
        </div>
        <div className="mpick-main">
          <Group gap={6} wrap="nowrap" mb={6}>
            <Button size="compact-sm" variant="default" disabled={!ls?.parent} onClick={() => ls?.parent && go(ls.parent)} leftSection={<IconArrowUp size={14} />}>
              {t('web.mp_up')}</Button>
            <TextInput size="xs" style={{ flex: 1 }} value={path} onChange={(e) => setPath(e.currentTarget.value)}
              onKeyDown={(e) => { if (e.key === 'Enter') go(path.replace(/\\/g, '/')); }} />
            {busy && <Loader size="xs" />}
          </Group>
          {err && <Text size="xs" c="rust.4" mb={6}>{t('web.mp_no_folder')}</Text>}
          <ScrollArea className="mpick-grid-box">
            <div className="mpick-grid">
              {ls?.dirs.map((d) => (
                <UnstyledButton key={d.path} className="mpick-tile dir" onDoubleClick={() => go(d.path)} onClick={() => go(d.path)} title={d.path}>
                  <IconFolder size={44} />
                  <Text size="xs" lineClamp={3} className="mpick-name">{d.name}</Text>
                </UnstyledButton>
              ))}
              {ls?.files.map((f) => (
                <UnstyledButton key={f.path} className={`mpick-tile${sel?.path === f.path ? ' on' : ''}`} title={f.name}
                  onClick={() => { setSel(f); setMeas(null); }} onDoubleClick={() => open(f)}>
                  <ModelThumb path={f.path} size={104} />
                  <Text size="xs" lineClamp={3} className="mpick-name">{f.name}</Text>
                </UnstyledButton>
              ))}
            </div>
            {ls && !ls.dirs.length && !ls.files.length && <Text size="sm" c="dimmed" p="md">{t('web.mp_empty')}</Text>}
          </ScrollArea>
        </div>
        <div className="mpick-view">
          <div className="mpick-3d">
            <Viewer3D url={sel ? fileUrl(sel.path, sel.mtime) : null} empty={t('web.mp_choose')} onMeasured={setMeas} />
          </div>
          {sel && (
            <Stack gap={2} mt={6}>
              <Text size="sm" fw={600} className="mpick-name" ta="left">{sel.name}</Text>
              <Text size="xs" c="dimmed">{t('web.mp_info', meas ? meas.faces.toLocaleString() : '…',
                meas ? meas.size.map((x) => x.toFixed(2)).join(' × ') : '…', mb(sel.size))}</Text>
            </Stack>
          )}
        </div>
      </div>
      <Group justify="space-between" mt="sm">
        <Button variant="subtle" color="gray" leftSection={<IconFolderOpen size={16} />} onClick={native}>{t('web.mp_native')}</Button>
        <Group gap="xs">
          <Button variant="default" onClick={() => done(null)}>{t('web.mp_cancel')}</Button>
          <Button disabled={!sel} onClick={() => open(sel)}>{t('web.mp_open')}</Button>
        </Group>
      </Group>
      <input ref={fileRef} type="file" accept=".glb" hidden onChange={async (e) => {
        const f = e.currentTarget.files?.[0]; if (!f) return;
        const [u] = await upload([f]); done(u);
      }} />
    </Modal>
  );
}
