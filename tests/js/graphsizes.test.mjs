// A look's drawn sizes: what is a number is kept within its range, the rest stays the base's.

import assert from 'node:assert/strict';
import test from 'node:test';

import { short, tuckNames } from '../../src/agentctl_core/web/static/graph/labels.js';
import { BASE_SIZES, sizesOf } from '../../src/agentctl_core/web/static/graph/sizes.js';

test('numbers outside the ranges are clamped and what is no number is passed over', () => {
  assert.deepEqual(sizesOf(undefined), BASE_SIZES);
  assert.deepEqual(sizesOf('big'), BASE_SIZES);
  const got = sizesOf({ nodeR: 99, subR: 1, rhombR: '30', namePx: NaN, fitMaxK: 0, other: 3 });
  assert.deepEqual(got, { ...BASE_SIZES, nodeR: 40, subR: 4, fitMaxK: 0.1 });
});

test('names are cut and put away by the sizes of the look', () => {
  assert.equal(short('a rather long name', 8), 'a rathe…');
  assert.equal(short('a rather long name'), 'a rather long name');
  const nodes = [0, 1].map((n) => ({ id: `${n}`, x: n * 90, y: 0, rad: 14, text: 'twelve chars' }));
  assert.equal(tuckNames(nodes, 1).size, 0);
  assert.equal(tuckNames(nodes, 1, { namePx: 18 }).size, 1);
});
