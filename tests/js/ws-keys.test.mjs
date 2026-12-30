/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  createPrefix,
  MAP,
  PREFIX_MS,
} from '../../src/agentctl_core/web/static/workspaces/keys.js';

const key = (name, more = {}) => ({ key: name, ...more });
const ctrlB = key('b', { ctrl: true });

test('arm, then a hit or a miss', () => {
  const prefix = createPrefix();
  assert.deepEqual(prefix.feed(key('h'), 0), { action: null, armed: false, consumed: false });
  assert.deepEqual(prefix.feed(ctrlB, 0), { action: null, armed: true, consumed: true });
  assert.deepEqual(prefix.feed(key('h'), 10), {
    action: 'focus left',
    armed: false,
    consumed: true,
  });
  prefix.feed(ctrlB, 20);
  assert.deepEqual(prefix.feed(key('q'), 30), { action: null, armed: false, consumed: true });
  prefix.feed(ctrlB, 40);
  assert.equal(prefix.feed(key('constructor'), 41).action, null);
  for (const [name, action] of Object.entries(MAP)) {
    prefix.feed(ctrlB, 50);
    assert.equal(prefix.feed(key(name), 60).action, action);
  }
});

test('the prefix times out', () => {
  const prefix = createPrefix();
  prefix.feed(ctrlB, 1000);
  assert.equal(prefix.feed(key('x'), 1000 + PREFIX_MS).action, 'close');
  prefix.feed(ctrlB, 5000);
  const late = prefix.feed(key('x'), 5001 + PREFIX_MS);
  assert.deepEqual(late, { action: null, armed: false, consumed: false });
});

test('Escape disarms; a second Ctrl-b goes through', () => {
  const prefix = createPrefix();
  prefix.feed(ctrlB, 0);
  assert.deepEqual(prefix.feed(key('Escape'), 1), { action: null, armed: false, consumed: true });
  assert.equal(prefix.feed(key('x'), 2).consumed, false);
  prefix.feed(ctrlB, 3);
  assert.deepEqual(prefix.feed(ctrlB, 4), { action: null, armed: false, consumed: false });
  assert.equal(prefix.feed(key('x'), 5).consumed, false);
});

test('what arms, and keys on the way to a capital', () => {
  const arms = (name, more) => createPrefix().feed(key(name, more), 0).armed;
  assert.ok(arms('B', { ctrl: true })); // Caps Lock
  assert.ok(!arms('B', { ctrl: true, shift: true }));
  assert.ok(!arms('b', { ctrl: true, alt: true }));
  assert.ok(!arms('b', { ctrl: true, meta: true }));
  assert.ok(!arms('b', {}));
  const prefix = createPrefix();
  prefix.feed(ctrlB, 0);
  assert.deepEqual(prefix.feed(key('Shift', { shift: true }), 1), {
    action: null,
    armed: true,
    consumed: false,
  });
  assert.equal(prefix.feed(key('H', { shift: true }), 2).action, 'move left');
});
