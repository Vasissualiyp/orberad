/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { createDrafts } from '../../src/orberad/web/static/kernel/drafts.js';

const DAY = 24 * 60 * 60 * 1000;

function setup(initial, { failing = false } = {}) {
  const data = new Map(initial ? [['orberad.drafts', initial]] : []);
  const writes = [];
  const storage = {
    getItem: (key) => data.get(key) ?? null,
    setItem: (key, value) => {
      if (failing) throw new Error('quota');
      writes.push(value);
      data.set(key, value);
    },
  };
  let now = 100 * DAY;
  const queued = [];
  const changes = [];
  const made = createDrafts({
    storage,
    now: () => now,
    onChange: (ref, has) => changes.push([ref, has]),
    timers: { set: (fn) => queued.push(fn), clear: () => queued.splice(0) },
  });
  return {
    made,
    writes,
    queued,
    changes,
    storage,
    later: (ms) => (now += ms),
    stored: () => JSON.parse(data.get('orberad.drafts') || '{}'),
  };
}

test('typing is held at once and written once, later or on flush', () => {
  const { made, writes, queued, changes } = setup();
  made.set('a', 'h');
  made.set('a', 'hi');
  assert.equal(made.get('a'), 'hi');
  assert.equal(writes.length, 0);
  assert.equal(queued.length, 1);
  made.flush();
  assert.equal(writes.length, 1);
  made.flush();
  assert.equal(writes.length, 1, 'nothing changed');
  assert.deepEqual(changes, [['a', true]]);
});

test('a blank draft is forgotten', () => {
  const { made, stored, changes } = setup();
  made.set('a', 'x');
  made.flush();
  made.set('a', '  \n ');
  made.flush();
  assert.equal(made.has('a'), false);
  assert.deepEqual(stored(), {});
  assert.deepEqual(changes.at(-1), ['a', false]);
});

test('the newest 60 are kept, and none older than 14 days', () => {
  const s = setup();
  for (let i = 0; i < 70; i += 1) {
    s.made.set(`r${i}`, 't');
    s.later(1);
  }
  s.made.flush();
  assert.equal(s.made.ids().length, 60);
  assert.equal(s.made.ids()[0], 'r69');
  assert.equal(s.made.has('r9'), false);
  s.later(15 * DAY);
  s.made.reload();
  assert.deepEqual(s.made.ids(), []);
});

test('long text is cut, and another tab keeps its drafts', () => {
  const s = setup();
  s.made.set('a', 'x'.repeat(30000));
  assert.equal(s.made.get('a').length, 20000);
  s.storage.setItem('orberad.drafts', JSON.stringify({ other: { t: 'theirs', at: 100 * DAY } }));
  s.made.flush();
  assert.deepEqual(Object.keys(s.stored()).sort(), ['a', 'other']);
});

test('corrupt storage and a full storage are silent', () => {
  assert.deepEqual(setup('{nonsense').made.ids(), []);
  const full = setup(null, { failing: true });
  full.made.set('a', 'kept');
  full.made.flush();
  assert.equal(full.made.get('a'), 'kept');
});
