// The worker's push and click handlers, run as the browser would: the real sw.js with swlogic.js
// in front (as the server serves it), in a vm with a fake worker scope. Checks the foreground
// suppression, the shown notification, and what each click does (and does not).
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const read = (name) =>
  readFileSync(
    new URL(`../../src/agentctl_core/web/static/notify/${name}`, import.meta.url),
    'utf8',
  );
const source =
  read('swlogic.js').replace(/^export /gm, '') + read('sw.js').replaceAll('__BUILD__', 'testbuild');
// objects made inside the vm have another realm's prototypes
const plain = (x) => JSON.parse(JSON.stringify(x));
const AGENT = 'https://example.com/app/agents';

function worker(windows = [], { maxActions = 3, available = true, navigator = undefined } = {}) {
  const handlers = {};
  const shown = [];
  const fetched = [];
  const posted = [];
  const opened = [];
  const badges = [];
  const calls = [];
  const wins = windows.map((w) => ({
    url: AGENT,
    ...w,
    focus: async () => calls.push('focus'),
    postMessage: (message) => posted.push(message),
  }));
  const self = {
    Notification: { maxActions },
    addEventListener: (type, fn) => (handlers[type] = fn),
    skipWaiting: () => calls.push('skip'),
    clients: {
      claim: async () => calls.push('claim'),
      matchAll: async () => wins,
      openWindow: async (url) => opened.push(url),
    },
    registration: {
      showNotification: async (title, options) => shown.push({ title, options }),
      pushManager: {
        subscribe: async (options) => {
          calls.push(['subscribe', Array.from(options.applicationServerKey)]);
          return { toJSON: () => ({ endpoint: 'e', keys: {} }) };
        },
      },
    },
    navigator: navigator ?? {
      setAppBadge: async (n) => badges.push(n),
      clearAppBadge: async () => badges.push(0),
    },
  };
  const fetch = async (path, init) => {
    fetched.push([path, init?.method, init?.body, init?.headers]);
    return { json: async () => ({ csrf: 'CSRF', available, key: 'AQID_w' }), ok: true };
  };
  vm.runInNewContext(source, { self, fetch, URL, atob, Uint8Array, console });
  const fire = async (type, more = {}) => {
    let waited;
    handlers[type]({ ...more, waitUntil: (p) => (waited = p) });
    await waited;
  };
  return { fire, handlers, shown, fetched, posted, opened, badges, calls };
}

const payload = (more) => ({
  v: 1,
  id: 'n-1',
  kind: 'done',
  title: 'alice-api finished',
  text: 'web/api',
  url: '/app/agents/box1/a1',
  tag: 'a-1',
  since: 'S',
  count: 2,
  actions: ['open', 'seen', 'mute'],
  ...more,
});
const push = (more) => ({ data: { text: () => JSON.stringify(payload(more)) } });
const click = (action, data = { url: '/app/agents/box1/a1', since: 'S' }, reply) => ({
  action,
  reply,
  notification: { data, close: () => {} },
});
const posts = (w) => w.fetched.filter((f) => f[1] === 'POST');

test('the served worker has the handlers, and takes over at once', async () => {
  const w = worker();
  for (const type of [
    'push',
    'notificationclick',
    'pushsubscriptionchange',
    'message',
    'install',
    'activate',
  ]) {
    assert.equal(typeof w.handlers[type], 'function', type);
  }
  await w.fire('install');
  await w.fire('activate');
  assert.deepEqual(w.calls, ['skip', 'claim']);
});

test('a push with no app on screen shows a notification with buttons and sets the badge', async () => {
  const w = worker([{ visibilityState: 'hidden', focused: false }]);
  await w.fire('push', push());
  assert.equal(w.shown.length, 1);
  assert.equal(w.shown[0].title, 'alice-api finished');
  assert.deepEqual(plain(w.shown[0].options.actions.map((a) => a.action)), [
    'open',
    'seen',
    'mute',
  ]);
  assert.equal(w.shown[0].options.tag, 'a-1');
  assert.deepEqual(w.badges, [2]);
  const none = worker();
  await none.fire('push', push({ count: 0 }));
  assert.deepEqual(none.badges, [0]); // nobody waits any more
});

test('a push while the app is focused shows nothing and tells the page', async () => {
  const w = worker([{ visibilityState: 'visible', focused: true }]);
  await w.fire('push', push());
  assert.equal(w.shown.length, 0);
  assert.equal(w.posted[0].type, 'push');
  assert.equal(w.posted[0].note.title, 'alice-api finished');
});

test('a window that is visible but not focused still gets the notification', async () => {
  const w = worker([{ visibilityState: 'visible', focused: false }]);
  await w.fire('push', push());
  assert.equal(w.shown.length, 1);
});

test('a focused login page is not the app: it could show nothing', async () => {
  const login = { url: 'https://example.com/login', visibilityState: 'visible', focused: true };
  const w = worker([login]);
  await w.fire('push', push());
  assert.equal(w.shown.length, 1);
  assert.equal(w.posted.length, 0);
});

test('malformed or empty pushes still show something', async () => {
  const events = [{ data: { text: () => '{' } }, { data: null }, push({ v: 9 }), {}];
  for (const event of events) {
    const w = worker();
    await w.fire('push', event);
    assert.equal(w.shown[0].title, 'agentctl');
    assert.equal(w.shown[0].options.body, 'Open the app');
  }
});

test('only two buttons where the platform shows two', async () => {
  const w = worker([], { maxActions: 2 });
  await w.fire('push', push());
  assert.equal(w.shown[0].options.actions.length, 2);
});

test('click: open focuses the visible window and posts the route; with no window it opens one', async () => {
  const w = worker([{ visibilityState: 'hidden' }, { visibilityState: 'visible' }]);
  await w.fire('notificationclick', click(''));
  assert.deepEqual(w.calls, ['focus']);
  assert.deepEqual(plain(w.posted), [{ type: 'open', url: '/app/agents/box1/a1' }]);
  assert.deepEqual(w.opened, []);
  const none = worker([]);
  await none.fire('notificationclick', click('open'));
  assert.deepEqual(none.opened, ['/app/agents/box1/a1']);
  assert.equal(none.fetched.length, 0);
});

test('click: Mark seen posts with the CSRF token and the state it saw; nothing opens', async () => {
  const w = worker([{ visibilityState: 'visible' }]);
  await w.fire('notificationclick', click('seen'));
  const [path, , body, headers] = posts(w)[0];
  assert.equal(path, '/api/agents/box1/a1/seen');
  assert.deepEqual(JSON.parse(body), { expect_since: 'S' });
  assert.equal(headers['x-actl-csrf'], 'CSRF');
  assert.deepEqual([w.posted, w.opened, w.calls], [[], [], []]);
});

test('click: Mute posts the mute minutes', async () => {
  const w = worker();
  await w.fire('notificationclick', click('mute'));
  const [path, , body] = posts(w)[0];
  assert.equal(path, '/api/notify/mute');
  assert.deepEqual(JSON.parse(body), { minutes: 60 });
});

test('click: a typed reply goes to the open window, else into the fragment; it is never posted', async () => {
  const w = worker([{ visibilityState: 'hidden' }]);
  await w.fire(
    'notificationclick',
    click('reply', { url: '/app/agents/box1/a1', since: '' }, ' use sqlite '),
  );
  assert.deepEqual(w.calls, ['focus']);
  assert.deepEqual(plain(w.posted), [
    { type: 'reply', ref: 'box1/a1', url: '/app/agents/box1/a1', text: 'use sqlite' },
  ]);
  assert.deepEqual(w.opened, []);
  const none = worker([]);
  await none.fire(
    'notificationclick',
    click('reply', { url: '/app/agents/box1/a1', since: '' }, 'a & b'),
  );
  assert.deepEqual(none.opened, ['/app/agents/box1/a1#reply=a%20%26%20b']);
  assert.ok(!none.opened[0].includes('?'));
  assert.equal(posts(w).length + posts(none).length, 0);
  const plainly = worker([]);
  await plainly.fire(
    'notificationclick',
    click('reply', { url: '/app/agents/box1/a1', since: '' }),
  );
  assert.deepEqual(plainly.opened, ['/app/agents/box1/a1']); // no text: as open
});

test('click: no other button does more than open', async () => {
  for (const action of ['allow', 'deny', 'answer', '1']) {
    const w = worker([]);
    await w.fire('notificationclick', click(action, undefined, 'yes'));
    assert.equal(posts(w).length, 0, action);
  }
});

test('a changed subscription is made again with the server key', async () => {
  const w = worker();
  await w.fire('pushsubscriptionchange');
  assert.deepEqual(w.calls, [['subscribe', [1, 2, 3, 255]]]);
  const [path, , body] = posts(w)[0];
  assert.equal(path, '/api/notify/subscribe');
  assert.deepEqual(JSON.parse(body), { subscription: { endpoint: 'e', keys: {} } });
  const off = worker([], { available: false });
  await off.fire('pushsubscriptionchange');
  assert.deepEqual([off.calls, posts(off)], [[], []]);
});

test('the worker answers which build it is', () => {
  const got = [];
  worker().handlers.message({
    data: { type: 'build?' },
    source: { postMessage: (message) => got.push(message) },
  });
  assert.deepEqual(plain(got), [{ type: 'build', build: 'testbuild' }]);
});

test('the worker never answers or sends', () => {
  assert.ok(!source.includes('/answer'));
  assert.ok(!source.includes('/send'));
});

test('a badge that is missing, throws or refuses never costs the notification', async () => {
  const throws = () => {
    throw new Error('no badge');
  };
  const refuses = async () => throws();
  for (const navigator of [
    {},
    { setAppBadge: throws, clearAppBadge: throws },
    { setAppBadge: refuses, clearAppBadge: refuses },
  ]) {
    const w = worker([], { navigator });
    await w.fire('push', { data: { text: () => JSON.stringify(payload()) } });
    assert.equal(w.shown.length, 1);
  }
});
