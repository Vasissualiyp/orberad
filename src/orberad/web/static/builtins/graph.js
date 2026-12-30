// The graph view: its panel, the layers of the base and its keys. The drawing is imported when
// the graph is first shown.

import { load, save } from '../kernel/storage.js';
import * as sdk from '../sdk/index.js';

let drawn = null;

/** id and z of the base's layers; a plugin puts its own between them. */
const LAYERS = [
  ['circles', 10],
  ['links', 20],
  ['projects', 30],
  ['nodes', 40],
  ['labels', 50],
  ['selection', 60],
];

/** Run a registered action on the selected agent, when it applies. */
function onSelected(ctx, ...ids) {
  const card = ctx.handle?.target();
  const { role, features = {} } = sdk.state.get().session;
  if (!card || role === 'viewer') return;
  const via = ctx.via === 'key' ? 'key' : 'click';
  const all = { surface: 'graph', role, features, via, event: ctx.event, sdk };
  const found = ids.map((id) => sdk.points.get('core.agent_actions', id));
  return found.find((one) => one?.applies(card, all))?.run(card, sdk, all);
}

/** Every live member of the selected agent's group is marked done. */
function groupDone(ctx) {
  const card = ctx.handle?.target();
  const action = sdk.points.get('core.group_actions', 'group-done');
  const state = sdk.state.get();
  const group = card && state.fleet.groups.find((one) => one.id === card.group_id);
  const { role, features = {} } = state.session;
  if (!group || !action || role === 'viewer') return;
  const members = Object.values(state.fleet.cards).filter((one) => one.group_id === group.id);
  const all = { surface: 'graph', role, features, via: 'key', event: ctx.event, members };
  if (action.applies(group, all)) return action.run(group, sdk, all);
}

// false gives the digit back to the dispatcher, which then counts with it
function answer(ctx) {
  const card = ctx.handle?.target();
  if (!card?.permission && !card?.question) return false;
  const digit = Number(ctx.event?.key);
  import('../actions/answer/index.js').then((m) => m.answerKey(card, digit, sdk, ctx.event));
}

function toggleView() {
  const ui = sdk.state.slice('ui');
  const view = sdk.state.get().ui.view === 'graph' ? 'list' : 'graph';
  if (sdk.nav.current().page !== 'agents') sdk.nav.go('/app/agents');
  ui.update({ view });
  // the agents page keeps the choice too; this one holds when it is not there yet
  if (load('view') !== view) save('view', view);
}

const on =
  (name, ...args) =>
  (ctx) =>
    ctx.handle?.[name](...args);
const does =
  (...ids) =>
  (ctx) =>
    onSelected(ctx, ...ids);

// id, label, keys, help section, run
/** @type {[string, string, string[], string, Function][]} */
const COMMANDS = [
  ['left', 'Agent to the left', ['h', 'ArrowLeft'], 'Move', on('move', 'left')],
  ['right', 'Agent to the right', ['l', 'ArrowRight'], 'Move', on('move', 'right')],
  ['up', 'Agent above', ['k', 'ArrowUp'], 'Move', on('move', 'up')],
  ['down', 'Agent below', ['j', 'ArrowDown'], 'Move', on('move', 'down')],
  ['open', 'Open the agent', ['Enter'], 'Open', on('open')],
  ['escape', 'Close the chat, or clear the selection', ['Escape'], 'Open', on('clear')],
  ['menu', 'Actions of the selection', ['.'], 'Open', on('menu')],
  ['zoomin', 'Zoom in', ['+', '='], 'Views', on('zoom', 1.25)],
  ['zoomout', 'Zoom out', ['-'], 'Views', on('zoom', 0.8)],
  ['filter', 'Filter', ['/'], 'Views', on('focusFilter')],
  ['done', 'Mark done', ['x', 'd'], 'Marks', does('mark-done')],
  ['idle', 'Mark idle', ['I'], 'Marks', does('mark-idle')],
  ['unmark', 'Unmark', ['u'], 'Marks', does('unmark')],
  ['pin', 'Pin or unpin', ['p'], 'Marks', does('pin', 'unpin')],
  ['continue', 'Continue limited agents', ['C'], 'Other', does('continue')],
  ['move', 'Move to a group', ['M'], 'Other', does('move')],
  ['timeline', 'Its timeline', ['t'], 'Open', on('timeline')],
  ['groupdone', 'Mark the group done', ['D'], 'Marks', groupDone],
  ['answer', 'Answer with that choice', [...'123456789'], 'Other', answer],
];

export function register(points) {
  points.contribute('core.panels', {
    type: 'graph',
    title: 'Graph',
    icon: 'graph',
    multiple: true,
    defaultState: {},
    load: async () => {
      const [view, layers] = await Promise.all([
        import('../graph/index.js'),
        import('../graph/layers.js'),
      ]);
      drawn = layers.LAYERS;
      return view.createGraph;
    },
  });
  for (const [id, z] of LAYERS) {
    points.contribute('core.graph_layers', {
      id,
      z,
      frame: (ctx) => drawn[id].frame(ctx),
      hit: (ctx, x, y, opts) => drawn[id].hit?.(ctx, x, y, opts) ?? null,
    });
  }
  for (const [id, label, keys, group, run] of COMMANDS) {
    const command = { id: `graph.${id}`, label, keys, group, run, scope: 'graph' };
    points.contribute('core.commands', command);
  }
  // no key scope is needed to fit: a phone's ribbon runs this one
  points.contribute('core.commands', {
    id: 'graph.fit',
    label: 'Fit the graph',
    keys: ['0'],
    group: 'Views',
    scope: 'graph',
    run: (ctx) => ctx.sdk.events.emit('graph.fit'),
  });
  points.contribute('core.commands', {
    id: 'graph.view',
    label: 'List or graph',
    keys: ['g v'],
    group: 'Views',
    scope: 'global',
    palette: 'graph',
    run: toggleView,
  });
  points.contribute('core.commands', {
    id: 'graph.close',
    label: 'Close the chat beside the graph',
    keys: ['Escape'],
    group: 'Open',
    scope: 'chat',
    when: () => sdk.state.get().ui.view === 'graph' && Boolean(sdk.nav.current().rest),
    run: () => sdk.nav.back('/app/agents'),
  });
}
