/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  createAxisLock,
  createLongPress,
  edgeBack,
  pullOutcome,
  swipeOutcome,
} from '../../src/agentctl_core/web/static/ui/gesture.js';

const axis = (x, y) => {
  const lock = createAxisLock();
  lock.start(0, 0);
  return lock.move(x, y);
};

test('a drag takes one way after ten pixels, a scroll when in doubt', () => {
  assert.equal(axis(9, 0), null);
  assert.equal(axis(12, 9), 'x');
  assert.equal(axis(12, 10), 'y', 'not 1.3 times the vertical movement');
  assert.equal(axis(15, 15), 'y');
  const lock = createAxisLock();
  lock.start(0, 0);
  lock.move(0, 20);
  assert.equal(lock.move(200, 20), 'y', 'it keeps its way');
});

test('what a swipe on a card means', () => {
  assert.equal(swipeOutcome(137, 390), 'done');
  assert.equal(swipeOutcome(136, 390), null);
  assert.equal(swipeOutcome(-61, 390), 'tray');
  assert.equal(swipeOutcome(-60, 390), null);
});

test('back is a long enough, level swipe from the very edge', () => {
  assert.ok(edgeBack({ x0: 23, dx: 81, dy: 59 }));
  assert.ok(!edgeBack({ x0: 24, dx: 200, dy: 0 }));
  assert.ok(!edgeBack({ x0: 0, dx: 80, dy: 0 }));
  assert.ok(!edgeBack({ x0: 0, dx: 200, dy: -60 }));
});

test('a long press fires unless the finger moves 11 pixels or lifts first', () => {
  let queued = null;
  const press = createLongPress({
    timers: { set: (fn) => (queued = fn), clear: () => (queued = null) },
  });
  let fired = 0;
  press.start(0, 0, () => (fired += 1));
  press.move(10, 0);
  assert.ok(queued);
  press.move(11, 0);
  assert.equal(queued, null);
  assert.equal(press.end(), false);
  press.start(0, 0, () => (fired += 1));
  /** @type {any} */ (queued)();
  assert.equal(press.end(), true);
  assert.equal(fired, 1);
});

test('a pull refreshes once per five seconds', () => {
  assert.ok(pullOutcome(81, 0, 5000));
  assert.ok(!pullOutcome(80, 0, 5000));
  assert.ok(!pullOutcome(200, 1000, 5999));
  assert.ok(pullOutcome(200, 1000, 6000));
});
