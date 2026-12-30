/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import * as plan from '../../src/agentctl_core/web/static/workspaces/plan.js';
import { panels } from '../../src/agentctl_core/web/static/workspaces/tree.js';

const p = (name, panel = 'list', state = {}) => ({
  type: 'panel',
  id: `p-panel${name}`.padEnd(8, '0'),
  panel,
  state,
});
const h = (a, b, ratio = 0.5) => ({ type: 'split', dir: 'h', ratio, a, b });
const list = p('a');
const chat = p('b', 'chat', { ref: 'box1/one' });
const empty = p('c', 'chat', { ref: null });
const follow = p('d', 'chat', { ref: 'box1/two', mode: 'follow' });
const graph = p('e', 'graph', { zoom: 2 });
const ws = (root, more = {}) => ({
  id: 'w',
  name: 'W',
  rev: 1,
  root,
  focus: null,
  target: null,
  ...more,
});
const names = (w) =>
  panels(w.root)
    .map((x) => x.id.slice(7, 8))
    .join('');
const full = () => {
  const level = (from, count) =>
    count === 1
      ? p(`f${from}`, 'chat')
      : h(level(from, count >> 1), level(from + (count >> 1), count - (count >> 1)));
  return ws(level(0, 12));
};
let seed = 0;
const rand = () => ((seed += 7) % 36) / 36;
const ctx = {
  rand,
  multiple: (type) => type !== 'graph',
  known: (type) => type !== 'nope',
  groupPanel: 'graph',
};

test('what kind of panel it is, and one follow chat', () => {
  assert.ok(plan.isChat(chat) && !plan.isChat(list) && !plan.isChat(h(list, chat)));
  assert.ok(plan.isEmptyChat(empty) && !plan.isEmptyChat(chat));
  assert.ok(plan.isFollow(follow) && !plan.isFollow(chat));
  const other = p('x', 'chat', { mode: 'follow' });
  const both = h(other, follow);
  const settled = plan.settleFollow(both);
  assert.deepEqual(panels(settled).map(plan.isFollow), [true, false]);
  assert.deepEqual(panels(plan.settleFollow(both, follow.id)).map(plan.isFollow), [false, true]);
  assert.equal(plan.settleFollow(null), null);
});

test('operations, and when they do not apply', () => {
  const start = ws(h(list, chat), { focus: chat.id, target: chat.id });
  const run = (op, from = start) => plan.applyOp(from, op);
  assert.equal(
    names(run({ op: 'split', id: list.id, dir: 'h', side: 'before', panel: graph })),
    'eab',
  );
  assert.equal(
    run({ op: 'split', id: 'p-none0000', dir: 'h', side: 'before', panel: graph }),
    null,
  );
  assert.equal(
    run({ op: 'split', id: 'p-panelf0', dir: 'h', side: 'after', panel: graph }, full()),
    null,
  );
  const closed = run({ op: 'close', id: chat.id });
  assert.deepEqual([names(closed), closed.focus, closed.target], ['a', list.id, null]);
  assert.equal(run({ op: 'close', id: 'p-none0000' }), null);
  assert.equal(run({ op: 'close', id: list.id }, ws(list)).root, null);
  assert.equal(names(run({ op: 'move', id: list.id, to: chat.id, zone: 'center' })), 'ba');
  assert.equal(run({ op: 'move', id: list.id, to: list.id, zone: 'left' }), null);
  assert.equal(run({ op: 'move', id: list.id, to: 'p-none0000', zone: 'left' }), null);
  assert.equal(names(run({ op: 'root', side: 'left', panel: graph })), 'eab');
  assert.equal(run({ op: 'root', side: 'middle', panel: graph }), null);
  assert.equal(run({ op: 'root', side: 'left', panel: graph }, full()), null);
  assert.equal(names(run({ op: 'moveroot', id: chat.id, side: 'left' })), 'ba');
  assert.equal(run({ op: 'moveroot', id: list.id, side: 'left' }, ws(list)), null);
  const replaced = run({ op: 'replace', id: chat.id, panel: empty });
  assert.deepEqual([names(replaced), replaced.focus, replaced.target], ['ac', empty.id, empty.id]);
  assert.equal(run({ op: 'replace', id: 'p-none0000', panel: empty }), null);
  assert.equal(run({ op: 'ratio', path: [], ratio: 0.3 }).root.ratio, 0.3);
  assert.equal(run({ op: 'ratio', path: ['a'], ratio: 0.3 }), null);
  assert.equal(run({ op: 'divider', path: [], delta: 0.1 }).root.ratio, 0.6);
  assert.equal(run({ op: 'divider', path: [], delta: 0 }), null);
  assert.equal(run({ op: 'divider', path: ['a'], delta: 0.1 }), null);
  assert.equal(run({ op: 'equalize', path: null }).root.ratio, 0.5);
  assert.equal(run({ op: 'equalize', path: ['a'] }), null);
  assert.equal(run({ op: 'state', id: list.id, state: { n: 1 } }).root.a.state.n, 1);
  assert.equal(run({ op: 'state', id: list.id, state: {} }), null);
  assert.equal(run({ op: 'state', id: 'p-none0000', state: {} }), null);
  const nested = ws({ ...list, state: { n: [1, { a: 2 }] } });
  const setTo = (n) => run({ op: 'state', id: list.id, state: { n } }, nested);
  assert.equal(setTo([1, { a: 2 }]), null);
  for (const n of [[1], [1, { a: 3 }], { 0: 1, 1: { a: 2 } }, null]) {
    assert.deepEqual(setTo(n).root.state.n, n);
  }
  assert.equal(run({ op: 'mode', id: chat.id, mode: 'follow' }).root.b.state.mode, 'follow');
  const unpinned = run({ op: 'mode', id: follow.id, mode: 'pinned' }, ws(follow));
  assert.deepEqual(unpinned.root.state, { ref: 'box1/two' });
  const stolen = run({ op: 'mode', id: chat.id, mode: 'follow' }, ws(h(follow, chat)));
  assert.deepEqual(panels(stolen.root).map(plan.isFollow), [false, true]);
  assert.equal(run({ op: 'mode', id: list.id, mode: 'follow' }), null);
  assert.equal(run({ op: 'focus', id: list.id }).focus, list.id);
  assert.equal(run({ op: 'focus', id: 'p-none0000' }), null);
  assert.equal(run({ op: 'target', id: chat.id }).target, chat.id);
  assert.equal(run({ op: 'target', id: list.id }), null);
  assert.equal(run({ op: 'rename', name: ' New  name ' }).name, 'New name');
  assert.equal(run({ op: 'rename', name: '  ' }), null);
  assert.equal(run({ op: 'rename', name: 'n'.repeat(81) }), null);
  assert.equal(run({ op: 'load', root: {} }).root, null);
  assert.equal(run({ op: 'load', root: graph }).focus, null);
  assert.equal(run({ op: 'nothing' }), null);
});

test('opening an agent', () => {
  const open = (from, ref, more = {}) => plan.openAgent(from, ref, { rand, ...more });
  const split = open(ws(h(chat, list), { focus: chat.id }), 'box1/new', { split: true });
  assert.equal(split.action, 'split');
  assert.equal(names(split.ws).length, 3);
  assert.equal(split.ws.root.a.dir, 'h');
  assert.equal(split.ws.root.a.b.state.ref, 'box1/new');
  assert.equal(split.ws.focus, split.focus);
  const first = open(ws(null), 'box1/new', { split: true });
  assert.equal(first.ws.root.state.ref, 'box1/new');
  assert.equal(open(ws(list), 'box1/new', { split: true }).ws.root.a, list);
  assert.equal(open(full(), 'box1/new', { split: true }).action, 'none');
  const shown = open(ws(h(follow, chat)), 'box1/one');
  assert.deepEqual([shown.action, shown.focus], ['focus', chat.id]);
  const repin = open(ws(h(follow, empty), { target: empty.id }), 'box1/new');
  assert.deepEqual([repin.action, repin.focus], ['repin', follow.id]);
  assert.deepEqual(repin.ws.root.a.state, { ref: 'box1/new', mode: 'follow' });
  const fill = open(ws(h(chat, empty), { target: empty.id }), 'box1/new');
  assert.deepEqual([fill.action, fill.ws.root.b.state.ref], ['fill', 'box1/new']);
  const pinned = ws(h(chat, empty));
  const none = open(pinned, 'box1/new');
  assert.deepEqual([none.action, none.focus, none.ws], ['none', null, pinned]);
});

const drop = (from, item, hit, more = {}) => plan.dropPlan(from, item, hit, { ...ctx, ...more });
const center = (to) => ({ to, zone: 'center' });
const edge = (to, zone = 'right') => ({ to, zone });
const gutter = (zone = 'left') => ({ to: null, zone, gutter: true });
const item = (kind, ref, more = {}) => ({ kind, ref, ...more });
const brief = (found) => found && [found.act, found.label, found.hl];
const after = (from, found) => found.ops.reduce(plan.applyOp, from);

test('dropping on an empty workspace', () => {
  const hit = { to: null, zone: 'center', empty: true };
  const found = drop(ws(null), item('ws-type', 'list', { state: {} }), hit);
  assert.deepEqual(brief(found), ['place', 'Open here', null]);
  const placed = after(ws(null), found);
  assert.deepEqual(
    [placed.root.panel, placed.focus, placed.target],
    ['list', placed.root.id, null],
  );
  const agent = drop(ws(null), item('agent', 'box1/a1'), hit);
  const opened = after(ws(null), agent);
  assert.equal(opened.root.panel, 'chat');
  assert.deepEqual([opened.focus, opened.target], [opened.root.id, opened.root.id]);
  assert.equal(drop(ws(null), item('ws-pane', list.id), hit), null);
  assert.equal(drop(ws(null), item('group', 'g', { name: 'x' }), hit, { groupPanel: null }), null);
});

test('dropping a panel of the workspace', () => {
  const from = ws(h(list, chat));
  const pane = item('ws-pane', list.id);
  assert.equal(drop(from, pane, center(list.id)), null);
  assert.equal(drop(from, pane, edge(list.id)), null);
  assert.deepEqual(brief(drop(from, pane, center(chat.id))), ['swap', 'Swap', chat.id]);
  const moved = drop(from, pane, edge(chat.id, 'bottom'));
  assert.deepEqual(brief(moved), ['move', 'Split down', null]);
  assert.equal(after(from, moved).root.dir, 'v');
  assert.deepEqual(brief(drop(from, pane, gutter('right'))), [
    'moveroot',
    'New column right',
    null,
  ]);
  assert.equal(drop(ws(list), pane, gutter()), null);
  assert.equal(drop(full(), item('ws-pane', 'p-panelf0'), center('p-panelf1')).act, 'swap');
});

test('dropping a new panel type', () => {
  const from = ws(h(graph, chat));
  const type = (ref) => item('ws-type', ref, { state: {} });
  assert.equal(drop(from, type('list'), center(chat.id)), null);
  assert.equal(drop(from, type('graph'), edge(chat.id)), null);
  assert.equal(drop(from, type('nope'), edge(chat.id)), null);
  const split = drop(from, type('chat'), edge(chat.id, 'left'));
  assert.deepEqual(brief(split), ['split', 'Split left', null]);
  assert.deepEqual(
    split.ops.map((o) => o.op),
    ['split', 'focus', 'target'],
  );
  assert.equal(after(from, split).target, split.ops[0].panel.id);
  const root = drop(from, type('list'), gutter('top'));
  assert.deepEqual(
    [brief(root), root.gutter, root.zone],
    [['root', 'New row top', null], true, 'top'],
  );
  const over = drop(full(), type('list'), edge('p-panelf0'));
  assert.deepEqual([over.act, over.label, over.ops], ['full', plan.FULL_LABEL, []]);
});

test('dropping an agent', () => {
  const from = ws(h(chat, h(empty, list)));
  const agent = (ref) => item('agent', ref);
  const repin = drop(from, agent('box1/new'), center(chat.id));
  assert.deepEqual(brief(repin), ['repin', 'Replace agent', chat.id]);
  assert.equal(after(from, repin).root.a.state.ref, 'box1/new');
  assert.deepEqual(brief(drop(from, agent('box1/new'), center(empty.id))), [
    'fill',
    'Open here',
    empty.id,
  ]);
  assert.equal(drop(from, agent(null), center(empty.id)).act, 'fill');
  // an agent from outside is not known while it hovers: the preview says what holds either way,
  // and the drop of the agent that a chat shows already brings that chat forward
  assert.deepEqual(brief(drop(from, agent(null), center(chat.id))), [
    'repin',
    'Show here',
    chat.id,
  ]);
  const same = drop(from, agent('box1/one'), center(chat.id));
  assert.deepEqual(brief(same), ['focus', 'Show here', chat.id]);
  assert.equal(after(from, same).root.a.state.ref, 'box1/one');
  assert.equal(drop(from, agent('box1/new'), center(list.id)), null);
  const split = drop(from, agent(null), edge(list.id));
  assert.deepEqual(split.ops[0].panel.state, { ref: null });
  assert.equal(drop(from, agent('box1/new'), gutter()).act, 'root');
  assert.equal(drop(full(), agent('box1/new'), gutter()).act, 'full');
});

test('dropping a group', () => {
  const group = item('group', 'g1', { name: 'My group' });
  const from = ws(h(graph, list));
  assert.equal(plan.groupFilter('plain'), 'group:plain');
  assert.equal(plan.groupFilter('a "b|c'), 'group:"a b|c"');
  const centre = drop(from, group, center(graph.id));
  assert.deepEqual(brief(centre), ['group', 'Show group', graph.id]);
  assert.deepEqual(after(from, centre).root.a.state, { zoom: 2, filter: 'group:"My group"' });
  assert.equal(drop(from, group, center(list.id)), null);
  assert.deepEqual(brief(drop(from, group, edge(list.id))), ['group', 'Show group', graph.id]);
  const hover = drop(from, item('group', null, { name: null }), center(graph.id));
  assert.deepEqual(
    hover.ops.map((o) => o.op),
    ['focus'],
  );
  const made = drop(ws(list), group, edge(list.id));
  assert.deepEqual([made.act, made.label], ['split', 'Split right']);
  assert.deepEqual(made.ops[0].panel.state, { filter: 'group:"My group"' });
  assert.deepEqual(drop(ws(list), item('group', null), gutter()).ops[0].panel.state, {});
  assert.equal(drop(from, group, center(graph.id), { groupPanel: null }), null);
  assert.equal(drop(full(), group, gutter()).act, 'full');
});
