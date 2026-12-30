/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { createSeen } from '../../src/agentctl_core/web/static/chat/seen.js';
import { createTurns, toolLine } from '../../src/agentctl_core/web/static/chat/turns.js';
import { createChat } from '../../src/agentctl_core/web/static/chat/view.js';
import { store } from '../../src/agentctl_core/web/static/kernel/store.js';
import { Element, installDom } from './fakedom.mjs';

/** The server, with every answer held until the test gives it. */
function heldServer(t, asked = []) {
  const held = [];
  t.mock.method(
    globalThis,
    'fetch',
    (path) =>
      new Promise((resolve) => {
        asked.push(path);
        held.push({ path, resolve });
      }),
  );
  return async (test) => {
    for (const { path, resolve } of held.splice(0)) {
      const body = path.includes('/transcript') ? { turns: [], cursor: 'c1' } : { card: null };
      resolve({ ok: true, status: 200, json: async () => body });
    }
    // with mocked timers a turn of the loop is taken without one
    test?.mock.timers.tick(0);
    await new Promise((resolve) => queueMacrotask(resolve));
  };
}

function chatDom() {
  const el = installDom();
  Object.assign(document, { addEventListener() {}, removeEventListener() {} });
  globalThis.localStorage ??= /** @type {any} */ ({ getItem: () => null, setItem() {} });
  Object.assign(Element.prototype, { querySelector: () => new Element('div') });
  return el;
}

// a turn of the event loop, which mocked timers leave alone
const queueMacrotask = /** @type {(fn: any) => void} */ (
  /** @type {any} */ (globalThis).setImmediate
);

/** @type {[string, (chat: any) => void][]} */
const LEAVING = [
  ['destroyed', (chat) => chat.destroy()],
  ['switched to no agent', (chat) => chat.update({ ref: null })],
];

const unseen = { ref: 'box1/a', sid: 'a', kind: 'fake', word: 'done', unseen: true, main: true };

for (const [how, leave] of LEAVING) {
  test(`a chat ${how} while its first page loads never watches, writes or marks`, async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
    const asked = [];
    const answer = heldServer(t, asked);
    store.slice('transcripts').set({});
    store.slice('session').set({ role: 'owner' });
    store.slice('fleet').update({ cards: { [unseen.ref]: unseen }, order: [unseen.ref] });
    const chat = createChat(/** @type {any} */ (chatDom()), { ref: unseen.ref, composer: false });
    leave(chat);
    await answer(t);
    t.mock.timers.tick(60000);
    await answer(t);
    assert.deepEqual(store.get().conn.watch, []);
    assert.deepEqual(store.get().transcripts, {});
    assert.ok(!asked.some((path) => path.endsWith('/seen')), asked.join());
    chat.destroy();
    store.slice('fleet').update({ cards: {}, order: [] });
  });
}

/** A seen dwell over a clock that the test moves. */
function dwell(outcomes) {
  const state = { card: unseen, shown: true, posts: [], timers: [] };
  const seen = createSeen({
    card: () => state.card,
    shown: () => state.shown,
    post: async (ref) => {
      state.posts.push(ref);
      return outcomes.shift() ?? { ok: true };
    },
    timers: {
      set: (fn, ms) => state.timers.push({ fn, ms }),
      clear: () => state.timers.splice(0),
    },
  });
  const fire = async () => {
    const { fn, ms } = state.timers.shift();
    fn();
    await new Promise((resolve) => queueMacrotask(resolve));
    return ms;
  };
  return { seen, state, fire };
}

test('an agent is marked seen after a second, and only while it is shown', async () => {
  const { seen, state, fire } = dwell([]);
  seen.check();
  seen.check();
  assert.equal(state.timers.length, 1);
  state.shown = false;
  assert.equal(await fire(), 1000);
  assert.deepEqual(state.posts, []);
  state.shown = true;
  state.card = { ...unseen, main: false };
  seen.check();
  assert.equal(state.timers.length, 0);
});

test('a refusal for its rate or a lost connection is tried again after the wait', async () => {
  const { seen, state, fire } = dwell([
    { ok: false, error: { status: 429, retryAfter: 7 } },
    { ok: false, error: { status: 0 } },
  ]);
  seen.check();
  await fire();
  seen.check(); // the card changed back meanwhile: the wait stands
  assert.equal(state.timers.length, 1);
  assert.equal(await fire(), 7000);
  assert.equal(await fire(), 5000);
  assert.equal(state.posts.length, 3);
});

test('a chat that is gone tries nothing again, and another refusal is final', async () => {
  const refused = { ok: false, error: { status: 403 } };
  const first = dwell([refused]);
  first.seen.check();
  await first.fire();
  first.seen.check();
  assert.equal(first.state.timers.length, 0);
  const second = dwell([{ ok: false, error: { status: 429, retryAfter: 1 } }]);
  second.seen.check();
  await second.fire();
  second.seen.destroy();
  assert.equal(second.state.timers.length, 0);
});

test('a finished tool is dimmed; a running or failed one is not', () => {
  installDom();
  const view = createTurns(/** @type {any} */ ({}));
  const tool = (id, output) => ({ id, name: id, kind: 'bash', summary: '$ ls', output });
  const turn = {
    id: 't1',
    role: 'assistant',
    thinking: 'First line.\nSecond line.',
    tools: [tool('a', { head: 'x' }), tool('b', null), tool('c', { head: 'x', is_error: true })],
  };
  view.update({ turns: [turn], pending: [], working: true, hasOlder: false, empty: '' });
  const [thinking, ...tools] = view.log.children[1].children[0].children;
  assert.deepEqual(
    tools.map((row) => row.className),
    ['tool done', 'tool running', 'tool error'],
  );
  const summary = thinking.children[0];
  assert.equal(summary.children[1].className, 'thinking-peek');
  assert.equal(summary.children[1].textContent, 'First line.');
});

test('a streaming turn is changed in place', () => {
  installDom();
  const view = createTurns(/** @type {any} */ ({}));
  const update = (turns, working) =>
    view.update({ turns, pending: [], working, hasOlder: false, empty: '' });
  const first = { id: 't1', role: 'assistant', text: 'rep' };
  update([first], true);
  const list = view.log.children[1];
  const node = list.children[0];
  assert.ok(node.classList.contains('streaming'));
  update([{ ...first, text: 'reply: hi' }], false);
  assert.equal(list.childElementCount, 1);
  assert.equal(list.children[0], node);
  assert.match(node.textContent, /reply: hi/);
  assert.ok(!node.classList.contains('streaming'));
});

test('a note says what happened once, and a captured screen is shown as a screen', () => {
  installDom();
  const view = createTurns(/** @type {any} */ ({}));
  const shown = (more) => {
    const turn = { id: `t${JSON.stringify(more)}`, role: 'event', options: [], ...more };
    view.update({ turns: [turn], pending: [], working: false, hasOlder: false, empty: '' });
    return view.log.children[1].children[0];
  };
  assert.equal(
    shown({ marker: 'limit', text: 'Usage limit reached' }).textContent,
    'Usage limit reached',
  );
  assert.equal(
    shown({ marker: 'interrupted', text: 'Interrupted by the user' }).textContent,
    'Interrupted by the user',
  );
  assert.equal(shown({ marker: 'compact', text: '' }).textContent, 'Conversation compacted');
  assert.equal(
    shown({ marker: 'background_started', text: 'Watching' }).textContent,
    'Background work started: Watching',
  );
  assert.equal(
    shown({ marker: 'waiting_input', text: 'Which?', options: [{ label: 'a' }, { label: 'b' }] })
      .textContent,
    'Waiting for your answer: Which?a · b',
  );
  const screen = shown({ marker: 'screen', text: '$ ls\nREADME', html: '<pre>$ ls</pre>' });
  assert.equal(screen.children[0].textContent, 'From the screen');
  assert.equal(/** @type {any} */ (screen.children[1]).innerHTML, '<pre>$ ls</pre>');
});

test('tool rows do not repeat the verb', () => {
  assert.deepEqual(toolLine({ kind: 'bash', summary: '$ ls' }), { verb: 'Ran', object: 'ls' });
  assert.deepEqual(toolLine({ kind: 'search', summary: 'Search for x' }), {
    verb: 'Searched',
    object: 'x',
  });
  assert.deepEqual(toolLine({ kind: 'other', name: 'lookup', summary: 'lookup docs' }), {
    verb: 'lookup',
    object: 'docs',
  });
});

test('the open prompt is not said twice: its marker turn steps aside while the panel shows it', () => {
  installDom();
  const view = createTurns(/** @type {any} */ ({}));
  const old = {
    id: 't1',
    role: 'event',
    marker: 'permission_pending',
    text: 'Run it?',
    options: [],
  };
  const now = { ...old, id: 't3' };
  const turns = [old, { id: 't2', role: 'assistant', text: 'ok' }, now];
  const asked = () =>
    [...view.log.children[1].children]
      .filter((n) => n.classList.contains('asked'))
      .map((n) => n.getAttribute('data-turn'));
  view.update({ turns, pending: [], working: false, hasOlder: false, empty: '', prompt: true });
  assert.deepEqual(asked(), ['t3']);
  view.update({ turns, pending: [], working: false, hasOlder: false, empty: '' });
  assert.deepEqual(asked(), []);
});
