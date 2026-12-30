/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  cardList,
  cardOf,
  inboxCount,
  isActive,
  needsYouCount,
} from '../../src/agentctl_core/web/static/kernel/cards.js';

const card = (ref, more = {}) => ({ ref, word: 'idle', main: true, ...more });

function stateOf(cards, pending = {}) {
  return {
    ui: { all: false },
    pending,
    fleet: {
      order: cards.map((c) => c.ref),
      cards: Object.fromEntries(cards.map((c) => [c.ref, c])),
    },
  };
}

const refs = (cards) => cards.map((c) => c.ref);

test('a pending patch is laid over its card, and stays one object', () => {
  const state = stateOf([card('a', { pinned: false })], { a: { patch: { pinned: true } } });
  assert.equal(cardOf(state, 'a').pinned, true);
  assert.equal(cardOf(state, 'a'), cardOf(state, 'a'));
  assert.equal(state.fleet.cards.a.pinned, false, 'the fleet keeps what the server said');
  assert.equal(cardOf(state, 'nothing'), null);
});

test('subagents, ended and dismissed agents are listed only when asked for', () => {
  const state = stateOf(
    [
      card('a'),
      card('sub', { main: false, sub: true }),
      card('dead', { word: 'dead' }),
      card('gone', { dismissed: true }),
      card('going'),
    ],
    { going: { patch: { dismissed: true } } },
  );
  assert.deepEqual(refs(cardList(state)), ['a']);
  assert.deepEqual(refs(cardList(state, { all: true })), ['a', 'sub']);
  assert.deepEqual(refs(cardList(state, { ended: true })), ['a', 'dead']);
  assert.deepEqual(refs(cardList(state, { dismissed: true })), ['a', 'gone', 'going']);
});

test('the counts of what needs the person and of the inbox', () => {
  const state = stateOf([
    card('p', { word: 'needs_permission' }),
    card('q', { word: 'waiting_input' }),
    card('e', { word: 'error', dismissed: true }),
    card('l', { word: 'limited' }),
    card('new', { word: 'done', unseen: true }),
    card('seen', { word: 'done' }),
    card('s', { word: 'needs_permission', sub: true, main: false }),
  ]);
  assert.equal(needsYouCount(state), 2);
  assert.equal(inboxCount(state), 4);
  assert.ok(isActive(card('a', { word: 'done', unseen: true })));
  assert.ok(!isActive(card('a', { word: 'done' })));
});
