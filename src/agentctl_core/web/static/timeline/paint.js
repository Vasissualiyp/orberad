// The rows of the timeline painted on a canvas: state bars with their patterns, clustered marks
// and the density band of a folded section. `p` is what one instance paints with.

import { glyphOf } from './lanes.js';
import {
  clusterMarkers,
  densityAt,
  lastLE,
  STATE_PRIORITY,
  visibleRows,
  WORD_OF,
} from './logic.js';

export const SEC_H = 28;
const FONT = '11px system-ui, sans-serif';

export function coloursFrom(el) {
  const cs = getComputedStyle(el);
  const v = (name) => cs.getPropertyValue(name).trim();
  const state = Object.fromEntries(
    Object.entries(WORD_OF).map(([code, word]) => [code, v(`--w-${word}`)]),
  );
  return {
    ...state,
    text: v('--text'),
    muted: v('--muted'),
    line: v('--surface-2'),
    line2: v('--border'),
    accent: v('--accent'),
    panel: v('--surface'),
    danger: v('--danger'),
  };
}

export function patterns(ctx, dpr) {
  const mk = (draw) => {
    const c = document.createElement('canvas');
    c.width = c.height = 6 * dpr;
    const x = c.getContext('2d');
    x.scale(dpr, dpr);
    x.strokeStyle = 'rgba(255,255,255,.55)';
    x.fillStyle = 'rgba(255,255,255,.6)';
    x.lineWidth = 1.2;
    draw(x);
    const p = ctx.createPattern(c, 'repeat');
    p.setTransform(new DOMMatrix().scale(1 / dpr));
    return p;
  };
  return {
    hatch: mk((x) => {
      x.beginPath();
      x.moveTo(0, 6);
      x.lineTo(6, 0);
      x.moveTo(-1, 1);
      x.lineTo(1, -1);
      x.moveTo(5, 7);
      x.lineTo(7, 5);
      x.stroke();
    }),
    dots: mk((x) => {
      x.beginPath();
      x.arc(1.5, 1.5, 0.9, 0, 7);
      x.arc(4.5, 4.5, 0.9, 0, 7);
      x.fill();
    }),
  };
}

// marker glyphs: paths in a 9-unit box around (0, 0)
const PATHS = {
  p: 'M-3 -4.5L4 0L-3 4.5Z',
  c: 'M0 -3.6A3.6 3.6 0 1 1 0 3.6A3.6 3.6 0 1 1 0 -3.6Z',
  h: 'M-4.5 -1.2H0V-4L4.5 0L0 4V1.2H-4.5Z',
  u: 'M-4.5 -4.5H1V1H-4.5ZM-1 -1H4.5V4.5H-1Z',
  m: 'M0 -4.8L4.8 0L0 4.8L-4.8 0Z',
  v: 'M-4.5 -1.5H1V-4.5L4.5 0L1 4.5V1.5H-4.5Z',
  k: 'M-4.5 .4L-3 -1L-1.2 1L3.2 -3.8L4.6 -2.4L-1.2 3.8Z',
  x: 'M-4 -2.6L-2.6 -4L0 -1.4L2.6 -4L4 -2.6L1.4 0L4 2.6L2.6 4L0 1.4L-2.6 4L-4 2.6L-1.4 0Z',
  s: 'M-1.3 -4.5H1.3V-1.3H4.5V1.3H1.3V4.5H-1.3V1.3H-4.5V-1.3H-1.3Z',
};
let paths = null; // made at the first paint: Path2D is the browser's
const G = () =>
  (paths ??= Object.fromEntries(Object.entries(PATHS).map(([k, d]) => [k, new Path2D(d)])));
// kinds with a shape of their own; the others are written as their character (glyphOf)
const SHAPE = {
  'agent.started': 's',
  'agent.sent': 'p',
  'agent.answered': 'k',
  'agent.handoff': 'h',
  'agent.duplicated': 'u',
  'agent.removed': 'x',
  'agent.deleted': 'x',
  'agent.revived': 'v',
  'agent.continued': 'v',
  'agent.model': 'm',
  'agent.message': 'c',
};
const MCOL = { s: 'text', p: 'accent', k: 'd', h: 'q', u: 'b', x: 'e', v: 'muted', m: 'b', c: 'd' };

const MARK_GAP = 20; // pixels between two marks of a lane, and room for a count between them
const HALF = 5; // of a mark's width
const DIGIT = 5.5;

const clustered = new WeakMap(); // a lane's marks -> {level: clusters}
/** The marks of a lane as they are drawn at `pps` pixels per second. */
export function clustersOf(mk, pps) {
  const lv = Math.ceil(Math.log2(Math.max(1, MARK_GAP / pps)));
  let levels = clustered.get(mk);
  if (!levels) clustered.set(mk, (levels = {}));
  return (levels[lv] ||= clusterMarkers(mk, 2 ** lv));
}

const path = (B, key) => B[key] || (B[key] = new Path2D());

/** The state bars of one lane, added to the batches `B`. */
function bars(p, B, lane, by, sc) {
  const { view, w } = p;
  const bh = 12;
  const pps = sc.pxPerS;
  const seg = lane.seg;
  let c = null;
  let t0 = 0;
  let t1 = 0;
  const put = () => {
    if (!c) return;
    const x0 = sc.x(t0);
    const ww = Math.max(1, sc.x(t1) - x0);
    if (x0 + ww < 0 || x0 > w) return;
    if (c === 'i' || c === 'd') return path(B, c).rect(x0, by + bh / 2 - 1.5, ww, 3);
    path(B, c).rect(x0, by, ww, bh);
    if (c === 'q') {
      path(B, 'q2').moveTo(x0, by + 1);
      path(B, 'q2').lineTo(x0 + ww, by + 1);
    } else if (c === 'e' && ww > 7) {
      const e = path(B, 'e2');
      e.moveTo(x0 + 2, by + 3);
      e.lineTo(x0 + 8, by + bh - 3);
      e.moveTo(x0 + 8, by + 3);
      e.lineTo(x0 + 2, by + bh - 3);
    }
  };
  for (let i = Math.max(0, lastLE(seg, view.start)); i < seg.length && seg[i][0] < view.end; i++) {
    const s = seg[i];
    const e = s[0] + s[1];
    if (e < view.start) continue;
    if (c === s[2] && s[0] - t1 < 1.5 / pps) t1 = e;
    // a sliver of another colour between two bars of one colour is absorbed; different colours
    // never merge
    else if (
      c &&
      c !== s[2] &&
      e - s[0] < 2 / pps &&
      seg[i + 1] &&
      seg[i + 1][2] === c &&
      seg[i + 1][0] - t1 < 3 / pps
    ) {
      t1 = e;
      continue;
    } else {
      put();
      c = s[2];
      t0 = s[0];
      t1 = e;
    }
  }
  put();
}

/** The clustered marks of one lane, their counts written and their shapes batched. */
function marks(p, B, lane, my, sc) {
  const { ctx, colours: C, view } = p;
  const pps = sc.pxPerS;
  const shapes = G();
  const cl = clustersOf(lane.mk, pps);
  const pad = 8 / pps;
  const j0 = Math.max(0, lastLE(cl, view.start - pad));
  let j1 = j0;
  while (j1 < cl.length && cl[j1][0] <= view.end + pad) j1++;
  const mx = new DOMMatrix();
  for (let j = j0; j < j1; j++) {
    const m = cl[j];
    const x = sc.x(m[0]);
    const shape = SHAPE[m[1]];
    if (shape) {
      mx.e = x;
      mx.f = my;
      path(B, 'm' + shape).addPath(shapes[shape], mx);
    } else {
      ctx.fillStyle = C.text;
      ctx.textAlign = 'center';
      ctx.fillText(glyphOf(m[1], p.kinds).slice(0, 2), x, my);
      ctx.textAlign = 'left';
    }
    if (p.sel && p.sel.id && m[4].includes(p.sel.id)) B.sel = [x, my];
    const room = j + 1 < cl.length ? (cl[j + 1][0] - m[0]) * pps : Infinity;
    const count = String(m[3]);
    if (m[3] > 1 && room >= 1 + HALF * 2 + count.length * DIGIT) {
      ctx.fillStyle = C.text;
      ctx.font = '9px system-ui, sans-serif';
      ctx.fillText(count, x + HALF + 1, my);
      ctx.font = FONT;
    }
  }
}

function paintLane(p, B, lane, y, sc, cur) {
  const { ctx, colours: C, w, float } = p;
  bars(p, B, lane, y + (float ? 24 : 11), sc);
  if (cur) {
    ctx.strokeStyle = C.accent;
    ctx.lineWidth = 1.5;
    ctx.strokeRect(0.5, y + 1, w - 1, p.laneH - 2);
    ctx.lineWidth = 1;
  }
  marks(p, B, lane, y + (float ? 18 : 6), sc);
}

function flush(p, B) {
  const { ctx, colours: C } = p;
  const f = (k, style, alpha = 1) => {
    if (B[k]) {
      ctx.fillStyle = style;
      ctx.globalAlpha = alpha;
      ctx.fill(B[k]);
    }
  };
  f('i', C.i, 0.55);
  f('d', C.d, 0.9);
  for (const c of 'wbnqle') f(c, C[c]);
  f('n', p.pat.hatch);
  f('l', p.pat.dots);
  ctx.globalAlpha = 1;
  ctx.lineWidth = 2;
  ctx.setLineDash([4, 3]);
  if (B.q2) {
    ctx.strokeStyle = C.panel;
    ctx.stroke(B.q2);
  }
  ctx.setLineDash([]);
  if (B.e2) {
    ctx.strokeStyle = '#fff';
    ctx.lineWidth = 1.4;
    ctx.stroke(B.e2);
  }
  for (const t in MCOL) f('m' + t, C[MCOL[t]]);
  if (B.sel) {
    ctx.globalAlpha = 1;
    ctx.strokeStyle = C.accent;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.arc(B.sel[0], B.sel[1], 7, 0, 7);
    ctx.stroke();
  }
  ctx.globalAlpha = 1;
  ctx.lineWidth = 1;
}

/** Who was doing what in a folded section, as shares of one band. */
function density(p, lanes, y, sc, w) {
  const { ctx, colours: C } = p;
  const step = 3;
  const by = y + (p.float ? 11 : 6);
  const bh = 16;
  for (let x = 0; x < w; x += step) {
    const d = densityAt(lanes, sc.t(x + step / 2));
    let yy = by + bh;
    let n = 0;
    // idle and done agents do not exist here: the agents that are active share the full height
    for (const c of STATE_PRIORITY) if (c !== 'i' && c !== 'd') n += d[c] || 0;
    for (const c of STATE_PRIORITY) {
      const k = d[c];
      if (!k || c === 'i' || c === 'd') continue;
      const hh = Math.max(1.5, (bh * k) / n);
      yy -= hh;
      ctx.fillStyle = C[c];
      ctx.fillRect(x, yy, step, hh);
    }
    if (d.i || d.d) {
      ctx.fillStyle = C.i;
      ctx.globalAlpha = 0.45;
      ctx.fillRect(x, by + bh - 2, step, 2);
      ctx.globalAlpha = 1;
    }
  }
}

/** The rows from `scroll` down, `hh` pixels of them from `yo`. */
export function paintRows(p, sc, { w, hh, scroll, yo, cur }) {
  const { ctx, colours: C, rows, tops } = p;
  const [a, b] = rows.length ? visibleRows(tops, scroll, hh) : [0, -1];
  const B = {};
  ctx.save();
  ctx.beginPath();
  ctx.rect(0, yo, w, hh);
  ctx.clip();
  ctx.font = FONT;
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'left';
  ctx.lineWidth = 1;
  for (let i = a; i <= b; i++) {
    const r = rows[i];
    const y = yo + tops[i] - scroll;
    if (y > yo + hh || y + (r.k === 'lane' ? p.laneH : SEC_H) < yo) continue;
    if (r.k === 'lane') paintLane(p, B, r.lane, y, sc, i === cur);
    else if (r.k === 'sec') {
      if (!r.open) density(p, r.lanes, y, sc, w);
      else {
        ctx.fillStyle = C.line;
        ctx.fillRect(0, y + SEC_H - 1, w, 1);
      }
    }
  }
  flush(p, B);
  ctx.restore();
}

/**
 * The names written on the canvas itself, where there is no column for them: they stay at the
 * left edge, so they are painted on every frame and never into the bitmap.
 */
export function paintTitles(p, { hh, scroll, yo }) {
  const { ctx, colours: C, rows, tops } = p;
  if (!p.float || !rows.length) return;
  const [a, b] = visibleRows(tops, scroll, hh);
  ctx.save();
  ctx.beginPath();
  ctx.rect(0, yo, p.w, hh);
  ctx.clip();
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'left';
  for (let i = a; i <= b; i++) {
    const r = rows[i];
    const y = yo + tops[i] - scroll;
    if (y > yo + hh || y + p.laneH < yo) continue;
    ctx.font = r.k === 'sec' ? '600 ' + FONT : FONT;
    ctx.fillStyle = r.k === 'sec' ? C.text : C.muted;
    if (r.k === 'lane') ctx.fillText(p.title(r.lane), 6, y + 8);
    else if (r.k === 'sec') ctx.fillText(`${r.open ? '▾' : '▸'} ${r.name} · ${r.n}`, 6, y + 7);
    else ctx.fillText(`+${r.n} quiet: show`, 6, y + SEC_H / 2);
  }
  ctx.restore();
}

/**
 * Calls `fn` when the screen's pixel ratio changes: a window moved to another screen keeps its
 * size, so no resize says so. @returns {() => void} the way out
 */
export function onRatio(fn) {
  let query = null;
  const changed = () => {
    listen();
    fn();
  };
  function listen() {
    query?.removeEventListener('change', changed);
    query = matchMedia(`(resolution: ${devicePixelRatio}dppx)`);
    query.addEventListener('change', changed);
  }
  listen();
  return () => query.removeEventListener('change', changed);
}
