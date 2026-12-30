/// <reference path="./node-shim.d.ts" />
// What the built-ins offer with no feature of the server switched on, and with all of them.
import assert from 'node:assert/strict';
import test from 'node:test';

import { actionsFor } from '../../src/agentctl_core/web/static/actions/menu.js';
import { registerBuiltin } from '../../src/agentctl_core/web/static/shell/builtin.js';
import { takesTyped } from '../../src/agentctl_core/web/static/chat/compose-logic.js';
import { points } from '../../src/agentctl_core/web/static/kernel/points.js';

const ALL = Object.fromEntries(
  [
    ...['answer', 'uploads', 'outbox', 'groups', 'handoff', 'duplicate', 'delete', 'revive'],
    ...['search', 'sessions', 'model_switch', 'fit', 'hosts', 'settings'],
  ].map((name) => [name, true]),
);
registerBuiltin();

const actions = (card, features) =>
  actionsFor(card, {
    surface: 'chat',
    role: 'owner',
    features,
    via: 'click',
    points,
  }).map((action) => action.id);
const session = (features) => ({ role: 'owner', features });
const pages = (features) =>
  [...points.items('core.pages')]
    .filter((page) => page.gate?.(session(features)) !== false)
    .map((page) => page.id);

test('the pages of hosts and settings need their feature', () => {
  assert.deepEqual(
    pages({}).filter((id) => ['new', 'hosts', 'settings', 'keys'].includes(id)),
    ['new', 'keys'],
  );
  for (const id of ['new', 'hosts', 'settings', 'keys']) assert.ok(pages(ALL).includes(id), id);
});

test('what needs a feature of an ended or a live agent is offered only with it', () => {
  const dead = { ref: 'box1/a', word: 'dead', resumable: true };
  assert.deepEqual(
    actions(dead, {}).filter((id) => ['revive', 'delete'].includes(id)),
    [],
  );
  const with_ = actions(dead, ALL);
  assert.ok(with_.includes('revive') && with_.includes('delete'));
  const live = { ref: 'box1/b', word: 'idle' };
  assert.ok(!actions(live, {}).includes('attach'));
  assert.ok(actions(live, ALL).includes('attach'));
});

test('a question takes typed text only where prompts can be answered', () => {
  const card = { word: 'waiting_input', question: { parts: [{ custom: true }] } };
  assert.equal(takesTyped(card, session({ answer: false })), false);
  assert.equal(takesTyped(card, session(ALL)), true);
});

test('a server without groups is offered no change to a group or a project', () => {
  const offered = (features) =>
    [...points.items('core.group_actions')]
      .filter((a) => a.applies({ id: 'g1' }, { surface: 'graph', role: 'owner', features }))
      .map((a) => a.id);
  const none = offered({});
  for (const id of [
    'group-rename',
    'group-merge',
    'group-archive',
    'project-rename',
    'project-rm',
  ]) {
    assert.ok(!none.includes(id), id);
    assert.ok(offered(ALL).includes(id), id);
  }
});
