// The token a reference makes, and which box takes a `composer.insert`.

import assert from 'node:assert/strict';
import test from 'node:test';

import {
  takeInsert,
  tokenOf,
  watchFocus,
} from '../../src/agentctl_core/web/static/chat/reference.js';

const fleet = { cards: { 'box1/a': { sid: 'abc12' } }, groups: [{ id: 'g1', name: 'docs' }] };
const sdk = { state: { get: () => ({ fleet }) } };

test('agents and groups have a token; other kinds and rubbish have none', () => {
  assert.equal(tokenOf('agent', { ref: 'box1/a' }, fleet), '@agent:abc12');
  assert.equal(tokenOf('group', { id: 'g1' }, fleet), '@group:docs');
  for (const [kind, payload] of [
    ['job', { id: 'g1' }],
    ['agent', null],
    ['agent', { ref: 'box1/none' }],
    ['agent', { sid: 7 }],
    ['group', { name: '' }],
  ]) {
    assert.equal(tokenOf(/** @type {string} */ (kind), payload, fleet), null);
  }
});

test('the first box that is seen takes it, once', () => {
  const put = [];
  const take = (data, width) =>
    takeInsert(data, /** @type {any} */ ({ clientWidth: width }), sdk, (token) => put.push(token));
  const data = { kind: 'group', payload: { id: 'g1' }, handled: false };
  take(data, 0); // a box of a hidden pane
  assert.equal(data.handled, false);
  take(data, 200);
  take(data, 200);
  assert.equal(data.handled, true);
  assert.deepEqual(put, ['@group:docs']);
  take(null, 200);
  take({ kind: 'files', payload: {}, handled: false }, 200);
  assert.equal(put.length, 1);
});

test('of two boxes side by side, the one written in last takes it', () => {
  const box = () => {
    const on = {};
    return {
      clientWidth: 200,
      addEventListener: (name, fn) => (on[name] = fn),
      focus: () => on.focus(),
    };
  };
  const [left, right] = [box(), box()];
  watchFocus(/** @type {any} */ (left));
  watchFocus(/** @type {any} */ (right));
  right.focus();
  const put = [];
  const data = { kind: 'group', payload: { id: 'g1' }, handled: false };
  for (const [name, one] of [
    ['left', left],
    ['right', right],
  ]) {
    takeInsert(data, /** @type {any} */ (one), sdk, () => put.push(name));
  }
  assert.deepEqual(put, ['right']);
  // a box that had the focus and is hidden now leaves it to the others
  right.clientWidth = 0;
  const again = { kind: 'group', payload: { id: 'g1' }, handled: false };
  takeInsert(again, /** @type {any} */ (left), sdk, () => put.push('left'));
  assert.deepEqual(put, ['right', 'left']);
});
