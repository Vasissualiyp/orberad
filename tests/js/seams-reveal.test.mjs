/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { unfoldFor } from '../../src/agentctl_core/web/static/agents/list/reveal.js';

const card = (ref, more = {}) => ({ ref, main: true, word: 'idle', group_id: 'g1', ...more });

test('what folds a row away: its section, its parents and its project', () => {
  const cards = [
    card('m'),
    card('member'),
    card('kid', { main: false, parent: 'member' }),
    card('other', { group_id: '' }),
    card('gone', { word: 'dead' }),
  ];
  const opts = {
    mode: /** @type {const} */ ('group'),
    all: true,
    groups: [{ id: 'g1', name: 'One', order: 1 }],
    projects: [{ id: 'p', name: 'P', master: 'm', members: ['member'], collapsed: true }],
    fold: { m: 'collapsed', o: {} },
  };
  assert.deepEqual(unfoldFor('kid', cards, opts), {
    section: 'g1',
    kids: ['member'],
    projects: ['p'],
  });
  assert.deepEqual(unfoldFor('m', cards, opts), { section: 'g1', kids: [], projects: [] });
  assert.equal(unfoldFor('other', cards, opts).section, '__none');
  assert.equal(unfoldFor('gone', cards, opts), null, 'ended ones are not shown here');
  assert.equal(unfoldFor('nobody', cards, opts), null);
  assert.equal(unfoldFor('other', cards, { ...opts, filterTest: () => false }), null);
});
