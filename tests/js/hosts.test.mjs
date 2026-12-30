/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { register } from '../../src/agentctl_core/web/static/builtins/pages.js';
import * as logic from '../../src/agentctl_core/web/static/hosts/logic.js';

const host = (name, more = {}) => ({ name, stale: false, error: null, tmux: true, ...more });

test('the states of a machine', () => {
  const state = (more) => logic.hostState(host('box1', more)).label;
  assert.equal(state({}), 'Up');
  assert.equal(state({ stale: true, error: 'gone' }), 'Down');
  assert.equal(state({ stale: true }), 'No answer yet');
  assert.equal(state({ tmux: false, stale: true, error: 'x' }), 'Not polled');
  assert.equal(state({ mode: 'off', up: false, stale: true }), 'Off in the config');
});

test('machines by board group, those without one last, by number then name', () => {
  const groups = logic.groupHosts([
    host('z'),
    host('b', { group: 'lab', number: '10' }),
    host('a', { group: 'lab', number: '9' }),
    host('c', { group: 'lab' }),
    host('d', { group: 'attic' }),
  ]);
  assert.deepEqual(
    groups.map(([name, rows]) => [name, rows.map((r) => r.name)]),
    [
      ['attic', ['d']],
      ['lab', ['a', 'b', 'c']],
      ['', ['z']],
    ],
  );
});

test('the page counts the machines that are down', () => {
  const pages = new Map();
  register({ contribute: (point, item) => point === 'core.pages' && pages.set(item.id, item) });
  const hosts = [
    host('a'),
    host('b', { stale: true, error: 'gone' }),
    host('c', { stale: true }),
    host('d', { tmux: false, stale: true, error: 'x' }),
  ];
  assert.equal(pages.get('hosts').count({ fleet: { hosts } }), 1);
});

test('how long ago a machine was heard from, and the filter for its agents', () => {
  assert.equal(logic.seenText(null), '');
  assert.equal(logic.seenText(20), 'seen just now');
  assert.equal(logic.seenText(200), 'seen 3m ago');
  assert.equal(logic.seenText(7300), 'seen 2h ago');
  assert.equal(logic.seenText(200000), 'seen 2d ago');
  assert.equal(logic.hostFilter('box1'), 'host:"box1"');
});
