/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { createDoubleTap } from '../../src/agentctl_core/web/static/graph/doubletap.js';

const make = () => {
  const changes = [];
  const taps = createDoubleTap({ onChange: (now, before) => changes.push([now, before]) });
  const tap = (key, x, t) => {
    const found = taps.down(key, x, 0, t);
    taps.up(key, x, 0, t + 20, false);
    return found;
  };
  return { taps, tap, changes };
};

test('a second touch soon and near arms the target', () => {
  const { taps, tap, changes } = make();
  assert.equal(tap('g-a', 0, 0).drag, false, 'one touch only pans');
  assert.deepEqual(taps.down('g-a', 20, 0, 300), { drag: true, fresh: true });
  assert.equal(taps.armed(), 'g-a');
  assert.deepEqual(changes, [['g-a', null]]);
});

test('too late, too far or another target is a first tap', () => {
  for (const [key, x, t] of [
    ['g-a', 0, 400],
    ['g-a', 30, 100],
    ['g-b', 0, 100],
    [null, 0, 100],
  ]) {
    const { taps, tap } = make();
    tap('g-a', 0, 0);
    assert.equal(taps.down(key, x, 0, t).drag, false);
    assert.equal(taps.armed(), null);
  }
});

test('armed lasts 2.5 s after the last touch and a touch elsewhere disarms', () => {
  const { taps, tap, changes } = make();
  tap('g-a', 0, 0);
  tap('g-a', 0, 100);
  assert.deepEqual(taps.down('g-a', 90, 9, 2000), { drag: true, fresh: false });
  taps.up('g-a', 90, 9, 2010, false);
  taps.tick(4500);
  assert.equal(taps.armed(), 'g-a');
  taps.tick(4600);
  assert.equal(taps.armed(), null);
  assert.deepEqual(changes, [
    ['g-a', null],
    [null, 'g-a'],
  ]);
  tap('g-a', 0, 5000);
  tap('g-a', 0, 5100);
  taps.down(null, 0, 0, 5200);
  assert.equal(taps.armed(), null);
});

test('a drag, a release and a rhombus end it', () => {
  const { taps, tap } = make();
  tap('g-a', 0, 0);
  taps.down('g-a', 0, 0, 100);
  taps.up('g-a', 0, 0, 500, true);
  assert.equal(taps.armed(), null);
  tap('p-x', 0, 1000);
  taps.down('p-x', 0, 0, 1100);
  taps.up('p-x', 0, 0, 1120, false, false);
  assert.equal(taps.armed(), null);
  tap('g-a', 0, 2000);
  taps.down('g-a', 0, 0, 2100);
  taps.release();
  assert.equal(taps.armed(), null);
});
