// What one timeline is set to, and how that is kept: in the pane, or for the page on this device.

import { now } from '../kernel/time.js';
import { MAX_SPAN, PRESETS, panView } from './scale.js';

const DAY = 86400;
export const seconds = () => now() / 1000;

/** The kept state, with what is missing filled in. */
export function normalised(state = {}) {
  const span = Number(state.span) > 0 ? Math.min(Number(state.span), MAX_SPAN) : DAY;
  return {
    scope: typeof state.scope === 'string' && state.scope ? state.scope : null,
    span,
    chosen: Number(state.span) > 0, // a range the person chose; else it follows the history's age
    end: Number(state.end) > 0 ? Number(state.end) : null,
    collapsed: Array.isArray(state.collapsed) ? state.collapsed.map(String) : [],
    filter: typeof state.filter === 'string' ? state.filter : '',
    quiet: state.quiet !== false,
    byStart: state.byStart === true,
  };
}

export function current(p) {
  return {
    scope: p.scope,
    span: p.chosen ? Math.round(p.view.end - p.view.start) : undefined,
    end: p.chosen && !p.follow ? Math.round(p.view.end) : null,
    collapsed: [...p.collapsed].sort(),
    filter: p.filter,
    quiet: p.quiet,
    byStart: p.byStart,
  };
}

/** Kept in the pane, or for the page on this device; written when it has settled. */
export function save(p) {
  clearTimeout(p.saving);
  p.saving = setTimeout(() => {
    const state = current(p);
    const made = JSON.stringify(state);
    if (made === p.saved) return;
    p.saved = made;
    p.store(state);
  }, 300);
}

export function apply(p, state) {
  const s = normalised(state);
  p.scope = s.scope;
  p.collapsed = new Set(s.collapsed);
  p.filter = s.filter;
  p.quiet = s.quiet;
  p.byStart = s.byStart;
  p.chosen = s.chosen;
  p.follow = s.end === null;
  p.ahead = 0;
  const end = s.end ?? seconds();
  p.view = panView({ start: end - s.span, end }, 0, seconds());
}

/** The smallest preset that holds a history whose oldest event is at `since`; null without one. */
export function fitted(since, t = seconds()) {
  if (!(Number(since) > 0)) return null;
  const age = t - Number(since);
  const spans = Object.values(PRESETS);
  return spans.find((span) => span >= age) ?? spans.at(-1);
}
