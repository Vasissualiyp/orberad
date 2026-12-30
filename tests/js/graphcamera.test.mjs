/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  pinch,
  screenToWorld,
  worldToScreen,
  zoomAt,
} from '../../src/agentctl_core/web/static/graph/camera.js';
import { createTweens } from '../../src/agentctl_core/web/static/graph/sim.js';

const view = { x: 120, y: -40, k: 1.3 };
const close = (a, b) => assert.ok(Math.abs(a.x - b.x) < 1e-9 && Math.abs(a.y - b.y) < 1e-9);

test('screen and world turn into each other', () => {
  close(worldToScreen(view, 10, 20), { x: 133, y: -14 });
  close(screenToWorld(view, 133, -14), { x: 10, y: 20 });
});

test('a zoom keeps the point under the cursor and stays within its limits', () => {
  const at = screenToWorld(view, 300, 200);
  const zoomed = zoomAt(view, 1.7, 300, 200);
  assert.ok(Math.abs(zoomed.k - 1.3 * 1.7) < 1e-9);
  close(worldToScreen(zoomed, at.x, at.y), { x: 300, y: 200 });
  assert.equal(zoomAt(view, 100, 0, 0).k, 4);
  assert.equal(zoomAt(view, 0.001, 0, 0).k, 0.15);
  assert.equal(zoomAt({ x: 0, y: 0, k: 0.1 }, 0.5, 0, 0).k, 0.1, 'a fit below the limit stays');
  assert.equal(zoomAt({ x: 0, y: 0, k: 0.1 }, 1.2, 0, 0).k, 0.12);
});

test('a pinch zooms about the middle of the fingers and follows them', () => {
  const [a0, b0] = [
    { x: 100, y: 100 },
    { x: 200, y: 100 },
  ];
  const [a1, b1] = [
    { x: 80, y: 130 },
    { x: 280, y: 130 },
  ];
  const at = screenToWorld(view, 150, 100);
  const next = pinch(view, a0, b0, a1, b1);
  assert.ok(Math.abs(next.k - 2.6) < 1e-9);
  close(worldToScreen(next, at.x, at.y), { x: 180, y: 130 });
  assert.equal(pinch(view, a0, a0, a1, b1).k, view.k);
});

test('tweens ease to their end and then rest', () => {
  const tweens = createTweens();
  tweens.set('a', { x: 0, y: 10 }, { x: 100, y: 10 });
  tweens.set('o', 0, 1, 220);
  assert.equal(tweens.active(), true);
  assert.deepEqual(tweens.step(1000), ['a', 'o']);
  assert.deepEqual(tweens.get('a'), { x: 0, y: 10 });
  tweens.step(1125);
  assert.ok(tweens.get('a').x > 50 && tweens.get('a').x < 100, 'ease out');
  tweens.set('a', null, { x: 0, y: 10 });
  assert.ok(tweens.get('a').x > 50, 'a new end starts from where it is');
  tweens.step(2000);
  tweens.step(2250);
  assert.deepEqual(tweens.get('a'), { x: 0, y: 10 });
  assert.equal(tweens.get('o'), 1);
  assert.equal(tweens.active(), false);
  assert.deepEqual(tweens.step(3000), []);
  tweens.drop('a');
  assert.equal(tweens.get('a'), undefined);
});

test('a radius springs by no more than four in a hundred', () => {
  const tweens = createTweens();
  tweens.set('c', { r: 100 }, { r: 200 });
  let top = 0;
  for (let now = 0; now <= 250; now += 5) {
    tweens.step(now);
    top = Math.max(top, tweens.get('c').r);
  }
  assert.ok(top > 200 && top <= 204, `${top}`);
  assert.equal(tweens.get('c').r, 200);
});

test('with reduced motion every tween ends in its first step', () => {
  let reduced = true;
  const tweens = createTweens({ reduced: () => reduced });
  tweens.set('a', { x: 0 }, { x: 9 });
  tweens.step(5);
  assert.deepEqual(tweens.get('a'), { x: 9 });
  assert.equal(tweens.active(), false);
});
