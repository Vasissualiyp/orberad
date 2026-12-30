import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import {
  GLYPH,
  HEAD_PX,
  LANE_PX,
  NEUTRAL,
  describe,
  glyphOf,
  layoutRows,
  mergeLive,
  segAt,
  summary,
  visibleRows,
} from '../../src/agentctl_core/web/static/timeline/lanes.js';

const START = Date.UTC(2026, 0, 10) / 1000;
const at = (offset) => new Date((START + offset) * 1000).toISOString();
const lane = (ref, group = null, more = {}) => ({
  ref,
  host: ref.split('/')[0],
  group,
  gone: false,
  segs: [[0, 100, 'working']],
  marks: [],
  ...more,
});
const data = (...lanes) => ({ start: START, end: START + 1000, res: 10, lanes });
const groups = [
  { id: 'g-z', name: 'Alpha' },
  { id: 'g-a', name: 'Beta' },
];

test('sections by name, then ungrouped, then removed agents', () => {
  const lanes = data(
    lane('box1/gone', null, { gone: true }),
    lane('box1/free'),
    lane('box1/b', 'g-a'),
    lane('box1/a', 'g-z'),
    lane('box1/a2', 'g-z'),
  );
  const rows = layoutRows(lanes, { groups });
  assert.deepEqual(
    rows.map((r) => r.name ?? r.lane.ref),
    [
      'Alpha',
      'box1/a',
      'box1/a2',
      'Beta',
      'box1/b',
      'Ungrouped',
      'box1/free',
      'Removed agents',
      'box1/gone',
    ],
  );
  assert.equal(rows[0].count, 2);
  assert.deepEqual(
    rows.slice(0, 4).map((r) => r.y),
    [0, HEAD_PX, HEAD_PX + LANE_PX, HEAD_PX + 2 * LANE_PX],
  );
  const folded = layoutRows(lanes, { groups, collapsed: new Set(['g-z', '__gone']) });
  assert.equal(folded.length, 6);
  const found = layoutRows(lanes, { groups, filter: 'FREE' });
  assert.deepEqual(
    found.map((r) => r.type),
    ['head', 'lane'],
  );
  assert.equal(layoutRows(lanes, { groups, filter: 'alpha' }).length, 3);
});

test('only the rows in sight, with padding', () => {
  const rows = layoutRows(
    data(...Array.from({ length: 200 }, (_, i) => lane(`box1/a${String(i).padStart(3, '0')}`))),
    { groups },
  );
  const shown = visibleRows(rows, HEAD_PX + 100 * LANE_PX, 3 * LANE_PX, 2);
  assert.equal(shown.length, 7);
  assert.equal(shown[2].lane.ref, 'box1/a100');
  assert.equal(visibleRows(rows, 0, LANE_PX, 0)[0].type, 'head');
  assert.deepEqual(visibleRows([], 0, 100), []);
});

test('the segment under a time', () => {
  const row = {
    lane: lane('box1/a', null, {
      segs: [
        [10, 20, 'working'],
        [50, 10, 'done'],
      ],
      marks: [
        [10, 'agent.sent', 1, 'x'],
        [30, 'agent.sent', 1, 'y'],
      ],
    }),
  };
  assert.equal(segAt(row, 10)[2], 'working');
  assert.equal(segAt(row, 30), null);
  assert.equal(segAt(row.lane, 59)[2], 'done');
  assert.equal(segAt(row, 5), null);
});

const card = (word, offset, more = {}) => ({
  ref: 'box1/a',
  host: 'box1',
  word,
  state_since: at(offset),
  main: true,
  ...more,
});

test('a live change extends, closes and opens segments', () => {
  const lanes = data(lane('box1/a'));
  const longer = mergeLive(lanes, card('working', 0), START + 300);
  assert.deepEqual(longer.lanes[0].segs, [[0, 300, 'working']]);
  assert.deepEqual(lanes.lanes[0].segs, [[0, 100, 'working']]);
  assert.equal(mergeLive(longer, card('working', 0), START + 300), longer);
  const changed = mergeLive(longer, card('done', 250), START + 320);
  assert.deepEqual(changed.lanes[0].segs, [
    [0, 250, 'working'],
    [250, 70, 'done'],
  ]);
  const dead = mergeLive(changed, card('dead', 400), START + 500);
  assert.deepEqual(dead.lanes[0].segs.at(-1), [250, 150, 'done']);
  assert.equal(mergeLive(dead, card('dead', 400), START + 600), dead);
  const again = mergeLive(dead, card('idle', 700), START + 800);
  assert.deepEqual(again.lanes[0].segs.slice(1), [
    [250, 150, 'done'],
    [700, 100, 'idle'],
  ]);
});

test('a live change adds a lane for a new agent and ignores subagents', () => {
  const lanes = data();
  const added = mergeLive(lanes, card('working', 10, { group_id: 'g-a' }), START + 20);
  assert.deepEqual(added.lanes[0].segs, [[10, 10, 'working']]);
  assert.equal(added.lanes[0].group, 'g-a');
  assert.equal(mergeLive(lanes, card('working', 10, { sub: true }), START + 20), lanes);
  assert.equal(mergeLive(lanes, card('working', 10, { main: false }), START + 20), lanes);
  assert.equal(mergeLive(lanes, card('dead', 10), START + 20), lanes);
  assert.equal(mergeLive(lanes, card('working', 2000), START + 2000), lanes);
  const moved = mergeLive(added, card('working', 10, { group_id: 'g-z' }), START + 20);
  assert.equal(moved.lanes[0].group, 'g-z');
});

test('one line per event', () => {
  const line = (kind, extra) => describe({ kind, data: extra });
  assert.equal(
    line('agent.state', { from: 'working', to: 'waiting_input', event: 'Stop' }),
    'working -> waiting_input (Stop)',
  );
  assert.equal(line('agent.state', { from: 'idle', to: 'working' }), 'idle -> working');
  assert.equal(line('agent.sent', { text: 'go on' }), 'sent: go on');
  assert.equal(line('agent.answered', { what: 'permission' }), 'answered permission');
  assert.equal(line('x.demo.ping', { z: 1, a: 'b' }), 'x.demo.ping a=b z=1');
  for (const kind of Object.keys(GLYPH)) {
    assert.ok(describe({ kind }).length > 0, kind);
    assert.equal(glyphOf(kind), GLYPH[kind]);
  }
  assert.equal(line('agent.renamed', { name: 'alice' }), 'agent.renamed name=alice');
  assert.equal(line('x.demo.ping', { a: 'b'.repeat(400) }).length, 160);
  assert.equal(glyphOf('x.demo.ping'), NEUTRAL);
  assert.equal(glyphOf('x.demo.ping', { 'x.demo.ping': 'P' }), 'P');
  assert.equal(glyphOf('constructor'), NEUTRAL);
});

test('the words for the drawing', () => {
  const lanes = data(
    lane('box1/a', null, { marks: [[5, 'agent.sent', 3, 'x']] }),
    lane('box1/b', null, { segs: [[900, 10, 'idle']] }),
  );
  const words = summary(lanes, { start: START, end: START + 500 });
  assert.match(words, /^1 agents, 4 events, \d{4}-\d\d-\d\d \d\d:\d\d to /);
});

test('the module is pure', () => {
  const source = readFileSync(
    new URL('../../src/agentctl_core/web/static/timeline/lanes.js', import.meta.url),
    'utf8',
  );
  assert.doesNotMatch(source, /\b(document|window)\.|localStorage|setTimeout|Date\.now/);
});
