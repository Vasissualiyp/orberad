// Mouse, wheel and touch on the timeline's canvas.

import { panView, scale, zoomView } from './scale.js';
import { AXIS_H } from './draw.js';
import { hit, tooltip } from './logic.js';
import { clustersOf } from './paint.js';

/** The row under y (canvas coordinates), -1 outside the rows. */
function rowAt(p, y) {
  const yy = y - AXIS_H + p.scroll;
  let lo = 0;
  let hi = p.rows.length - 1;
  if (yy < 0 || yy >= p.total) return -1;
  while (lo < hi) {
    const m = (lo + hi + 1) >> 1;
    if (p.tops[m] <= yy) lo = m;
    else hi = m - 1;
  }
  return lo;
}

export function pick(p, px, py) {
  const i = rowAt(p, py);
  if (py < AXIS_H || i < 0) return null;
  const row = p.rows[i];
  const sc = scale(p.view, p.w);
  const t = sc.t(px);
  const tol = 8 / sc.pxPerS;
  if (row.k === 'lane') {
    const drawn = { seg: row.lane.seg, mk: clustersOf(row.lane.mk, sc.pxPerS) };
    return { i, row, t, lane: row.lane, hit: hit(drawn, t, tol) };
  }
  return { i, row, t };
}

function tip(p, text, at) {
  const el = p.tip;
  if (!text) {
    el.hidden = true;
    return;
  }
  el.textContent = text;
  el.hidden = false;
  const left = Math.max(2, Math.min(at[0] + 14, p.w - el.offsetWidth - 4));
  el.style.setProperty('left', `${left}px`);
  el.style.setProperty('top', `${Math.max(AXIS_H, at[1] + 14)}px`);
}

function hover(p, at) {
  const k = pick(p, ...at);
  p.cv.classList.toggle('hot', Array.isArray(k?.hit));
  if (!k?.hit) return tip(p);
  tip(p, tooltip(p.info(k.lane).name, k.hit, p.offset()), at);
}

function wheel(p, e) {
  e.preventDefault();
  const x = e.clientX - p.cv.getBoundingClientRect().left;
  const sc = scale(p.view, p.w);
  if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
    p.setView(panView(p.view, (e.deltaX || e.deltaY) / sc.pxPerS, p.seconds()), false);
    return;
  }
  p.zoomAt = performance.now();
  const factor = Math.exp(e.deltaY * (e.ctrlKey ? 0.01 : 0.0016));
  p.setView(zoomView(p.view, factor, sc.t(x), p.seconds()), false);
}

/** Two fingers: the range as wide as their distance says, around the time between them. */
function pinchTo(p, pinch, a, b) {
  const d = Math.hypot(a[0] - b[0], a[1] - b[1]);
  const sc = scale(pinch.view, p.w);
  p.zoomAt = performance.now();
  const mid = sc.t((a[0] + b[0]) / 2);
  p.setView(zoomView(pinch.view, pinch.d / Math.max(1, d), mid, p.seconds()), false);
}

/**
 * @param {any} p the instance: its canvas, tip, view, rows and what the gestures call
 */
export function wire(p) {
  const cv = p.cv;
  const ptrs = new Map();
  let drag = null;
  let pinch = null;
  const pos = (e) => {
    const r = cv.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  };
  const stop = () => {
    drag = null;
    cv.classList.remove('drag');
  };
  cv.addEventListener('wheel', (e) => wheel(p, e), { passive: false });
  cv.addEventListener('pointerdown', (e) => {
    cv.setPointerCapture(e.pointerId);
    p.grab();
    const at = pos(e);
    ptrs.set(e.pointerId, at);
    if (ptrs.size === 2) {
      const [a, b] = [...ptrs.values()];
      pinch = { d: Math.hypot(a[0] - b[0], a[1] - b[1]), view: p.view };
      drag = null;
    } else drag = { x: at[0], y: at[1], x0: at[0], y0: at[1], moved: false };
    tip(p);
  });
  cv.addEventListener('pointermove', (e) => {
    const at = pos(e);
    if (ptrs.has(e.pointerId)) ptrs.set(e.pointerId, at);
    if (pinch && ptrs.size === 2) return pinchTo(p, pinch, ...ptrs.values());
    if (drag) {
      if (!drag.moved && Math.hypot(at[0] - drag.x0, at[1] - drag.y0) > 4) {
        drag.moved = true;
        cv.classList.add('drag');
      }
      if (!drag.moved) return;
      const sc = scale(p.view, p.w);
      p.setView(panView(p.view, -(at[0] - drag.x) / sc.pxPerS, p.seconds()), false);
      p.scrollBy(-(at[1] - drag.y));
      drag.x = at[0];
      drag.y = at[1];
    } else if (e.pointerType === 'mouse') hover(p, at);
  });
  cv.addEventListener('pointerup', (e) => {
    ptrs.delete(e.pointerId);
    if (pinch) {
      if (ptrs.size < 2) pinch = null;
      stop();
      return;
    }
    const d = drag;
    stop();
    if (d && !d.moved) p.click(pick(p, ...pos(e)));
  });
  // no click made of a tap may follow onto what the tap opened
  cv.addEventListener('touchend', (e) => {
    if (e.cancelable) e.preventDefault();
  });
  cv.addEventListener('pointercancel', (e) => {
    ptrs.delete(e.pointerId);
    pinch = null;
    stop();
  });
  cv.addEventListener('pointerleave', () => tip(p));
  cv.addEventListener('dblclick', (e) => {
    const k = pick(p, ...pos(e));
    if (k?.lane) p.openConversation({ lane: k.lane, t: k.hit?.[0] ?? k.t });
  });
  p.labels.addEventListener(
    'wheel',
    (e) => {
      e.preventDefault();
      p.scrollBy(e.deltaY);
    },
    { passive: false },
  );
}
