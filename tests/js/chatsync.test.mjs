/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { merge } from '../../src/agentctl_core/web/static/chat/loader.js';
import { createSync } from '../../src/agentctl_core/web/static/chat/sync.js';

const turns = (from, to) =>
  Array.from({ length: to - from + 1 }, (_, i) => ({ id: `t${from + i}` }));
const page = (from, to, more = {}) => ({ turns: turns(from, to), cursor: `c${to}`, ...more });

/** A conversation whose first page, turns 11 to 50, has arrived. */
function opened(more = /** @type {object} */ ({ first: 'b11', truncated_before: true })) {
  const sync = createSync();
  sync.open();
  sync.done(sync.next(), page(11, 50, more));
  return sync;
}

test('a frame that continues the conversation asks for nothing', () => {
  const sync = opened();
  sync.onFrame(page(51, 51));
  sync.onFrame({ ...page(52, 52), from: 'c51' });
  assert.equal(sync.next(), null);
  sync.onState();
  assert.deepEqual(sync.next(), { kind: 'since', cursor: 'c52' });
});

test('a gap is asked for from where the conversation was', () => {
  const sync = opened();
  sync.onFrame({ ...page(90, 90), from: 'c89' });
  assert.deepEqual(sync.next(), { kind: 'since', cursor: 'c50' });
});

test('an opening frame that shares no turn replaces what is held', () => {
  const sync = opened();
  sync.onFrame(page(45, 60, { first: 'b45' }));
  assert.equal(sync.next(), null); // overlapping: nothing is missing
  sync.onFrame(page(100, 119, { first: 'b100' }));
  assert.deepEqual(sync.next(), { kind: 'first', reset: true });
});

test('a page that says more is followed, and a reset replaces', () => {
  const sync = opened();
  sync.onVisible();
  sync.done(sync.next(), page(51, 60, { more: true }));
  const next = sync.next();
  assert.deepEqual(next, { kind: 'since', cursor: 'c60' });
  sync.done(next, page(200, 210, { reset: true, first: 'b200', truncated_before: true }));
  sync.olderRequest();
  assert.deepEqual(sync.next(), { kind: 'before', cursor: 'b200' });
});

test('one request at a time, and what is wanted meanwhile is asked once', () => {
  const sync = opened();
  sync.onState();
  const request = sync.next();
  sync.onReconnect();
  sync.onVisible();
  sync.onState();
  assert.equal(sync.next(), null);
  sync.done(request, page(51, 51));
  assert.deepEqual(sync.next(), { kind: 'since', cursor: 'c51' });
  assert.equal(sync.next(), null);
});

test('a failed first page is asked again, a dropped conversation too', () => {
  const sync = createSync();
  sync.open();
  sync.done(sync.next(), null);
  assert.equal(sync.next(), null);
  sync.onReconnect();
  assert.equal(sync.next().kind, 'first');
  const held = opened();
  held.onDropped();
  assert.equal(held.next().kind, 'first');
});

test('a conversation opened at a turn starts there and catches up to the newest', () => {
  const sync = createSync({ around: 't30' });
  sync.open();
  const first = sync.next();
  assert.deepEqual(first, { kind: 'around', cursor: 't30' });
  sync.done(first, page(10, 49, { first: 'b10', truncated_before: true, more: true }));
  assert.deepEqual(sync.next(), { kind: 'since', cursor: 'c49' });
});

test('a turn that must be shown is paged back to when the server cannot start there', () => {
  const sync = createSync({ around: 't3' });
  sync.open();
  sync.done(sync.next(), null); // around= refused
  assert.deepEqual(sync.next(), { kind: 'first', reset: false });
  sync.done({ kind: 'first' }, page(11, 50, { first: 'b11', truncated_before: true }));
  const older = sync.next();
  assert.deepEqual(older, { kind: 'before', cursor: 'b11' });
  sync.done(older, page(1, 10, { first: 'b1', truncated_before: false }));
  assert.equal(sync.next(), null);
});

test('older pages are asked only while something is older', () => {
  const sync = opened({ truncated_before: false });
  sync.olderRequest();
  assert.equal(sync.next(), null);
});

const held = (...ids) => ({ turns: ids.map((id) => ({ id })), cursor: '', first: '' });
const ids = (entry) => entry.turns.map((turn) => turn.id);
const FIRST = { kind: /** @type {const} */ ('first') };

test('a first page keeps older turns it overlaps, and keeps what streamed meanwhile', () => {
  const start = held('t1', 't2');
  assert.deepEqual(ids(merge(start, start, page(2, 3), FIRST)), ['t1', 't2', 't3']);
  assert.deepEqual(ids(merge(start, start, page(8, 9), FIRST)), ['t8', 't9']);
  const streamed = { ...start, turns: [...start.turns, { id: 't4' }] };
  assert.deepEqual(ids(merge(streamed, start, page(2, 3), FIRST)), ['t1', 't2', 't3', 't4']);
});
