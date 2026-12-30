/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { createUndo } from '../../src/agentctl_core/web/static/kernel/undo.js';

test('the newest is taken back first, and each only once', async () => {
  const done = [];
  const undo = createUndo();
  const first = undo.push({ label: 'a', run: () => done.push('a') });
  undo.push({ label: 'b', run: () => done.push('b') });
  assert.equal(await undo.runLast(), true);
  assert.equal(await first(), true);
  assert.equal(await first(), false);
  assert.equal(await undo.runLast(), false);
  assert.deepEqual(done, ['b', 'a']);
});

test('entries lapse after a minute and only ten are kept', async () => {
  let now = 0;
  const done = [];
  const undo = createUndo({ now: () => now });
  for (let i = 0; i < 12; i += 1) undo.push({ label: `${i}`, run: () => done.push(i) });
  assert.equal(undo.size(), 10);
  now = 60000;
  assert.equal(undo.size(), 0);
  assert.equal(await undo.runLast(), false);
  assert.deepEqual(done, []);
});

test('a failing undo is reported once', async () => {
  const reported = [];
  const undo = createUndo({
    onError: (error, label) => reported.push(`${label}: ${error.message}`),
  });
  undo.push({
    label: 'pin',
    run: async () => {
      throw new Error('gone');
    },
  });
  assert.equal(await undo.runLast(), false);
  assert.equal(await undo.runLast(), false);
  assert.deepEqual(reported, ['pin: gone']);
});
