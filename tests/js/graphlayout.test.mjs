/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import * as L from '../../src/agentctl_core/web/static/graph/layout.js';

/** A small seeded generator, so that a failing case can be run again. */
function random(seed) {
  let a = seed + 1;
  return () => {
    a = (a * 48271) % 2147483647;
    return a / 2147483647;
  };
}
const int = (rand, max) => Math.floor(rand() * (max + 1));
const shuffled = (list, rand) =>
  list
    .map((item) => [rand(), item])
    .sort((a, b) => a[0] - b[0])
    .map(([, item]) => item);

function fleet(seed) {
  const rand = random(seed);
  const groups = Array.from({ length: 1 + int(rand, 39) }, (_, order) => ({
    id: `g-${order}`,
    order,
    nMain: int(rand, order % 7 ? 6 : 40),
    nSub: int(rand, 4),
    nProjects: int(rand, 2),
  }));
  const stored = /** @type {Record<string, any>} */ ({});
  for (const g of groups) {
    if (rand() < 0.3) stored[g.id] = { x: rand() * 1600 - 800, y: rand() * 1200 - 600 };
  }
  return { rand, groups, stored };
}

/** How far into each other the worst pair of circles reaches, past `gap(a, b)`. */
function worst(circles, gap) {
  const all = [...circles.values()];
  let found = -Infinity;
  for (let i = 0; i < all.length; i += 1) {
    for (let j = i + 1; j < all.length; j += 1) {
      const [a, b] = [all[i], all[j]];
      const d = Math.hypot(a.x - b.x, a.y - b.y);
      found = Math.max(found, a.r + b.r + gap(a, b) - d);
    }
  }
  return found;
}
const needed = (a, b) => (a.fixed && b.fixed ? 0 : L.GAP);

test('circles never overlap, and the order of the input changes nothing', () => {
  for (let seed = 0; seed < 200; seed += 1) {
    const { rand, groups, stored } = fleet(seed);
    const packed = L.packGroups(groups, stored);
    assert.ok(worst(packed, needed) < 1e-6, `seed ${seed}: ${worst(packed, needed)}`);
    const again = L.packGroups(shuffled(groups, rand), stored);
    for (const [id, circle] of packed) assert.deepEqual(again.get(id), circle, `seed ${seed}`);
  }
});

test('a stored circle stays exactly where it was left unless it truly overlaps', () => {
  const groups = ['a', 'b', 'c'].map((id, order) => ({ id, order, nMain: 1, nSub: 0 }));
  const stored = { a: { x: 3.25, y: -7.5 }, b: { x: 120.5, y: -7.5 } };
  const packed = L.packGroups(groups, stored);
  for (const id of ['a', 'b']) {
    assert.equal(packed.get(id).x, stored[id].x, 'five pixels between them is no overlap');
    assert.equal(packed.get(id).y, stored[id].y);
  }
  const close = L.packGroups(groups, { a: { x: 0, y: 0 }, b: { x: 40, y: 0 } });
  assert.ok(worst(close, needed) < 1e-6);
});

test('pinned circles give way only when they overlap each other', () => {
  const circles = new Map([
    ['a', { x: 0, y: 0, r: 100 }],
    ['b', { x: 110, y: 0, r: 100 }],
    ['c', { x: -500, y: 0, r: 60 }],
  ]);
  L.resolveOverlaps(circles, { pinned: ['a', 'b', 'c'] });
  assert.ok(worst(circles, () => 0) < 1e-6);
  assert.equal(circles.get('c').x, -500);
  const one = new Map([
    ['a', { x: 0, y: 0, r: 100 }],
    ['b', { x: 0, y: 0, r: 100 }],
  ]);
  L.resolveOverlaps(one, { pinned: 'a' });
  assert.deepEqual([one.get('a').x, one.get('a').y], [0, 0]);
  assert.ok(worst(one, () => L.GAP) < 1e-6);
});

test('a radius fits its members, a stored one only grows it, folded and empty stay small', () => {
  assert.equal(L.circleRadius(0, 0, 0), L.RMIN);
  assert.equal(L.circleRadius(2000, 0, 0), L.RMAX);
  assert.ok(L.circleRadius(20, 0, 0) > L.circleRadius(10, 0, 0));
  assert.ok(L.circleRadius(10, 0, 2) > L.circleRadius(10, 0, 0));
  assert.equal(L.circleRadius(1, 0, 0, 300), 300);
  assert.equal(L.circleRadius(30, 0, 0, 57), L.circleRadius(30, 0, 0));
  const stored = { a: { x: 0, y: 0, r: 300 }, b: { x: 900, y: 0, r: 300 } };
  const packed = L.packGroups(
    [
      { id: 'a', nMain: 9, nSub: 0, folded: true },
      { id: 'b', nMain: 0, nSub: 0, empty: true },
    ],
    stored,
  );
  assert.deepEqual([packed.get('a').r, packed.get('b').r], [L.RMIN, L.RMIN]);
});

test('a new circle goes where it was asked for, or to the nearest free spot', () => {
  const circles = [{ x: 0, y: 0, r: 100 }];
  assert.deepEqual(L.placeNewCircle({ x: 400, y: 0 }, circles, 56), { x: 400, y: 0 });
  const near = L.placeNewCircle({ x: 20, y: 0 }, circles, 56);
  assert.ok(Math.hypot(near.x, near.y) >= 100 + 56 + L.GAP);
  assert.ok(near.x > 0 && Math.abs(near.y) < 1, 'on the side that was asked for');
});

/**
 * Nodes of one circle: mains, subagents under some of them, and rhombi.
 * @returns {any[]}
 */
function members(mains, subs, rhombi = 0) {
  return [
    ...Array.from({ length: mains }, (_, i) => ({ id: `box1/m${i}` })),
    ...Array.from({ length: subs }, (_, i) => ({
      id: `box1/s${i}`,
      sub: true,
      parent: mains ? `box1/m${i % mains}` : null,
    })),
    ...Array.from({ length: rhombi }, (_, i) => ({ id: `p-${i}`, rhombus: true })),
  ];
}
const radius = (n) => (n.rhombus ? L.RHOMB : n.sub ? L.SUB_R : L.NODE_R);

function checkInside(r, nodes, placed, label) {
  for (const node of nodes) {
    const { dx, dy } = placed.get(node.id);
    assert.ok(Math.hypot(dx, dy) <= r - radius(node) - L.PAD + 1e-6, `${label}: ${node.id} out`);
  }
  for (let i = 0; i < nodes.length; i += 1) {
    for (let j = i + 1; j < nodes.length; j += 1) {
      const [a, b] = [placed.get(nodes[i].id), placed.get(nodes[j].id)];
      const over = radius(nodes[i]) + radius(nodes[j]) - Math.hypot(a.dx - b.dx, a.dy - b.dy);
      assert.ok(over <= 2, `${label}: ${nodes[i].id} and ${nodes[j].id} overlap by ${over}`);
    }
  }
}

test('nodes stay inside their circle and clear of each other up to 60 and 60', () => {
  const sizes = [
    [1, 0],
    [2, 1],
    [7, 3, 2],
    [20, 0],
    [0, 30],
    [33, 33, 3],
    [60, 0],
    [60, 60],
  ];
  for (let seed = 0; seed < 40; seed += 1) {
    const rand = random(seed);
    sizes.push([int(rand, 60), int(rand, 60), int(rand, 2)]);
  }
  for (const [mains, subs, rhombi = 0] of sizes) {
    const nodes = members(mains, subs, rhombi);
    const r = L.circleRadius(mains, subs, rhombi);
    const placed = L.layoutNodes({ r }, nodes);
    checkInside(r, nodes, placed, `${mains}+${subs}+${rhombi}`);
  }
});

test('node layout ignores the order, keeps what stood, and holds what is held', () => {
  const nodes = members(12, 5, 1);
  const r = L.circleRadius(12, 5, 1);
  const first = L.layoutNodes({ r }, nodes);
  assert.deepEqual(L.layoutNodes({ r }, shuffled(nodes, random(3))), first);

  const again = L.layoutNodes({ r }, nodes, first);
  for (const [id, at] of first) {
    assert.ok(Math.hypot(again.get(id).dx - at.dx, again.get(id).dy - at.dy) < 1.5, id);
  }
  const grown = L.layoutNodes({ r }, [...nodes, { id: 'box1/new' }], first);
  const moved = [...first].map(([id, at]) =>
    Math.hypot(grown.get(id).dx - at.dx, grown.get(id).dy - at.dy),
  );
  assert.ok(Math.max(...moved) < 20, `a newcomer moved another by ${Math.max(...moved)}`);

  const held = L.layoutNodes({ r }, [
    ...members(4, 0),
    { id: 'p-1', rhombus: true, at: { x: 9, y: -4 } },
  ]);
  assert.deepEqual(held.get('p-1'), { dx: 9, dy: -4 });
  checkInside(r, [...members(4, 0), { id: 'p-1', rhombus: true }], held, 'held');
});

test('what is linked is drawn towards what it is linked to', () => {
  const nodes = [...members(6, 0), { id: 'p-1', rhombus: true }];
  const linked = nodes.map((n) =>
    ['box1/m0', 'box1/m1'].includes(n.id) ? { ...n, parent: 'p-1' } : n,
  );
  const sum = (placed) =>
    ['box1/m0', 'box1/m1'].reduce((total, id) => {
      const [a, b] = [placed.get(id), placed.get('p-1')];
      return total + Math.hypot(a.dx - b.dx, a.dy - b.dy);
    }, 0);
  assert.ok(sum(L.layoutNodes({ r: 200 }, linked)) < sum(L.layoutNodes({ r: 200 }, nodes)));
});

test('a circle with room keeps its nodes far enough apart for their labels', () => {
  const nodes = members(8, 0);
  const placed = [...L.layoutNodes({ r: 300 }, nodes).values()];
  for (const [i, a] of placed.entries()) {
    for (const b of placed.slice(i + 1)) assert.ok(Math.hypot(a.dx - b.dx, a.dy - b.dy) > 45);
  }
});

test('250 nodes in 25 groups are placed quickly', () => {
  const groups = Array.from({ length: 25 }, (_, i) => ({
    id: `g-${i}`,
    order: i,
    nMain: 8,
    nSub: 2,
  }));
  const before = { ...L.stats };
  const start = performance.now();
  const packed = L.packGroups(groups);
  for (const g of groups) {
    L.layoutNodes(
      packed.get(g.id),
      members(8, 2).map((n) => ({
        ...n,
        id: `${g.id}/${n.id}`,
        parent: n.parent ? `${g.id}/${n.parent}` : null,
      })),
    );
  }
  const spent = performance.now() - start;
  console.log(`250 nodes, 25 groups: ${spent.toFixed(1)} ms`);
  assert.ok(spent < 400);
  assert.equal(L.stats.packs - before.packs, 1);
  assert.equal(L.stats.layouts - before.layouts, 25);
});

test('the fit shows every circle and leaves the overlays free', () => {
  const circles = [
    { x: -300, y: 0, r: 100 },
    { x: 400, y: 200, r: 80 },
  ];
  const leave = { left: 200, right: 100, top: 40, bottom: 10 };
  const view = L.fitView(circles, 1000, 700, { leave });
  for (const c of circles) {
    assert.ok((c.x - c.r) * view.k + view.x >= 232 - 1e-9);
    assert.ok((c.x + c.r) * view.k + view.x <= 868 + 1e-9);
    assert.ok((c.y - c.r) * view.k + view.y >= 72 - 1e-9);
    assert.ok((c.y + c.r) * view.k + view.y <= 658 + 1e-9);
  }
  assert.equal(L.fitView([{ x: 0, y: 0, r: 10 }], 1000, 700).k, 1.8);
  assert.deepEqual(L.fitView(new Map(), 1000, 700, { leave }), { x: 550, y: 365, k: 1 });
});

test('the neighbour in each of four directions', () => {
  const points = new Map([
    ['mid', { x: 0, y: 0 }],
    ['left', { x: -50, y: 5 }],
    ['right', { x: 60, y: 0 }],
    ['aside', { x: 40, y: 30 }],
    ['up', { x: 0, y: -40 }],
    ['down', { x: 3, y: 90 }],
  ]);
  for (const dir of /** @type {const} */ (['left', 'right', 'up', 'down'])) {
    assert.equal(L.neighbour('mid', points, dir), dir);
  }
  assert.equal(L.neighbour('left', points, 'left'), null);
  assert.equal(L.neighbour('nothing', points, 'left'), null);
});

test('with nothing stored, a tall view gets its circles below each other', () => {
  const groups = ['a', 'b', 'c'].map((id, order) => ({ id, nMain: 12, nSub: 0, order }));
  const tall = [...L.packGroups(groups, {}, { aspect: 2 }).values()];
  const ys = tall.map((c) => c.y);
  const xs = tall.map((c) => c.x);
  assert.ok(Math.max(...xs) - Math.min(...xs) < 1, 'one column');
  for (let i = 1; i < tall.length; i += 1) {
    assert.ok(ys[i] - ys[i - 1] >= tall[i].r + tall[i - 1].r, 'apart, in order');
  }
  // a wide view, or any stored place, keeps the spiral
  const wide = [...L.packGroups(groups, {}, { aspect: 0.6 }).values()];
  assert.ok(Math.max(...wide.map((c) => c.x)) - Math.min(...wide.map((c) => c.x)) > 1);
  const kept = L.packGroups(groups, { a: { x: 0, y: 0 } }, { aspect: 2 });
  assert.deepEqual([kept.get('a').x, kept.get('a').y], [0, 0]);
  assert.ok(Math.abs(kept.get('b').x - kept.get('c').x) > 1);
});

test('many circles fill a tall view, in rows', () => {
  const groups = Array.from({ length: 40 }, (_, i) => ({
    id: `g${i}`,
    nMain: i % 7,
    nSub: 0,
    order: i,
  }));
  const all = [...L.packGroups(groups, {}, { aspect: 2 }).values()];
  const span = (of) => Math.max(...all.map(of)) - Math.min(...all.map(of));
  const shape = span((c) => c.y) / span((c) => c.x);
  assert.ok(shape > 1 && shape < 4, `${shape}`);
  for (const [i, a] of all.entries()) {
    for (const b of all.slice(i + 1)) assert.ok(Math.hypot(a.x - b.x, a.y - b.y) > a.r + b.r);
  }
});
