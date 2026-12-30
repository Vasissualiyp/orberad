/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  expandRefs,
  removeToken,
  tokenBefore,
  tokensIn,
} from '../../src/agentctl_core/web/static/chat/compose-logic.js';
import { labelOf, takeInsert, tokenOf } from '../../src/agentctl_core/web/static/chat/reference.js';
import {
  referable,
  tokenPrefix,
  tokenPrefixes,
} from '../../src/agentctl_core/web/static/kernel/tokens.js';
import { placeOf, targetOn } from '../../src/agentctl_core/web/static/ui/drag.js';

const KINDS = [
  { id: 'agent', token: '@agent:' },
  { id: 'agents', token: '' },
  { id: 'job', token: '@job:' },
  { id: 'bad', token: 'job ' },
  { id: 'sly', token: '@group:' },
  { id: 'odd', token: 7 },
];
const points = { items: () => KINDS };
const fleet = { cards: {}, groups: [] };

test('a message box takes the plugin kinds that have a token of their own', () => {
  assert.deepEqual(tokenPrefixes(points), ['@job:']);
  assert.equal(tokenPrefix(undefined), null);
  const taken = ['agent', 'group', 'job', 'agents', 'bad', 'sly', 'odd', 'gone'].filter((kind) =>
    referable(points, kind),
  );
  assert.deepEqual(taken, ['agent', 'group', 'job']);
});

test('a plugin token is its prefix and the id, and remembers its label', () => {
  const made = tokenOf('job', { id: 'acme/7', label: 'Analyst' }, fleet, KINDS);
  assert.equal(made, '@job:acme/7');
  assert.equal(labelOf(made), 'Analyst');
  for (const id of ['', 'two words', 'end.', 'a"b', 7, undefined, 'x'.repeat(129)]) {
    assert.equal(tokenOf('job', { id }, fleet, KINDS), null);
  }
  assert.equal(tokenOf('odd', { id: '1' }, fleet, KINDS), null);
  assert.equal(tokenOf('job', null, fleet, KINDS), null);
});

test('composer.insert stays with agents and groups', () => {
  const data = { kind: 'job', payload: { id: '1' }, handled: false };
  const box = /** @type {any} */ ({ clientWidth: 10 });
  const sdk = { state: { get: () => ({ fleet }) } };
  takeInsert(data, box, sdk, () => assert.fail('taken'));
  assert.equal(data.handled, false);
});

test('a plugin token is one thing to Backspace and to its pill', () => {
  const prefixes = ['@job:'];
  const text = 'see @job:acme/7. and @agent:abcde';
  assert.deepEqual(tokensIn(text, prefixes), ['@job:acme/7', '@agent:abcde']);
  assert.deepEqual(tokensIn(text), ['@agent:abcde']);
  assert.deepEqual(tokenBefore('@job:12 ', 8, prefixes), { start: 0, end: 8 });
  assert.equal(removeToken('a @job:12 b', '@job:12', prefixes), 'a b');
  assert.equal(expandRefs('@job:12', fleet), '@job:12');
});

const element = (marks, parent = null) => ({
  marks,
  matches: (zone) => zone in marks,
  getAttribute: (name) => marks[name] ?? null,
  closest(selector) {
    const name = selector.slice(1, -1);
    return name in marks ? this : (parent?.closest(selector) ?? null);
  },
});

test('a drop names the marked places at and above its element', () => {
  const group = element({ 'data-group': 'g-1' });
  const row = element({ 'data-ref': 'box1/a' }, group);
  assert.deepEqual(placeOf(element({}, row)), { ref: 'box1/a', group: 'g-1' });
  assert.deepEqual(placeOf(element({})), {});
});

test('a plugin target goes before a yielding one, and a broken one takes nothing', (t) => {
  t.mock.method(console, 'error', () => {});
  const el = /** @type {any} */ (element({ '.box': 1 }));
  const drop = () => {};
  const base = { zone: '.box', accepts: () => true, yields: (kind) => kind === 'job', drop };
  const own = { zone: '.box', accepts: (kind) => kind === 'job', drop };
  const broken = {
    zone: '.box',
    accepts: () => {
      throw new Error('no');
    },
    drop,
  };
  assert.equal(targetOn([broken, base, own], el, 'job'), own);
  assert.equal(targetOn([base, own], el, 'agent'), base);
  assert.equal(targetOn([base], el, 'job'), base);
  assert.equal(targetOn([broken], el, 'job'), null);
});

test('a target whose yields throws is passed over and told of once, not at every move', (t) => {
  const errors = t.mock.method(console, 'error', () => {});
  const el = /** @type {any} */ (element({ '.box': 1 }));
  const drop = () => {};
  const odd = {
    id: 'odd',
    zone: '.box',
    accepts: () => true,
    yields: () => {
      throw new Error('no');
    },
    drop,
  };
  const other = { id: 'other', zone: '.box', accepts: () => true, drop };
  for (let move = 0; move < 5; move += 1) assert.equal(targetOn([odd, other], el, 'job'), odd);
  assert.equal(errors.mock.callCount(), 1);
});
