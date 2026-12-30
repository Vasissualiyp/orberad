// What makes a timeline move: loading, live updates, the view, the size and the drawing of it.

import { cardList, groupList } from '../kernel/cards.js';
import { text } from '../kernel/dom.js';
import { adapt, cached, keep, unavailable } from './data.js';
import { AXIS_H, draw as layers, SEC_H } from './draw.js';
import { renderLabels } from './labels.js';
import { mergeLive, summary } from './lanes.js';
import { rowTops, rowsOf, sectionOf, textOf } from './logic.js';
import { coloursFrom, patterns } from './paint.js';
import { loadWindow, needFetch, panView, pickRes } from './scale.js';
import { fitted, save, seconds } from './model.js';

const LANE_H = 26;
// a state bucket is some pixels wide: finer ones cannot be seen
const resFor = (p) => pickRes(p.view.end - p.view.start, (p.w || 1000) / 2);
const PHONE_LANE_H = 38;
const NARROW_PX = 420; // under it the lane names are written on the canvas, as on a phone

export const shownNow = (el) =>
  el.checkVisibility ? el.checkVisibility({ visibilityProperty: true }) : el.offsetParent !== null;
export const paintHead = (p) => p.head.paint(p);

export function message(p) {
  const stale = p.raw?.stale ?? [];
  const empty = !p.error && p.raw && !p.raw.lanes.length && !p.loading;
  const none = !p.error && p.lanes.length && !p.rows.some((r) => r.k !== 'quiet');
  const said = p.error
    ? p.error
    : stale.length
      ? `Not answered: ${stale.join(', ')} (shown from an earlier copy, if any)`
      : empty
        ? 'No agent activity in this scope and range.'
        : none && p.filter
          ? 'No lane matches the filter.'
          : '';
  text(p.msg, said);
  p.msg.className = `tl-msg${p.error ? ' err' : stale.length ? ' tl-stale' : ' tl-empty'}`;
  p.msg.hidden = !said;
}

export function layout(p) {
  const groups = groupList(p.sdk.state.get());
  const names = new Map(groups.map((g) => [g.id, g.name]));
  p.rows = rowsOf(p.lanes, {
    groups,
    collapsed: p.collapsed,
    filter: p.filter,
    text: (lane) =>
      textOf(lane, p.sdk.state.get().fleet.cards[lane.ref], names.get(sectionOf(lane))),
    quiet: p.quiet,
    byStart: p.byStart,
    flat: Boolean(p.scope),
    a: p.loaded?.start ?? p.raw?.start,
    b: p.loaded?.end ?? p.raw?.end,
  });
  p.ver++;
  p.tops = rowTops(p.rows, p.laneH, SEC_H);
  p.total = p.tops[p.tops.length - 1];
  p.cur = p.curKey === null ? null : p.rows.findIndex((r) => p.keyOf(r) === p.curKey);
  if (p.cur < 0) p.cur = null;
  p.scroll = Math.max(0, Math.min(p.scroll, Math.max(0, p.total - p.plotH)));
  renderLabels(p.labels, p);
  message(p);
}

export function draw(p) {
  if (!p.w || p.tab !== 'lanes') return;
  const started = performance.now();
  p.colours ??= coloursFrom(p.root);
  p.now = seconds();
  layers(p.ctx0, p);
  if (p.probe) p.probe.push(performance.now() - started);
  const d = p.root.dataset;
  d.since = String(Math.round(p.view.start));
  d.until = String(Math.round(p.view.end));
  d.rows = String(p.rows.length);
  d.res = String(p.loaded?.res ?? '');
}

export const redraw = (p) => {
  p.frame ||= requestAnimationFrame(() => {
    p.frame = 0;
    draw(p);
  });
};

// ---- data ------------------------------------------------------------------------------------

function scoped(p) {
  const all = cardList(p.sdk.state.get(), { all: true, ended: true, dismissed: true });
  const s = p.scope;
  if (!s) return all;
  if (s.startsWith('group:')) return all.filter((c) => c.group_id === s.slice(6));
  if (s.startsWith('host:')) return all.filter((c) => c.host === s.slice(5));
  return all.filter((c) => c.ref === s);
}

/** Agents that still run are all as recent as now, so that their order does not change under the
 * eye from one update to the next; the ended ones sink by when they ended. */
function live(p, t) {
  const cards = p.sdk.state.get().fleet.cards;
  for (const lane of p.lanes) {
    const card = cards[lane.ref];
    if (card && card.word !== 'dead') lane.last = t;
  }
}

/** The loaded answer with the fleet's latest words in it. */
export function relane(p) {
  if (!p.raw) return;
  const t = seconds();
  let merged = p.raw;
  if (p.follow || p.view.end >= t - 120) {
    for (const card of scoped(p)) merged = mergeLive(merged, card, t);
  }
  p.lanes = adapt(merged);
  if (merged !== p.raw) live(p, t);
  layout(p);
  draw(p);
  p.cv.setAttribute('aria-label', `Timeline. ${summary(merged, p.view)}`);
}

function take(p, raw) {
  p.raw = raw;
  p.res = p.loaded?.res ?? raw.res;
  p.markRes = raw.mark_res ?? p.res;
  p.kinds = raw.kinds ?? {};
  p.error = '';
  relane(p);
}

export async function load(p) {
  if (p.dead) return;
  clearTimeout(p.fetching);
  const t = seconds();
  const win = loadWindow(p.view, t);
  const res = resFor(p);
  const seq = ++p.seq;
  const scope = p.scope;
  if (!p.raw) {
    const kept = cached(scope); // instant paint from the last visit; the fetch refreshes it
    if (kept) take(p, kept);
  }
  p.loading = true;
  p.asked = t;
  p.root.classList.add('loading');
  try {
    const raw = await p.data.lanes(win, res, scope);
    if (p.dead || seq !== p.seq) return;
    keep(scope, raw);
    p.loaded = { start: win.start, end: win.end, res };
    p.loading = false;
    take(p, raw);
    p.first ??= performance.now() - p.born;
  } catch (error) {
    if (p.dead || seq !== p.seq) return;
    p.error = unavailable(error);
  }
  p.loading = false;
  p.root.classList.remove('loading');
  message(p);
}

/**
 * No range chosen yet: the smallest preset that holds the scope's history, decided before the
 * first paint; a slow answer leaves the range as it is after a moment.
 */
export async function decide(p) {
  if (p.chosen) return;
  const t = seconds();
  const asked = p.data.lanes(loadWindow(p.view, t), resFor(p), p.scope).then(
    (raw) => raw.since ?? null,
    () => null,
  );
  let timer = 0;
  const late = new Promise((done) => (timer = setTimeout(() => done(null), 3000)));
  const since = await Promise.race([asked, late]);
  clearTimeout(timer);
  const span = fitted(since, t);
  if (p.dead || p.chosen || !span) return;
  p.view = { start: t - span, end: t };
  p.follow = true;
  p.ahead = 0;
}

export function setView(p, view, follow) {
  const t = seconds();
  p.view = panView(view, 0, t);
  p.follow = Boolean(follow);
  p.ahead = Math.max(0, p.view.end - t); // the present line stays this far from the right edge
  p.root.dataset.span = String(Math.round(p.view.end - p.view.start));
  p.root.dataset.follow = p.follow ? '1' : '0';
  clearTimeout(p.fetching);
  const res = resFor(p);
  if (needFetch(p.loaded, p.view, res)) p.fetching = setTimeout(() => void load(p), 250);
  paintHead(p);
  save(p);
  redraw(p);
}

/** A new range keeps the present line where it is on screen; `snap` puts it back on the right
 * edge (the Now button). */
export function fitNow(p, span, snap = false) {
  p.chosen = true;
  const t = seconds();
  const v = p.view;
  const ahead = snap ? 0 : (Math.max(0, v.end - t) / (v.end - v.start)) * span;
  setView(p, { start: t + ahead - span, end: t + ahead }, true);
}

// ---- size, time -----------------------------------------------------------------------------

export function resize(p) {
  const r = p.plot.getBoundingClientRect();
  const dpr = Math.min(3, window.devicePixelRatio || 1);
  const phone = Boolean(p.sdk.state.get().ui.phone);
  const width = p.root.clientWidth;
  const float = phone || (width > 0 && width < NARROW_PX);
  p.root.dataset.narrow = String(float);
  if (!r.width || !r.height) return;
  const w = Math.round(r.width);
  const hh = Math.round(r.height);
  if (w === p.w && hh === p.height && dpr === p.dpr && float === p.float) return;
  Object.assign(p, { w, height: hh, dpr, plotH: hh - AXIS_H, float });
  p.laneH = float ? PHONE_LANE_H : LANE_H;
  p.cv.width = Math.round(w * dpr);
  p.cv.height = Math.round(hh * dpr);
  p.pat = patterns(p.ctx0, dpr);
  layout(p);
  draw(p);
}

export function tick(p) {
  if (p.dead || document.hidden || p.tab !== 'lanes' || !shownNow(p.root)) return;
  const t = seconds();
  if (p.follow) {
    const span = p.view.end - p.view.start;
    p.view = { start: t + p.ahead - span, end: t + p.ahead };
    paintHead(p);
  }
  const res = resFor(p);
  if (t - p.asked > 60 && p.view.end >= t - 120) void load(p);
  else if (p.follow && !p.loading && needFetch(p.loaded, p.view, res)) void load(p);
  else relane(p);
}
