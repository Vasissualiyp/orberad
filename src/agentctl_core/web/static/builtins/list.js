// The list's panel, badges, agent actions and keys; anything heavy is imported at first use.

import { drafts } from '../kernel/drafts.js';
import * as sdk from '../sdk/index.js';
import { callLater } from '../ui/overlay.js';

const MARKS = { done: 'done', idle: 'idle', working: 'in progress' };
const badge = (glyph, text, tone = 'neutral', label = '') => ({ glyph, text, tone, label });
const BADGES = {
  pinned: (c) => c.pinned && badge('pin', '', 'neutral', 'Pinned'),
  mark: (c) => c.mark && badge('flag', MARKS[c.mark] ?? c.mark),
  unseen: (c) => c.unseen && badge('dot', '', 'accent', 'New'),
  draft: (c) => drafts(sdk).has(c.ref) && badge('pencil', 'draft'),
  handoff: (c) =>
    (c.handoff_to?.length && badge('arrow-right', '', 'neutral', 'Handed off')) ||
    (c.handoff_from && badge('corner-up-left', '', 'neutral', 'Continues another agent')),
  'host-offline': (c) => c.host_stale && badge('cloud-off', 'offline', 'warn'),
  grep: (c) => c.grep && badge('search', c.grep.count > 99 ? '99+' : `${c.grep.count}`, 'accent'),
};
const act = (name, ...args) => import('../actions/agent.js').then((m) => m[name](...args));
const sheet = (name, ...args) => callLater(import('../actions/sheets.js'), name, ...args);
const alive = (c) => c.word !== 'dead';
const DISMISSABLE = new Set(['done', 'idle', 'error', 'limited', 'dead']);
// a bulk run says once what it did, so each action keeps its own toast to itself
const quiet = (ctx) => ({ undo: !ctx.bulk });
const marks = (state) => (c, s, ctx) => act('mark', s, c.ref, state, quiet(ctx));
const to = (state) => (c) =>
  alive(c) && c.mark !== state && !(state === 'done' && c.word === state);
const pins = (on) => (c, s) => act('pin', s, c.ref, on);
const go = (c, s, ctx) => (ctx.open ? ctx.open(c.ref) : s.nav.go(s.nav.agent(c.ref)));
const deletes = (c, s, ctx) =>
  sheet(ctx.cards ? 'deleteEndedSheet' : 'deleteSheet', ctx.cards ?? c, s, ctx.event);

// id, label, order, group, icon, applies, run, surfaces (bulk ones take many cards)
// prettier-ignore
const [MENU, BULK, TRAY, IDLE] = [['menu', 'chat'], ['menu', 'chat', 'bulk'], ['menu', 'tray'],
  ['menu', 'chat', 'tray', 'bulk']];
// prettier-ignore
/** @type {any[][]} */
const ACTIONS = [
  ['open', 'Open', 10, 'open', 'external', () => true, go, TRAY],
  ['mark-done', 'Mark done', 30, 'mark', 'check-square', to('done'), marks('done'), BULK],
  ['mark-idle', 'Mark idle', 31, 'mark', 'flag', to('idle'), marks('idle'), IDLE],
  ['mark-working', 'Mark in progress', 32, 'mark', 'flag', to('working'), marks('working'), MENU],
  ['unmark', 'Unmark', 33, 'mark', 'flag', (c) => Boolean(c.mark), marks(null), BULK],
  ['pin', 'Pin to top', 40, 'manage', 'pin', (c) => !c.pinned, pins(true), MENU],
  ['unpin', 'Unpin', 40, 'manage', 'pin', (c) => c.pinned, pins(false), MENU],
  ['rename', 'Rename…', 41, 'manage', 'pencil', (c) => !c.sub,
    (c, s) => sheet('renameSheet', c, s), MENU],
  ['continue', 'Continue', 42, 'manage', 'play', (c) => c.word === 'limited',
    (c, s) => act('continueKind', s, c.kind), MENU],
  ['dismiss', 'Dismiss', 50, 'manage', 'eye-off', (c) => !c.dismissed && DISMISSABLE.has(c.word),
    (c, s, ctx) => act('dismiss', s, c.ref, quiet(ctx)), BULK],
  ['restore', 'Restore', 50, 'manage', 'undo', (c) => c.dismissed,
    (c, s, ctx) => act('undismiss', s, c.ref, quiet(ctx)), BULK],
  ['revive', 'Revive…', 51, 'manage', 'rotate-ccw',
    (c, ctx) => !alive(c) && c.resumable && ctx.features?.revive,
    (c, s, ctx) => sheet('reviveSheet', c, s, ctx.event), MENU],
  ['delete', 'Delete…', 90, 'danger', 'trash', (c, ctx) => !alive(c) && ctx.features?.delete,
    deletes, BULK],
  ['kill', 'Kill agent…', 91, 'danger', 'stop', (c) => alive(c) && !c.sub,
    (c, s) => sheet('killSheet', c, s), MENU],
];

/** Run a registered action on the card under the cursor, when it applies. */
export function onCursor(ctx, ...ids) {
  const { session, fleet } = sdk.state.get();
  const card = ctx.handle?.target?.() ?? fleet.cards[ctx.handle?.cursor?.()];
  const { role, features = {} } = session;
  if (!card || role === 'viewer') return;
  const via = ctx.via === 'key' ? 'key' : 'click';
  const all = { surface: 'list', role, features, via, event: ctx.event };
  const found = ids.map((id) => sdk.points.get('core.agent_actions', id));
  return found.find((one) => one?.applies(card, all))?.run(card, sdk, all);
}

// prettier-ignore
const [on, does] = [(name, ...args) => (c) => c.handle?.[name](...args),
  (...ids) => (c) => onCursor(c, ...ids)];
const [goNew, hasNew] = [() => sdk.nav.go('/app/new'), () => sdk.points.get('core.pages', 'new')];
// false gives the digit back to the dispatcher, which then counts with it
function answers(c) {
  const card = c.handle?.target();
  if (!card?.permission && !card?.question) return false;
  const digit = Number(c.event?.key);
  import('../actions/answer/index.js').then((m) => m.answerKey(card, digit, sdk, c.event));
}

// id, label, keys, help section, run, and what else the command needs
// prettier-ignore
/** @type {any[][]} */
const COMMANDS = [
  ['down', 'Next agent', ['j', 'ArrowDown'], 'Move', (c) => c.handle?.move(c.count || 1), { count: true }],
  ['up', 'Previous agent', ['k', 'ArrowUp'], 'Move', (c) => c.handle?.move(-(c.count || 1)), { count: true }],
  ['first', 'First agent', ['g g'], 'Move', on('moveTo', 'first')],
  ['last', 'Last agent', ['G'], 'Move', on('moveTo', 'last')],
  ['pagedown', 'Half a screen down', ['Ctrl-d'], 'Move', on('page', 1)],
  ['pageup', 'Half a screen up', ['Ctrl-u'], 'Move', on('page', -1)],
  ['open', 'Open the agent', ['Enter', 'l', 'o'], 'Open', on('open')],
  ['menu', 'Actions of the agent', ['.'], 'Open', on('menu')],
  ['space', 'Open subagents, or tick while selecting', ['Space'], 'Open', on('space')],
  ['done', 'Mark done', ['x', 'd'], 'Marks', does('mark-done'), { palette: 'done' }],
  ['idle', 'Mark idle', ['I'], 'Marks', does('mark-idle'), { palette: 'idle' }],
  ['unmark', 'Unmark', ['u'], 'Marks', does('unmark'), { palette: 'unmark' }],
  ['pin', 'Pin or unpin', ['p'], 'Marks', does('pin', 'unpin'), { palette: 'pin' }],
  ['dismiss', 'Dismiss', [], 'Marks', does('dismiss'), { palette: 'dismiss' }],
  ['pick', 'Select agents', ['v'], 'Marks', on('pick'), { palette: 'select' }],
  ['leave', 'Stop selecting', ['Escape'], 'Marks', on('leave'), { when: (c) => c.handle?.picking?.() }],
  ['fold', 'Fold the section', ['z'], 'Views', on('fold'), { palette: 'fold' }],
  ['foldmode', 'Next fold mode', ['Z'], 'Views', on('foldMode'), { palette: 'foldall' }],
  ['bygroup', 'By group or by rank', ['w'], 'Views', on('byGroup'), { palette: 'bygroup' }],
  ['rank', 'Order by rank', [], 'Views', on('byGroup', 'rank'), { palette: 'rank' }],
  ['continue', 'Continue limited agents', ['C'], 'Other', does('continue'), { palette: 'continue' }],
  ['new', 'New agent', ['n'], 'Other', goNew, { when: hasNew }],
  ['answer', 'Answer with that choice', [...'123456789'], 'Other', answers],
];

export function register(points) {
  points.contribute('core.panels', {
    type: 'list',
    title: 'Agents',
    icon: 'list',
    multiple: true,
    defaultState: {},
    load: () => import('../agents/list/index.js').then((module) => module.createList),
  });
  Object.entries(BADGES).forEach(([id, of], at) => {
    const render = (c) => of(c) || null;
    points.contribute('core.badges', { id, place: 'card', order: (at + 1) * 10, render });
  });
  for (const [id, label, order, group, symbol, applies, run, surfaces] of ACTIONS) {
    points.contribute('core.agent_actions', {
      id,
      label,
      order,
      group,
      icon: symbol,
      applies: (c, ctx) => Boolean(applies(c, ctx)),
      run,
      surfaces,
      many: surfaces.includes('bulk'),
      danger: group === 'danger',
      zone: /^(mark-done|mark-working|unmark|delete|kill)$/.test(id) ? 'quick' : undefined,
    });
  }
  for (const [id, label, keys, group, run, more] of COMMANDS) {
    const command = { id: `list.${id}`, label, keys, group, scope: 'list', run };
    points.contribute('core.commands', { ...command, ...more });
  }
}
