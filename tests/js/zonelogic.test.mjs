/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { zoneEdge, zoneSlots } from '../../src/agentctl_core/web/static/graph/zonelogic.js';

const rect = { left: 100, top: 50, width: 800, height: 600 };

test('the nearest edge, kept until another is clearly nearer', () => {
  assert.equal(zoneEdge({ x: 500, y: 620 }, rect), 'bottom');
  assert.equal(zoneEdge({ x: 500, y: 70 }, rect), 'top');
  assert.equal(zoneEdge({ x: 110, y: 350 }, rect), 'left');
  assert.equal(zoneEdge({ x: 890, y: 350 }, rect), 'right');
  const pointer = { x: 250, y: 500 }; // 150 from the left, 150 from the bottom
  assert.equal(zoneEdge(pointer, rect), 'bottom', 'a tie goes to the bottom');
  assert.equal(zoneEdge({ x: 280, y: 500 }, rect, 'left'), 'left', '30 px within the hysteresis');
  assert.equal(zoneEdge({ x: 300, y: 500 }, rect, 'left'), 'bottom');
});

test('a row on the bottom edge, centred on the pointer and kept inside', () => {
  const slots = zoneSlots(3, 'bottom', rect, { x: 500, y: 600 });
  assert.deepEqual(
    slots.map((s) => [s.left, s.top, s.width, s.height]),
    [
      [312, 574, 120, 64],
      [440, 574, 120, 64],
      [568, 574, 120, 64],
    ],
  );
  assert.equal(zoneSlots(3, 'bottom', rect, { x: 100, y: 600 })[0].left, 112);
  assert.equal(zoneSlots(3, 'bottom', rect, { x: 900, y: 600 })[2].left + 120, 888);
  assert.equal(zoneSlots(2, 'top', rect, { x: 500, y: 60 })[0].top, 62);
});

test('a column at the sides', () => {
  const left = zoneSlots(2, 'left', rect, { x: 110, y: 350 });
  assert.deepEqual(
    left.map((s) => [s.left, s.top, s.width, s.height]),
    [
      [112, 282, 120, 64],
      [112, 354, 120, 64],
    ],
  );
  assert.equal(zoneSlots(2, 'right', rect, { x: 890, y: 350 })[0].left, 768);
});

test('a short edge gives equal shares, as a phone can ask for outright', () => {
  const phone = { left: 0, top: 0, width: 390, height: 700 };
  const slots = zoneSlots(4, 'bottom', phone, { x: 200, y: 690 });
  assert.equal(slots[0].width, (390 - 24 - 24) / 4);
  assert.equal(slots[3].left + slots[3].width, 378);
  assert.equal(zoneSlots(2, 'bottom', phone, { x: 0, y: 0 }, { min: Infinity })[0].width, 179);
  const tall = zoneSlots(12, 'left', phone, { x: 0, y: 0 });
  assert.ok(tall[11].top + tall[11].height <= 688 + 1e-9);
  assert.deepEqual(zoneSlots(0, 'left', phone, { x: 0, y: 0 }), []);
});

test('the strip slides past what lies over the graph', () => {
  const avoid = [{ left: 450, top: 560, width: 100, height: 90 }];
  const slots = zoneSlots(2, 'bottom', rect, { x: 500, y: 600 }, { avoid });
  const [from, to] = [slots[0].left, slots[1].left + slots[1].width];
  assert.ok(to <= 442 || from >= 558, `${from}..${to}`);
});
