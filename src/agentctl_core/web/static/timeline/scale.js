// The time axis of the timeline: a view is {start, end} in epoch seconds. Pure.

export const MIN_SPAN = 300;
export const MAX_SPAN = 400 * 86400;
export const PRESETS = { '1h': 3600, '24h': 86400, '7d': 604800, '30d': 2592000 };
export const RES_STEPS = [10, 60, 300, 900, 3600, 10800, 21600, 86400];

const MAX_BUCKETS = 1500;
const AHEAD = 0.05; // how much of the span may lie after now
const DAY = 86400;
const TICK_STEPS = [60, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200].concat(
  [1, 2, 7, 14, 30, 60, 90, 180].map((days) => days * DAY),
);
const MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' ');

export function pickRes(span, widthPx) {
  const most = Math.max(1, Math.min(MAX_BUCKETS, widthPx));
  return RES_STEPS.find((step) => span / step <= most) ?? RES_STEPS[RES_STEPS.length - 1];
}

export function scale(view, widthPx) {
  const pxPerS = widthPx / (view.end - view.start);
  return {
    pxPerS,
    x: (t) => (t - view.start) * pxPerS,
    t: (x) => view.start + x / pxPerS,
  };
}

const bounded = (start, span, now) => {
  const end = Math.min(start + span, now + span * AHEAD);
  return { start: end - span, end };
};

/** `factor` multiplies the span: below 1 zooms in. The time `atT` stays where it is. */
export function zoomView(view, factor, atT, now) {
  const span = view.end - view.start;
  const next = Math.min(MAX_SPAN, Math.max(MIN_SPAN, span * factor));
  return bounded(atT - ((atT - view.start) / span) * next, next, now);
}

export function panView(view, dt, now) {
  return bounded(view.start + dt, view.end - view.start, now);
}

export function followNow(view, now) {
  return { start: now - (view.end - view.start), end: now };
}

/** `loaded` is {start, end, res} as asked for. */
export function needFetch(loaded, view, res) {
  if (!loaded) return true;
  const slack = (view.end - view.start) / 4;
  return view.start < loaded.start - slack || view.end > loaded.end + slack || res < loaded.res;
}

export function loadWindow(view, now) {
  const pad = (view.end - view.start) / 2;
  const end = Math.min(view.end + pad, now + 60);
  return { start: Math.max(view.start - pad, end - MAX_SPAN), end };
}

const two = (n) => String(n).padStart(2, '0');

/** Ticks on round local times; `tzOffsetMin` is minutes east of UTC. */
export function axisTicks(view, widthPx, tzOffsetMin, minPx = 80) {
  const { pxPerS } = scale(view, widthPx);
  const step = TICK_STEPS.find((s) => s * pxPerS >= minPx) ?? TICK_STEPS[TICK_STEPS.length - 1];
  const shift = tzOffsetMin * 60;
  const ticks = [];
  for (let at = Math.ceil((view.start + shift) / step) * step; at <= view.end + shift; at += step) {
    const date = new Date(at * 1000);
    const major = at % DAY === 0;
    const label = major
      ? `${MONTHS[date.getUTCMonth()]} ${date.getUTCDate()}`
      : `${two(date.getUTCHours())}:${two(date.getUTCMinutes())}`;
    ticks.push({ t: at - shift, label, major });
  }
  return ticks;
}
