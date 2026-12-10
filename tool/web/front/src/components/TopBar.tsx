import { ActionIcon, Badge, Button, Group, Menu, Text, Tooltip, UnstyledButton, useMantineColorScheme } from '@mantine/core';
import { spotlight } from '@mantine/spotlight';
import { IconHeart, IconLanguage, IconMoon, IconSearch, IconSun, IconSettings } from '@tabler/icons-react';
import { live, useStore } from '../api';
import { useI18n } from '../i18n';
import { type Route } from '../nav';

// the card's memory as heat: cold iron while there is room, ember when it fills, yellow heat when nearly full
const heatOf = (pct: number) => (pct > 85 ? '#f2c14e' : pct > 55 ? '#e0782e' : '#6f7c88');
const DONATE_URL = 'https://boosty.to/neuropoligon/donate';

export default function TopBar({ go, testBench }: { route: Route; go: (r: Route) => void; testBench: boolean }) {
  const { t, lang, langs, setLang } = useI18n();
  const { colorScheme, setColorScheme } = useMantineColorScheme();
  const gpu = useStore(live, (s) => s.gpu);
  const tasks = useStore(live, (s) => s.tasks);
  const connected = useStore(live, (s) => s.connected);
  const running = Object.values(tasks).filter((x) => x.status === 'running');
  const queued = Object.values(tasks).filter((x) => x.status === 'queued');
  const pct = gpu.total ? (100 * (gpu.used || 0)) / gpu.total : 0;
  // (the object the editors work on is chosen at the top of their right panel now: components/ObjectPicker, App)

  return (
    <Group h="100%" px="sm" gap="sm" wrap="nowrap" className="topbar">
      <Text className="brand">3d-animator</Text>
      {testBench && <Badge color="yellow" variant="light">{t('web.test_bench')}</Badge>}
      <div style={{ flex: 1 }} />
      {/* the author's Boosty (the «Нейрополигон» channel): opens in the browser, apart from the app's window */}
      <Tooltip label="boosty.to/neuropoligon">
        <Button component="a" href={DONATE_URL} target="_blank" rel="noopener noreferrer" size="compact-xs" variant="light"
          color="orange" leftSection={<IconHeart size={14} />} aria-label="Donate">Donate</Button>
      </Tooltip>
      <Tooltip label={t('web.gpu_tip', gpu.used ?? '—', gpu.total ?? '—', gpu.util ?? '—') + (gpu.sf3d ? '. ' + t('web.sf3d_loaded') : '')}>
        <UnstyledButton className="gpu" onClick={() => go({ section: 'gpu', step: '' })}>
          <Group gap={6} wrap="nowrap">
            <Text size="xs" c="dimmed">{t('web.gpu')}</Text>
            <div className="heatmeter"><i style={{ width: `${pct}%`, background: heatOf(pct) }} /></div>
            <Text size="xs">{gpu.used != null ? `${(gpu.used / 1024).toFixed(1)} / ${((gpu.total || 0) / 1024).toFixed(0)}` : '—'}</Text>
          </Group>
        </UnstyledButton>
      </Tooltip>
      <UnstyledButton onClick={() => go({ section: 'tasks', step: '' })}>
        <Group gap={6} wrap="nowrap">
          <span className={'mark ' + (running.length ? 'running' : 'cancelled')} />
          <Text size="xs">{running.length ? t('web.tasks_running', running.length + queued.length) : t('web.tasks_none')}</Text>
        </Group>
      </UnstyledButton>
      {!connected && <Badge color="rust" variant="light">{t('web.offline')}</Badge>}
      <Tooltip label={t('web.search_tip')}><ActionIcon variant="subtle" color="gray" onClick={() => spotlight.open()} aria-label={t('web.search_tip')}><IconSearch size={18} /></ActionIcon></Tooltip>
      <Menu position="bottom-end">
        <Menu.Target><ActionIcon variant="subtle" color="gray" aria-label="language"><IconLanguage size={18} /></ActionIcon></Menu.Target>
        <Menu.Dropdown>
          {Object.entries(langs).map(([code, name]) => (
            <Menu.Item key={code} onClick={() => setLang(code)} fw={code === lang ? 700 : 400}>{name}</Menu.Item>))}
        </Menu.Dropdown>
      </Menu>
      <Tooltip label={t('web.theme')}>
        <ActionIcon variant="subtle" color="gray" onClick={() => setColorScheme(colorScheme === 'dark' ? 'light' : 'dark')} aria-label={t('web.theme')}>
          {colorScheme === 'dark' ? <IconSun size={18} /> : <IconMoon size={18} />}
        </ActionIcon>
      </Tooltip>
      <Tooltip label={t('ui.settings_2')}><ActionIcon variant="subtle" color="gray" onClick={() => go({ section: 'settings', step: '' })} aria-label={t('ui.settings_2')}><IconSettings size={18} /></ActionIcon></Tooltip>
    </Group>
  );
}
