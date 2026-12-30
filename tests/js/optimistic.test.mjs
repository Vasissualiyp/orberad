/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import * as agent from '../../src/agentctl_core/web/static/actions/agent.js';
import {
  apply,
  confirm,
  rollback,
  sweep,
} from '../../src/agentctl_core/web/static/actions/optimistic.js';
import { cardOf } from '../../src/agentctl_core/web/static/kernel/cards.js';
import { applyFleet } from '../../src/agentctl_core/web/static/kernel/fleet.js';
import { createStore, emptyFleet } from '../../src/agentctl_core/web/static/kernel/store.js';

const CARD = { ref: 'box1/a', sid: 'a', word: 'done', pinned: false, state_since: 's1' };

function setup(answers = []) {
  const store = createStore({ fleet: emptyFleet(), pending: {}, ui: { all: false }, x: {} });
  const fleet = store.slice('fleet');
  const frame = (more) =>
    fleet.set(applyFleet(fleet.get(), { snapshot: false, upsert: [{ ...CARD, ...more }] }));
  frame({});
  const toasts = [];
  const posts = [];
  const sdk = {
    state: store,
    api: {
      post: async (path, body, opts) => {
        posts.push({ path, body, ...opts });
        const next = answers.shift() ?? {};
        if (next.error)
          throw Object.assign(new Error(next.error), { code: next.error, status: 409 });
        return next;
      },
      get: async () => ({ card: { ...CARD, state_since: 's2' } }),
    },
    ui: { toast: (text, opts) => toasts.push({ text, ...opts }) },
    services: { get: () => null },
  };
  const card = () => cardOf(store.get(), CARD.ref);
  return { sdk, store, frame, card, toasts, posts };
}

test('a patch shows at once, outlives a stale frame and goes when the fleet agrees', () => {
  const { sdk, store, frame, card } = setup();
  apply(sdk, CARD.ref, { pinned: true });
  assert.equal(card().pinned, true);
  frame({ attention: 'older news' });
  assert.equal(card().pinned, true);
  assert.equal(card().attention, 'older news');
  frame({ pinned: true });
  assert.deepEqual(store.get().pending, {});
});

test('rollback restores, the time limit lapses', () => {
  const { sdk, store, card } = setup();
  rollback(apply(sdk, CARD.ref, { pinned: true }));
  assert.equal(card().pinned, false);
  apply(sdk, CARD.ref, { pinned: true }, { ttl: 1000 });
  assert.deepEqual(sweep(Date.now(), sdk), []);
  assert.deepEqual(sweep(Date.now() + 2000, sdk), [CARD.ref]);
  assert.deepEqual(store.get().pending, {});
});

test('two patches on one card keep the newest of each field', () => {
  const { sdk, card } = setup();
  const first = apply(sdk, CARD.ref, { pinned: true, mark: 'done' });
  apply(sdk, CARD.ref, { mark: 'idle' });
  assert.equal(card().mark, 'idle');
  confirm(first);
  assert.equal(card().mark, 'idle', 'the newer patch of the field stays');
  assert.equal(card().pinned, false);
});

test('an action offers Undo, and a refused one rolls back and says why', async () => {
  const { sdk, card, toasts, posts } = setup([{}, {}, { error: 'stale' }]);
  const done = await agent.pin(sdk, CARD.ref, true);
  assert.equal(done.ok, true);
  assert.equal(card().pinned, true);
  assert.equal(toasts[0].action.label, 'Undo');
  await toasts[0].action.run();
  assert.equal(posts[1].body.pinned, false);
  const refused = await agent.dismiss(sdk, CARD.ref);
  assert.equal(refused.ok, false);
  assert.notEqual(card().dismissed, true);
  assert.match(toasts.at(-1).text, /moved on/);
});

test('what only a person may do is not sent without their click or key', async () => {
  const { sdk, posts, toasts } = setup();
  for (const act of [agent.kill, agent.remove, agent.revive]) {
    assert.equal((await act(sdk, CARD.ref, { via: null })).ok, false);
  }
  assert.equal(
    (await agent.answer(sdk, CARD.ref, { expect_since: 's1' }, { via: null })).ok,
    false,
  );
  assert.equal(posts.length, 0);
  assert.match(toasts[0].text, /click or a key/);
});

test('a kill refused because the agent moved on is tried once more', async () => {
  const { sdk, posts } = setup([{ error: 'stale' }, {}]);
  assert.equal((await agent.kill(sdk, CARD.ref, { confirmSid: 'a', via: 'click' })).ok, true);
  assert.deepEqual(
    posts.map((p) => p.body.expect_since),
    ['s1', 's2'],
  );
});

test('many ended agents are deleted in calls of at most 200', async () => {
  const { sdk, posts } = setup([
    { results: [], deleted: 200 },
    { results: [], deleted: 5 },
  ]);
  const refs = Array.from({ length: 205 }, (_, i) => `box1/d${i}`);
  const done = await agent.deleteDead(sdk, refs, { via: 'click' });
  assert.equal(done.deleted, 205);
  assert.deepEqual(
    posts.map((p) => [p.body.refs.length, p.body.confirm, p.via]),
    [
      [200, true, 'click'],
      [5, true, 'click'],
    ],
  );
});
