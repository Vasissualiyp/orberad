/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { WORDS, shapeOf } from '../../src/agentctl_core/web/static/kernel/words.js';
import {
  applyAnswer,
  applyFleet,
  applyTurns,
  hasOlder,
  compareCards,
} from '../../src/agentctl_core/web/static/kernel/fleet.js';
import { emptyFleet } from '../../src/agentctl_core/web/static/kernel/store.js';

const card = (ref, more = {}) => ({
  ref,
  word: 'idle',
  state: 'idle',
  last_event_at: '2030-01-01T00:00:00Z',
  ...more,
});

test('a snapshot replaces the cards and ranks them', () => {
  const first = applyFleet(emptyFleet(), {
    snapshot: true,
    upsert: [card('a'), card('b', { word: 'needs_permission' })],
    rev: 3,
  });
  assert.deepEqual(first.order, ['b', 'a']);
  const second = applyFleet(first, { snapshot: true, upsert: [card('c')], rev: 4 });
  assert.deepEqual(second.order, ['c']);
  assert.equal(second.rev, 4);
});

test('"same" keeps the cards; upsert and remove change them', () => {
  const held = applyFleet(emptyFleet(), { snapshot: true, upsert: [card('a')], rev: 1 });
  const same = applyFleet(held, { snapshot: true, same: true, upsert: [], rev: 1 }, 'e1');
  assert.deepEqual(same.order, ['a']);
  assert.equal(same.epoch, 'e1');
  const next = applyFleet(held, {
    snapshot: false,
    upsert: [card('b', { word: 'error' }), card('a', { word: 'working' })],
    rev: 2,
  });
  assert.deepEqual(next.order, ['b', 'a']);
  assert.equal(next.cards.a.word, 'working');
  const removed = applyFleet(next, { snapshot: false, remove: ['b'], rev: 3 });
  assert.deepEqual(removed.order, ['a']);
  assert.deepEqual(held.order, ['a'], 'the reducer changes nothing it was given');
});

test('the answer of GET /api/fleet is a snapshot', () => {
  const held = applyFleet(emptyFleet(), { cards: [card('a')], rev: 9, epoch: 'abc' });
  assert.deepEqual(held.order, ['a']);
  assert.equal(held.epoch, 'abc');
  assert.equal(held.loaded, true);
});

test('the order is pinned, urgency, newest, reference', () => {
  const cards = [
    card('dead', { word: 'dead' }),
    card('seen', { word: 'done', state: 'done', unseen: false }),
    card('idle'),
    card('unseen', { word: 'done', state: 'done', unseen: true }),
    card('limited', { word: 'limited' }),
    card('pinned', { pinned: true, word: 'dead' }),
    card('newer', { last_event_at: '2030-01-02T00:00:00Z' }),
  ];
  assert.deepEqual(
    cards.sort(compareCards).map((c) => c.ref),
    ['pinned', 'limited', 'unseen', 'newer', 'idle', 'seen', 'dead'],
  );
});

const turn = (id, text = id) => ({ id, role: 'assistant', text });
const ids = (entry) => entry.turns.map((t) => t.id);

test('turns merge by id: a streaming answer is replaced, a replay doubles nothing', () => {
  let entry = applyTurns(undefined, {
    turns: [turn('1'), turn('2', 'rep')],
    cursor: 'c1',
    first: 'f1',
  });
  entry = applyTurns(entry, { turns: [turn('2', 'reply')], cursor: 'c2' });
  entry = applyTurns(entry, { turns: [turn('2', 'reply: hi'), turn('3')], cursor: 'c3' });
  entry = applyTurns(entry, { turns: [turn('2', 'reply: hi'), turn('3')], cursor: 'c3' });
  assert.deepEqual(ids(entry), ['1', '2', '3']);
  assert.equal(entry.turns[1].text, 'reply: hi');
  assert.equal(entry.cursor, 'c3');
  assert.equal(entry.first, 'f1', 'a newer page does not move where history continues');
});

test('a reset replaces, an older page goes in front and moves the start', () => {
  let entry = applyTurns(undefined, { turns: [turn('5')], cursor: 'c', first: 'f5' });
  entry = applyTurns(entry, { turns: [turn('3'), turn('4'), turn('5')], first: 'f3' }, 'older');
  assert.deepEqual(ids(entry), ['3', '4', '5']);
  assert.equal(entry.first, 'f3');
  entry = applyTurns(entry, { turns: [], first: 'f3' }, 'older');
  assert.equal(entry.first, '', 'nothing older');
  entry = applyTurns(entry, { turns: [turn('9')], cursor: 'z', reset: true });
  assert.deepEqual(ids(entry), ['9']);
});

test('older turns exist only while a page says so', () => {
  const page = { turns: [turn('5')], cursor: 'c', first: 'f5' };
  assert.equal(hasOlder(undefined), false);
  assert.equal(hasOlder(applyTurns(undefined, page)), false, 'a short conversation');
  let entry = applyTurns(undefined, { ...page, truncated_before: true });
  assert.equal(hasOlder(entry), true);
  entry = applyTurns(entry, { turns: [turn('6')], cursor: 'd' });
  assert.equal(hasOlder(entry), true, 'a newer page says nothing about older ones');
  entry = applyTurns(entry, { turns: [turn('4')], first: 'f4', truncated_before: true }, 'older');
  assert.equal(hasOlder(entry), true);
  entry = applyTurns(entry, { turns: [turn('3')], first: 'f3', truncated_before: false }, 'older');
  assert.equal(hasOlder(entry), false, 'the oldest page is here');
});

test('every display word of the server has a label and a shape', () => {
  const source = readFileSync(
    new URL('../../src/agentctl_core/model/agent.py', import.meta.url),
    'utf8',
  );
  const tuple = /STATES = \(([^)]*)\)/.exec(source)[1];
  const states = [...tuple.matchAll(/"(\w+)"/g)].map((m) => m[1]);
  assert.ok(states.length >= 8);
  for (const word of [...states, 'background']) {
    assert.ok(WORDS[word]?.label && WORDS[word]?.shape, word);
  }
  assert.equal(shapeOf({ word: 'done', unseen: false }), 'hollow');
  assert.equal(shapeOf({ word: 'done', unseen: true }), 'dot');
});

test('an answer that was overtaken by the event stream changes nothing', () => {
  const at = (state_since, last_event_at, state) => ({
    ref: 'box1/a',
    word: state,
    state,
    state_since,
    last_event_at,
  });
  const newer = at('2030-01-01T00:00:05Z', '2030-01-01T00:00:06Z', 'working');
  const fleet = applyFleet(emptyFleet(), { snapshot: true, upsert: [newer], rev: 3 });
  const late = at('2030-01-01T00:00:01Z', '2030-01-01T00:00:01Z', 'done');
  assert.equal(applyAnswer(fleet, late), fleet);
  assert.equal(applyAnswer(fleet, { ...newer, last_event_at: '2030-01-01T00:00:05Z' }), fleet);
  const seen = applyAnswer(fleet, { ...newer, unseen: false });
  assert.equal(seen.cards['box1/a'].unseen, false);
  assert.equal(seen.rev, 3);
});

test('a delta changes only the rows of groups and hosts that it names', () => {
  const groups = [
    { id: 'g1', name: 'one', counts: {} },
    { id: 'g2', name: 'two', counts: {} },
  ];
  const hosts = [{ name: 'box1', up: true }];
  let fleet = applyFleet(emptyFleet(), { snapshot: true, upsert: [], rev: 1, groups, hosts });
  fleet = applyFleet(fleet, {
    snapshot: false,
    upsert: [],
    rev: 2,
    groups_changed: [{ id: 'g2', name: 'two', counts: { working: 1 } }],
    hosts_changed: [{ name: 'box1', up: false }],
  });
  assert.deepEqual(
    fleet.groups.map((g) => g.counts),
    [{}, { working: 1 }],
  );
  assert.equal(fleet.groups[0], groups[0]);
  assert.equal(fleet.hosts[0].up, false);
});
