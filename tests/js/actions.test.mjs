/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { explain, viaOf } from '../../src/agentctl_core/web/static/actions/errors.js';
import { actionsFor, runAction } from '../../src/agentctl_core/web/static/actions/menu.js';
import { createPoints, withCorePoints } from '../../src/agentctl_core/web/static/kernel/points.js';

function registry(items) {
  const points = withCorePoints(createPoints());
  for (const item of items) {
    points.contribute('core.agent_actions', { applies: () => true, run() {}, ...item });
  }
  return points;
}

test('actions are chosen by surface and card, and sorted by group and order', (t) => {
  t.mock.method(console, 'warn', () => {});
  const points = registry([
    { id: 'kill', group: 'danger', order: 91 },
    { id: 'plug' },
    { id: 'pin', group: 'manage', order: 40 },
    { id: 'open', group: 'open', order: 10, surfaces: ['menu', 'tray'] },
    { id: 'bulk', group: 'mark', surfaces: ['bulk'] },
    { id: 'never', applies: () => false },
    { id: 'broken', applies: () => assert.fail('no') },
  ]);
  const ids = (ctx) => actionsFor({ ref: 'a' }, { points, ...ctx }).map((item) => item.id);
  assert.deepEqual(ids({ surface: 'menu', role: 'owner' }), ['open', 'pin', 'plug', 'kill']);
  assert.deepEqual(ids({ surface: 'chat', role: 'owner' }), ['pin', 'plug', 'kill']);
  assert.deepEqual(ids({ surface: 'bulk', role: 'owner' }), ['bulk']);
  assert.deepEqual(ids({ surface: 'menu', role: 'viewer' }), []);
});

test('an action asks first when it has a question, and its failure is said', async (t) => {
  t.mock.method(console, 'warn', () => {});
  const asked = [];
  const toasts = [];
  let answer = false;
  let runs = 0;
  const sdk = {
    state: { get: () => ({ fleet: { cards: {} }, pending: {} }) },
    ui: {
      confirm: async (opts) => (asked.push(opts.title), answer),
      toast: (text) => toasts.push(text),
    },
  };
  const item = { id: 'x', label: 'Zap', confirm: 'Sure?', run: () => (runs += 1) };
  const card = { ref: 'a' };
  assert.equal(await runAction(item, card, sdk, {}), false);
  answer = true;
  assert.equal(await runAction(item, card, sdk, {}), true);
  assert.deepEqual(asked, ['Sure?', 'Sure?']);
  assert.equal(runs, 1);
  const bad = {
    id: 'y',
    label: 'Zap',
    run: () => {
      throw new Error('broke');
    },
  };
  assert.equal(await runAction(bad, card, sdk, {}), false);
  assert.deepEqual(toasts, ['Zap failed: broke']);
});

test('only a trusted click or key is a person', () => {
  assert.equal(viaOf({ isTrusted: true, type: 'click' }), 'click');
  assert.equal(viaOf({ isTrusted: true, type: 'pointerup' }), 'click');
  assert.equal(viaOf({ isTrusted: true, type: 'keydown' }), 'key');
  assert.equal(viaOf({ isTrusted: false, type: 'click' }), null);
  assert.equal(viaOf({ isTrusted: true, type: 'input' }), null);
  assert.equal(viaOf(undefined), null);
});

test('errors are one sentence', () => {
  const of = (status, code, more = {}) =>
    explain({ status, code, message: 'why', ...more }, 'Pin', { host: 'box2' });
  assert.match(of(0, 'network'), /offline/);
  assert.equal(of(401, 'auth'), '');
  assert.match(of(403, 'viewer'), /only look/);
  assert.match(of(409, 'stale'), /moved on/);
  assert.equal(of(409, 'busy'), 'why');
  assert.match(of(429, 'rate', { retryAfter: 7 }), /wait 7 s/);
  assert.equal(of(502, 'host_down'), 'box2 does not answer.');
  assert.equal(of(500, 'internal'), 'Pin failed: why');
  assert.equal(of(403, 'human_only'), 'That needs a click or a key from you.');
  // another machine's own reason is shown as it is
  assert.equal(of(403, 'human_only', { extra: { relay: 'none' } }), 'why');
});
