// The History tab of one agent's chat: seven days of its lane as a strip, and its events.

import { loadCss } from '../kernel/css.js';
import { h } from '../kernel/dom.js';
import { now } from '../kernel/time.js';
import { adapt, createData, unavailable } from './data.js';
import { createFeed } from './feed.js';
import { openAt } from './side.js';
import { coloursFrom, onRatio } from './paint.js';
import { mergeLive } from './lanes.js';
import { pickRes, scale } from './scale.js';
import { dayKey } from './logic.js';

const WEEK = 7 * 86400;
const DAY = 86400;
const LABEL_PX = 46; // what a day's label takes, with a little air

/** The strip: day ticks, marks of what was sent above, the state bars below. */
function paintStrip(canvas, lane, view, colours, height) {
  const w = canvas.clientWidth || 600;
  const dpr = Math.min(3, window.devicePixelRatio || 1);
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(height * dpr);
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const sc = scale(view, w);
  const off = -new Date().getTimezoneOffset() * 60;
  ctx.fillStyle = colours.line2;
  for (let t = Math.ceil((view.start + off) / DAY) * DAY - off; t < view.end; t += DAY) {
    ctx.fillRect(Math.round(sc.x(t)), 0, 1, height);
  }
  if (!lane) return;
  const bar = Math.round(height * 0.44);
  const top = height - bar - 3;
  for (const [t, d, c] of lane.seg) {
    const thin = c === 'i' || c === 'd';
    ctx.fillStyle = colours[c] || colours.i;
    ctx.globalAlpha = c === 'i' ? 0.5 : 1;
    ctx.fillRect(
      sc.x(t),
      thin ? top + bar / 2 - 1.5 : top,
      Math.max(1, d * sc.pxPerS),
      thin ? 3 : bar,
    );
  }
  ctx.globalAlpha = 1;
  ctx.fillStyle = colours.accent;
  for (const m of lane.mk) {
    if (m[1] === 'agent.sent') ctx.fillRect(sc.x(m[0]) - 1, 3, 2, top - 6);
  }
}

const summed = (lane) => {
  const sent = lane.mk.reduce((n, m) => n + (m[1] === 'agent.sent' ? m[3] : 0), 0);
  const worked = lane.seg.reduce((s, x) => s + (x[2] === 'w' ? x[1] : 0), 0) / 3600;
  return `7 days: ${sent} sent · ${worked.toFixed(1)} h working`;
};

/** @param {HTMLElement} el the slot @param {any} ctx of the chat */
export function mountHistory(el, ctx) {
  const { ref, sdk } = ctx;
  const data = createData({ sdk, scope: () => ref });
  const height = ctx.phone ? 24 : 32;
  const canvas = h('canvas', {
    class: 'tl-strip',
    role: 'img',
    'aria-label': 'Last 7 days of this agent',
  });
  const sum = h('p', { class: 'tl-hsum' });
  const days = h('div', { class: 'tl-days', 'aria-hidden': 'true' });
  const list = h('div', { class: 'tl-feed' });
  const root = h('div', { class: 'phist scroll' }, canvas, days, sum, list);
  el.append(root);
  let raw = null;
  let dead = false;

  const open = async (ts) => {
    ctx.chat.openTab('conversation');
    await openAt({ sdk, data }, ref, ts);
  };

  function paint() {
    if (dead || !raw || !canvas.clientWidth) return;
    const view = { start: raw.start, end: raw.end };
    const lane = adapt(raw).find((l) => l.ref === ref);
    paintStrip(canvas, lane, view, coloursFrom(el), height);
    const sc = scale(view, 100);
    const labels = [];
    // in a narrow pane every second or third day is named, counting back from the newest
    const every = Math.max(1, Math.ceil((7 * LABEL_PX) / canvas.clientWidth));
    for (let k = 6; k >= 0; k -= every) {
      const t = view.end - (6.5 - k) * DAY;
      const label = h('span', {}, dayKey(t, -new Date().getTimezoneOffset()).slice(5));
      label.style.setProperty('left', `max(1.7rem, ${sc.x(t)}%)`); // not cut at the edge
      labels.push(label);
    }
    days.replaceChildren(...labels);
    sum.textContent = lane ? summed(lane) : '7 days: nothing recorded';
  }

  async function load() {
    const end = now() / 1000;
    try {
      const view = { start: end - WEEK, end };
      raw = await data.lanes(view, pickRes(WEEK, (canvas.clientWidth || 600) / 2));
      paint();
    } catch (error) {
      if (!dead) sum.textContent = unavailable(error);
    }
  }

  canvas.addEventListener('click', (event) => {
    if (!raw) return;
    const r = canvas.getBoundingClientRect();
    void open(scale({ start: raw.start, end: raw.end }, r.width).t(event.clientX - r.left));
  });

  const feed = createFeed(list, {
    sdk,
    data,
    scope: ref,
    filter: () => '',
    all: () => false,
    onOpen: (row) => void open(row.t),
    onError: (message) => {
      if (message) sum.textContent = message;
    },
  });
  root.dataset.ref = ref;
  // painted when it is first seen and again when its width changes
  const resize = globalThis.ResizeObserver ? new ResizeObserver(paint) : null;
  resize?.observe(canvas);
  void loadCss('css/timeline-panels.css').then(() => {
    if (!dead) void load();
  });
  feed.update(ref);
  const theme = new MutationObserver(paint);
  theme.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  const unratio = onRatio(paint);

  return {
    update(card) {
      if (!raw || !card) return;
      const merged = mergeLive(
        { ...raw, end: Math.max(raw.end, now() / 1000) },
        card,
        now() / 1000,
      );
      if (merged.lanes !== raw.lanes) {
        raw = merged;
        paint();
      }
    },
    destroy() {
      dead = true;
      resize?.disconnect();
      theme.disconnect();
      unratio();
      feed.destroy();
      root.remove();
    },
  };
}
