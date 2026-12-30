/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { listKey, moveActive } from '../../src/agentctl_core/web/static/ui/listbox.js';

test('the active row wraps, and can be no row at all', () => {
  assert.equal(moveActive(3, 2, 1), 0);
  assert.equal(moveActive(3, 0, -1), 2);
  assert.equal(moveActive(3, 2, 1, { wrap: false }), 2);
  assert.equal(moveActive(3, -1, 1), 0);
  assert.equal(moveActive(3, -1, -1), 2);
  assert.equal(moveActive(3, 2, 1, { none: true }), -1);
  assert.equal(moveActive(3, 0, -1, { none: true }), -1);
  assert.equal(moveActive(3, -1, -1, { none: true }), 2);
  assert.equal(moveActive(0, -1, 1), -1);
});

test('the keys of an open list', () => {
  const open = { open: true, active: -1, count: 2 };
  assert.equal(listKey({ key: 'Tab' }, open), 'acceptFirst');
  assert.equal(listKey({ key: 'Tab' }, { ...open, active: 1 }), 'accept');
  assert.equal(listKey({ key: 'Enter' }, open), null, 'Enter goes to the field');
  assert.equal(listKey({ key: 'Enter' }, { ...open, active: 0 }), 'accept');
  assert.equal(listKey({ key: 'Escape' }, open), 'close');
  assert.equal(listKey({ key: 'ArrowDown' }, open), 'down');
  assert.equal(listKey({ key: 'ArrowUp' }, open), 'up');
  assert.equal(listKey({ key: 'Enter', isComposing: true }, { ...open, active: 0 }), null);
  assert.equal(listKey({ key: 'Escape' }, { ...open, open: false }), null);
  assert.equal(listKey({ key: 'a' }, open), null);
});
