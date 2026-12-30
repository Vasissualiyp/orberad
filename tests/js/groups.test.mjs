/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test, { afterEach, beforeEach, mock } from 'node:test';
import {
  PALETTE,
  createGroupAndMove,
  freeColour,
  groupOp,
  moveAgents,
  projectOp,
  releaseAgents,
  saveLayout,
} from '../../src/agentctl_core/web/static/actions/groups.js';
import { cardOf, groupList } from '../../src/agentctl_core/web/static/kernel/cards.js';
import { createStore, emptyFleet } from '../../src/agentctl_core/web/static/kernel/store.js';

beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1000 }));
afterEach(() => mock.timers.reset());

/** Lets what waits on an answer go on; the timers are faked, so this only turns microtasks. */
const settle = async () => {
  for (let i = 0; i < 50; i += 1) await null;
};
const group = (id, name, order, colour = 39) => ({ id, name, order, colour });

/** A page with two agents, one in g-a and one in no group; requests wait to be answered. */
function page() {
  const cards = { 'box1/a': { ref: 'box1/a', sid: 'aaaa', title: 'first', group_id: 'g-a' } };
  cards['box1/b'] = { ref: 'box1/b', sid: 'bbbb', group_id: null };
  const groups = [group('g-a', 'alpha', 1), group('g-b', 'beta', 2, 141)];
  const store = createStore({
    fleet: { ...emptyFleet(), cards, groups, projects_rev: 4 },
    pending: {},
    pendingGroups: {},
  });
  const sent = [];
  const toasts = [];
  const sdk = {
    state: store,
    services: { get: () => null },
    ui: { toast: (text, opts) => toasts.push({ text, ...opts }) },
    api: {
      post: (path, body) =>
        new Promise((resolve, reject) => {
          sent.push({ path, body, resolve, reject });
        }),
    },
  };
  return {
    sdk,
    sent,
    toasts,
    store,
    shown: (ref) => cardOf(store.get(), ref).group_id,
    frame(patch) {
      const fleet = store.slice('fleet');
      fleet.set({ ...fleet.get(), ...patch });
    },
    moved(ref, id) {
      const now = store.get().fleet.cards;
      this.frame({ cards: { ...now, [ref]: { ...now[ref], group_id: id } } });
    },
  };
}

const conflict = () => Object.assign(new Error('changed'), { status: 409, code: 'conflict' });
const broken = () => Object.assign(new Error('boom'), { status: 500, code: 'internal' });

test('a move shows at once and goes when a frame shows it', async () => {
  const p = page();
  const done = moveAgents(p.sdk, ['box1/a'], 'g-b');
  assert.equal(p.shown('box1/a'), 'g-b');
  await settle();
  assert.deepEqual(p.sent[0].body, { op: 'set', ids: ['box1/a'], group: 'g-b' });
  p.sent[0].resolve({});
  assert.equal(await done, true);
  assert.equal(p.toasts[0].text, 'Moved first to beta');
  assert.equal(p.toasts[0].action.label, 'Undo');
  p.moved('box1/a', 'g-b');
  assert.deepEqual(p.store.get().pending, {});
  mock.timers.tick(31000);
  assert.equal(p.toasts.length, 1);
});

test('a refused move is taken back with one line', async () => {
  const p = page();
  const done = moveAgents(p.sdk, ['box1/a', 'box1/b'], 'g-b');
  await settle();
  p.sent[0].reject(broken());
  assert.equal(await done, false);
  assert.deepEqual([p.shown('box1/a'), p.shown('box1/b')], ['g-a', null]);
  assert.deepEqual(
    p.toasts.map((t) => t.text),
    ['Move failed: boom'],
  );
});

test('a newer move supersedes an older one, whose answer is then ignored', async () => {
  const p = page();
  const first = moveAgents(p.sdk, ['box1/a'], 'g-b');
  const second = moveAgents(p.sdk, ['box1/a'], 'g-a');
  await settle();
  assert.equal(p.sent.length, 1, 'one write at a time');
  p.sent[0].reject(broken());
  await first;
  assert.equal(p.shown('box1/a'), 'g-a');
  assert.equal(p.toasts.length, 0);
  await settle();
  assert.equal(p.sent[1].body.group, 'g-a');
  p.sent[1].resolve({});
  assert.equal(await second, true);
});

test('a move that no frame confirms is dropped after a while', async () => {
  const p = page();
  moveAgents(p.sdk, ['box1/a'], 'g-b', { undo: false });
  await settle();
  p.sent[0].resolve({});
  await settle();
  mock.timers.tick(29000);
  assert.equal(p.shown('box1/a'), 'g-b');
  mock.timers.tick(1000);
  assert.equal(p.shown('box1/a'), 'g-a');
  assert.deepEqual(
    p.toasts.map((t) => t.text),
    ['Move to beta not confirmed yet'],
  );
});

test('Undo puts each agent back, the ungrouped one by releasing it', async () => {
  const p = page();
  const done = moveAgents(p.sdk, ['box1/a', 'box1/b'], 'g-b');
  await settle();
  p.sent[0].resolve({});
  await done;
  p.moved('box1/a', 'g-b');
  p.moved('box1/b', 'g-b');
  p.toasts[0].action.run();
  await settle();
  assert.deepEqual(p.sent[1].body, { op: 'set', ids: ['box1/a'], group: 'g-a' });
  p.sent[1].resolve({});
  await settle();
  assert.deepEqual(p.sent[2].body, { op: 'set', ids: ['box1/b'], auto: true });
});

test('releasing follows where the rules put the agent', async () => {
  const p = page();
  const done = releaseAgents(p.sdk, ['box1/a']);
  assert.equal(p.shown('box1/a'), null);
  await settle();
  p.sent[0].resolve({ assign: { 'box1/a': { group: 'g-b' } } });
  await done;
  assert.equal(p.shown('box1/a'), 'g-b');
  assert.equal(p.toasts[0].text, 'Back to automatic grouping');
});

test('a new group shows at once and takes its real id by name', async () => {
  const p = page();
  const layout = { x: 1, y: 2 };
  const done = createGroupAndMove(p.sdk, ['box1/b'], '  New   One ', { layout });
  const temp = groupList(p.store.get()).at(-1);
  assert.deepEqual([temp.name, temp.pending, temp.colour], ['New One', true, PALETTE[2]]);
  assert.match(temp.id, /^tmp:/);
  assert.equal(p.shown('box1/b'), temp.id);
  assert.deepEqual(p.store.get().fleet.layout[temp.id], layout);
  // a second move onto the temporary circle waits for the group and follows it
  const more = moveAgents(p.sdk, ['box1/a'], temp.id, { undo: false });
  await settle();
  assert.deepEqual(p.sent[0].body, { op: 'new', name: 'New One', colour: PALETTE[2] });
  p.sent[0].resolve({ groups: [group('g-new-one', 'New One', 3)] });
  await settle();
  assert.equal(p.shown('box1/b'), 'g-new-one');
  assert.equal(p.shown('box1/a'), 'g-new-one');
  assert.equal(groupList(p.store.get()).at(-1).id, 'g-new-one');
  assert.deepEqual(p.store.get().fleet.layout, { 'g-new-one': layout });
  assert.deepEqual(p.sent[1].body, { op: 'set', ids: ['box1/b'], group: 'g-new-one' });
  p.sent[1].resolve({});
  assert.equal(await done, 'g-new-one');
  await settle();
  assert.deepEqual(p.sent[2].body, { op: 'set', ids: ['box1/a'], group: 'g-new-one' });
  p.sent[2].resolve({});
  assert.equal(await more, true);
  p.frame({ groups: [...p.store.get().fleet.groups, group('g-new-one', 'New One', 3)] });
  assert.deepEqual(p.store.get().pendingGroups, {});
  mock.timers.tick(600);
  await settle();
  assert.deepEqual(p.sent[3].body, { op: 'layout', layouts: { 'g-new-one': layout } });
});

test('a group that cannot be made leaves no trace', async () => {
  const p = page();
  const done = createGroupAndMove(p.sdk, ['box1/b'], 'gamma', { layout: { x: 0, y: 0 } });
  await settle();
  p.sent[0].reject(broken());
  assert.equal(await done, null);
  assert.equal(p.shown('box1/b'), null);
  assert.deepEqual(p.store.get().pendingGroups, {});
  assert.deepEqual(p.store.get().fleet.layout, {});
  assert.deepEqual(
    p.toasts.map((t) => t.text),
    ['New group failed: boom'],
  );
});

test('when only the move into a new group fails, the group stays and the agents go back', async () => {
  const p = page();
  const done = createGroupAndMove(p.sdk, ['box1/a'], 'gamma');
  await settle();
  p.sent[0].resolve({ groups: [group('g-gamma', 'gamma', 3)] });
  await settle();
  p.sent[1].reject(broken());
  assert.equal(await done, 'g-gamma');
  assert.equal(p.shown('box1/a'), 'g-a');
  assert.ok(groupList(p.store.get()).some((g) => g.id === 'g-gamma'));
});

test('a live group of the same name is used instead of a new one', async () => {
  const p = page();
  const done = createGroupAndMove(p.sdk, ['box1/a'], 'BETA');
  await settle();
  assert.deepEqual(p.sent[0].body, { op: 'set', ids: ['box1/a'], group: 'g-b' });
  p.sent[0].resolve({});
  assert.equal(await done, 'g-b');
  assert.equal(p.toasts[0].text, 'Moved to the existing group beta');
});

test('writes go in the order they were asked, also past a failure', async () => {
  const p = page();
  const first = groupOp(p.sdk, 'rename', { group: 'g-a', new_name: 'x' }, { expectRev: 3 });
  const second = projectOp(p.sdk, 'collapse', { project: 'p-a' });
  const third = projectOp(p.sdk, 'rm', { project: 'p-a' });
  await settle();
  assert.equal(p.sent.length, 1);
  assert.deepEqual(p.sent[0].body, { op: 'rename', group: 'g-a', new_name: 'x', expect_rev: 3 });
  p.sent[0].reject(conflict());
  await assert.rejects(first);
  await settle();
  assert.deepEqual(p.sent[1].body, { op: 'project', action: 'collapse', project: 'p-a' });
  p.sent[1].resolve({ projects_rev: 5 });
  await second;
  await settle();
  assert.equal(p.sent[2].body.expect_rev, 5, 'the answer is newer than the fleet');
  p.sent[2].resolve({ projects_rev: 6 });
  await third;
});

test('layout writes are delayed, merged and the newest wins', async () => {
  const p = page();
  saveLayout(p.sdk, { 'g-a': { x: 1, y: 1 } });
  mock.timers.tick(500);
  saveLayout(p.sdk, { 'g-a': { x: 2, y: 2 }, 'g-b': { x: 3, y: 3 } });
  assert.deepEqual(p.store.get().fleet.layout['g-a'], { x: 2, y: 2 });
  mock.timers.tick(599);
  await settle();
  assert.equal(p.sent.length, 0);
  mock.timers.tick(1);
  await settle();
  assert.deepEqual(p.sent[0].body, {
    op: 'layout',
    layouts: { 'g-a': { x: 2, y: 2 }, 'g-b': { x: 3, y: 3 } },
  });
});

test('the first write also keeps the circles that had no place', async () => {
  const p = page();
  p.frame({ layout: { 'g-b': { x: 9, y: 9 } } });
  const freeze = [
    { id: 'g-a', x: 0, y: 0, r: 80 },
    { id: 'g-b', x: 1, y: 1 },
    { id: '__none', x: 5, y: 5 },
  ];
  saveLayout(p.sdk, { __none: { x: 7, y: 7 } }, { freeze });
  mock.timers.tick(600);
  await settle();
  assert.deepEqual(p.sent[0].body.layouts, {
    __none: { x: 7, y: 7 },
    'g-a': { x: 0, y: 0, r: 80 },
  });
});

test('a failed layout write is tried once more, without what has changed since', async () => {
  const p = page();
  mock.method(console, 'warn', () => {});
  saveLayout(p.sdk, { 'g-a': { x: 1, y: 1 }, 'g-b': { x: 2, y: 2 } });
  mock.timers.tick(600);
  await settle();
  p.sent[0].reject(broken());
  await settle();
  saveLayout(p.sdk, { 'g-a': { x: 5, y: 5 } });
  mock.timers.tick(600);
  await settle();
  p.sent[1].resolve({});
  mock.timers.tick(4400);
  await settle();
  assert.deepEqual(p.sent[2].body.layouts, { 'g-b': { x: 2, y: 2 } });
  p.sent[2].reject(broken());
  await settle();
  mock.timers.tick(10000);
  await settle();
  assert.equal(p.sent.length, 3);
  assert.deepEqual(p.store.get().fleet.layout['g-b'], { x: 2, y: 2 });
  mock.restoreAll();
});

test('a reset drops what was still to be written', async () => {
  const p = page();
  saveLayout(p.sdk, { 'g-a': { x: 1, y: 1 } });
  groupOp(p.sdk, 'layout', { reset: true });
  mock.timers.tick(600);
  await settle();
  assert.deepEqual(
    p.sent.map((s) => s.body),
    [{ op: 'layout', reset: true }],
  );
});

test('the free colour is the first that no group uses', () => {
  assert.equal(freeColour([]), PALETTE[0]);
  assert.equal(freeColour([{ id: 'a', colour: PALETTE[0] }]), PALETTE[1]);
  const full = PALETTE.map((colour, i) => ({ id: `g${i}`, colour }));
  assert.equal(freeColour(full), PALETTE[0]);
  assert.equal(freeColour([...full, { id: 'x', colour: 1 }]), PALETTE[1]);
});
