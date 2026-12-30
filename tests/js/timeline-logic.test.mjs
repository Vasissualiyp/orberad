/// <reference path="./node-shim.d.ts" />
// The logic of the drawing: clusters, hits, rows, the Feed and the adapter from the server's
// lanes to the drawn ones.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { WORDS } from '../../src/agentctl_core/web/static/kernel/words.js';
import { adapt } from '../../src/agentctl_core/web/static/timeline/data.js';
import { GONE, UNGROUPED } from '../../src/agentctl_core/web/static/timeline/lanes.js';
import {
  STATE_CODES,
  STATE_PRIORITY,
  clock,
  clusterMarkers,
  dayKey,
  dayLabel,
  densityAt,
  feedRows,
  fmtDur,
  hit,
  rowTops,
  rowsOf,
  segAt,
  tooltip,
  visibleRows,
} from '../../src/agentctl_core/web/static/timeline/logic.js';
import { sentence } from '../../src/agentctl_core/web/static/timeline/words.js';

const lane = (ref, more = {}) => ({
  ref,
  host: 'box1',
  group: null,
  gone: false,
  seg: [],
  mk: [],
  last: 0,
  ...more,
});

test('every display word but the ended one has a code', () => {
  assert.deepEqual(
    Object.keys(STATE_CODES).sort(),
    Object.keys(WORDS)
      .filter((word) => word !== 'dead')
      .sort(),
  );
  assert.equal(STATE_PRIORITY, 'neqlwbdi');
  assert.equal(STATE_CODES.needs_permission, 'n');
});

test('marks too close for two become one, with the kind that tells most and all the count', () => {
  const two = clusterMarkers(
    [
      [10, 'agent.sent', 'a', 1],
      [12, 'agent.sent', 'b', 1],
      [400, 'agent.message', 'c', 1],
    ],
    300,
  );
  assert.equal(two.length, 2);
  assert.equal(two[0][3], 2);
  const out = clusterMarkers(
    [
      [1, 'agent.message', 'a', 2],
      [2, 'agent.removed', 'b', 1],
      [3, 'x.sample.ping', 'c', 1],
    ],
    10,
  );
  assert.deepEqual(out, [[1, 'agent.removed', 'b', 4, ['a', 'b', 'c']]]);
});

test('no two marks that are drawn are closer than the gap, wherever buckets would fall', () => {
  const mk = Array.from({ length: 500 }, (_, i) => [(i * 37) % 997, 'agent.sent', `${i}`, 1]).sort(
    (a, b) => Number(a[0]) - Number(b[0]),
  );
  const out = clusterMarkers(mk, 16);
  for (let i = 1; i < out.length; i++) assert.ok(out[i][0] - out[i - 1][0] >= 16);
  assert.equal(
    out.reduce((sum, mark) => sum + mark[3], 0),
    500,
  );
});

test('the rows in view of unequal heights, padded by ten', () => {
  const rows = [{ k: 'sec' }, ...Array.from({ length: 60 }, () => ({ k: 'lane' }))];
  const tops = rowTops(rows, 26, 28);
  assert.equal(tops.length, 62);
  assert.equal(tops[1], 28);
  assert.equal(tops[2], 54);
  assert.deepEqual(visibleRows(tops, 0, 260), [0, 19]);
  assert.deepEqual(visibleRows(tops, 28 + 26 * 40, 260), [31, 60]);
});

test('the state under a time, and how many are in each', () => {
  const a = lane('a', {
    seg: [
      [0, 10, 'w'],
      [10, 10, 'n'],
    ],
  });
  const b = lane('b', { seg: [[5, 20, 'w']] });
  assert.equal(segAt(a.seg, 12), 'n');
  assert.equal(segAt(a.seg, 25), null);
  assert.equal(segAt(a.seg, -1), null);
  assert.deepEqual(densityAt([a, b], 12), { n: 1, w: 1 });
});

test('a hit is the nearest mark, else the segment, else nothing', () => {
  const l = lane('a', {
    mk: [
      [10, 'p', 'a', 1],
      [14, 'c', 'b', 1],
    ],
    seg: [[0, 50, 'w']],
  });
  assert.equal(hit(l, 13, 2)[2], 'b');
  assert.equal(hit(l, 11, 2)[2], 'a');
  assert.deepEqual(hit(l, 30, 2), { seg: [0, 50, 'w'] });
  assert.equal(hit(l, 80, 2), null);
  assert.equal(hit(lane('e'), 1, 5), null);
});

const busy = (ref, group, last, more = {}) =>
  lane(ref, { group, last, seg: [[0, last, 'w']], ...more });
const names = (rows) => rows.map((r) => r.name ?? r.lane?.ref ?? r.n);

test('sections by name, the newest work first, quiet agents in one row', () => {
  const lanes = [
    busy('a', 'g1', 900),
    busy('b', 'g2', 100),
    busy('c', null, 999),
    busy('d', 'g3', 500),
    busy('e', 'g1', 950),
    lane('q', { group: 'g1', seg: [[0, 5, 'i']] }),
    busy('x', 'g1', 300, { gone: true }),
  ];
  const groups = [
    { id: 'g1', name: 'Zeta' },
    { id: 'g2', name: 'alpha' },
    { id: 'g3', name: 'Mid' },
  ];
  const all = { groups, a: 0, b: 1000 };
  let rows = rowsOf(lanes, all);
  assert.deepEqual(names(rows), [
    'alpha',
    'b',
    'Mid',
    'd',
    'Zeta',
    'e',
    'a',
    'Ungrouped',
    'c',
    'Removed agents',
    'x',
    1,
  ]);
  assert.equal(rows.at(-1).k, 'quiet');
  assert.deepEqual(
    rows.filter((r) => r.k === 'sec').map((r) => r.id),
    ['g2', 'g3', 'g1', UNGROUPED, GONE],
  );
  lanes[1].last = 5000; // recent work never reorders the sections
  assert.deepEqual(
    rowsOf(lanes, all)
      .filter((r) => r.k === 'sec')
      .map((r) => r.name),
    ['alpha', 'Mid', 'Zeta', 'Ungrouped', 'Removed agents'],
  );
  assert.equal(rowsOf(lanes, { ...all, quiet: false }).filter((r) => r.k === 'lane').length, 7);
});

test('with a scope chosen there are no section heads', () => {
  const rows = rowsOf([busy('a', 'g1', 5), busy('b', 'g1', 9)], {
    flat: true,
    collapsed: new Set(['g1']),
  });
  assert.deepEqual(names(rows), ['b', 'a']);
});

test('a folded section keeps its head and its lanes for the band', () => {
  const rows = rowsOf([busy('a', 'g1', 5), busy('b', 'g1', 9)], { collapsed: new Set(['g1']) });
  assert.equal(rows.length, 1);
  assert.equal(rows[0].open, false);
  assert.equal(rows[0].n, 2);
  assert.deepEqual(rows[0].lanes.map((l) => l.ref).sort(), ['a', 'b']);
});

test('the filter reads the words given for a lane, and lanes can be ordered by their start', () => {
  const a = busy('box1/claude-a', null, 50, { seg: [[10, 40, 'w']] });
  const b = busy('box1/codex-b', null, 90, { seg: [[0, 90, 'w']] });
  const text = (l) => (l === a ? 'kettle proj' : 'other');
  assert.deepEqual(names(rowsOf([a, b], { filter: 'KETTLE', text })), ['Ungrouped', a.ref]);
  assert.deepEqual(names(rowsOf([a, b], { byStart: true })), ['Ungrouped', a.ref, b.ref]);
  assert.deepEqual(names(rowsOf([a, b], {})), ['Ungrouped', b.ref, a.ref]);
});

test('a tooltip names the agent, the kind or word, and the time', () => {
  assert.equal(tooltip('a12', [3600, 'agent.sent', 'x', 1], 0), 'a12 · agent.sent · 01:00');
  assert.equal(tooltip('a12', [3600, 'agent.sent', 'x', 3], 0), 'a12 · agent.sent ×3 · 01:00');
  assert.equal(tooltip('a12', { seg: [0, 5400, 'n'] }, 0), 'a12 · needs_permission · 00:00 (1.5h)');
  assert.equal(tooltip('a12', null), '');
  assert.equal(fmtDur(45), '45s');
  assert.equal(fmtDur(600), '10m');
  assert.equal(fmtDur(86400 * 3), '3d');
  assert.equal(clock(0, 120), '02:00');
  assert.equal(dayKey(0, -60), '1969-12-31');
});

const at = (s) => new Date(s * 1000).toISOString();
const ev = (s, ref, kind, data = {}) => ({ ts: at(s), ref, kind, data, id: `${s}` });

test('the Feed: major events unless all, newest first under days, rails follow the state', () => {
  const events = [
    ev(100, 'h/x', 'agent.state', { from: 'idle', to: 'working' }),
    ev(200, 'h/x', 'agent.sent', { text: 'go' }),
    ev(300, 'h/x', 'agent.state', { from: 'working', to: 'needs_permission' }),
    ev(400, 'h/y', 'x.sample.ping'),
    ev(500, 'h/x', 'agent.renamed', { name: 'n' }),
    ev(86410, 'h/x', 'agent.started'),
  ];
  const only = (rows) => rows.filter((r) => r.kind === 'event').map((r) => r.e.kind);
  const major = /** @type {any[]} */ (feedRows(events));
  assert.deepEqual(only(major), ['agent.started', 'x.sample.ping', 'agent.state', 'agent.sent']);
  const [state, sent] = major.filter((r) => r.kind === 'event').slice(2);
  assert.equal(state.rail, 'n');
  assert.equal(sent.rail, 'w');
  assert.equal(only(feedRows(events, { all: true })).length, 6);
  assert.deepEqual(only(feedRows(events, { text: 'ping' })), ['x.sample.ping']);
  assert.deepEqual(only(feedRows(events, { text: 'h/y' })), ['x.sample.ping']);
  const days = (off) =>
    /** @type {any[]} */ (feedRows(events, { all: true, off }))
      .filter((r) => r.kind === 'day')
      .map((r) => r.day);
  assert.deepEqual(days(0), ['1970-01-02', '1970-01-01']);
  assert.deepEqual(days(-180), ['1970-01-01', '1969-12-31']);
  assert.equal(dayLabel('2026-12-05', '2026-12-05'), 'Today');
  assert.equal(dayLabel('2026-12-04', '2026-12-05'), 'Yesterday');
  assert.equal(dayLabel('2026-12-01', '2026-12-05'), 'Tue 12-01');
});

test('the adapter makes times absolute once and ends a lane at its last thing', () => {
  const raw = {
    start: 1000,
    lanes: [
      {
        ref: 'box1/a',
        host: 'box1',
        group: 'g',
        gone: false,
        segs: [
          [0, 100, 'working'],
          [100, 50, 'idle'],
        ],
        marks: [[20, 'agent.sent', 2, 'x']],
      },
    ],
  };
  const [one] = adapt(raw);
  assert.deepEqual(one.seg[1], [1100, 50, 'i']);
  assert.deepEqual(one.mk[0], [1020, 'agent.sent', 'x', 2]);
  assert.equal(one.last, 1150);
  assert.equal(adapt(raw)[0].mk, one.mk); // the clusters cached for these marks stay
});

test('the logic is pure', () => {
  const path = 'src/agentctl_core/web/static/timeline/logic.js';
  assert.doesNotMatch(readFileSync(path, 'utf8'), /document|window|fetch\(|Date\.now|Math\.random/);
});

test('every kind the core writes is said in words, a plugin kind with its fields', () => {
  const derived = readFileSync('src/agentctl_core/timeline/derive.py', 'utf8');
  const kinds = [
    ...derived.matchAll(/\("((?:agent|group|host)\.[a-z]+)", "(?:short|normal|long)"/g),
  ];
  assert.ok(kinds.length >= 16);
  for (const [, kind] of kinds) {
    const line = sentence({ kind, data: {} });
    assert.doesNotMatch(line, /[a-z]\.[a-z]|=|undefined/, `${kind}: ${line}`);
  }
  const say = (kind, data) => sentence({ kind, data });
  assert.equal(say('agent.message', { text: 'Document\nthe view' }), 'Message: Document the view');
  assert.equal(say('agent.state', { from: 'working', to: 'done' }), 'Working → Done');
  assert.equal(say('agent.state', { to: 'done' }), 'Done');
  assert.equal(say('agent.uploaded', { name: 'a.txt', bytes: 2048 }), 'Uploaded: a.txt (2.0 KB)');
  assert.equal(
    say('agent.answered', { what: 'permission', choice: 'Yes' }),
    'Answered a permission prompt: Yes',
  );
  assert.equal(say('x.sample.ping', { n: 3, note: 'hi' }), 'Sample ping · n 3 · note hi');
});
