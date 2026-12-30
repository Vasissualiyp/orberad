/// <reference path="./node-shim.d.ts" />
// Nothing is asked of a machine that is offline; it is asked again once it is back.
import assert from 'node:assert/strict';
import test from 'node:test';

import { installDom } from './fakedom.mjs';
import { hostDown } from '../../src/agentctl_core/web/static/kernel/cards.js';
import { createLoader } from '../../src/agentctl_core/web/static/chat/loader.js';
import { createOutbox } from '../../src/agentctl_core/web/static/chat/outbox.js';

const REF = 'box2/claude-a1';

function world(up) {
  const state = {
    session: { role: 'owner', features: { outbox: true } },
    fleet: {
      cards: { [REF]: { ref: REF, host: 'box2', word: 'idle' } },
      hosts: [
        { name: 'box1', up: true },
        { name: 'box2', up },
      ],
    },
  };
  const asked = [];
  const sdk = {
    state: { get: () => state },
    api: {
      get: async (/** @type {string} */ path) =>
        /** @type {any} */ (asked.push(path), { files: [] }),
    },
  };
  return { state, asked, sdk };
}

test('a card is on a machine that is down when its host row says so, or the card does', () => {
  assert.equal(hostDown(world(false).state, REF), true);
  assert.equal(hostDown(world(true).state, REF), false);
  const stale = world(true).state;
  stale.fleet.cards[REF].host_stale = true;
  assert.equal(hostDown(stale, REF), true);
  assert.equal(hostDown(stale, 'box9/none'), false);
});

test('the outbox of an agent on an offline machine is not asked for, until it is back', async () => {
  installDom();
  const { state, asked, sdk } = world(false);
  const outbox = createOutbox(sdk, REF);
  outbox.refresh();
  await Promise.resolve();
  assert.deepEqual(asked, []);
  state.fleet.hosts[1].up = true;
  outbox.refresh();
  await Promise.resolve();
  assert.equal(asked.length, 1);
  outbox.destroy();
});

test('the conversation of an agent on an offline machine is asked for once it is back', async () => {
  const { state, asked, sdk } = world(false);
  let transcripts = {};
  sdk.state.slice = () => ({
    get: () => transcripts,
    update: (f) => (transcripts = f(transcripts)),
  });
  sdk.api.get = async (path) => (asked.push(path), { turns: [], cursor: 'c1' });
  const loader = createLoader({ sdk, ref: REF, changed() {}, settled() {}, missing() {} });
  loader.open();
  await Promise.resolve();
  assert.deepEqual(asked, []);
  state.fleet.hosts[1].up = true;
  loader.reconnect();
  await new Promise((done) => setTimeout(done, 0));
  assert.equal(asked.length, 1);
  assert.match(asked[0], /transcript/);
  loader.destroy();
});
