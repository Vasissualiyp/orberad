// The layers of the timeline's canvas: grid, rows, selection, the present line, the scroll thumb
// and the axis. The rows are kept in a bitmap of their own, so that panning only blits it.

import { axisTicks, scale } from './scale.js';
import { paintRows, paintTitles, SEC_H } from './paint.js';

export const AXIS_H = 26;
export { SEC_H };

const offset = () => -new Date().getTimezoneOffset();

/**
 * The rows are painted into an offscreen bitmap twice as wide as the view (and a few lanes
 * taller); a pan or a small scroll only blits it. While a wheel or pinch zoom goes on the rows
 * are painted straight onto the canvas as vectors (a stretched bitmap would blur); the bitmap is
 * rebuilt by the next pan.
 */
function rowsLayer(p, sc) {
  const { ctx, view, w, dpr } = p;
  const pps = sc.pxPerS;
  const m = 4 * p.laneH;
  let c = p.cache;
  const same =
    c &&
    c.ver === p.ver &&
    c.dpr === Math.min(dpr, 2) &&
    c.h === p.plotH + 2 * m &&
    c.w === Math.round(w * 2);
  const near = c && Math.abs(c.pps / pps - 1) < 1e-6;
  const covers =
    same &&
    near &&
    view.start >= c.since &&
    view.end <= c.until &&
    Math.abs(p.scroll - c.scroll) <= m;
  if (!covers) {
    if (same && !near && p.clock() - p.zoomAt < 200) {
      paintRows(p, sc, { w, hh: p.plotH, scroll: p.scroll, yo: AXIS_H, cur: -1 });
      return;
    }
    const cd = Math.min(dpr, 2);
    const span = view.end - view.start;
    const since = view.start - span / 2;
    const W = Math.round(w * 2);
    const HH = p.plotH + 2 * m;
    if (!c || c.cv.width !== W * cd || c.cv.height !== HH * cd) {
      c = { cv: p.canvas() };
      c.cv.width = W * cd;
      c.cv.height = HH * cd;
    }
    Object.assign(c, { ver: p.ver, dpr: cd, pps, since, until: since + W / pps, w: W, h: HH });
    c.scroll = p.scroll;
    c.top = p.scroll - m;
    const off = { ...p, ctx: c.cv.getContext('2d'), view: { start: since, end: c.until }, w: W };
    off.sel = null;
    off.ctx.setTransform(cd, 0, 0, cd, 0, 0);
    off.ctx.clearRect(0, 0, W, HH);
    paintRows(off, scale(off.view, W), { w: W, hh: HH, scroll: c.top, yo: 0, cur: -1 });
    p.cache = c;
  }
  c = p.cache;
  if (!c) return;
  const k = c.cv.width / c.w;
  const t0 = Math.max(view.start, c.since);
  const t1 = Math.min(view.end, c.until);
  if (t1 <= t0) return;
  const sy = (p.scroll - c.top) * k;
  ctx.drawImage(
    c.cv,
    (t0 - c.since) * c.pps * k,
    sy,
    (t1 - t0) * c.pps * k,
    p.plotH * k,
    sc.x(t0),
    AXIS_H,
    (t1 - t0) * pps,
    p.plotH,
  );
}

/** The keyboard's row and the chosen time: the dashed line, and a ring on the chosen mark. */
function selection(p, sc) {
  const { ctx, colours: C, w, height } = p;
  const top = p.cur == null ? null : p.tops[p.cur];
  if (top != null) {
    ctx.strokeStyle = C.accent;
    ctx.lineWidth = 1.5;
    ctx.save();
    ctx.beginPath();
    ctx.rect(0, AXIS_H, w, p.plotH);
    ctx.clip();
    const h = p.rows[p.cur].k === 'lane' ? p.laneH : SEC_H;
    ctx.strokeRect(1, AXIS_H + top - p.scroll + 1, w - 2, h - 2);
    ctx.restore();
    ctx.lineWidth = 1;
  }
  const s = p.sel;
  if (!s || s.t == null) return;
  const x = Math.round(sc.x(s.t)) + 0.5;
  if (x >= 0 && x <= w) {
    ctx.strokeStyle = C.accent;
    ctx.setLineDash([3, 3]);
    ctx.beginPath();
    ctx.moveTo(x, AXIS_H);
    ctx.lineTo(x, height);
    ctx.stroke();
    ctx.setLineDash([]);
  }
  const i = p.rows.findIndex((r) => r.k === 'lane' && r.lane.ref === s.ref);
  if (i < 0 || !s.id) return;
  ctx.strokeStyle = C.accent;
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.arc(x - 0.5, AXIS_H + p.tops[i] - p.scroll + (p.float ? 18 : 6), 7, 0, 7);
  ctx.stroke();
  ctx.lineWidth = 1;
}

/**
 * One frame.
 * @param {any} ctx a 2D context
 * @param {{view: {start: number, end: number}, w: number, height: number, plotH: number,
 *   dpr: number, rows: any[], tops: number[], total: number, scroll: number, laneH: number,
 *   float: boolean, colours: any, pat: any, cur: number|null, sel: any, res: number, ver: number,
 *   zoomAt: number, cache: any, ctx?: any, now: number, clock: () => number, canvas: () => any,
 *   title: (lane: any) => string}} p what the instance paints with
 */
export function draw(ctx, p) {
  const { view, w, height, dpr, colours: C } = p;
  p.ctx = ctx;
  const sc = scale(view, w);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, height);
  ctx.font = '11px system-ui, sans-serif';
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'left';
  ctx.lineWidth = 1;
  const ticks = axisTicks(view, w, offset(), 84);
  for (const k of ticks) {
    const x = Math.round(sc.x(k.t)) + 0.5;
    ctx.strokeStyle = k.major ? C.line2 : C.line;
    ctx.beginPath();
    ctx.moveTo(x, k.major ? 0 : AXIS_H - 6);
    ctx.lineTo(x, height);
    ctx.stroke();
  }
  rowsLayer(p, sc);
  paintTitles(p, { hh: p.plotH, scroll: p.scroll, yo: AXIS_H });
  selection(p, sc);
  const nx = sc.x(p.now);
  if (nx >= 0 && nx <= w + 1) {
    ctx.strokeStyle = C.accent;
    ctx.globalAlpha = 0.8;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(nx, 0);
    ctx.lineTo(nx, height);
    ctx.stroke();
    ctx.globalAlpha = 1;
    ctx.lineWidth = 1;
  }
  if (p.total > p.plotH) {
    const th = Math.max(24, (p.plotH * p.plotH) / p.total);
    const ty = AXIS_H + (p.scroll / (p.total - p.plotH)) * (p.plotH - th);
    ctx.fillStyle = C.line2;
    ctx.fillRect(w - 4, ty, 3, th);
  }
  ctx.fillStyle = C.panel;
  ctx.fillRect(0, 0, w, AXIS_H);
  ctx.fillStyle = C.line2;
  ctx.fillRect(0, AXIS_H - 1, w, 1);
  for (const k of ticks) {
    const x = sc.x(k.t);
    if (x > 2 && x < w - 30) {
      ctx.fillStyle = k.major ? C.text : C.muted;
      ctx.fillText(k.label, x + 4, AXIS_H / 2);
    }
  }
}
