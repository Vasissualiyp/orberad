/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  anchorDelta,
  reorderPlan,
} from '../../src/agentctl_core/web/static/agents/list/reorder.js';

function applied(oldKeys, newKeys) {
  const { remove, moves } = reorderPlan(oldKeys, newKeys);
  const keys = oldKeys.filter((key) => !remove.includes(key));
  for (const { key, before } of moves) {
    if (keys.includes(key)) keys.splice(keys.indexOf(key), 1);
    keys.splice(before === null ? keys.length : keys.indexOf(before), 0, key);
  }
  return { keys, moves: moves.length, remove };
}

test('one card that moved is one operation', () => {
  const old = ['a', 'b', 'c', 'd', 'e'];
  for (const wanted of [
    ['e', 'a', 'b', 'c', 'd'],
    ['b', 'c', 'd', 'e', 'a'],
    ['a', 'c', 'd', 'b', 'e'],
  ]) {
    const done = applied(old, wanted);
    assert.deepEqual(done.keys, wanted);
    assert.equal(done.moves, 1);
  }
});

test('removals and insertions', () => {
  const done = applied(['a', 'b', 'c'], ['c', 'x', 'a']);
  assert.deepEqual(done.keys, ['c', 'x', 'a']);
  assert.deepEqual(done.remove, ['b']);
  assert.equal(done.moves, 2);
  assert.equal(applied(['a', 'b'], ['a', 'b']).moves, 0);
  assert.deepEqual(applied([], ['a', 'b']).keys, ['a', 'b']);
});

test('any order is reached', () => {
  const old = [...'abcdefgh'];
  for (let turn = 1; turn < 40; turn += 1) {
    const wanted = [...old, 'x']
      .map((key, at) => ({ key, rank: (at * 7919 * turn) % 101 }))
      .sort((a, b) => a.rank - b.rank)
      .map((one) => one.key)
      .slice(turn % 4);
    assert.deepEqual(applied(old, wanted).keys, wanted);
  }
});

test('less than half a pixel is not a movement', () => {
  assert.equal(anchorDelta(100, 100.4), 0);
  assert.equal(anchorDelta(100, 160), 60);
  assert.equal(anchorDelta(100, 99.5), -0.5);
});
