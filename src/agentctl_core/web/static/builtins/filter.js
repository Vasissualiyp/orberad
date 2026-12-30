// The filter's fields and commands. A field is `{name, values(ctx), match(card, value, ctx)}`;
// `ctx.exact` says that the value was quoted.

import { panes } from '../kernel/panes.js';

const ALIASES = {
  needs: 'needs_permission',
  waiting: 'waiting_input',
  question: 'waiting_input',
  ended: 'dead',
  bg: 'background',
};
const WORDS = [
  'needs_permission',
  'waiting_input',
  'error',
  'limited',
  'working',
  'background',
  'done',
  'idle',
  'dead',
];
const IS = {
  pinned: (card) => card.pinned,
  marked: (card) => card.mark,
  unseen: (card) => card.unseen,
  draft: (card, ctx) => ctx.drafts?.(card.ref),
  sub: (card) => card.sub || card.main === false,
  dismissed: (card) => card.dismissed,
  ended: (card) => card.word === 'dead',
};

const substring = (text, value, ctx) => {
  const held = String(text ?? '').toLowerCase();
  const wanted = value.toLowerCase();
  return ctx.exact ? held === wanted : held.includes(wanted);
};
const prefix = (text, value, ctx) => {
  const held = String(text ?? '').toLowerCase();
  const wanted = value.toLowerCase();
  return ctx.exact ? held === wanted : held.startsWith(wanted);
};

const fleetOf = (ctx) => ctx.state?.().fleet ?? {};
const listed = (ctx, list) => Object.values(fleetOf(ctx)[list] ?? {});
const nameIn = (ctx, list, id) => listed(ctx, list).find((item) => item.id === id)?.name;
const distinct = (ctx, name) => [
  ...new Set(
    Object.values(fleetOf(ctx).cards ?? {})
      .map((c) => c[name])
      .filter(Boolean),
  ),
];
/** group or project: by the name of the one the card is in; `none` for a card in none */
const member = (name, list, idName) => ({
  name,
  values: (ctx) => listed(ctx, list).map((item) => item.name),
  match: (card, value, ctx) =>
    value.toLowerCase() === 'none' && !ctx.exact
      ? !card[idName]
      : Boolean(card[idName]) && substring(nameIn(ctx, list, card[idName]), value, ctx),
});

/** @type {any[]} */
export const FIELDS = [
  member('group', 'groups', 'group_id'),
  member('project', 'projects', 'project_id'),
  {
    name: 'host',
    values: (ctx) => distinct(ctx, 'host'),
    match: (card, value, ctx) => substring(card.host, value, ctx),
  },
  {
    name: 'kind',
    values: (ctx) => distinct(ctx, 'kind'),
    match: (card, value, ctx) => prefix(card.kind, value, ctx),
  },
  {
    name: 'state',
    values: () => WORDS,
    match: (card, value, ctx) => prefix(card.word, ALIASES[value.toLowerCase()] ?? value, ctx),
  },
  {
    name: 'is',
    values: () => Object.keys(IS),
    match: (card, value, ctx) =>
      Object.entries(IS).some(([name, test]) => prefix(name, value, ctx) && test(card, ctx)),
  },
];

/** The id of the page that shows: the key under which its filter is kept. */
const pageOf = (sdk) => sdk.nav.current().page;

function setFilter(ctx, text) {
  ctx.sdk.events.emit('filter.set', { page: pageOf(ctx.sdk), text });
}

const focusFilter = (ctx) => ctx.handle?.focusFilter?.();

export function register(points) {
  for (const field of FIELDS) points.contribute('core.filter_fields', field);
  for (const [id, scope] of [
    ['filter.focus', 'list'],
    ['filter.focus.inbox', 'inbox'],
  ]) {
    points.contribute('core.commands', {
      id,
      label: 'Filter',
      keys: ['/'],
      scope,
      group: 'Views',
      run: focusFilter,
    });
  }
  points.contribute('core.commands', {
    id: 'go.search',
    label: 'Search the agents',
    keys: ['g s'],
    scope: 'global',
    group: 'Go to',
    run: () =>
      panes()
        .find((pane) => pane.scope === 'list' || pane.scope === 'inbox')
        ?.handle.focusFilter?.(),
  });
  points.contribute('core.commands', {
    id: 'filter.set',
    label: 'Filter by',
    scope: 'global',
    palette: 'filter',
    args: 'text',
    run: (ctx, arg) => setFilter(ctx, arg ?? ''),
  });
  points.contribute('core.commands', {
    id: 'filter.clear',
    label: 'Clear the filter',
    scope: 'global',
    palette: 'clear',
    run: (ctx) => setFilter(ctx, ''),
  });
}
