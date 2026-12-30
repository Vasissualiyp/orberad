// The range a timeline opens on: the one the person chose, else the smallest that holds the history.

import assert from 'node:assert/strict';
import test from 'node:test';

import { current, fitted, normalised } from '../../src/agentctl_core/web/static/timeline/model.js';

const T = 2_000_000_000;

test('the smallest preset that holds the history', () => {
  assert.equal(fitted(T - 300, T), 3600);
  assert.equal(fitted(T - 3 * 3600, T), 86400);
  assert.equal(fitted(T - 3 * 86400, T), 604800);
  assert.equal(fitted(T - 20 * 86400, T), 2592000);
  assert.equal(fitted(T - 90 * 86400, T), 2592000); // older than every preset: the widest
  assert.equal(fitted(null, T), null);
  assert.equal(fitted(undefined, T), null);
});

test('only a range the person chose is kept', () => {
  assert.equal(normalised({}).chosen, false);
  assert.equal(normalised({ span: 3600 }).chosen, true);
  const p = { scope: null, collapsed: new Set(), filter: '', quiet: true, byStart: false };
  const view = { start: T - 3600, end: T };
  const auto = current({ ...p, chosen: false, follow: false, view });
  assert.equal(JSON.parse(JSON.stringify(auto)).span, undefined);
  assert.equal(auto.end, null);
  assert.equal(current({ ...p, chosen: true, follow: true, view }).span, 3600);
});
