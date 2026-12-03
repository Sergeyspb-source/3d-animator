// A model's thumbnail where a model is chosen (the top «Object», the knife's cards, lists): /api/thumb renders it once
// (F3D, kept in work/thumbs) - a soft box while it is rendered, a cube when none can be made; larger on hover (zoom).
// objThumb: the file of a character to show (its source model, the rigged one as the fallback).
//
// How they come: one record per picture for the whole page (every copy of it - the top field, a card, a list's line -
// shows it the moment one of them has it). Asked for only while a copy is on screen (a closed list's lines, kept in
// the page hidden, ask for nothing). The server answers at once - the picture, 404 (none), or 202 (being rendered:
// asked again a little later) - so no request waits on a render and the browser's few connections stay free.
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Group, HoverCard, Text } from '@mantine/core';
import { IconCube } from '@tabler/icons-react';
import type { SceneObject } from '../api';

export const thumbUrl = (path: string, alt?: (string | null | undefined)[]) =>
  `/api/thumb?path=${encodeURIComponent(path)}${alt && alt.filter(Boolean).length ? `&alt=${encodeURIComponent(alt.filter(Boolean).join('|'))}` : ''}`;

export const objThumb = (o?: SceneObject | null) => (o ? { path: o.source || o.rigged || '', alt: [o.rigged] } : { path: '', alt: [] });

type State = 'wait' | 'ready' | 'fail';
type Rec = { state: State; src: string; at: number; asking: boolean; tries: number; seen: number; subs: Set<() => void> };
const recs = new Map<string, Rec>();
const FRESH = 60_000; // a picture older than this is checked again when a copy of it comes on screen (a model remade)

const rec = (url: string) => {
  let r = recs.get(url);
  if (!r) { r = { state: 'wait', src: '', at: 0, asking: false, tries: 0, seen: 0, subs: new Set() }; recs.set(url, r); }
  return r;
};
const tell = (r: Rec) => r.subs.forEach((f) => f());

async function ask(url: string) {
  const r = rec(url);
  if (r.asking) return;
  r.asking = true;
  let again = 0;
  const stop = new AbortController();
  const timer = window.setTimeout(() => stop.abort(), 15_000); // a request never hangs on
  try {
    const res = await fetch(`${url}&wait=0`, { cache: 'no-cache', signal: stop.signal });
    if (res.status === 202) { await res.text().catch(() => ''); again = Math.min(800 + r.tries * 400, 3000); r.tries++; } // (read: the connection is kept)
    else if (res.ok) {
      const blob = await res.blob();
      if (r.src) URL.revokeObjectURL(r.src);
      Object.assign(r, { state: 'ready', src: URL.createObjectURL(blob), at: Date.now(), tries: 0 });
    } else if (res.status >= 400 && res.status < 500) Object.assign(r, { state: 'fail', at: Date.now() }); // (none, or a file it may not read: asked no more)
    else throw new Error(String(res.status));
  } catch {
    r.tries++;
    if (r.tries < 6) again = 3000; else if (r.state !== 'ready') r.state = 'fail';
  } finally {
    window.clearTimeout(timer);
    r.asking = false;
  }
  tell(r);
  // asked again only while some copy is still on screen; one coming on screen later asks anew
  if (again && r.seen > 0) window.setTimeout(() => { if (r.seen > 0) ask(url); }, again);
}

// the picture of a url for a box: asked for while the box is on screen
function useThumb(url: string) {
  const box = useRef<HTMLSpanElement>(null);
  const [, redraw] = useState(0);
  useEffect(() => {
    if (!url) return;
    const r = rec(url);
    const sub = () => redraw((n) => n + 1);
    r.subs.add(sub);
    sub();
    let on = false;
    const el = box.current;
    const io = el && 'IntersectionObserver' in window
      ? new IntersectionObserver(([e]) => {
        const now = e.isIntersecting;
        if (now === on) return;
        on = now;
        r.seen += now ? 1 : -1;
        if (now && (r.state === 'wait' || Date.now() - r.at > FRESH)) ask(url);
      }, { rootMargin: '80px' })
      : null;
    if (io && el) io.observe(el);
    else { on = true; r.seen++; ask(url); }
    return () => { io?.disconnect(); if (on) r.seen--; r.subs.delete(sub); };
  }, [url]);
  const r = url ? recs.get(url) : undefined;
  return { box, state: (r?.state ?? 'wait') as State, src: r?.src ?? '' };
}

export default function ModelThumb({ path, alt, size = 40, zoom = false }: { path?: string | null; alt?: (string | null | undefined)[]; size?: number; zoom?: boolean }) {
  const url = path ? thumbUrl(path, alt) : '';
  const { box, state, src } = useThumb(url);
  const dims = { width: size, height: size };
  const none = !path || state === 'fail';
  const pic = (
    <span ref={box} className={`mthumb${none ? ' none' : ''}${state === 'wait' && !none ? ' wait' : ''}`} style={dims}>
      {none ? <IconCube size={Math.round(size * 0.45)} /> : state === 'ready' && <img src={src} alt="" draggable={false} />}
    </span>
  );
  if (!zoom) return pic;
  // (the card stays in the tree while there is no picture yet - disabled - so the box is the same element when it comes)
  return (
    <HoverCard openDelay={250} closeDelay={60} position="right-start" withinPortal zIndex={1000} shadow="md" disabled={state !== 'ready'}>
      <HoverCard.Target>{pic}</HoverCard.Target>
      <HoverCard.Dropdown p={4}><img className="mthumb big" src={src} alt="" /></HoverCard.Dropdown>
    </HoverCard>
  );
}

// (a list's content is laid out as a table - Mantine's ScrollArea - and grows to its longest name: the name is held to
// this width, so it is cut and the list, 400-420 px wide, never scrolls sideways)
const OPT_TEXT = 280;

// a Select's option with the model's thumbnail (64 px: the figures are tall and thin; larger on hover) and its name
// (and a note under it); the name is cut, never the list scrolled sideways
export const thumbOption = (find: (id: string) => SceneObject | undefined, note?: (o: SceneObject) => ReactNode) =>
  ({ option }: { option: { value: string; label: string } }) => {
    const o = find(option.value);
    const th = objThumb(o);
    return (
      <Group gap={10} wrap="nowrap" w="100%">
        <ModelThumb path={th.path} alt={th.alt} size={64} zoom />
        <div style={{ minWidth: 0, flex: 1, overflow: 'hidden', maxWidth: OPT_TEXT }}>
          <Text size="sm" truncate>{o ? o.name : option.label}</Text>
          {o && note && <Text size="xs" c="dimmed" truncate>{note(o)}</Text>}
        </div>
      </Group>
    );
  };

// the same for a list of «category/name» models (Materials, Destructibles): paths - each name's GLB
export const assetOption = (paths: Record<string, string> | undefined) =>
  ({ option }: { option: { value: string; label: string } }) => (
    <Group gap={10} wrap="nowrap" w="100%">
      <ModelThumb path={paths?.[option.value]} size={64} zoom />
      <Text size="sm" truncate title={option.label} style={{ minWidth: 0, flex: 1, maxWidth: OPT_TEXT }}>{option.label}</Text>
    </Group>
  );
