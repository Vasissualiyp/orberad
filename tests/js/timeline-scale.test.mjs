import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import {
  MAX_SPAN,
  MIN_SPAN,
  PRESETS,
  RES_STEPS,
  axisTicks,
  followNow,
  loadWindow,
  needFetch,
  panView,
  pickRes,
  scale,
  zoomView,
} from '../../src/agentctl_core/web/static/timeline/scale.js';

const NOW = Date.UTC(2026, 0, 10, 12) / 1000;
const day = { start: NOW - 86400, end: NOW };

test('the step keeps one bucket per pixel and at most 1500', () => {
  assert.equal(pickRes(3600, 1000), 10);
  assert.equal(pickRes(86400, 1000), 300);
  assert.equal(pickRes(86400, 4000), 60);
  assert.equal(pickRes(MAX_SPAN, 100), 86400);
  assert.deepEqual(RES_STEPS, [10, 60, 300, 900, 3600, 10800, 21600, 86400]);
  assert.equal(PRESETS['7d'], 7 * 86400);
});

test('x and t are inverses', () => {
  const s = scale(day, 800);
  assert.equal(s.x(day.start), 0);
  assert.equal(s.x(day.end), 800);
  assert.ok(Math.abs(s.t(s.x(NOW - 1234)) - (NOW - 1234)) < 1e-6);
});

test('zooming keeps the time under the pointer, within limits', () => {
  const at = NOW - 60000;
  const zoomed = zoomView(day, 0.5, at, NOW);
  assert.equal(zoomed.end - zoomed.start, 43200);
  assert.ok(Math.abs(scale(zoomed, 800).x(at) - scale(day, 800).x(at)) < 1e-6);
  assert.equal(zoomView(day, 1e-9, at, NOW).end - zoomView(day, 1e-9, at, NOW).start, MIN_SPAN);
  const wide = zoomView(day, 1e9, at, NOW);
  assert.equal(Math.round(wide.end - wide.start), MAX_SPAN);
  assert.ok(wide.end <= NOW + MAX_SPAN * 0.05 + 1e-3);
});

test('panning stops a little after now, and Now follows', () => {
  assert.deepEqual(panView(day, -100, NOW), { start: day.start - 100, end: day.end - 100 });
  const ahead = panView(day, 1e7, NOW);
  assert.equal(ahead.end, NOW + 86400 * 0.05);
  assert.equal(ahead.end - ahead.start, 86400);
  assert.deepEqual(followNow({ start: 0, end: 3600 }, NOW), { start: NOW - 3600, end: NOW });
});

test('a new fetch when the view leaves what is loaded or needs finer steps', () => {
  const loaded = { start: NOW - 2000, end: NOW, res: 60 };
  assert.equal(needFetch(null, day, 60), true);
  assert.equal(needFetch(loaded, { start: NOW - 1000, end: NOW }, 60), false);
  assert.equal(needFetch(loaded, { start: NOW - 2200, end: NOW - 1200 }, 60), false);
  assert.equal(needFetch(loaded, { start: NOW - 2300, end: NOW - 1300 }, 60), true);
  assert.equal(needFetch(loaded, { start: NOW - 700, end: NOW + 300 }, 60), true);
  assert.equal(needFetch(loaded, { start: NOW - 1000, end: NOW }, 10), true);
  assert.equal(needFetch(loaded, { start: NOW - 1000, end: NOW }, 300), false);
});

test('the loaded window has half a span on each side, never far past now', () => {
  const view = { start: NOW - 7200, end: NOW - 3600 };
  assert.deepEqual(loadWindow(view, NOW), { start: NOW - 9000, end: NOW - 1800 });
  assert.equal(loadWindow(day, NOW).end, NOW + 60);
  const all = loadWindow({ start: NOW - MAX_SPAN, end: NOW }, NOW);
  assert.equal(all.end - all.start, MAX_SPAN);
});

test('ticks sit on round local times, midnights major, not too close', () => {
  const view = { start: NOW - 2 * 86400, end: NOW };
  const ticks = axisTicks(view, 900, 330);
  assert.ok(ticks.length > 3);
  for (const [i, tick] of ticks.entries()) {
    const local = tick.t + 330 * 60;
    assert.equal(tick.major, local % 86400 === 0);
    if (i) assert.ok(scale(view, 900).x(tick.t) - scale(view, 900).x(ticks[i - 1].t) >= 80);
  }
  const majors = ticks.filter((t) => t.major);
  assert.equal(majors.length, 2);
  assert.match(majors[0].label, /^Jan \d+$/);
  assert.match(ticks.find((t) => !t.major).label, /^\d\d:\d\d$/);
  assert.ok(axisTicks({ start: NOW - MAX_SPAN, end: NOW }, 900, 0).every((t) => t.major));
});

test('the module is pure', () => {
  const source = readFileSync(
    new URL('../../src/agentctl_core/web/static/timeline/scale.js', import.meta.url),
    'utf8',
  );
  assert.doesNotMatch(source, /\b(document|window)\.|localStorage|setTimeout|Date\.now/);
  const before = { ...day };
  zoomView(day, 2, NOW, NOW);
  panView(day, 5, NOW);
  assert.deepEqual(day, before);
});
