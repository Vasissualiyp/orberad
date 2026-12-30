/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  buildRows,
  grepOf,
  nextFoldMode,
} from '../../src/agentctl_core/web/static/agents/list/model.js';

const card = (ref, more = {}) => ({ ref, word: 'idle', main: true, ...more });
const groups = [
  { id: 'g-b', name: 'Beta', order: 2, colour_hex: '#222222' },
  { id: 'g-a', name: 'Alpha', order: 1, colour_hex: '#111111' },
];
const fleet = [
  card('ask', { word: 'needs_permission', group_id: 'g-b' }),
  card('gone', { word: 'dead', group_id: 'g-a', pinned: true }),
  card('busy', { word: 'working', group_id: 'g-a' }),
  card('rest', { group_id: 'g-a' }),
  card('loose'),
  card('parent', { group_id: 'g-b' }),
  card('kid', { main: false, parent: 'parent' }),
  card('kid2', { main: false, parent: 'parent', word: 'done' }),
  card('orphan', { main: false, parent: 'elsewhere' }),
];
const names = (rows) => rows.map((row) => (row.type === 'card' ? row.ref : row.key));
const fold = (m, o = {}) => ({ m, o });
const build = (more) => buildRows(fleet, { mode: 'group', groups, ended: true, ...more });

test('rank keeps the order of the server, with ended agents last and no subagents', () => {
  const rows = buildRows(fleet, { mode: 'rank', ended: true });
  assert.deepEqual(names(rows), ['ask', 'busy', 'rest', 'loose', 'parent', 'gone']);
  assert.ok(!names(buildRows(fleet, { mode: 'rank' })).includes('gone'));
});

test('sections follow the registry, with Ungrouped last and their counts', () => {
  const rows = build({});
  assert.deepEqual(names(rows), [
    'section:g-a',
    'busy',
    'rest',
    'gone',
    'section:g-b',
    'ask',
    'parent',
    'section:__none',
    'loose',
  ]);
  const beta = rows.find((row) => row.key === 'section:g-b');
  assert.deepEqual([beta.total, beta.needs, beta.open, beta.hex], [2, 1, true, '#222222']);
});

test('closed folds everything, a choice of the reader wins, and picking adds no rows', () => {
  const closed = build({ fold: fold('collapsed') });
  assert.deepEqual(names(closed), ['section:g-a', 'section:g-b', 'section:__none']);
  const one = build({ fold: fold('collapsed', { 'g-b': true }) });
  assert.deepEqual(names(one).slice(1, 4), ['section:g-b', 'ask', 'parent']);
  assert.deepEqual(names(build({ picking: true })), names(build({})));
});

test('active opens the busy sections and tucks their quiet agents into one row', () => {
  const rows = build({ fold: fold('active') });
  assert.deepEqual(names(rows), [
    'section:g-a',
    'busy',
    'gone',
    'rest:g-a',
    'section:g-b',
    'ask',
    'rest:g-b',
    'section:__none',
  ]);
  const tucked = rows.find((row) => row.key === 'rest:g-a');
  assert.deepEqual([tucked.asleep, tucked.ended], [1, 0], 'a pinned card is not tucked away');
  const unfolded = build({ fold: fold('active'), restOpen: new Set(['g-a']) });
  assert.deepEqual(names(unfolded).slice(1, 5), ['busy', 'gone', 'rest:g-a', 'rest']);
  const kept = build({ fold: fold('active'), keep: new Set(['rest']) });
  assert.ok(names(kept).includes('rest'));
});

test('a filter opens the sections that match and hides the others', () => {
  const rows = build({ fold: fold('collapsed'), filterTest: (c) => c.ref === 'ask' });
  assert.deepEqual(names(rows), ['section:g-b', 'ask']);
});

test('All nests subagents under their parent, orphans stay at the top', () => {
  const shut = build({ all: true });
  const parent = shut.find((row) => row.ref === 'parent');
  assert.deepEqual([parent.kids, parent.open], [2, false]);
  assert.ok(!names(shut).includes('kid'));
  assert.equal(shut.find((row) => row.ref === 'orphan').orphan, true);
  const open = build({ all: true, kids: new Set(['parent']) });
  const at = names(open).indexOf('parent');
  assert.deepEqual(names(open).slice(at, at + 3), ['parent', 'kid', 'kid2']);
  assert.equal(open[at + 1].depth, 1);
});

test('dismissed agents are listed only when asked for, hidden ones are counted', () => {
  const cards = [card('a', { dismissed: true }), card('b')];
  assert.deepEqual(names(buildRows(cards, { mode: 'rank' })), ['b']);
  assert.deepEqual(names(buildRows(cards, { mode: 'rank', dismissed: true })), ['a', 'b']);
  const counted = buildRows(cards, { mode: 'rank', hidden: 3 });
  assert.equal(counted.at(-1).count, 3);
  assert.equal(buildRows(cards, { mode: 'rank', hidden: 3, all: true }).at(-1).key, 'b');
});

test('fold modes go round and the newest search hit is shown', () => {
  assert.deepEqual(['collapsed', 'active', 'expanded'].map(nextFoldMode), [
    'active',
    'expanded',
    'collapsed',
  ]);
  const hits = [
    { turn: 't1', ts: '2026-01-01T00:00:00Z', snippet: 'old' },
    { turn: 't2', ts: '2026-01-02T00:00:00Z', snippet: 'new' },
  ];
  assert.deepEqual(grepOf(hits), { count: 2, snippet: 'new', turn: 't2' });
  assert.equal(grepOf({ count: 7, snippet: 's' }).count, 7);
  assert.equal(grepOf(undefined), null);
  assert.equal(grepOf([]), null);
});
