// The object the editors work on (a character in Character and Equipment, a creature in Creatures): one choice for
// the whole app (objects.tsx), shown at the top of the right panel of every editor of those sections (App puts it
// there, .obj-dock) - the list with the models' thumbnails, the chosen one's thumbnail by the field.
import { ActionIcon, Group, Select, Tooltip } from '@mantine/core';
import { IconRefresh } from '@tabler/icons-react';
import { useI18n } from '../i18n';
import { useObjects } from '../objects';
import ModelThumb, { objThumb, thumbOption } from './ModelThumb';

export default function ObjectPicker({ kind }: { kind: 'character' | 'creature' }) {
  const { t } = useI18n();
  const objs = useObjects();
  // a model can be listed both as a character and as a creature (export\character\front, nurgls_medium); Mantine's
  // Select throws on a value given twice and the whole page went black - each id once, under the first group it is in
  const seen = new Set<string>();
  const once = (list: typeof objs.characters) => list.filter((o) => !seen.has(o.id) && !!seen.add(o.id));
  const fits = (o: (typeof objs.characters)[number]) => (kind === 'creature' ? o.as_creature : o.as_character);
  const data = [
    { group: t('web.characters'), items: once(objs.characters.filter(fits)).map((o) => ({ value: o.id, label: `${o.name}   ${o.tags}` })) },
    { group: t('web.creatures'), items: once(objs.creatures.filter(fits)).map((o) => ({ value: o.id, label: `${o.name}   ${o.tags}` })) },
  ].filter((g) => g.items.length);
  const byId = (id: string) => objs.characters.find((o) => o.id === id) || objs.creatures.find((o) => o.id === id);
  const cur = data.some((g) => g.items.some((x) => x.value === objs.current)) ? objs.current : null;
  const th = objThumb(cur ? byId(cur) : null);
  return (
    <Group gap={6} wrap="nowrap" className="obj-picker">
      <ModelThumb path={th.path} alt={th.alt} size={30} zoom />
      <Select size="xs" style={{ flex: 1, minWidth: 0 }} data={data} value={cur} onChange={(v) => objs.choose(v)} searchable
        placeholder={t(kind === 'creature' ? 'web.pick_creature' : 'web.kf_pick_char')} aria-label={t('web.current_object')}
        nothingFoundMessage={t('web.nothing_found')} comboboxProps={{ width: 420, position: 'bottom-end' }} maxDropdownHeight={520}
        renderOption={thumbOption(byId, (o) => o.tags)} />
      <Tooltip label={t('ui.refresh')}><ActionIcon variant="subtle" color="gray" onClick={objs.refresh} aria-label={t('ui.refresh')}><IconRefresh size={16} /></ActionIcon></Tooltip>
    </Group>
  );
}
