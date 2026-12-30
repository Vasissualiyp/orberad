/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';
import { placeLabels, tuckNames } from '../../src/agentctl_core/web/static/graph/labels.js';
import { LAYERS } from '../../src/agentctl_core/web/static/graph/layers.js';
import { stats } from '../../src/agentctl_core/web/static/graph/layout.js';
import { buildModel } from '../../src/agentctl_core/web/static/graph/model.js';
import { createPlacer } from '../../src/agentctl_core/web/static/graph/place.js';
import { installDom } from './fakedom.mjs';

const card = (ref, more) => ({ ref, sid: ref, kind: 'fake', word: 'idle', host: 'box1', ...more });
const groups = [
  { id: 'g1', name: 'one', order: 1 },
  { id: 'g2', name: 'two', order: 2 },
];
const model = (cards) => buildModel({ cards, groups });
const fleet = () => [
  card('a', { group_id: 'g1' }),
  card('b', { group_id: 'g1' }),
  card('c', { group_id: 'g2' }),
];

test('a change of looks costs no layout, a move lays out only the circles it touches', () => {
  const placer = createPlacer();
  placer.place(model(fleet()), {});
  const before = { places: placer.places(), a: { ...placer.offset('a') } };
  const count = { ...stats };
  const working = fleet();
  working[0].word = 'working';
  assert.equal(placer.place(model(working), {}).stateOnly, true);
  assert.deepEqual(stats, count);
  assert.deepEqual(placer.offset('a'), before.a);

  const moved = fleet();
  moved[1].group_id = 'g2';
  const c = { ...placer.offset('c') };
  placer.place(model(moved), {});
  assert.equal(placer.offset('b').gid, 'g2');
  assert.equal(stats.layouts - count.layouts, 2);
  // shown circles stay where they were, and what did not change barely moves
  for (const [gid, place] of placer.places()) {
    assert.equal(place.x, before.places.get(gid).x, gid);
  }
  assert.ok(Math.hypot(placer.offset('c').dx - c.dx, placer.offset('c').dy - c.dy) < 20);
});

test('a stored place that is given up sends every circle back to the automatic layout', () => {
  const layout = { g1: { x: 900, y: 0 } };
  const stored = () => buildModel({ cards: fleet(), groups, layout });
  const placer = createPlacer();
  placer.place(stored(), layout);
  assert.equal(placer.places().get('g1').x, 900);
  const fresh = createPlacer();
  fresh.place(model(fleet()), {});
  assert.equal(placer.place(model(fleet()), {}).reset, true);
  assert.deepEqual(placer.places(), fresh.places());
});

test('a node left somewhere by hand keeps that offset', () => {
  const placer = createPlacer();
  const first = model(fleet());
  placer.place(first, {});
  /** @type {any} */ (first.nodes.get('a')).at = { x: 10, y: -12 };
  placer.place(first, {}, ['g1']);
  const later = fleet();
  later.push(card('d', { group_id: 'g1' }));
  placer.place(model(later), {});
  assert.deepEqual(placer.offset('a'), { gid: 'g1', dx: 10, dy: -12 });
});

test('elements are kept by id; a new state changes their classes and nothing else', () => {
  installDom();
  const g = /** @type {any} */ (globalThis.document.createElement('g'));
  const view = { host: () => null, selected: () => 'b', ghost: () => null };
  const sdk = { state: { get: () => ({ ui: { picked: [] } }) } };
  const placer = createPlacer();
  const draw = (cards) => {
    const next = model(cards);
    placer.place(next, {});
    for (const node of next.nodes.values()) Object.assign(node, { x: 1, y: 2, rad: 14 });
    LAYERS.nodes.frame(
      /** @type {any} */ ({ g, model: next, view, sdk, reduced: true, camera: { k: 1 } }),
    );
  };
  draw(fleet());
  const made = [...g.children];
  assert.deepEqual(
    made.map((el) => el.getAttribute('data-ref')),
    ['a', 'b', 'c'],
  );
  const cards = fleet();
  Object.assign(cards[0], { word: 'done', unseen: false });
  draw(cards);
  assert.equal(g.moves, 3); // nothing was added or reordered
  made.forEach((el, at) => assert.equal(g.children[at], el));
  assert.match(made[0].getAttribute('class'), /nd w-done seen/);
  assert.match(made[1].getAttribute('class'), /sel/);
  assert.equal(made[1].getAttribute('tabindex'), '0');
  assert.equal(made[0].getAttribute('aria-label'), 'a, Done, in group one');
  draw(cards.slice(1));
  assert.equal(g.children.length, 2);
});

test('a circle name goes above, else below, else waits for the pointer', () => {
  const circle = (id, x, y, r) => ({ id, x, y, r, text: id });
  const alone = placeLabels([circle('solo', 0, 0, 100)], 1).get('solo');
  assert.ok(alone.y < -100 && !alone.tucked);
  const under = [circle('low', 0, 0, 60), circle('high', 0, -130, 60)];
  assert.ok(placeLabels(under, 1).get('low').y > 60);
  const between = [circle('mid', 0, 0, 60), circle('n', 0, -130, 60), circle('s', 0, 130, 60)];
  assert.equal(placeLabels(between, 1).get('mid').tucked, true);
  // the same size on the screen at any zoom
  for (const k of [0.2, 1, 3]) assert.equal(placeLabels(under, k).get('low').size * k, 13);
});

test('a name that would lie on an earlier one, or on a node, is put away', () => {
  const at = (id, x, more = {}) => ({ id, x, y: 0, rad: 14, text: 'a rather long name', ...more });
  const row = [at('first', 0), at('second', 40), at('far', 400)];
  assert.deepEqual([...tuckNames(row, 1)], ['second']);
  // zoomed in, names keep their size on the screen while nodes grow apart: both fit
  assert.deepEqual([...tuckNames(row, 4)], []);
  // a node just under another one takes the room its name would have
  assert.deepEqual([...tuckNames([at('top', 0), at('below', 0, { y: 34 })], 1)], ['top']);
  // a project's two lines count
  const below = at('n', 0, { y: 52 });
  assert.deepEqual([...tuckNames([at('pj', 0), below], 1)], []);
  assert.deepEqual([...tuckNames([at('pj', 0, { lines: 2 }), below], 1)], ['pj']);
});

test("a name that would lie on a circle's name is put away", () => {
  const nodes = [{ id: 'a', x: 0, y: 0, rad: 14, text: 'first' }];
  assert.deepEqual([...tuckNames(nodes, 1)], []);
  const circle = { id: 'g', x: 0, y: 62, r: 30, text: 'group' };
  const box = placeLabels([circle], 1).get('g').box;
  assert.deepEqual([...tuckNames(nodes, 1, { groups: [box] })], ['a']);
});

test("a name that would cover even the rim of another agent's circle is put away", () => {
  const node = (id, y) => ({ id, x: 0, y, rad: 14, text: id });
  // the first name's line ends 2 px inside the second circle
  assert.deepEqual([...tuckNames([node('above', 0), node('under', 44)], 1)], ['above']);
});

test('a first size that was not the real one does not keep a fresh fleet from its column', () => {
  const placer = createPlacer();
  // the svg before its stylesheet: 300 by 150
  placer.place(model(fleet()), {}, [], 0.5);
  assert.equal(placer.place(model(fleet()), {}, [], 2).reset, true);
  const xs = [...placer.places().values()].map((place) => place.x);
  assert.deepEqual(
    xs,
    xs.map(() => 0),
  );
});
