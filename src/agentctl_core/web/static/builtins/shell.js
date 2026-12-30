// The pages, themes and the commands that work everywhere.

import { inboxCount, needsYouCount } from '../kernel/cards.js';
import { HOME, router } from '../kernel/router.js';

const INBOX = '/app/inbox';
const emit = (name, data) => (ctx) => ctx.sdk.events.emit(name, data);
const go = (route) => () => router().go(route);
const setAll = (ctx, all) => ctx.sdk.state.slice('ui').update({ all });
const desktop = (ctx) => !ctx.sdk.state.get().ui.phone;

async function undo(ctx) {
  const stack = ctx.sdk.services.get('core.undo', '>=1,<2');
  if (!(await stack?.runLast())) ctx.sdk.ui.toast('Nothing to undo.');
}

// id, label, group, run and what else the command has
/** @type {[string, string, string, Function, object][]} */
const COMMANDS = [
  ['help', 'Keyboard help', 'Other', emit('shell.help'), { keys: ['?'], palette: 'help' }],
  ['palette', 'Command palette', 'Other', emit('shell.palette'), { keys: [':'], when: desktop }],
  ['go.agents', 'Go to Agents', 'Go to', go(HOME), { keys: ['g f'], palette: 'fleet' }],
  ['alias.ga', 'Go to Agents', 'Go to', go(HOME), { keys: ['g a'] }],
  ['go.inbox', 'Go to Inbox', 'Go to', go(INBOX), { keys: ['g i'], palette: 'inbox' }],
  ['pane.left', 'Pane on the left', 'Move', emit('shell.pane', { dir: -1 }), { keys: ['H'] }],
  ['pane.right', 'Pane on the right', 'Move', emit('shell.pane', { dir: 1 }), { keys: ['L'] }],
  ['column.toggle', 'Fold the column', 'Views', emit('shell.column'), { keys: ['\\'] }],
  [
    'view.all',
    'Main agents or all',
    'Views',
    (ctx) => setAll(ctx, !ctx.sdk.state.get().ui.all),
    { keys: ['m'] },
  ],
  ['view.showall', 'Show all agents', 'Views', (ctx) => setAll(ctx, true), { palette: 'all' }],
  ['view.main', 'Show main agents', 'Views', (ctx) => setAll(ctx, false), { palette: 'main' }],
  ['view.ended', 'Show or hide ended', 'Views', emit('shell.ended'), { palette: 'ended' }],
  [
    'theme',
    'Theme: light, dark or system',
    'Other',
    (ctx, arg) => ctx.sdk.events.emit('shell.theme', { theme: arg }),
    { palette: 'theme', args: 'theme' },
  ],
  [
    'look',
    'Design: base or an installed one',
    'Other',
    (ctx, arg) => ctx.sdk.events.emit('shell.look', { look: arg }),
    // only where a design is installed
    {
      palette: 'look',
      args: 'text',
      when: () => Boolean(document.querySelector('link[data-look]')),
    },
  ],
  ['undo', 'Undo the last action', 'Other', undo, { palette: 'undo' }],
];

export function register(points) {
  points.contribute('core.pages', {
    id: 'agents',
    title: 'Agents',
    icon: 'list',
    key: 'g f',
    route: HOME,
    section: 'main',
    order: 10,
    ownHeader: true,
    count: needsYouCount,
    load: () => import('../agents/page.js').then((module) => module.createSplitPage('list')),
  });
  points.contribute('core.pages', {
    id: 'inbox',
    title: 'Inbox',
    icon: 'inbox',
    key: 'g i',
    route: INBOX,
    section: 'main',
    order: 20,
    ownHeader: true,
    count: inboxCount,
    load: () => import('../agents/page.js').then((module) => module.createSplitPage('inbox')),
  });
  points.contribute('core.pages', {
    id: 'devices',
    title: 'Devices',
    icon: 'key',
    key: 'g d',
    route: '/app/devices',
    section: 'more',
    load: () => import('../login/devices.js').then((module) => module.createDevicesPage),
  });
  for (const [id, label, group, run, more] of COMMANDS) {
    points.contribute('core.commands', { id, label, group, run, scope: 'global', ...more });
  }
  for (const [id, label] of [
    ['light', 'Light'],
    ['dark', 'Dark'],
  ]) {
    points.contribute('core.themes', { id, label, css: `css/themes/${id}.css` });
  }
}
