/// <reference path="./node-shim.d.ts" />
// What the painting asks of the canvas: bars by state, the patterns of the blocking states, only
// the rows in view, counted marks and the neutral mark of an unknown kind.
import assert from 'node:assert/strict';
import test from 'node:test';

import { NEUTRAL } from '../../src/agentctl_core/web/static/timeline/lanes.js';
import { paintRows } from '../../src/agentctl_core/web/static/timeline/paint.js';
import { rowTops } from '../../src/agentctl_core/web/static/timeline/logic.js';
import { scale } from '../../src/agentctl_core/web/static/timeline/scale.js';

class Path {
  rects = [];
  lines = [];
  paths = [];
  rect(x, y, w, h) {
    this.rects.push([x, y, w, h]);
  }
  moveTo(x, y) {
    this.lines.push([x, y]);
  }
  lineTo() {}
  addPath(path, at) {
    this.paths.push([path.d, at.e, at.f]);
  }
}
const browser = /** @type {any} */ (globalThis);
browser.Path2D = class extends Path {
  constructor(d) {
    super();
    this.d = d;
  }
};
browser.DOMMatrix = class {
  e = 0;
  f = 0;
};

function context() {
  const calls = [];
  const state = {};
  const ctx = new Proxy(state, {
    get(target, name) {
      if (name in target) return target[name];
      return (...args) => calls.push([name, args, { ...target }]);
    },
  });
  return { ctx, calls };
}

const COLOURS = Object.fromEntries('wbnqdile'.split('').map((c) => [c, `col-${c}`]));

function paint(rows, more = {}) {
  const { ctx, calls } = context();
  const p = {
    ctx,
    view: { start: 0, end: 1000 },
    w: 1000,
    rows,
    tops: rowTops(rows, 26, 28),
    laneH: 26,
    float: false,
    colours: { ...COLOURS, text: 'text', muted: 'muted', line: 'line', accent: 'accent' },
    pat: { hatch: 'hatch', dots: 'dots' },
    res: 10,
    sel: null,
    title: (lane) => lane.ref,
    ...more,
  };
  paintRows(p, scale(p.view, p.w), { w: p.w, hh: more.hh ?? 500, scroll: 0, yo: 0, cur: -1 });
  const filled = calls
    .filter(([name]) => name === 'fill')
    .map(([, [path], at]) => ({ style: at.fillStyle, path }));
  return { calls, filled, texts: calls.filter(([n]) => n === 'fillText').map(([, a]) => a[0]) };
}

const lane = (ref, seg = [], mk = []) => ({ k: 'lane', lane: { ref, seg, mk } });
const heightsOf = (filled, colour) =>
  filled.filter((f) => f.style === colour).flatMap((f) => f.path.rects.map((r) => r[3]));

test('working and blocking bars are full, idle and done are thin lines', () => {
  const seg = [
    [0, 100, 'w'],
    [100, 100, 'n'],
    [200, 100, 'i'],
    [300, 100, 'd'],
  ];
  const { filled } = paint([lane('a', seg)]);
  assert.deepEqual(heightsOf(filled, 'col-w'), [12]);
  assert.deepEqual(heightsOf(filled, 'col-n'), [12]);
  assert.deepEqual(heightsOf(filled, 'col-i'), [3]);
  assert.deepEqual(heightsOf(filled, 'col-d'), [3]);
});

test('no state is told by colour alone: hatching, dots, a dashed edge and crosses', () => {
  const seg = [
    [0, 100, 'n'],
    [100, 100, 'l'],
    [200, 100, 'q'],
    [300, 100, 'e'],
  ];
  const { filled, calls } = paint([lane('a', seg)]);
  assert.equal(heightsOf(filled, 'hatch').length, 1);
  assert.equal(heightsOf(filled, 'dots').length, 1);
  const strokes = calls.filter(([name]) => name === 'stroke').map(([, [path]]) => path);
  assert.equal(strokes.filter((path) => path?.lines.length).length, 2);
});

test('only the rows in view are painted', () => {
  const rows = Array.from({ length: 100 }, (_, i) => lane(`l${i}`, [[0, 10, 'w']]));
  const { filled } = paint(rows, { hh: 260 });
  const drawn = filled.find((f) => f.style === 'col-w').path.rects.length;
  assert.ok(drawn >= 10 && drawn <= 22, `${drawn} rows`);
});

test('marks are shapes with counts; an unknown kind is the neutral mark', () => {
  const mk = [
    [100, 'agent.sent', 'a', 3],
    [500, 'x.other.thing', 'b', 1],
  ];
  const { filled, texts } = paint([lane('a', [[0, 1000, 'w']], mk)]);
  assert.ok(texts.includes('3'));
  assert.ok(texts.includes(NEUTRAL));
  assert.ok(filled.some((f) => f.path.paths.length === 1));
});

test('a folded section is a band of who was doing what, idle agents thin', () => {
  const lanes = [{ seg: [[0, 1000, 'w']] }, { seg: [[0, 1000, 'n']] }, { seg: [[0, 1000, 'i']] }];
  const { calls } = paint([{ k: 'sec', id: 'g', name: 'G', n: 3, open: false, lanes }]);
  const bands = calls.filter(([name]) => name === 'fillRect');
  const first = bands.filter(([, [x]]) => x === 0).map(([, [, , , h], at]) => [at.fillStyle, h]);
  assert.deepEqual(first.slice(0, 2), [
    ['col-n', 8],
    ['col-w', 8],
  ]);
  assert.equal(first[2][1], 2);
});

test('a sliver is absorbed only between two bars of one colour', () => {
  const seg = [
    [0, 100, 'w'],
    [100, 1, 'n'],
    [101, 100, 'w'],
    [201, 1, 'e'],
    [202, 100, 'i'],
  ];
  const { filled } = paint([lane('a', seg)], { w: 1000 });
  assert.equal(heightsOf(filled, 'col-w').length, 1);
  assert.equal(heightsOf(filled, 'col-n').length, 0);
  assert.equal(heightsOf(filled, 'col-e').length, 1); // between two colours it stays
});

test('a count is left out where the next mark leaves no room for it, and plugin glyphs are drawn', () => {
  const mk = [
    [100, 'agent.renamed', 'a', 888],
    [122, 'x.other.thing', 'b', 1],
    [600, 'agent.sent', 'c', 77],
  ];
  const { texts } = paint([lane('a', [], mk)], { kinds: { 'x.other.thing': 'P' } });
  assert.ok(!texts.includes('888'));
  assert.ok(texts.includes('77'));
  assert.ok(texts.includes('P'));
});
