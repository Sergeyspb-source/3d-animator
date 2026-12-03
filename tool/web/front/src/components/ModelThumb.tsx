// A model's thumbnail where a model is chosen (the top «Object», the knife's cards, lists): /api/thumb renders it once
// (F3D, kept in work/thumbs) - a box with a soft background while it comes, a cube when none can be made; larger on
// hover (zoom). objThumb: the file of a character to show (its source model, the rigged one as the fallback).
import { useEffect, useState, type ReactNode } from 'react';
import { Group, HoverCard, Text } from '@mantine/core';
import { IconCube } from '@tabler/icons-react';
import type { SceneObject } from '../api';

export const thumbUrl = (path: string, alt?: (string | null | undefined)[]) =>
  `/api/thumb?path=${encodeURIComponent(path)}${alt && alt.filter(Boolean).length ? `&alt=${encodeURIComponent(alt.filter(Boolean).join('|'))}` : ''}`;

export const objThumb = (o?: SceneObject | null) => (o ? { path: o.source || o.rigged || '', alt: [o.rigged] } : { path: '', alt: [] });

// at most two thumbnails asked for at a time: a browser keeps 6 connections to the server, and a list of 30 models
// asking at once would hold them all while the renders run - the app's own requests (state, saves) would wait
const MAX = 2;
let busy = 0;
const waiting: (() => void)[] = [];
const take = (go: () => void) => { if (busy < MAX) { busy++; go(); } else waiting.push(go); };
const give = () => { const next = waiting.shift(); if (next) next(); else busy = Math.max(0, busy - 1); };
const loaded = new Set<string>(); // shown once: in the browser's cache, no turn needed

// -> [the url once it is this picture's turn (null till then), let go: the turn handed on - once, on load, error or unmount]
function useQueued(url: string): [string | null, () => void] {
  const [src, setSrc] = useState<string | null>(url && loaded.has(url) ? url : null);
  const [release, setRelease] = useState<() => void>(() => () => {});
  useEffect(() => {
    if (!url || loaded.has(url)) { setSrc(url || null); setRelease(() => () => {}); return; }
    let live = true, held = false;
    const free = () => { if (held) { held = false; give(); } };
    const go = () => { if (!live) { give(); return; } held = true; setSrc(url); };
    setSrc(null);
    setRelease(() => free);
    take(go);
    return () => { live = false; const i = waiting.indexOf(go); if (i >= 0) waiting.splice(i, 1); free(); };
  }, [url]);
  return [src, release];
}

export default function ModelThumb({ path, alt, size = 40, zoom = false }: { path?: string | null; alt?: (string | null | undefined)[]; size?: number; zoom?: boolean }) {
  const [bad, setBad] = useState(false);
  const url = path ? thumbUrl(path, alt) : '';
  const [src, release] = useQueued(bad ? '' : url);
  const box = { width: size, height: size };
  if (!path || bad) return <span className="mthumb none" style={box}><IconCube size={Math.round(size * 0.45)} /></span>;
  // the turn is given back when the picture comes (or fails); until then a soft empty box
  const done = (ok: boolean) => { if (ok) loaded.add(url); release(); if (!ok) setBad(true); };
  const img = src
    ? <img className="mthumb" src={src} style={box} alt="" onLoad={() => done(true)} onError={() => done(false)} draggable={false} />
    : <span className="mthumb" style={box} />;
  if (!zoom) return img;
  return (
    <HoverCard openDelay={250} closeDelay={60} position="right-start" withinPortal shadow="md">
      <HoverCard.Target>{img}</HoverCard.Target>
      <HoverCard.Dropdown p={4}><img className="mthumb big" src={url} alt="" /></HoverCard.Dropdown>
    </HoverCard>
  );
}

// a Select's option with the model's thumbnail and its name (and a note under it)
export const thumbOption = (find: (id: string) => SceneObject | undefined, note?: (o: SceneObject) => ReactNode) =>
  ({ option }: { option: { value: string; label: string } }) => {
    const o = find(option.value);
    const th = objThumb(o);
    return (
      <Group gap={8} wrap="nowrap">
        <ModelThumb path={th.path} alt={th.alt} size={36} />
        <div style={{ minWidth: 0 }}>
          <Text size="sm" truncate>{o ? o.name : option.label}</Text>
          {o && note && <Text size="xs" c="dimmed" truncate>{note(o)}</Text>}
        </div>
      </Group>
    );
  };
