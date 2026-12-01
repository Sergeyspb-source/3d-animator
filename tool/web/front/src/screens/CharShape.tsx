// Character → Shape: the built character's shape by hand, as in ZBrush - the markup editor opened with mode=shape
// (/editor/shape: brushes on the skin at rest, «Bone length», «Remove extra»); it saves through /api/char/shape/save
// itself. Here: a line on how it works and the Godot fitting room to check the result in motion.
import { Button, Group, Text, useMantineColorScheme } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { useEffect } from 'react';
import { live, onTaskFinished, post, useStore } from '../api';
import { useT } from '../i18n';
import { asCharacter, useCurrent } from '../objects';
import EditorFrame from '../components/EditorFrame';

export default function CharShape() {
  const t = useT();
  const { colorScheme } = useMantineColorScheme();
  const cur = useCurrent();
  const id = asCharacter(cur) ? cur.id : undefined;
  const running = useStore(live, (s) => Object.values(s.tasks).some((x) => x.kind === 'char' && x.meta?.char === id && (x.status === 'running' || x.status === 'queued')));
  useEffect(() => onTaskFinished((tk) => {
    if (tk.kind !== 'char' || tk.meta?.char !== id) return;
    if (tk.status === 'error') notifications.show({ color: 'rust', title: tk.title, message: tk.error || '' });
    else if (tk.status === 'done') notifications.show({ color: 'patina', message: tk.title });
  }), [id]);
  if (!id) return <div className="placeholder"><Text c="ember.3">{t('web.need_character')}</Text></div>;
  if (!cur?.rigged) return <div className="placeholder"><Text c="ember.3">{t('web.shape_no_rig')}</Text></div>;
  return (
    <div className="equip">
      <Group className="equip-head" gap="md" wrap="nowrap">
        <Text size="xs" c="dimmed" truncate style={{ flex: 1 }}>{t('web.shape_hint')}</Text>
        <Button size="compact-sm" variant="default" disabled={running} onClick={() => post('/api/char/wardrobe', { id })}>{t('ed.fitting_room_in_godot')}</Button>
      </Group>
      <EditorFrame src={`/editor/shape?id=${encodeURIComponent(id)}&theme=${colorScheme}`} title={t('web.step_shape')} />
    </div>
  );
}
