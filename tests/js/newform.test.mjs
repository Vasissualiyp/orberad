/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import * as logic from '../../src/agentctl_core/web/static/agents/new/logic.js';
import { createSessions } from '../../src/agentctl_core/web/static/agents/new/sessions.js';
import { installDom } from './fakedom.mjs';

const DAY = 86400000;
const NOW = 1_900_000_000_000;

test('a path splits into the directory to list and what is typed of an entry', () => {
  assert.deepEqual(logic.splitPath('~/src/de'), { dir: '~/src/', prefix: 'de' });
  assert.deepEqual(logic.splitPath('~/src/'), { dir: '~/src/', prefix: '' });
  assert.deepEqual(logic.splitPath('~'), { dir: '~/', prefix: '' });
  assert.deepEqual(logic.splitPath('/h'), { dir: '/', prefix: 'h' });
  assert.ok(logic.isPath('~') && logic.isPath('a/b') && !logic.isPath('demo'));
});

test('Tab takes one match with its slash and several as far as they agree', () => {
  assert.deepEqual(logic.tabComplete('~/s', ['~/src']), { text: '~/src/', list: false });
  assert.deepEqual(logic.tabComplete('~/d', ['~/demo-a', '~/demo-b']), {
    text: '~/demo-',
    list: true,
  });
  assert.deepEqual(logic.tabComplete('~/x', []), { text: '~/x', list: false });
  assert.deepEqual(logic.tabComplete('~/', ['~/a', '~/b']), { text: '~/', list: true });
});

test('Alt+Backspace deletes the last segment', () => {
  assert.equal(logic.deleteSegment('~/src/demo'), '~/src/');
  assert.equal(logic.deleteSegment('~/src/demo/'), '~/src/');
  assert.equal(logic.deleteSegment('/a'), '/');
  assert.equal(logic.deleteSegment('~/'), '');
});

test('a name that the parent does not hold is a new folder', () => {
  const listing = { entries: ['demo'], exists: true };
  assert.equal(logic.isNewFolder('~/src/demo', listing), '');
  assert.equal(logic.isNewFolder('~/src/fresh', listing), 'fresh');
  assert.equal(logic.isNewFolder('~/src/', listing), '');
  assert.equal(logic.isNewFolder('~/gone/', { entries: [], exists: false }), 'gone');
  assert.equal(logic.isNewFolder('~/x', { entries: [], exists: null }), '');
  assert.equal(logic.isNewFolder('~/x', null), '');
});

test('frecency counts starts, halves them in a week and keeps the newest hundred', () => {
  let entries = [];
  const start = { host: 'box1', kind: 'fake', cwd: '/a' };
  entries = logic.record(entries, start, NOW - 14 * DAY);
  entries = logic.record(entries, start, NOW - 14 * DAY);
  entries = logic.record(entries, { ...start, cwd: '/b' }, NOW);
  assert.equal(entries.length, 2);
  assert.equal(logic.score(entries[1], NOW), 0.5);
  assert.deepEqual(logic.frequentDirs(entries, 'box1', NOW), ['/b', '/a']);
  const known = logic.withRecent(entries, [
    { path: '/a', host: 'box1', ts: new Date(NOW).toISOString() },
  ]);
  assert.deepEqual(logic.frequentDirs(known, 'box1', NOW), ['/a', '/b']);
  for (let i = 0; i < 120; i += 1) {
    entries = logic.record(entries, { ...start, cwd: `/d${i}` }, NOW + i);
  }
  assert.equal(entries.length, 100);
  const hosts = [{ name: 'box1' }, { name: 'box2' }];
  const used = [{ host: 'box2', at: NOW, n: 1 }];
  assert.deepEqual(
    logic.rankHosts(hosts, used, NOW).map((h) => h.name),
    ['box2', 'box1'],
  );
});

test('the rows of the path field', () => {
  const data = {
    frequent: ['/home/alice/src/demo', '/srv/docs'],
    projects: [
      { name: 'demo', path: '/home/alice/src/demo' },
      { name: 'x', path: '/srv/x-docs' },
    ],
    listing: { entries: ['src', 'spare', 'other'] },
  };
  const values = (text) => logic.suggest(text, data).map((r) => r.value);
  assert.deepEqual(values(''), ['/home/alice/src/demo', '/srv/docs', '/srv/x-docs']);
  assert.deepEqual(values('/home/alice/s'), [
    '/home/alice/src/demo',
    '/home/alice/src',
    '/home/alice/spare',
  ]);
  assert.equal(logic.wordScore('/srv/docs', '/srv'), 4);
  assert.equal(logic.wordScore('/srv/docs', 'doc'), 3);
  assert.equal(logic.wordScore('/srv/docs', 'sr'), 2);
  assert.equal(logic.wordScore('/srv/docs', 'oc'), 1);
  assert.deepEqual(values('doc'), ['/srv/docs', '/srv/x-docs']);
  const many = { ...data, frequent: Array.from({ length: 20 }, (_, i) => `/p${i}`) };
  assert.equal(logic.suggest('', many).length, 12);
});

test('only what was filled in is sent, and a resumed session takes no prompt', () => {
  const form = { kind: 'fake', cwd: ' /a ', host: 'box1', prompt: '', model: '', name: '' };
  assert.deepEqual(logic.startBody(form), { kind: 'fake', cwd: '/a', host: 'box1' });
  assert.deepEqual(logic.startBody({ ...form, resume: 's1', prompt: 'p', worktree: 'w' }), {
    kind: 'fake',
    cwd: '/a',
    host: 'box1',
    resume: 's1',
  });
  assert.equal(logic.byteLength('é'), 2);
});

test('the address fills the form, and an unusable host says why', () => {
  assert.deepEqual(logic.prefill('?group=g-docs&cwd=%2Fa&other=1'), {
    group: 'g-docs',
    cwd: '/a',
  });
  assert.equal(logic.hostRefusal({ stale: true }), 'not answering');
  assert.match(logic.hostRefusal({ interactive: false }), /no agents/);
  assert.equal(logic.hostRefusal(undefined), '');
});

test('sessions asked for again keep their rows, so a choice just made stays', async () => {
  installDom();
  const sessions = [{ session_id: 's1', title: 'one', host: 'box1', kind: 'claude', ts: '' }];
  const sdk = { api: { get: async () => ({ sessions }) } };
  const list = createSessions({ sdk, onPick: () => {} });
  const query = { host: 'box1', kind: 'claude' };
  await list.load(query);
  const row = list.el.children[0];
  const radio = /** @type {any} */ (row.children[0]);
  radio.checked = true;
  radio.dispatch('change');
  await list.load(query);
  assert.equal(list.el.children[0], row);
  assert.equal(list.chosen.session_id, 's1');
  assert.equal(radio.checked, true);
});
