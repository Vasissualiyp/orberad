/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

const root = '../../src/agentctl_core/web/static';
const { presets } = await import(`${root}/actions/ask.js`);
const { nameTaken, reorderIds } = await import(`${root}/actions/group-sheets.js`);
const { PALETTE, freeColour } = await import(`${root}/actions/groups.js`);
const { ruleOf } = await import(`${root}/agents/groups/rules.js`);
const { buildRows } = await import(`${root}/agents/list/model.js`);

test('a dragged group goes before or after its target', () => {
  const ids = ['a', 'b', 'c'];
  assert.deepEqual(reorderIds(ids, 'c', 'a'), ['c', 'a', 'b']);
  assert.deepEqual(reorderIds(ids, 'a', 'b', true), ['b', 'a', 'c']);
  assert.deepEqual(reorderIds(ids, 'a', '__none'), ['b', 'c', 'a']);
  assert.equal(reorderIds(ids, 'b', 'b'), ids);
});

test('a name is taken whatever its case and spaces, except by itself', () => {
  const groups = [{ id: 'g-a', name: 'Two words' }];
  assert.equal(nameTaken(groups, ' two   WORDS ')?.id, 'g-a');
  assert.equal(nameTaken(groups, 'two words', 'g-a'), undefined);
  assert.equal(nameTaken(groups, 'other'), undefined);
});

test('a new group gets a colour that no group has', () => {
  assert.equal(freeColour([{ id: 'g', colour: PALETTE[0] }]), PALETTE[1]);
});

test('a rule needs a value, a directory rule a path', () => {
  assert.ok(ruleOf('project', '  ').error);
  assert.ok(ruleOf('cwd_prefix', 'src/x').error);
  assert.deepEqual(ruleOf('cwd_prefix', ' ~/x ', ' ').rule, {
    type: 'cwd_prefix',
    value: '~/x',
    host: '*',
  });
  assert.equal(ruleOf('git_common', '/r', 'box2').rule?.host, 'box2');
});

test('presets that are only digits are left out', () => {
  assert.deepEqual(presets(['1', ' 22 ', '', 'go on']), ['go on']);
  assert.equal(presets(null).length, 3);
});

const card = (ref, group_id, word = 'idle') => ({ ref, group_id, word, main: true });
const groups = [
  { id: 'g-a', name: 'a', order: 1 },
  { id: 'g-b', name: 'b', order: 2 },
];
const project = (collapsed) => ({
  id: 'p-x',
  name: 'x',
  master: 'm',
  members: ['m', 'n'],
  collapsed,
});
const cards = [card('m', 'g-a'), card('o', 'g-b'), card('n', 'g-b', 'working')];
const rows = (collapsed, more = {}) =>
  buildRows(cards, {
    mode: 'group',
    fold: { m: 'expanded', o: {} },
    groups,
    projects: [project(collapsed)],
    ...more,
  });
const shape = (list) =>
  list.map((row) =>
    row.type === 'section' ? `${row.name}:${row.total}` : `${row.ref}${row.depth}`,
  );

test('members of a project nest under its master, in its section', () => {
  assert.deepEqual(shape(rows(false)), ['a:2', 'm0', 'n1', 'b:1', 'o0']);
  assert.equal(rows(false)[1].project?.count, 1);
});

test('a folded project shows its master only, unless a filter is set', () => {
  assert.deepEqual(shape(rows(true)), ['a:2', 'm0', 'b:1', 'o0']);
  assert.deepEqual(shape(rows(true, { filterTest: () => true })), ['a:2', 'm0', 'n1', 'b:1', 'o0']);
});

test('a master stays in view while a member of its project is at work', () => {
  assert.deepEqual(shape(rows(false, { fold: { m: 'active', o: {} } })).slice(0, 3), [
    'a:2',
    'm0',
    'n1',
  ]);
});

test('by rank nothing nests', () => {
  assert.deepEqual(shape(rows(false, { mode: 'rank' })), ['m0', 'o0', 'n0']);
});
