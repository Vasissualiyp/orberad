/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { createApi } from '../../src/agentctl_core/web/static/kernel/api.js';
import { createEvents } from '../../src/agentctl_core/web/static/kernel/events.js';
import { createStore } from '../../src/agentctl_core/web/static/kernel/store.js';

function setup(answer) {
  const store = createStore({ session: { csrf: 'tok' }, conn: {}, x: {} });
  const events = createEvents();
  const sent = [];
  const box = { answer };
  const api = createApi({
    state: store,
    bus: events,
    fetch: async (path, init) => {
      sent.push({ path, init });
      if (typeof box.answer === 'function') return box.answer(init);
      return box.answer;
    },
  });
  return { api, events, sent, box };
}

test('raw sends the bytes as they are, with CSRF and via, and returns the Response', async () => {
  const response = { ok: true, status: 200, headers: new Map() };
  const { api, sent } = setup(response);
  const bytes = new Uint8Array([1, 2, 3]).buffer;
  const got = await api.raw('PUT', '/api/x/voice/clip', bytes, {
    headers: { 'content-type': 'audio/webm', 'X-Actl-Csrf': 'forged', 'x-actl-via': 'key' },
    via: 'click',
  });
  assert.equal(got, response);
  const { path, init } = sent[0];
  assert.equal(path, '/api/x/voice/clip');
  assert.equal(init.method, 'PUT');
  assert.equal(init.body, bytes);
  assert.equal(init.credentials, 'same-origin');
  assert.deepEqual(init.headers, {
    'content-type': 'audio/webm',
    'x-actl-csrf': 'tok',
    'x-actl-via': 'click',
  });
});

test('raw without via sends no via header and no body when none is given', async () => {
  const { api, sent } = setup({ ok: true, status: 204 });
  await api.raw('GET', '/api/x/voice/clip', undefined, { headers: { 'x-actl-via': 'click' } });
  assert.equal(sent[0].init.body, undefined);
  assert.deepEqual(sent[0].init.headers, { 'x-actl-csrf': 'tok' });
});

test('raw maps refusals, a lost session, network errors and aborts like post', async () => {
  const { api, events, box } = setup({
    ok: false,
    status: 413,
    headers: new Map([['retry-after', '7']]),
    json: async () => ({ error: 'too big', code: 'too_large', limit: 10 }),
  });
  await assert.rejects(api.raw('POST', '/api/x/p/a', new Uint8Array(1)), {
    name: 'ApiError',
    status: 413,
    code: 'too_large',
    message: 'too big',
    extra: { limit: 10 },
    retryAfter: 7,
  });
  let lost = 0;
  events.on('session.lost', () => (lost += 1));
  box.answer = { ok: false, status: 401, json: async () => Promise.reject(new Error('no json')) };
  await assert.rejects(api.raw('POST', '/api/x/p/a'), { status: 401, code: 'internal' });
  assert.equal(lost, 1);
  box.answer = () => Promise.reject(new TypeError('down'));
  await assert.rejects(api.raw('POST', '/api/x/p/a'), { status: 0, code: 'network' });
  const stop = new AbortController();
  box.answer = (init) => {
    stop.abort();
    assert.equal(init.signal, stop.signal);
    return Promise.reject(new DOMException('aborted', 'AbortError'));
  };
  await assert.rejects(api.raw('POST', '/api/x/p/a', null, { signal: stop.signal }), {
    status: 0,
    code: 'aborted',
  });
});
