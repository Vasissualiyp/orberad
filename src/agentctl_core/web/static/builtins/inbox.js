// The inbox's panel, the bulk message action and the inbox's keys.

import { onCursor } from './list.js';

const panel = {
  type: 'inbox',
  title: 'Inbox',
  icon: 'inbox',
  multiple: true,
  defaultState: {},
  load: () => import('../agents/inbox/index.js').then((module) => module.createInbox),
};

const message = {
  id: 'message',
  label: 'Message…',
  icon: 'send',
  group: 'manage',
  order: 45,
  surfaces: ['bulk'],
  many: true,
  applies: (card) => card.word !== 'dead',
  // run once per picked card: the first opens the sheet for all of them
  async run(card, sdk) {
    const { openBulk } = await import('../agents/inbox/bulk.js');
    if (document.querySelector('.bulk-sheet')) return;
    openBulk(sdk, [...new Set([...sdk.state.get().ui.picked, card.ref])]);
  },
};

/** A command that calls one method of the focused pane's handle. */
const on =
  (name, ...args) =>
  (ctx) =>
    ctx.handle?.[name]?.(...args);
const cursorDo = (fn) => async (ctx) => {
  const ref = ctx.handle?.cursor();
  if (ref) await fn(ctx.sdk, ref);
};
// marks go through the agent actions, as the list's do
const marking = (id) => (ctx) => onCursor(ctx, id);

// [id, label, keys, group, run, more]
const COMMANDS = [
  ['down', 'Next row', ['j', 'ArrowDown'], 'Move', (c) => c.handle?.move(c.count || 1), true],
  ['up', 'Previous row', ['k', 'ArrowUp'], 'Move', (c) => c.handle?.move(-(c.count || 1)), true],
  ['first', 'First row', ['g g'], 'Move', on('moveTo', 'first')],
  ['last', 'Last row', ['G'], 'Move', on('moveTo', 'last')],
  ['half-down', 'Half a screen down', ['Ctrl-d'], 'Move', on('page', 1)],
  ['half-up', 'Half a screen up', ['Ctrl-u'], 'Move', on('page', -1)],
  ['open', 'Open the agent', ['Enter', 'l', 'o'], 'Open', on('open')],
  ['menu', 'Actions of the agent', ['.'], 'Open', on('menu')],
  ['reply', 'Reply in the row', ['r'], 'Compose', on('reply')],
  ['done', 'Mark done', ['x', 'd'], 'Marks', marking('mark-done')],
  ['idle', 'Mark idle', ['I'], 'Marks', marking('mark-idle')],
  ['unmark', 'Unmark', ['u'], 'Marks', marking('unmark')],
  ['pick', 'Select agents', ['v'], 'Marks', on('pick')],
  ['toggle', 'Select this agent', ['Space'], 'Marks', on('toggle')],
  [
    'continue',
    'Continue the limited agents',
    ['C'],
    'Other',
    cursorDo(async (sdk, ref) => {
      const card = sdk.state.get().fleet.cards[ref];
      if (card?.word !== 'limited') return;
      await (await import('../actions/agent.js')).continueKind(sdk, card.kind);
    }),
  ],
  [
    'answer',
    'Answer with that number',
    ['1', '2', '3', '4', '5', '6', '7', '8', '9'],
    'Other',
    (ctx) => ctx.handle?.answer?.(Number(/** @type {any} */ (ctx.event)?.key), ctx.event),
  ],
];

export function register(points) {
  points.contribute('core.panels', panel);
  points.contribute('core.agent_actions', message);
  for (const [name, label, keys, group, run, count] of COMMANDS) {
    const id = `inbox.${name}`;
    points.contribute('core.commands', {
      id,
      label,
      keys,
      scope: 'inbox',
      group,
      run,
      ...(count && { count: true }),
    });
  }
}
