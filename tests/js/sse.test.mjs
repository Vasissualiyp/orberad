/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { createApi } from '../../src/agentctl_core/web/static/kernel/api.js';
import { createEvents } from '../../src/agentctl_core/web/static/kernel/events.js';
import { BACKOFF, createSse, streamUrl } from '../../src/agentctl_core/web/static/kernel/sse.js';
import { createStore, emptyFleet } from '../../src/agentctl_core/web/static/kernel/store.js';

class FakeSource {
  static all = [];

  constructor(url) {
    this.url = new URL(url, 'http://x');
    this.listeners = {};
    this.closed = false;
    FakeSource.all.push(this);
  }

  addEventListener(name, fn) {
    this.listeners[name] = fn;
  }

  close() {
    this.closed = true;
  }

  send(name, data, lastEventId = '') {
    this.listeners[name]?.({ data: JSON.stringify(data), lastEventId });
  }
}

/** @param {any} query */
const address = (query) => new URL(streamUrl(query), 'http://x').searchParams;

function setup() {
  FakeSource.all = [];
  const store = createStore({
    session: { device: { id: 'd1' } },
    conn: { sse: 'connecting', epoch: '', lastId: '', retryAt: 0, watch: [], tab: '' },
    fleet: emptyFleet(),
    transcripts: {},
    x: {},
  });
  const events = createEvents();
  const timers = [];
  const calls = [];
  const owes = { watch: false };
  /** @type {any} */
  const client = {
    get: async (path) => calls.push(['get', path]),
    syncWatch: () => calls.push(['watch', store.get().conn.watch]),
    owesWatch: () => owes.watch,
  };
  const sse = createSse({
    EventSource: FakeSource,
    state: store,
    bus: events,
    client,
    tab: 't1',
    timers: { set: (fn, ms) => timers.push({ fn, ms }), clear: () => {} },
  });
  return { sse, store, events, timers, calls, owes, last: () => FakeSource.all.at(-1) };
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 5));
const hello = { epoch: 'aa', version: '1', server_time: 1_900_000_000 };

test('the address says what is watched and where the stream stopped', () => {
  const query = address({
    watch: ['box1/a', 'box2/b'],
    tab: 't',
    lastId: 'aa.4',
    epoch: 'aa',
    rev: 7,
  });
  assert.equal(query.get('watch'), 'box1/a,box2/b');
  assert.equal(query.get('lastEventId'), 'aa.4');
  assert.equal(query.get('have'), 'aa.7');
  assert.equal(query.get('tab'), 't');
  assert.equal(address({ watch: [], tab: 't', rev: 0 }).has('have'), false);
});

test('a failed stream is reopened with a growing pause, resuming where it was', () => {
  const { sse, store, timers, calls, last } = setup();
  sse.start();
  last().send('hello', hello, 'aa.1');
  last().send('fleet', { snapshot: true, upsert: [], rev: 2 }, 'aa.2');
  assert.equal(store.get().conn.sse, 'open');
  for (let i = 0; i < 8; i += 1) {
    last().onerror();
    assert.equal(store.get().conn.sse, 'down');
    const { fn, ms } = timers.at(-1);
    assert.equal(ms, BACKOFF[Math.min(i, BACKOFF.length - 1)] * 1000);
    fn();
  }
  const query = last().url.searchParams;
  assert.equal(query.get('lastEventId'), 'aa.2');
  assert.equal(query.get('have'), 'aa.2');
  assert.ok(FakeSource.all.slice(0, -1).every((source) => source.closed));
  assert.deepEqual(calls[0], ['get', '/api/session'], 'a lost session is looked for');
  last().send('hello', hello);
  last().onerror();
  assert.equal(timers.at(-1).ms, 1000, 'an open stream starts the pauses over');
});

test('a device that goes offline is told at once, and the stream opens when it is back', () => {
  const { sse, store, last } = setup();
  sse.start();
  last().send('hello', hello, 'aa.1');
  const first = last();
  sse.lost(); // the browser says the network is gone: an open stream may not notice for minutes
  assert.equal(store.get().conn.sse, 'down');
  assert.ok(first.closed);
  sse.retry(); // online again
  assert.notEqual(last(), first);
  assert.equal(last().closed, false);
  sse.stop();
  sse.lost(); // a stopped stream stays stopped
  assert.equal(store.get().conn.retryAt, 0);
});

test('a stream that opens again repeats a watch the server never took', () => {
  const { sse, timers, calls, owes, last } = setup();
  sse.start();
  last().send('hello', hello);
  assert.deepEqual(calls, []);
  last().onerror();
  owes.watch = true;
  timers.at(-1).fn();
  last().send('hello', hello);
  assert.deepEqual(calls.at(-1), ['watch', []]);
});

test('the revision is told with the epoch it was counted in', () => {
  const { sse, timers, last } = setup();
  sse.start();
  last().send('hello', hello, 'aa.1');
  last().send('fleet', { snapshot: true, upsert: [], rev: 2 }, 'aa.2');
  last().onerror();
  timers.at(-1).fn();
  last().send('hello', { ...hello, epoch: 'bb' }); // a new server, and cut off before its cards
  last().onerror();
  timers.at(-1).fn();
  assert.equal(last().url.searchParams.get('have'), 'aa.2');
});

test('reset and a new epoch drop the conversations; turns merge by id', () => {
  const { sse, store, last } = setup();
  sse.start();
  last().send('hello', hello);
  const frame = { agent: 'box1/a', turns: [{ id: '1', role: 'user', text: 'x' }], cursor: 'c' };
  last().send('turns', frame);
  last().send('turns', frame);
  assert.equal(store.get().transcripts['box1/a'].turns.length, 1);
  last().send('reset', { reason: 'ring' });
  assert.deepEqual(store.get().transcripts, {});
  last().send('turns', frame);
  last().send('hello', { ...hello, epoch: 'bb' });
  assert.deepEqual(store.get().transcripts, {});
  assert.equal(store.get().conn.epoch, 'bb');
});

test('the revocation of this device ends the stream for good', () => {
  const { sse, events, timers, last } = setup();
  let lost = 0;
  events.on('session.lost', () => (lost += 1));
  sse.start();
  last().send('device', { id: 'other', revoked: true });
  assert.equal(lost, 0);
  last().send('device', { id: 'd1', revoked: true });
  assert.equal(lost, 1);
  assert.equal(last().closed, true);
  sse.retry();
  assert.equal(FakeSource.all.length, 1);
  assert.equal(timers.length, 0);
});

test('a plugin event is listened to by name', () => {
  const { sse, events, last } = setup();
  const got = [];
  events.on('x.sample.tick', (data) => got.push(data));
  sse.start();
  last().send('x.sample.tick', { n: 1 });
  events.on('x.sample.tock', (data) => got.push(data));
  last().send('x.sample.tock', { n: 2 });
  assert.deepEqual(got, [{ n: 1 }, { n: 2 }]);
});

test('api: CSRF and the human marker go with a post; errors become ApiError', async () => {
  const store = createStore({
    session: { csrf: 'tok' },
    conn: { sse: 'open', tab: 't', watch: [] },
    x: {},
  });
  const events = createEvents();
  const sent = [];
  let answer = { ok: true, status: 200, json: async () => ({}) };
  const api = createApi({
    state: store,
    bus: events,
    fetch: async (path, init) => {
      sent.push({ path, init });
      return answer;
    },
  });
  await api.post('/api/x', { a: 1 }, { via: 'click' });
  assert.equal(sent[0].init.headers['x-actl-csrf'], 'tok');
  assert.equal(sent[0].init.headers['x-actl-via'], 'click');
  assert.deepEqual(JSON.parse(sent[0].init.body), { a: 1, via: 'click' });
  await api.watch(['box1/a']);
  assert.deepEqual(JSON.parse(sent[1].init.body), { agents: ['box1/a'], tab: 't' });
  await api.get('/api/agents', { since: '', limit: 3 });
  assert.equal(sent[2].path, '/api/agents?limit=3');
  answer = {
    ok: false,
    status: 409,
    json: async () => ({ error: 'old', code: 'stale', state: 'done' }),
  };
  await assert.rejects(api.post('/api/x'), {
    status: 409,
    code: 'stale',
    extra: { state: 'done' },
  });
  let lost = 0;
  events.on('session.lost', () => (lost += 1));
  answer = { ok: false, status: 401, json: async () => null };
  await assert.rejects(api.get('/api/x'), { status: 401 });
  assert.equal(lost, 1);
});

test('api: views watch side by side, and the last word reaches the server last', async () => {
  const store = createStore({ session: {}, conn: { sse: 'open', tab: 't', watch: [] }, x: {} });
  const sent = [];
  const waiting = [];
  const api = createApi({
    state: store,
    fetch: (_path, init) => {
      sent.push(JSON.parse(init.body).agents);
      return new Promise((resolve) => waiting.push(() => resolve({ ok: true, status: 204 })));
    },
  });
  api.watch(['box1/a'], 'one');
  api.watch(['box1/b'], 'two');
  const done = api.watch(['box1/c'], 'one');
  await tick();
  assert.deepEqual(sent, [['box1/b', 'box1/c']], 'changes of one moment are one request');
  api.watch(['box1/d'], 'one');
  await tick();
  assert.equal(sent.length, 1, 'one request at a time');
  waiting.shift()();
  await tick();
  assert.deepEqual(sent[1], ['box1/b', 'box1/d']);
  waiting.shift()();
  await done;
  assert.equal(sent.length, 2);
  const last = api.watch([], 'two');
  assert.deepEqual(store.get().conn.watch, ['box1/d']);
  await tick();
  waiting.shift()();
  await last;
});

/** An api whose /api/watch gives `answers` in turn, then 204; pauses end only when told to. */
function watcher(answers) {
  const store = createStore({ session: {}, conn: { sse: 'open', tab: 't', watch: [] }, x: {} });
  const sent = [];
  const pauses = [];
  const api = createApi({
    state: store,
    timers: {
      set: (fn, ms) => (ms ? pauses.push({ fn, ms }) : setTimeout(fn, 0)),
    },
    fetch: async (_path, init) => {
      sent.push(JSON.parse(init.body).agents);
      const [status, after] = answers.shift() || [204];
      if (!status) throw new Error('gone');
      const headers = { get: (name) => (name === 'retry-after' ? (after ?? null) : null) };
      return { ok: status < 400, status, headers, json: async () => ({ code: 'x' }) };
    },
  });
  return { api, store, sent, pauses };
}

test('api: a refused watch is repeated after Retry-After with what is wanted then', async () => {
  const { api, sent, pauses } = watcher([[429, '7'], [0], [500]]);
  const done = api.watch(['box1/a']);
  await tick();
  assert.deepEqual([sent.length, pauses.length, pauses[0].ms], [1, 1, 7000]);
  assert.equal(api.owesWatch(), true);
  api.watch(['box1/b']);
  await tick();
  assert.equal(sent.length, 1, 'a change waits for the pause too');
  for (const count of [2, 3, 4]) {
    pauses.at(-1).fn();
    await tick();
    assert.deepEqual([sent.length, sent.at(-1)], [count, ['box1/b']]);
  }
  await done;
  assert.ok(
    pauses.slice(1).every(({ ms }) => ms >= 2000),
    'no quick loop',
  );
  assert.equal(pauses.length, 3);
  assert.equal(api.owesWatch(), false);
});

test('api: a watch is not repeated without a stream or when it can never succeed', async () => {
  const down = watcher([[429, '1']]);
  const done = down.api.watch(['box1/a']);
  await tick();
  down.store.slice('conn').update({ sse: 'down' });
  down.pauses[0].fn();
  await done;
  assert.equal(down.sent.length, 1);
  assert.equal(down.api.owesWatch(), true, 'the next stream has to repeat it');
  for (const status of [400, 401, 403]) {
    const { api, sent, pauses } = watcher([[status]]);
    await api.watch(['box1/a']);
    assert.deepEqual([sent.length, pauses.length], [1, 0]);
  }
});

test('api: an unreachable server and a silent one are told apart', async () => {
  const store = createStore({ session: {}, conn: {}, x: {} });
  const gone = createApi({ state: store, fetch: async () => Promise.reject(new Error('x')) });
  await assert.rejects(gone.get('/a'), { status: 0, code: 'network' });
  const slow = createApi({
    state: store,
    timeout: 5,
    fetch: (_path, { signal }) =>
      new Promise((_resolve, reject) =>
        signal.addEventListener('abort', () => reject(new Error('aborted'))),
      ),
  });
  await assert.rejects(slow.get('/a'), { code: 'timeout' });
});
