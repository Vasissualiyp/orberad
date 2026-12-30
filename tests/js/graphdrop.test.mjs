// What a drop in the graph means: the pure table behind it.

import assert from 'node:assert/strict';
import test from 'node:test';

import { dropOutcome } from '../../src/agentctl_core/web/static/graph/drags.js';

const group = (id) => ({ kind: 'group', id });
const node = (id, gid, pid = null) => ({ kind: 'agent', id, gid, pid });
const project = (id, gid) => ({ kind: 'project', id, gid });
const one = { ids: ['a'], gid: 'g-1' };
const member = { ids: ['a'], gid: 'g-1', pid: 'p-1' };
const two = { ids: ['a', 'b'], gid: 'g-1' };

/** kind, source, target, sameCircle, the expected op and its arguments */
const TABLE = /** @type {any[]} */ ([
  ['agent', one, group('g-1'), true, 'keep', { ids: ['a'] }],
  ['agent', one, group('g-2'), false, 'set', { ids: ['a'], group: 'g-2' }],
  ['agents', two, group('g-2'), false, 'set', { ids: ['a', 'b'], group: 'g-2' }],
  ['agent', one, group('__none'), false, 'auto', { ids: ['a'] }],
  ['agent', one, null, false, 'new-group', { ids: ['a'] }],
  [
    'agent',
    one,
    node('b', 'g-1'),
    false,
    'new-project',
    { members: ['b', 'a'], group: 'g-1', move: [] },
  ],
  [
    'agent',
    one,
    node('b', 'g-2'),
    false,
    'new-project',
    { members: ['b', 'a'], group: 'g-2', move: ['a'] },
  ],
  [
    'agent',
    one,
    node('b', 'g-2', 'p-2'),
    false,
    'project-add',
    { project: 'p-2', members: ['a'], group: 'g-2' },
  ],
  [
    'agent',
    one,
    project('p-2', 'g-2'),
    false,
    'project-add',
    { project: 'p-2', members: ['a'], group: 'g-2' },
  ],
  ['agents', two, node('c', 'g-2'), false, 'set', { ids: ['a', 'b'], group: 'g-2' }],
  ['agents', two, node('c', 'g-1'), false, 'keep', { ids: ['a', 'b'] }],
  [
    'agent',
    { ...member, outside: true },
    group('g-1'),
    true,
    'project-remove',
    { project: 'p-1', members: ['a'] },
  ],
  ['agent', { ...member, outside: false }, group('g-1'), true, 'keep', { ids: ['a'] }],
  ['group', { gid: 'g-1' }, null, false, 'layout', {}],
  ['group', { gid: 'g-1' }, group('g-2'), false, 'merge', { from_group: 'g-1', into: 'g-2' }],
  ['group', { gid: 'g-1' }, group('__none'), false, 'layout', {}],
  ['group', { gid: '__none' }, group('g-2'), false, 'layout', {}],
  [
    'project',
    { gid: 'g-1', pid: 'p-1' },
    group('g-1'),
    false,
    'project-layout',
    { project: 'p-1' },
  ],
  [
    'project',
    { gid: 'g-1', pid: 'p-1' },
    group('g-2'),
    false,
    'project-move',
    { project: 'p-1', group: 'g-2' },
  ],
  ['project', { gid: 'g-1', pid: 'p-1' }, null, false, 'project-new-group', { project: 'p-1' }],
]);

test('every row of the drop table', () => {
  for (const [kind, source, target, sameCircle, op, args] of TABLE) {
    const got = dropOutcome({ kind, source, target, sameCircle });
    assert.deepEqual(got, { op, args }, `${kind} on ${target?.id ?? 'nothing'}`);
  }
});

test('a member let go on its own project changes nothing', () => {
  for (const target of /** @type {any[]} */ ([project('p-1', 'g-1'), node('b', 'g-1', 'p-1')])) {
    assert.equal(dropOutcome({ kind: 'agent', source: member, target }), null);
  }
});
