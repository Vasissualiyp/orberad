/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { bulkPlan, inboxRows } from '../../src/agentctl_core/web/static/agents/inbox/model.js';
import { arrange, pinnedOrder } from '../../src/agentctl_core/web/static/agents/inbox/order.js';
import { kindOf, saidOf } from '../../src/agentctl_core/web/static/agents/inbox/row.js';
import { register } from '../../src/agentctl_core/web/static/builtins/inbox.js';
import { createPoints, withCorePoints } from '../../src/agentctl_core/web/static/kernel/points.js';
import { installDom } from './fakedom.mjs';

const card = (ref, word, minute, more = {}) => ({
  ref,
  word,
  state_since: `2030-01-01T12:${String(minute).padStart(2, '0')}:00+00:00`,
  ...more,
});

test('needs you oldest first, then limited, then unseen finished newest first', () => {
  const rows = inboxRows([
    card('done-old', 'done', 1, { unseen: true }),
    card('done-new', 'done', 9, { unseen: true }),
    card('seen', 'done', 5),
    card('lim', 'limited', 2),
    card('err', 'error', 8),
    card('ask', 'waiting_input', 3),
    card('perm', 'needs_permission', 4),
    card('sub', 'error', 0, { sub: true }),
    card('leftover', 'error', 0, { main: false }),
    card('gone', 'error', 0, { dismissed: true }),
    card('busy', 'working', 0),
  ]);
  assert.deepEqual(
    rows.map((row) => `${row.section}:${row.ref}`),
    [
      'needs:ask',
      'needs:perm',
      'needs:err',
      'limited:lim',
      'finished:done-new',
      'finished:done-old',
    ],
  );
});

test('a bulk text never answers a permission prompt and never picks a choice', () => {
  const question = (parts) => ({ question: { parts } });
  const plan = bulkPlan(
    [
      card('perm', 'needs_permission', 1, { permission: { text: 'Run?' } }),
      card('typed', 'waiting_input', 2, question([{ key: 'q', custom: true }])),
      card('choice', 'waiting_input', 3, question([{ key: 'q' }])),
      card('form', 'waiting_input', 4, question([{ key: 'a', custom: true }, { key: 'b' }])),
      card('dead', 'dead', 5),
      card('other', 'done', 6),
    ],
    'go on',
  );
  assert.deepEqual(
    plan.map((row) => [row.ref, row.action, row.reason]),
    [
      ['perm', 'skip', 'permission prompt'],
      ['typed', 'answer', undefined],
      ['choice', 'skip', 'needs a choice'],
      ['form', 'skip', 'needs a choice'],
      ['dead', 'skip', 'ended'],
      ['other', 'send', undefined],
    ],
  );
  assert.deepEqual(plan[1].body, {
    parts: [{ key: 'q', text: 'go on' }],
    expect_since: '2030-01-01T12:02:00+00:00',
  });
  assert.deepEqual(plan[5].body, { text: 'go on' });
});

test('a row has the controls of its state', () => {
  const owner = { role: 'owner' };
  assert.equal(kindOf(card('a', 'needs_permission', 0, { permission: {} }), owner), 'answer');
  assert.equal(kindOf(card('a', 'needs_permission', 0), owner), 'terminal');
  assert.equal(kindOf(card('a', 'limited', 0), owner), 'limited');
  assert.equal(kindOf(card('a', 'error', 0), owner), 'reply');
  assert.equal(kindOf(card('a', 'error', 0), { role: 'viewer' }), 'none');
  assert.equal(saidOf(card('a', 'error', 0, { attention: 'Login expired' })), 'Login expired');
});

test('nothing moves above the busy row, and it is never taken out of the page', () => {
  const shown = ['needs', 'a', 'b', 'finished', 'c'];
  const wanted = ['needs', 'new', 'a', 'finished', 'c'];
  assert.deepEqual(pinnedOrder(shown, wanted, 'c'), ['needs', 'a', 'finished', 'c', 'new']);
  assert.deepEqual(pinnedOrder(shown, wanted, null), wanted);
  assert.deepEqual(pinnedOrder(shown, ['needs'], 'b'), ['needs', 'b']);

  const list = installDom();
  const items = ['a', 'b', 'c'].map((name) => {
    const el = document.createElement('li');
    el.textContent = name;
    list.append(el);
    return el;
  });
  const [a, b, c] = items;
  let removed = 0;
  b.remove = () => (removed += 1);
  arrange(/** @type {any} */ (list), /** @type {any} */ ([c, b, a]), /** @type {any} */ (b));
  assert.deepEqual(
    list.children.map((li) => li.textContent),
    ['c', 'b', 'a'],
  );
  assert.equal(removed, 0);
});

test('the built-in commands of the inbox act on the handle', () => {
  const points = withCorePoints(createPoints());
  register(points);
  const run = (id, ctx) => points.get('core.commands', id).run(ctx);
  const calls = [];
  const handle = {
    move: (n) => calls.push(n),
    answer: (n) => calls.push(`answer ${n}`),
  };
  run('inbox.down', { handle, count: 5 });
  run('inbox.up', { handle, count: 0 });
  run('inbox.answer', { handle, event: { key: '2' } });
  assert.deepEqual(calls, [5, -1, 'answer 2']);
  run('inbox.open', { handle });
  const [bulk] = points.items('core.agent_actions');
  assert.equal(bulk.id, 'message');
  assert.ok(!bulk.applies({ word: 'dead' }));
});

test('the marks of the inbox run the agent actions, as the list does', async () => {
  const sdk = await import('../../src/agentctl_core/web/static/sdk/index.js');
  const points = withCorePoints(createPoints());
  register(points);
  const ran = [];
  const off = ['mark-done', 'mark-idle', 'unmark'].map((id) =>
    sdk.points.contribute('core.agent_actions', {
      id,
      label: id,
      applies: (c) => c.word === 'done',
      run: (c, _sdk, ctx) => ran.push(`${id} ${c.ref} ${ctx.via}`),
    }),
  );
  sdk.state.slice('session').update({ role: 'owner' });
  sdk.state.slice('fleet').update({ cards: { a: { ref: 'a', word: 'done' } } });
  const run = (id) =>
    points.get('core.commands', id).run({ handle: { cursor: () => 'a' }, via: 'key' });
  run('inbox.done');
  run('inbox.unmark');
  sdk.state.slice('session').update({ role: 'viewer' });
  run('inbox.idle');
  assert.deepEqual(ran, ['mark-done a key', 'unmark a key']);
  for (const undo of off) undo?.();
});

test('an empty fleet says that nothing needs you', async (t) => {
  const stored = new Map();
  globalThis.sessionStorage = /** @type {any} */ ({
    getItem: (key) => stored.get(key) ?? null,
    setItem: (key, value) => stored.set(key, value),
  });
  const el = installDom();
  const { createInbox } = await import('../../src/agentctl_core/web/static/agents/inbox/index.js');
  const { state } = await import('../../src/agentctl_core/web/static/sdk/index.js');
  const fleet = state.slice('fleet');
  fleet.set({ ...fleet.get(), loaded: true });
  t.mock.method(globalThis, 'setInterval', () => 0);
  const view = createInbox(el, {}, {});
  assert.match(el.textContent, /Nothing needs you\./);
  view.destroy();
});
