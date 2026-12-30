/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  hitGroup,
  hitNode,
  hitRhombus,
  hitRing,
} from '../../src/agentctl_core/web/static/graph/hit.js';

const circles = new Map([
  ['big', { x: 0, y: 0, r: 200 }],
  ['small', { x: 150, y: 0, r: 60 }],
]);

test('the circle the point is deepest in, unless it is left out', () => {
  assert.equal(hitGroup({ x: 140, y: 0 }, circles), 'small');
  assert.equal(hitGroup({ x: 0, y: 0 }, circles), 'big');
  assert.equal(hitGroup({ x: 140, y: 0 }, circles, { exclude: 'small' }), 'big');
  assert.equal(hitGroup({ x: 500, y: 0 }, circles), null);
});

test('the outline within its band', () => {
  assert.equal(hitRing({ x: -195, y: 0 }, circles), 'big');
  assert.equal(hitRing({ x: 95, y: 0 }, circles), 'small');
  assert.equal(hitRing({ x: -170, y: 0 }, circles), null);
  assert.equal(hitRing({ x: -170, y: 0 }, circles, 40), 'big');
});

test('of two nodes under the point the one with the smaller distance for its size wins', () => {
  const nodes = [
    { id: 'main', x: 0, y: 0, rad: 14 },
    { id: 'sub', x: 16, y: 0, rad: 8 },
  ];
  assert.equal(hitNode({ x: 7, y: 0 }, nodes), 'main', '7/14 against 9/8');
  assert.equal(hitNode({ x: 13, y: 0 }, nodes), 'sub');
  assert.equal(hitNode({ x: 0, y: 19 }, nodes), 'main', 'within the slop');
  assert.equal(hitNode({ x: 0, y: 21 }, nodes), null);
  const same = new Map([
    ['under', { x: 0, y: 0 }],
    ['over', { x: 0, y: 0 }],
  ]);
  assert.equal(hitNode({ x: 1, y: 1 }, same), 'over');
});

test('a rhombus is hit inside its four sides only', () => {
  const projects = [{ id: 'p-x', x: 100, y: 100 }];
  assert.equal(hitRhombus({ x: 121, y: 100 }, projects), 'p-x');
  assert.equal(hitRhombus({ x: 110, y: 110 }, projects), 'p-x');
  assert.equal(hitRhombus({ x: 115, y: 115 }, projects), null);
});
