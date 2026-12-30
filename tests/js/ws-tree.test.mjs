/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import * as t from '../../src/agentctl_core/web/static/workspaces/tree.js';
import {
  phoneAdd,
  phoneOrder,
  phonePick,
} from '../../src/agentctl_core/web/static/workspaces/phone.js';

const p = (name, panel = 'list', state = {}) => ({
  type: 'panel',
  id: `p-panel${name}`.padEnd(8, '0'),
  panel,
  state,
});
const h = (a, b, ratio = 0.5) => ({ type: 'split', dir: 'h', ratio, a, b });
const v = (a, b, ratio = 0.5) => ({ type: 'split', dir: 'v', ratio, a, b });
const [a, b, c, d, e] = ['a', 'b', 'c', 'd', 'e'].map((name) => p(name));
const ids = (root) =>
  t
    .panels(root)
    .map((x) => x.id.slice(7, 8))
    .join('');
const widths = (root) => [...t.rects(root, 1, 1).values()].map((r) => r.w);
const close_to = (found, wanted) => {
  assert.equal(found.length, wanted.length);
  found.forEach((value, i) => assert.ok(Math.abs(value - wanted[i]) < 1e-9, `${found}`));
};
const four = h(h(a, b), h(c, d));

test('wire form, ids and panels', () => {
  assert.equal(t.fromWire({}), null);
  assert.equal(t.fromWire(a), a);
  assert.deepEqual(t.toWire(null), {});
  assert.equal(
    t.newId(() => 0),
    'p-aaaaaaaa',
  );
  assert.equal(
    t.newId(() => 0.999999),
    'p-99999999',
  );
  const state = { list: [1] };
  const made = t.makePanel('chat', state, () => 0.5);
  made.state.list.push(2);
  assert.deepEqual(state, { list: [1] });
  assert.equal(ids(four), 'abcd');
  assert.deepEqual(t.find(four, c.id).path, ['b', 'a']);
  assert.equal(t.find(four, 'p-nothing0'), null);
  assert.equal(t.nodeAt(four, ['b', 'b']), d);
  assert.equal(t.nodeAt(four, ['b', 'b', 'a']), null);
  assert.equal(t.depth(four), 2);
  assert.equal(t.depth(null), 0);
  assert.equal(t.bytes('é', null), new TextEncoder().encode('{"name":"é","root":{}}').length);
});

test('validate has the words of the server', () => {
  assert.deepEqual(t.validate(null), []);
  assert.deepEqual(t.validate({ type: 'x' }), ['not a node']);
  assert.deepEqual(t.validate({ ...h(a, b), dir: 'z' }), ['bad split']);
  assert.deepEqual(t.validate({ ...a, id: 'p-A' }), ['bad panel']);
  assert.deepEqual(t.validate(h(a, a)), ['duplicate panel id']);
  assert.deepEqual(t.validate(p('a', 'list', { x: 'y'.repeat(17000) })), ['state too large']);
  /** @type {any} */
  let deep = a;
  for (let i = 0; i < 9; i += 1) deep = h(deep, p(`x${i}`));
  assert.deepEqual(t.validate(deep), ['too deep']);
  /** @returns {any} */
  const many = (from, count) =>
    count === 1
      ? p(`m${from}`)
      : h(many(from, count >> 1), many(from + (count >> 1), count - (count >> 1)));
  assert.deepEqual(t.validate(many(0, 12)), []);
  assert.deepEqual(t.validate(many(0, 13)), ['too many panels']);
});

test('split, replace, state and ratio', () => {
  const before = t.split(a, a.id, 'v', 'before', b);
  assert.deepEqual(before, v(b, a));
  assert.deepEqual(t.split(a, a.id, 'h', 'after', b), h(a, b));
  assert.equal(t.split(a, 'p-nothing0', 'h', 'after', b), null);
  assert.equal(t.split(a, a.id, 'h', 'after', a), null);
  assert.deepEqual(t.replace(h(a, b), a.id, c), h(c, b));
  assert.equal(t.replace(h(a, b), c.id, d), null);
  assert.deepEqual(t.setState(a, a.id, { n: 1 }).state, { n: 1 });
  assert.equal(t.setState(a, b.id, {}), null);
  assert.equal(t.setRatio(h(a, b), [], 0.001).ratio, t.MIN);
  assert.equal(t.setRatio(h(a, b), [], 2).ratio, 1 - t.MIN);
  assert.equal(t.setRatio(a, [], 0.5), null);
});

test('runOf gives the slots of a run', () => {
  const run = t.runOf(h(a, h(b, c)), ['b']);
  assert.deepEqual(run.top, []);
  close_to(
    run.slots.map((s) => s.size),
    [0.5, 0.25, 0.25],
  );
  assert.deepEqual(t.runOf(h(a, v(b, c)), ['b']).top, ['b']);
  assert.equal(t.runOf(a, []), null);
});

test('close gives the room to the others of the run in proportion', () => {
  const equal = t.equalize(four, []);
  close_to(widths(t.close(equal, b.id)), [1 / 3, 1 / 3, 1 / 3]);
  const uneven = h(a, h(b, c, 0.5), 0.6); // 0.6, 0.2, 0.2
  close_to(widths(t.close(uneven, c.id)), [0.75, 0.25]);
  close_to(widths(t.close(uneven, a.id)), [0.5, 0.5]);
  const mixed = h(a, h(v(b, c), d, 0.5), 0.5);
  const left = t.close(mixed, c.id);
  assert.equal(ids(left), 'abd');
  close_to(widths(left), [0.5, 0.25, 0.25]);
  assert.deepEqual(t.close(v(a, b), a.id), b);
  assert.equal(t.close(a, a.id), null);
  assert.equal(t.close(four, e.id), four);
});

test('swap, move, rootSplit and moveRoot', () => {
  assert.deepEqual(t.swap(h(a, b), a.id, b.id), h(b, a));
  assert.equal(t.move(four, a.id, a.id, 'left'), four);
  assert.equal(ids(t.move(four, a.id, d.id, 'center')), 'dbca');
  const moved = t.move(h(a, b), a.id, b.id, 'bottom');
  assert.deepEqual(moved, v(b, a));
  assert.equal(t.move(h(a, b), a.id, e.id, 'left'), null);
  assert.deepEqual(t.rootSplit(a, 'left', b), h(b, a, 1 / 3));
  assert.deepEqual(t.rootSplit(a, 'bottom', b), v(a, b, 1 - 1 / 3));
  assert.equal(t.rootSplit(null, 'top', b), b);
  assert.equal(t.rootSplit(a, 'middle', b), null);
  assert.equal(ids(t.moveRoot(four, c.id, 'left')), 'cabd');
  assert.equal(t.moveRoot(a, a.id, 'left'), a);
  assert.equal(t.moveRoot(a, b.id, 'left'), null);
});

test('moveDivider changes the two slots beside it only', () => {
  const three = h(a, h(b, c), 1 / 3);
  const found = widths(t.moveDivider(three, [], 0.1));
  close_to(found, [1 / 3 + 0.1, 1 / 3 - 0.1, 1 / 3]);
  const quad = t.equalize(four, []);
  close_to(widths(t.moveDivider(quad, [], 0.05)), [0.25, 0.3, 0.2, 0.25]);
  close_to(widths(t.moveDivider(quad, [], 9)), [0.25, 0.42, t.MIN, 0.25]);
  close_to(widths(t.moveDivider(quad, ['a'], -9)), [t.MIN, 0.42, 0.25, 0.25]);
  assert.deepEqual(t.moveDivider(h(a, b), [], 0.2), t.setRatio(h(a, b), [], 0.7));
  const floor = h(a, b, t.MIN);
  assert.equal(t.moveDivider(floor, [], -0.1), floor);
  assert.equal(t.moveDivider(a, [], 0.1), null);
});

test('equalize', () => {
  const three = t.equalize(h(a, h(b, c), 0.7), []);
  close_to(widths(three), [1 / 3, 1 / 3, 1 / 3]);
  close_to([three.ratio, three.b.ratio], [1 / 3, 0.5]);
  const mixed = h(a, v(h(b, c, 0.9), d, 0.8), 0.7);
  const all = t.equalize(mixed, null);
  assert.deepEqual([all.ratio, all.b.ratio, all.b.a.ratio], [0.5, 0.5, 0.5]);
  const one = t.equalize(mixed, []);
  assert.deepEqual([one.ratio, one.b.ratio], [0.5, 0.8]);
  assert.equal(t.equalize(a, []), null);
  assert.equal(t.equalize(null, null), null);
});

test('rects and neighbour on a grid and an L', () => {
  const grid = h(v(a, b), v(c, d));
  assert.deepEqual(t.rects(grid, 100, 80).get(d.id), { x: 50, y: 40, w: 50, h: 40 });
  assert.equal(t.neighbour(grid, a.id, 'right'), c.id);
  assert.equal(t.neighbour(grid, d.id, 'left'), b.id);
  assert.equal(t.neighbour(grid, d.id, 'up'), c.id);
  assert.equal(t.neighbour(grid, a.id, 'left'), null);
  assert.equal(t.neighbour(grid, e.id, 'left'), null);
  const ell = h(a, v(b, c, 0.3));
  assert.equal(t.neighbour(ell, a.id, 'right'), c.id); // the larger overlap
  assert.equal(t.neighbour(ell, b.id, 'left'), a.id);
  assert.equal(t.neighbour(h(a, v(b, c)), a.id, 'right'), b.id); // a tie: reading order
});

test('sameShape', () => {
  assert.ok(t.sameShape(h(a, b, 0.2), h({ ...a, state: { n: 1 } }, b)));
  assert.ok(!t.sameShape(h(a, b), v(a, b)));
  assert.ok(!t.sameShape(h(a, b), h(b, a)));
  assert.ok(t.sameShape(null, null));
});

test('the phone shows one panel in reading order', () => {
  assert.deepEqual(phoneOrder(h(a, b)), [a.id, b.id]);
  assert.equal(phonePick(h(a, b), b.id, a.id), b.id);
  assert.equal(phonePick(h(a, b), 'p-gone0000', b.id), b.id);
  assert.equal(phonePick(h(a, b), null, null), a.id);
  assert.equal(phonePick(null, a.id, b.id), null);
  assert.equal(phoneAdd(null, a), a);
  assert.deepEqual(phoneAdd(h(a, b), c), h(h(a, b), c, 2 / 3));
  let root = null;
  for (let i = 0; i < 12; i += 1) {
    root = phoneAdd(root, p(`q${i}`));
    assert.deepEqual(t.validate(root), [], `${i}`);
  }
  assert.equal(phoneOrder(root).length, 12);
  close_to(widths(root), Array(12).fill(1 / 12));
  assert.equal(phoneAdd(root, p('z')), null);
});

test('the workspace logic is pure', () => {
  const folder = new URL('../../src/agentctl_core/web/static/workspaces/', import.meta.url);
  for (const name of ['tree', 'plan', 'zones', 'keys', 'phone']) {
    const source = readFileSync(new URL(`${name}.js`, folder), 'utf8');
    const banned = /\b(document|window|fetch|localStorage|Date\.now|Math\.random)\b/;
    assert.doesNotMatch(source, banned, name);
    for (const [, from] of source.matchAll(/from '([^']+)'/g)) assert.equal(from, './tree.js');
  }
});
