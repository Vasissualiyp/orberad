/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { createEvents } from '../../src/agentctl_core/web/static/kernel/events.js';
import {
  CORE_POINTS,
  createPoints,
  withCorePoints,
} from '../../src/agentctl_core/web/static/kernel/points.js';
import {
  createRouter,
  pageRoute,
  parse,
} from '../../src/agentctl_core/web/static/kernel/router.js';
import { createServices, fits } from '../../src/agentctl_core/web/static/kernel/services.js';
import { createStore } from '../../src/agentctl_core/web/static/kernel/store.js';
import { absolute, age } from '../../src/agentctl_core/web/static/kernel/time.js';

test('a subscriber is called only when what it selected changes', () => {
  const store = createStore({ a: { n: 1 }, b: 0, x: {} });
  const seen = [];
  const stop = store.subscribe(
    (s) => s.a,
    (value) => seen.push(value.n),
  );
  store.slice('b').set(5);
  store.slice('a').set({ n: 1 }); // equal by shallow comparison
  store.slice('a').update({ n: 2 });
  stop();
  store.slice('a').update({ n: 3 });
  assert.deepEqual(seen, [2]);
  assert.equal(
    store.select((s) => s.a.n),
    3,
  );
});

test('a plugin slice lives under x', () => {
  const store = createStore({ x: {} });
  store.slice('x.sample').set({ n: 1 });
  store.slice('x.sample').update((value) => ({ n: value.n + 1 }));
  assert.deepEqual(store.get().x, { sample: { n: 2 } });
});

test('points follow the server rules: namespaces, keys and the freeze', () => {
  const points = withCorePoints(createPoints());
  assert.ok('core.pages' in CORE_POINTS && 'core.badges' in CORE_POINTS);
  points.define('sample.things', { key: 'id' }, 'sample');
  assert.throws(() => points.define('core.more', {}, 'sample'), /only define/);
  assert.throws(() => points.define('sample.things', {}, 'sample'), /twice/);
  points.contribute('sample.things', { id: 'a' });
  assert.throws(() => points.contribute('sample.things', { id: 'a' }), /twice/);
  assert.throws(() => points.contribute('sample.things', {}), /no id/);
  assert.throws(() => points.contribute('nothing.here', {}), /no extension point/);
  assert.equal(points.get('sample.things', 'a').id, 'a');
  assert.equal(points.get('sample.things', 'b'), null);
  points.freeze();
  assert.throws(() => points.contribute('sample.things', { id: 'b' }), /frozen/);
  assert.equal(points.items('sample.things').length, 1);
});

test('services are asked for by version range', () => {
  const services = createServices();
  services.provide('a', 'obj', '1.2.0');
  assert.equal(services.require('a', '>=1,<2'), 'obj');
  assert.equal(services.get('a', '>=2'), null);
  assert.equal(services.get('b'), null);
  assert.throws(() => services.require('b'), /no service/);
  assert.throws(() => services.provide('a', 'x', '1.0'), /twice/);
  assert.equal(fits('1.0', '==1.0.0'), true);
});

test('events match exactly, by prefix, or all; a failing listener stops nothing', (t) => {
  t.mock.method(console, 'warn', () => {});
  const events = createEvents();
  const got = [];
  events.on('a.b', () => {
    throw new Error('broken');
  });
  events.on('a.*', (_data, name) => got.push(`prefix ${name}`));
  const off = events.on('*', (_data, name) => got.push(`all ${name}`));
  events.emit('a.b', 1);
  off();
  events.emit('c', 2);
  assert.deepEqual(got, ['prefix a.b', 'all a.b']);
});

test('routes are read from the path, with the agent reference kept whole', () => {
  assert.deepEqual(parse('/app/agents/box1/claude-fx01'), {
    path: '/app/agents/box1/claude-fx01',
    page: 'agents',
    rest: 'box1/claude-fx01',
    turn: '',
    query: {},
  });
  const hit = parse('/app/agents/box1/claude-fx01?turn=t%2042');
  assert.deepEqual(
    [hit.path, hit.rest, hit.turn],
    ['/app/agents/box1/claude-fx01', 'box1/claude-fx01', 't 42'],
  );
  assert.equal(parse('/app/x/sample-a').rest, 'sample-a');
  assert.equal(parse('/').page, 'agents');
  assert.equal(parse('/app/agents/%').rest, '');
});

test('a route carries its query, without the turn, which is its own', () => {
  const hit = parse('/app/x/home/a?room=living%20room&q=1&q=2&turn=t1#x=3');
  assert.deepEqual(hit.query, { room: 'living room', q: '2' });
  assert.equal(hit.turn, 't1');
  assert.deepEqual(parse('/?a=1').query, {});
});

test("a page's route has as rest what comes after the page's own route", () => {
  const pages = [{ route: '/app/agents' }, { route: '/app/x/home' }, { route: undefined }];
  const rest = (path) => pageRoute(parse(path), pages).rest;
  assert.equal(rest('/app/x/home'), '');
  assert.equal(rest('/app/x/home/'), '');
  assert.equal(rest('/app/x/home/loc/a%20b'), 'loc/a b');
  assert.equal(rest('/app/x/home/%'), '');
  assert.equal(rest('/app/x/homely/1'), 'homely/1');
  assert.equal(rest('/app/agents/box1/k'), 'box1/k');
  assert.equal(pageRoute(parse('/app/x/home/a?n=1'), pages).query.n, '1');
});

test('the router goes, reports changes and knows where back leads', () => {
  const location = { pathname: '/app/agents', search: '' };
  const calls = [];
  const history = {
    state: null,
    pushState(state, _title, path) {
      this.state = state;
      [location.pathname, location.search = ''] = path.split(/(?=\?)/);
    },
    replaceState(state, _title, path) {
      this.state = state;
      [location.pathname, location.search = ''] = path.split(/(?=\?)/);
    },
    back: () => calls.push('back'),
  };
  const router = createRouter({ history, location, target: { addEventListener() {} } });
  const seen = [];
  router.onChange((route) => seen.push(route.rest));
  router.back();
  assert.deepEqual(calls, []); // nothing of ours before this entry
  router.go('/app/agents/box1/a');
  router.go('/app/agents/box1/a');
  router.back();
  assert.deepEqual(seen, ['box1/a']);
  assert.deepEqual(calls, ['back']);
  router.go('/app/agents/box1/a?turn=t9'); // the same agent at a turn is a change
  assert.equal(router.current().turn, 't9');
});

test('ages are short and unknown times are empty', () => {
  const at = Date.parse('2030-03-17T12:00:00Z');
  const ago = (seconds) => new Date(at - seconds * 1000).toISOString();
  assert.equal(age(ago(5), at), 'now');
  assert.equal(age(ago(200), at), '3m');
  assert.equal(age(ago(7300), at), '2h');
  assert.equal(age(ago(5 * 86400 + 5), at), '5d');
  assert.equal(age(ago(-60), at), 'now');
  assert.equal(age('', at), '');
  assert.equal(absolute('nonsense'), '');
});
