/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { packGroups, layoutNodes } from '../../src/agentctl_core/web/static/graph/layout.js';
import { buildModel, diffModel } from '../../src/agentctl_core/web/static/graph/model.js';

const card = (ref, group, more = {}) => ({
  ref,
  group_id: group,
  word: 'idle',
  main: true,
  sub: false,
  parent: null,
  ...more,
});
const sub = (ref, parent, more = {}) =>
  card(ref, null, { main: false, sub: true, parent, ...more });
const group = (id, more = {}) => ({
  id,
  name: id.slice(2),
  colour_hex: '#00afff',
  order: 1,
  ...more,
});
const project = (id, members, more = {}) => ({
  id,
  name: id.slice(2),
  group: 'g-a',
  members,
  collapsed: false,
  colour: null,
  master: null,
  ...more,
});

const cards = [
  card('box1/one', 'g-a'),
  card('box1/two', 'g-a'),
  card('box1/three', 'g-a', { word: 'needs_permission' }),
  card('box1/four', 'g-b'),
  sub('box1/kid', 'box1/one'),
  sub('box1/orphan', 'box1/gone', { group_id: 'g-b' }),
];
const groups = [group('g-a'), group('g-b', { order: 2 })];
const build = (more = {}) => buildModel({ cards, groups, ...more });
const linksOf = (model) => model.links.map((l) => `${l.from}>${l.to}`).sort();

test('circles for groups with members; Ungrouped only when it has some', () => {
  const model = build();
  assert.deepEqual([...model.circles.keys()], ['g-a', 'g-b']);
  assert.equal(model.circles.get('g-a').nMain, 3);
  assert.equal(model.circles.get('g-a').warn, true);
  assert.equal(model.circles.get('g-b').warn, false);
  const loose = buildModel({
    cards: [card('box1/x', null), card('box1/y', 'g-unknown')],
    groups,
    layout: { __none: { x: 1, y: 2 } },
  });
  assert.deepEqual([...loose.circles.keys()], ['__none']);
  assert.equal(loose.circles.get('__none').count, 2);
  assert.equal(loose.circles.get('__none').colour, null);
  assert.deepEqual(loose.circles.get('__none').stored, { x: 1, y: 2 });
  assert.equal(
    buildModel({ cards: [], groups, layout: { __none: { x: 1, y: 2 } } }).circles.size,
    0,
  );
});

test('an empty group shows when it has a stored place or is being made', () => {
  const model = build({
    groups: [
      ...groups,
      group('g-kept'),
      group('g-unseen'),
      group('tmp:1', { name: 'new one', pending: true, colour: 141, colour_hex: undefined }),
    ],
    layout: { 'g-kept': { x: 5, y: 6, r: 90 } },
  });
  assert.ok(!model.circles.has('g-unseen'));
  assert.equal(model.circles.get('g-kept').empty, true);
  assert.equal(model.circles.get('tmp:1').temp, true);
  assert.equal(model.circles.get('tmp:1').empty, true);
  assert.equal(model.circles.get('tmp:1').colour, '#af87ff');
  assert.equal(model.circles.get('g-a').empty, false);
});

test('subagents show only in All, beside their parent and linked to it', () => {
  assert.equal(build().nodes.size, 4);
  const model = build({ all: true });
  assert.equal(model.nodes.get('box1/kid').gid, 'g-a');
  assert.equal(model.nodes.get('box1/kid').parent, 'box1/one');
  assert.equal(model.nodes.get('box1/orphan').sub, true);
  assert.equal(model.nodes.get('box1/orphan').parent, null);
  assert.deepEqual(linksOf(model), ['box1/kid>box1/one']);
  assert.equal(model.circles.get('g-a').nSub, 1);
  assert.ok(!build({ cards: [card('box1/x', 'g-a', { dismissed: true })] }).nodes.size);
});

test('a project is a rhombus its members are linked to; others in another group stay plain', () => {
  const model = build({
    projects: [project('p-x', ['box1/one', 'box1/two', 'box1/four', 'box1/gone'])],
    layout: { 'p-x': { x: 10, y: -5 } },
  });
  const rhombus = model.projects.get('p-x');
  assert.deepEqual(rhombus.members, ['box1/one', 'box1/two']);
  assert.equal(rhombus.colour, '#00afff', 'the group colour when it has none');
  assert.deepEqual(rhombus.at, { x: 10, y: -5 });
  assert.equal(model.circles.get('g-a').nProjects, 1);
  assert.equal(model.nodes.get('box1/four').parent, null);
  assert.deepEqual(linksOf(model), ['box1/one>p-x', 'box1/two>p-x']);
  const coloured = build({ projects: [project('p-x', ['box1/one'], { colour: 196 })] });
  assert.equal(coloured.projects.get('p-x').colour, '#ff0000');
  assert.equal(build({ projects: [project('p-y', ['box1/gone'])] }).projects.size, 0);
});

test('a folded project hides its members and warns when one needs the person', () => {
  const members = ['box1/one', 'box1/three'];
  const model = build({ all: true, projects: [project('p-x', members, { collapsed: true })] });
  assert.ok(!model.nodes.has('box1/one') && !model.nodes.has('box1/three'));
  assert.ok(!model.nodes.has('box1/kid'), 'nor the subagents of a hidden member');
  assert.ok(model.nodes.has('box1/two'));
  const rhombus = model.projects.get('p-x');
  assert.deepEqual([rhombus.folded, rhombus.hidden, rhombus.warn], [true, 2, true]);
  assert.deepEqual(rhombus.members, []);
  assert.equal(model.links.length, 0);
  assert.equal(model.circles.get('g-a').count, 3, 'the group still counts them');
});

test('a live main master replaces its node with the rhombus', () => {
  const members = ['box1/one', 'box1/two'];
  const projects = [project('p-x', members, { master: 'box1/one' })];
  const model = build({ all: true, projects });
  assert.ok(!model.nodes.has('box1/one'));
  const rhombus = model.projects.get('p-x');
  assert.equal(rhombus.master, 'box1/one');
  assert.equal(rhombus.card, cards[0]);
  assert.deepEqual(rhombus.members, ['box1/two']);
  assert.deepEqual(linksOf(model), ['box1/kid>p-x', 'box1/two>p-x']);

  const folded = build({ projects: [{ ...projects[0], collapsed: true }] });
  assert.equal(folded.projects.get('p-x').hidden, 1);
  assert.equal(folded.projects.get('p-x').master, 'box1/one');

  const ended = cards.map((c) => (c.ref === 'box1/one' ? { ...c, word: 'dead' } : c));
  const plain = build({ cards: ended, projects });
  assert.equal(plain.projects.get('p-x').master, null);
  assert.ok(plain.nodes.has('box1/one'));
  const alone = build({ projects: [project('p-x', ['box1/one'], { master: 'box1/one' })] });
  assert.equal(alone.projects.get('p-x').master, 'box1/one');
});

test('a folded circle keeps its name and count and holds nothing', () => {
  const model = build({ fold: new Set(['g-a']), projects: [project('p-x', ['box1/one'])] });
  const circle = model.circles.get('g-a');
  assert.deepEqual([circle.folded, circle.count, circle.warn, circle.nMain], [true, 3, true, 0]);
  assert.equal(model.projects.size, 0);
  assert.deepEqual([...model.nodes.keys()], ['box1/four']);
});

test('the filter dims and removes nothing', () => {
  const model = build({ match: (c) => c.ref === 'box1/one' });
  assert.equal(model.nodes.size, 4);
  assert.equal(model.nodes.get('box1/one').dim, false);
  assert.equal(model.nodes.get('box1/two').dim, true);
  assert.equal(model.circles.get('g-a').dim, false);
  assert.equal(model.circles.get('g-b').dim, true);
});

test('the model can be laid out as it stands, whatever the order of the input', () => {
  const input = { all: true, projects: [project('p-x', ['box1/one', 'box1/two'])] };
  const model = build(input);
  assert.deepEqual(
    build({ ...input, cards: [...cards].reverse(), groups: [...groups].reverse() }),
    model,
  );
  const packed = packGroups([...model.circles.values()]);
  assert.equal(packed.size, 2);
  const inside = [...model.nodes.values(), ...model.projects.values()].filter(
    (n) => n.gid === 'g-a',
  );
  assert.equal(layoutNodes(packed.get('g-a'), inside).size, 5);
});

test('a change of looks only is told apart from one that moves things', () => {
  const projects = [project('p-x', ['box1/one'])];
  const model = build({ projects });
  const state = cards.map((c) => (c.ref === 'box1/two' ? { ...c, word: 'working' } : c));
  assert.deepEqual(diffModel(model, build({ projects, cards: state, match: () => false })), {
    stateOnly: true,
    changedCircles: [],
    added: [],
    removed: [],
  });

  const moved = cards.map((c) => (c.ref === 'box1/two' ? { ...c, group_id: 'g-b' } : c));
  const move = diffModel(model, build({ projects, cards: moved }));
  assert.deepEqual([move.stateOnly, move.changedCircles], [false, ['g-a', 'g-b']]);

  const gone = diffModel(model, build({ cards: cards.filter((c) => c.ref !== 'box1/four') }));
  assert.deepEqual(gone.removed.sort(), ['box1/four', 'g-b', 'p-x']);
  assert.deepEqual(gone.changedCircles, ['g-a']);

  const came = diffModel(model, build({ projects, cards: [...cards, card('box1/five', 'g-b')] }));
  assert.deepEqual([came.added, came.changedCircles], [['box1/five'], ['g-b']]);

  const placed = diffModel(model, build({ projects, layout: { 'g-a': { x: 1, y: 1 } } }));
  assert.deepEqual([placed.stateOnly, placed.changedCircles], [false, []]);

  const folded = diffModel(model, build({ projects, fold: ['g-b'] }));
  assert.deepEqual(folded.changedCircles, ['g-b']);
  assert.equal(diffModel(null, model).added.length, model.circles.size + model.nodes.size + 1);
});
