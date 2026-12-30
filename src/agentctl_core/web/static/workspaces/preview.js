// Where a drag points, and what shows it: hit testing over the panes, the four edit-mode gutters and
// the live preview of a drop.

import { h } from '../kernel/dom.js';
import * as Z from './zones.js';

const SIDES = ['left', 'right', 'top', 'bottom'];
const NS = 'http://www.w3.org/2000/svg';

// A region is a div placed at its polygon's bounding box with an SVG polygon inside (no inline
// style strings: CSP).
const polyEl = () => {
  const s = document.createElementNS(NS, 'svg');
  s.setAttribute('class', 'wsz-svg');
  s.setAttribute('aria-hidden', 'true');
  s.setAttribute('preserveAspectRatio', 'none');
  s.append(document.createElementNS(NS, 'polygon'));
  return s;
};

const setPoly = (el, poly) => {
  const xs = poly.map((q) => q[0]);
  const ys = poly.map((q) => q[1]);
  const x0 = Math.min(...xs);
  const y0 = Math.min(...ys);
  const w = Math.max(...xs) - x0;
  const hh = Math.max(...ys) - y0;
  el.style.setProperty('left', `${x0}px`);
  el.style.setProperty('top', `${y0}px`);
  el.style.setProperty('width', `${w}px`);
  el.style.setProperty('height', `${hh}px`);
  const sv = el.querySelector('svg.wsz-svg');
  sv.setAttribute('viewBox', `0 0 ${w || 1} ${hh || 1}`);
  const points = poly.map((q) => `${(q[0] - x0).toFixed(1)},${(q[1] - y0).toFixed(1)}`);
  sv.firstChild.setAttribute('points', points.join(' '));
};

function padOf(host) {
  const cs = getComputedStyle(host);
  const f = (v) => parseFloat(v) || 0;
  return {
    l: f(cs.paddingLeft),
    r: f(cs.paddingRight),
    t: f(cs.paddingTop),
    b: f(cs.paddingBottom),
  };
}

/** The content box of `box`, inside the host's padding. */
function inner(box, p) {
  return { x: box.x + p.l, y: box.y + p.t, w: box.w - p.l - p.r, h: box.h - p.t - p.b };
}

/**
 * @param {HTMLElement} host the tiling area
 * @param {{panes: () => [string, HTMLElement][], blocked: () => boolean, empty: () => boolean}} view
 *   `panes` in reading order, `blocked` on a phone and read-only
 */
export function createPreview(host, view) {
  const gutEls = new Map(
    SIDES.map((side) => [
      side,
      h('div', { class: 'ws-gut', 'data-side': side, hidden: true }, polyEl()),
    ]),
  );
  const labEl = h('span', { class: 'wsz-lab' });
  const prevEl = h('div', { class: 'wsz-prev', hidden: true }, polyEl(), labEl);
  host.append(...gutEls.values(), prevEl);

  function layoutGutters() {
    const on = host.classList.contains('ws-edit');
    const r = host.getBoundingClientRect();
    if (on) host.style.setProperty('--ws-gut', `${Z.gutterSize(r.width, r.height)}px`);
    else host.style.removeProperty('--ws-gut');
    const area = { x: 0, y: 0, w: r.width, h: r.height };
    const polys = Z.gutterPolys(area, inner(area, padOf(host)));
    for (const [side, el] of gutEls) {
      el.hidden = !on;
      setPoly(el, polys[side]);
      if (!on) el.classList.remove('on');
    }
  }

  function hitAt(x, y) {
    if (view.blocked()) return null;
    const rect = host.getBoundingClientRect();
    if (x < rect.left || x > rect.right || y < rect.top || y > rect.bottom) return null;
    if (view.empty()) return { to: null, zone: 'center', empty: true };
    const area = { x: rect.left, y: rect.top, w: rect.width, h: rect.height };
    if (host.classList.contains('ws-edit')) {
      const side = Z.gutterAt(area, inner(area, padOf(host)), x, y);
      if (side) return { to: null, zone: side, gutter: true };
    }
    for (const [id, el] of view.panes()) {
      const r = el.getBoundingClientRect();
      if (!(r.width > 0) || !(r.height > 0)) continue;
      const zone = Z.zoneAt({ x: r.left, y: r.top, w: r.width, h: r.height }, x, y);
      if (zone) return { to: id, zone };
    }
    return null;
  }

  function showPreview(plan, hit) {
    for (const [side, el] of gutEls) {
      el.classList.toggle('on', Boolean(plan && hit?.gutter && hit.zone === side));
    }
    if (!plan) {
      prevEl.hidden = true;
      prevEl.classList.remove('full');
      labEl.textContent = '';
      delete prevEl.dataset.act;
      delete prevEl.dataset.zone;
      return;
    }
    const hr = host.getBoundingClientRect();
    const area = { x: 0, y: 0, w: hr.width, h: hr.height };
    const byId = new Map(view.panes());
    const rectOf = (id) => {
      const el = byId.get(id);
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { x: r.left - hr.left, y: r.top - hr.top, w: r.width, h: r.height };
    };
    const geo = { content: inner(area, padOf(host)), area, rectOf };
    const shape = Z.previewShape(plan, hit, geo);
    if (!shape) return showPreview(null);
    prevEl.hidden = false;
    setPoly(prevEl, shape.points);
    prevEl.dataset.act = plan.act;
    prevEl.dataset.zone = plan.zone;
    prevEl.classList.toggle('full', plan.act === 'full');
    labEl.textContent = plan.label ?? '';
  }

  const resize = globalThis.ResizeObserver
    ? new ResizeObserver(() => host.classList.contains('ws-edit') && layoutGutters())
    : null;
  resize?.observe(host, { box: 'border-box' });

  return {
    hitAt,
    showPreview,
    layoutGutters,
    destroy() {
      resize?.disconnect();
      for (const el of [...gutEls.values(), prevEl]) el.remove();
    },
  };
}
