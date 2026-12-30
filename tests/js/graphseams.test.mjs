// The seams of the graph's layers, without a page: hits with a purpose, a layer's own things,
// shapes, room, claims, the drag, anchors and the key grab.

import assert from 'node:assert/strict';
import test from 'node:test';

import { anchorOf, createLayerApi } from '../../src/agentctl_core/web/static/graph/layerapi.js';
import { LAYERS } from '../../src/agentctl_core/web/static/graph/layers.js';
import { fitView } from '../../src/agentctl_core/web/static/graph/layout.js';
import { buildModel } from '../../src/agentctl_core/web/static/graph/model.js';
import {
  endGrab,
  grabbedBy,
  grabKeys,
  offerKey,
} from '../../src/agentctl_core/web/static/kernel/keygrab.js';

const card = (ref, more) => ({ ref, sid: ref, kind: 'fake', word: 'idle', host: 'box1', ...more });
const groups = [
  { id: 'g1', name: 'one', order: 1 },
  { id: 'g2', name: 'two', order: 2 },
];
const placed = () =>
  new Map([
    ['g1', { id: 'g1', x: 0, y: 0, r: 100 }],
    ['g2', { id: 'g2', x: 300, y: 0, r: 100 }],
  ]);

function quiet(run) {
  const { warn } = console;
  const said = [];
  console.warn = (...args) => said.push(args.join(' '));
  try {
    run();
  } finally {
    console.warn = warn;
  }
  return said;
}

/** A graph of two groups and these layers, the base's circles below them. */
function graph(...items) {
  const model = buildModel({ cards: [card('a', { group_id: 'g1' })], groups });
  for (const [gid, place] of placed()) {
    const circle = model.circles.get(gid) ?? { id: gid };
    model.circles.set(gid, /** @type {any} */ (Object.assign(circle, place)));
  }
  const attrs = new Map();
  const seen = { painted: 0, camera: { x: 0, y: 0, k: 1 }, ghost: null, fits: 0 };
  const layers = [{ id: 'circles', ...LAYERS.circles }, ...items].map((item) => ({
    item,
    ctx: { model, camera: seen.camera },
  }));
  const api = createLayerApi(/** @type {any} */ (layers), {
    el: {},
    svg: {
      setAttribute: (name, value) => attrs.set(name, value),
      removeAttribute: (name) => attrs.delete(name),
    },
    model: () => model,
    camera: () => seen.camera,
    measure: () => ({ w: 800, h: 600 }),
    setCamera: (next) => (seen.camera = next),
    fitAll: () => (seen.fits += 1),
    places: placed,
    ghost: () => seen.ghost,
    paint: () => (seen.painted += 1),
    asked: () => {},
    taken: () => [{ right: 0 }, { left: 40 }],
  });
  const context = (layer) => layer.ctx;
  const members = layers.map((layer) => api.members(layer, context));
  return { api, seen, attrs, model, layers, members, view: api.forView(context) };
}

const on = (test, answer) => ({ hit: (_ctx, x, y) => (test(x, y) ? answer : null) });

test('a point is asked from the top; rubbish and a throwing layer are passed over', () => {
  let asked = 0;
  const bad = {
    id: 'bad',
    hit: () => {
      asked += 1;
      throw new Error('no');
    },
  };
  const rubbish = [
    { id: 'n', hit: () => 7 },
    { id: 'p', hit: () => Promise.reject(new Error('late')) },
    { id: 'u', hit: () => ({ kind: 'group', id: 'nowhere' }) },
  ];
  const { view } = graph(...rubbish, bad);
  const said = quiet(() => {
    assert.equal(view.hit(0, 0, { purpose: 'drop' }).id, 'g1');
    assert.equal(view.hit(300, 0, { purpose: 'drop' }).id, 'g2');
  });
  assert.equal(asked, 2);
  assert.equal(said.filter((line) => line.includes('bad failed in hit')).length, 1);
});

test('the circles answer a press on their ring, a drop and a menu on their disc', () => {
  const { view } = graph();
  assert.equal(view.hit(0, 0, { purpose: 'press' }), null);
  assert.equal(view.hit(105, 0, { purpose: 'press' }).id, 'g1');
  assert.equal(view.hit(0, 0, { purpose: 'menu' }).id, 'g1');
  assert.equal(view.hit(105, 0, { purpose: 'menu' }).id, 'g1');
  assert.equal(view.hit(105, 0, { purpose: 'drop' }), null);
  assert.equal(view.hit(0, 0, { purpose: 'drop', exclude: 'g1' }), null);
});

test('a layer can take a point for another group, or say that nothing is there', () => {
  const cells = {
    id: 'cells',
    hit: (_ctx, x, _y, { purpose }) => {
      if (purpose !== 'drop') return null;
      return x < 150 ? { kind: 'group', id: 'g2' } : { kind: 'empty' };
    },
  };
  const { view } = graph(cells);
  assert.equal(view.hit(0, 0, { purpose: 'drop' }).id, 'g2');
  assert.equal(view.hit(300, 0, { purpose: 'drop' }).kind, 'empty');
});

test("an asker passes over what it cannot use; a layer's own answer comes with its layer", () => {
  const own = { kind: 'pill', id: 'p1', extra: 2 };
  const pill = {
    id: 'pill',
    ...on((x) => x === 0, own),
    tap: (ctx, found, event) => (ctx.tapped = [found, event]),
  };
  const { view, layers } = graph(pill);
  const got = view.hit(0, 0, { purpose: 'press' }, (found, item) => Boolean(item.tap));
  assert.equal(got.found, own);
  view.call(got.layer, 'tap', got.found, 'e');
  assert.deepEqual(layers[1].ctx.tapped, [own, 'e']);
  assert.equal(view.hit(0, 0, { purpose: 'drop' }, (found) => found.kind === 'group').id, 'g1');
});

test('the highest layer that has a shape for a group gives its box, and fits use it', () => {
  const box = { x: 0, y: 0, w: 400, h: 100 };
  const low = { id: 'low', shape: () => ({ x: 9, y: 9, w: 9, h: 9 }) };
  const high = { id: 'high', shape: (_ctx, gid) => (gid === 'g1' ? box : { w: 'x' }) };
  const { api, members, seen } = graph(low, high);
  assert.deepEqual(members[0].groupBox('g1'), box);
  assert.deepEqual(members[0].groupBox('g2'), { x: 9, y: 9, w: 9, h: 9 });
  assert.equal(members[0].groupBox('nowhere'), null);
  const boxes = api.boxes((layer) => layer.ctx);
  assert.deepEqual(boxes[0], box);
  members[0].fit(['g1', 'nowhere']);
  const leave = { left: 40, right: 0, top: 0, bottom: 0 };
  assert.deepEqual(seen.camera, fitView([box], 800, 600, { leave }));
  members[0].fit();
  assert.equal(seen.fits, 1);
});

test('a circle alone is its own box', () => {
  const { members } = graph();
  assert.deepEqual(members[0].groupBox('g2'), { x: 300, y: 0, w: 200, h: 200 });
});

test('per side the largest inset counts, and one goes with null', () => {
  const { api, members } = graph({ id: 'other' });
  members[0].inset('a', { right: 100, top: 5 });
  members[1].inset('a', { right: 60, top: 'x', bottom: -3, left: 10 });
  assert.deepEqual(api.leave(), { left: 40, right: 100, top: 5, bottom: 0 });
  members[0].inset('a', null);
  assert.deepEqual(api.leave(), { left: 40, right: 60, top: 0, bottom: 0 });
});

test('the camera a layer asks for keeps the limits of the zoom', () => {
  const { members, seen } = graph();
  members[0].setCamera({ x: 1, y: 2, k: 100 });
  assert.deepEqual(seen.camera, { x: 1, y: 2, k: 4 });
  members[0].setCamera({ x: NaN, y: 2, k: 1 });
  members[0].setCamera(null);
  assert.equal(seen.camera.k, 4);
});

test('a claim on the groups holds until every claimer has let go; two are warned of', () => {
  const { api, members, attrs } = graph({ id: 'one' }, { id: 'two' });
  const said = quiet(() => {
    members[1].claimGroups(true);
    members[1].claimGroups(true);
    members[2].claimGroups(true);
  });
  assert.equal(said.length, 1);
  assert.match(said[0], /one and by two/);
  assert.equal(attrs.get('data-groups'), 'claimed');
  members[2].claimGroups(false);
  assert.equal(api.claimed(), true);
  members[1].claimGroups(false);
  assert.equal(api.claimed(), false);
  assert.equal(attrs.has('data-groups'), false);
});

test('each frame gets a copy of the drag that cannot be changed', () => {
  const { api, seen } = graph();
  assert.equal(api.drag(), null);
  const at = { x: 1, y: 2 };
  const target = { kind: 'group', id: 'g2', gid: 'g2' };
  api.setDrag({ kind: 'agent', ids: ['a'], gid: 'g1', at, target, op: 'set' });
  seen.ghost = { x: 5, y: 6, r: 7 };
  const one = api.drag();
  assert.deepEqual(one, {
    kind: 'agent',
    ids: ['a'],
    gid: 'g1',
    at,
    target: { kind: 'group', id: 'g2' },
    op: 'set',
    ghost: { x: 5, y: 6, r: 7 },
  });
  assert.throws(() => Object.assign(one, { op: 'merge' }), TypeError);
  assert.throws(() => Object.assign(one.ids, ['b']), TypeError);
  assert.notEqual(api.drag(), one);
  api.setDrag(null);
  assert.equal(api.drag(), null);
});

test('at its end a layer lets go of claims, room and keys, hears of it once, and is mute', () => {
  const gone = [];
  const layer = {
    id: 'mine',
    mount: () => {
      throw new Error('no');
    },
    destroy: () => gone.push(1),
  };
  const { api, members, attrs, seen, layers } = graph(layer);
  const context = (one) => one.ctx;
  quiet(() => api.mount(context));
  const keys = [];
  members[1].claimGroups(true);
  members[1].inset('a', { top: 9 });
  members[1].grabKeys((event) => void keys.push(event));
  api.destroy(context);
  api.destroy(context);
  assert.deepEqual(gone, [1]);
  assert.deepEqual(keys, [null]);
  assert.equal(grabbedBy(), null);
  assert.equal(attrs.size, 0);
  assert.equal(api.leave().top, 0);
  const before = seen.painted;
  members[1].paint();
  members[1].claimGroups(true);
  assert.equal(seen.painted, before);
  assert.equal(layers.length, 2);
});

test('an agent is found at its node, its rhombus or the folded thing that holds it', () => {
  const cards = [
    card('m', { group_id: 'g1' }),
    card('a', { group_id: 'g1' }),
    card('s', { group_id: 'g1', sub: true, parent: 'a' }),
    card('b', { group_id: 'g2' }),
  ];
  const projects = [
    { id: 'p', name: 'p', group: 'g1', members: ['m', 'a'], master: 'm', collapsed: true },
  ];
  const model = buildModel({ cards, groups, projects, all: true, fold: ['g2'] });
  assert.equal(anchorOf(model, 'b'), null); // nothing is placed yet
  let n = 0;
  for (const thing of [...model.circles.values(), ...model.projects.values()]) {
    Object.assign(thing, { x: (n += 1), y: 0, r: 50, rad: 22 });
  }
  const rhombus = {
    id: 'p',
    kind: 'project',
    x: /** @type {any} */ (model.projects.get('p')).x,
    y: 0,
    rad: 22,
  };
  assert.deepEqual(anchorOf(model, 'm'), rhombus);
  assert.deepEqual(anchorOf(model, 'a'), rhombus);
  assert.deepEqual(anchorOf(model, 's'), rhombus);
  assert.equal(anchorOf(model, 'b').kind, 'group');
  assert.equal(anchorOf(model, 'b').rad, 50);
  assert.equal(anchorOf(model, 'unknown'), null);
});

test('one grab holds the keys; a second tells the first once', () => {
  const first = [];
  const off = grabKeys(/** @type {any} */ ('a'), (event) => void first.push(event));
  assert.equal(offerKey(/** @type {any} */ ('k')), false); // taken only when true is returned
  const second = grabKeys(/** @type {any} */ ('b'), (event) => event !== null);
  assert.deepEqual(first, ['k', null]);
  assert.equal(offerKey(/** @type {any} */ ('k')), true);
  off(); // no longer held by it: nothing happens
  assert.equal(grabbedBy(), 'b');
  second();
  assert.equal(grabbedBy(), null);
  endGrab();
  assert.equal(offerKey(/** @type {any} */ ('k')), false);
});

test('what a double tap armed is told, and asks for a frame', () => {
  const { api, seen, view } = graph();
  assert.equal(api.armed(), null);
  view.setArmed({ kind: 'group', id: 'g1' });
  assert.deepEqual(api.armed(), { kind: 'group', id: 'g1' });
  assert.ok(Object.isFrozen(api.armed()));
  assert.equal(seen.painted, 1);
  view.setArmed(null);
  assert.equal(api.armed(), null);
});

test('only the layer that claims the groups adds its picture of a dragged one', () => {
  const el = { cloneNode: () => el };
  const cells = { id: 'cells', picture: (_ctx, gid) => (gid === 'g1' ? [el, null, 'x'] : 'no') };
  const { members, view } = graph(cells);
  assert.deepEqual(view.picture('g1'), []);
  members[1].claimGroups(true);
  assert.deepEqual(view.picture('g1'), [el]);
  assert.deepEqual(view.picture('g2'), []);
  const throws = graph({
    id: 'bad-picture',
    picture() {
      throw new Error('x');
    },
  });
  throws.members[1].claimGroups(true);
  assert.equal(quiet(() => assert.deepEqual(throws.view.picture('g1'), [])).length, 1);
});

test('the room that overlays and insets leave', () => {
  const { members } = graph({ id: 'one' });
  assert.deepEqual(members[1].free(), { left: 40, top: 0, right: 800, bottom: 600 });
  members[1].inset('list', { right: 100, bottom: 50 });
  assert.deepEqual(members[1].free(), { left: 40, top: 0, right: 700, bottom: 550 });
});
