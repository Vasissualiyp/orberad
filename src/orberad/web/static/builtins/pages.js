// The pages beside the agents and the inbox.

import { referable } from '../kernel/tokens.js';

const owner = (session) => session.role !== 'viewer' && !session.read_only;
const has = (feature) => (session) => Boolean(session.features?.[feature]);

const PAGES = [
  {
    id: 'new',
    title: 'New agent',
    icon: 'plus',
    key: 'g n',
    section: 'main',
    order: 30,
    gate: owner,
    load: () => import('../agents/new/page.js').then((module) => module.createNewPage),
  },
  {
    id: 'hosts',
    title: 'Hosts',
    icon: 'cpu',
    key: 'g h',
    section: 'other',
    order: 50,
    gate: has('hosts'),
    // the machines that are down, as the board says it
    count: (state) =>
      state.fleet.hosts.filter((h) => h.tmux !== false && h.stale && h.error).length,
    load: () => import('../hosts/page.js').then((module) => module.createHostsPage),
  },
  {
    id: 'settings',
    title: 'Settings',
    icon: 'gear',
    key: 'g ,',
    section: 'other',
    order: 60,
    gate: has('settings'),
    load: () => import('../settings/page.js').then((module) => module.createSettingsPage),
  },
  {
    id: 'plugins',
    title: 'Plugins',
    icon: 'plug',
    section: 'other',
    order: 61,
    gate: has('plugins'),
    load: () => import('../plugins/page.js').then((module) => module.createPluginsPage),
  },
  {
    id: 'keys',
    title: 'Keyboard',
    icon: 'keyboard',
    section: 'other',
    order: 70,
    load: () => import('../shell/keymap.js').then((module) => module.createKeymapPage),
  },
];

export function register(points) {
  // a card or a group dragged onto the prompt of the New form leaves its token there
  points.contribute('core.drop_targets', {
    id: 'new-prompt',
    accepts: (kind) => referable(points, kind),
    yields: (kind) => kind !== 'agent' && kind !== 'group',
    zone: '.new-prompt',
    drop(payload, ctx) {
      const detail = { kind: ctx.kind, payload };
      ctx.el.dispatchEvent(new CustomEvent('orberad:reference', { bubbles: true, detail }));
    },
  });
  for (const page of PAGES) {
    points.contribute('core.pages', { ...page, route: `/app/${page.id}` });
  }
}
