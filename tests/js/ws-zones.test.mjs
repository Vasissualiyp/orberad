/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import * as z from '../../src/agentctl_core/web/static/workspaces/zones.js';

const rect = { x: 10, y: 20, w: 200, h: 100 };

const area = (points) =>
  Math.abs(
    points.reduce((sum, [x, y], i) => {
      const [nx, ny] = points[(i + 1) % points.length];
      return sum + x * ny - nx * y;
    }, 0),
  ) / 2;

test('the centre and the quadrants between the diagonals', () => {
  assert.equal(z.zoneAt(rect, 110, 70), 'center');
  assert.equal(z.zoneAt(rect, 110 + 59, 70 + 29), 'center');
  assert.equal(z.zoneAt(rect, 15, 70), 'left');
  assert.equal(z.zoneAt(rect, 205, 70), 'right');
  assert.equal(z.zoneAt(rect, 110, 25), 'top');
  assert.equal(z.zoneAt(rect, 110, 115), 'bottom');
  assert.equal(z.zoneAt(rect, 15, 24), 'left'); // |dx| 0.95 > |dy| 0.92
  assert.equal(z.zoneAt(rect, 21, 21), 'top');
  assert.equal(z.zoneAt(rect, 9, 70), null);
  assert.equal(z.zoneAt(rect, 110, 121), null);
});

test('gutters are mitred and never overlap', () => {
  assert.equal(z.gutterSize(100, 100), 56);
  assert.equal(z.gutterSize(900, 1200), 72);
  assert.equal(z.gutterSize(3000, 3000), 96);
  const outer = { x: 0, y: 0, w: 400, h: 300 };
  const content = { x: 60, y: 60, w: 280, h: 180 };
  const polys = z.gutterPolys(outer, content);
  const total = Object.values(polys).reduce((sum, points) => sum + area(points), 0);
  assert.ok(Math.abs(total - (400 * 300 - 280 * 180)) < 1e-6);
  assert.equal(z.gutterAt(outer, content, 10, 150), 'left');
  assert.equal(z.gutterAt(outer, content, 390, 150), 'right');
  assert.equal(z.gutterAt(outer, content, 200, 10), 'top');
  assert.equal(z.gutterAt(outer, content, 200, 290), 'bottom');
  assert.equal(z.gutterAt(outer, content, 10, 30), 'left'); // corner: further left than up
  assert.equal(z.gutterAt(outer, content, 30, 10), 'top');
  assert.equal(z.gutterAt(outer, content, 20, 20), 'left'); // a tie
  assert.equal(z.gutterAt(outer, content, 200, 150), null);
  assert.equal(z.gutterAt(outer, content, 401, 150), null);
});

test('the preview of a plan', () => {
  const geo = {
    content: { x: 0, y: 0, w: 300, h: 200 },
    rectOf: (id) => (id === 'one' ? { x: 0, y: 0, w: 100, h: 200 } : null),
  };
  const box = (plan, hit) => z.previewShape(plan, hit, geo)?.box ?? null;
  assert.equal(z.previewShape(null, {}, geo), null);
  assert.deepEqual(box({ hl: 'one' }, { zone: 'center' }), { x: 0, y: 0, w: 100, h: 200 });
  assert.deepEqual(box({ hl: null }, { empty: true }), geo.content);
  assert.deepEqual(box({}, { gutter: true, zone: 'right' }), { x: 200, y: 0, w: 100, h: 200 });
  assert.ok(Math.abs(box({}, { gutter: true, zone: 'top' }).h - 200 / 3) < 1e-9);
  assert.deepEqual(box({}, { to: 'one', zone: 'bottom' }), { x: 0, y: 100, w: 100, h: 100 });
  assert.deepEqual(box({}, { to: 'one', zone: 'left' }), { x: 0, y: 0, w: 50, h: 200 });
  assert.deepEqual(box({ act: 'full' }, { to: 'one', zone: 'center' }), geo.rectOf('one'));
  assert.equal(box({}, { to: 'gone', zone: 'left' }), null);
  assert.equal(z.previewShape({ hl: 'one' }, {}, geo).points.length, 4);
});
