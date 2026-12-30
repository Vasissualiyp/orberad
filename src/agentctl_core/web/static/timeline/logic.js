// What the drawing of the timeline needs beyond scale.js and lanes.js: pure, no DOM, no clock
// (times are passed in). Times are epoch seconds; a drawn lane holds [t, dur, code] segments and
// [t, kind, id, count] marks.

import { layoutRows, GONE, UNGROUPED } from './lanes.js';

/** The display words of the server as the one-letter codes of the drawing. */
export const STATE_CODES = {
  working: 'w',
  background: 'b',
  needs_permission: 'n',
  waiting_input: 'q',
  done: 'd',
  idle: 'i',
  limited: 'l',
  error: 'e',
};
export const WORD_OF = Object.fromEntries(Object.entries(STATE_CODES).map(([w, c]) => [c, w]));
export const STATE_PRIORITY = 'neqlwbdi';
const BLOCKING = new Set(['needs_permission', 'waiting_input', 'error', 'limited', 'done', 'dead']);
const MAJOR_EV = new Set(['agent.started', 'agent.sent', 'agent.answered', 'agent.handoff']);
const pad = (n) => String(n).padStart(2, '0');

// ---- rows ----------------------------------------------------------------------------------

export const visibleRows = (tops, scrollTop, height) => {
  const n = tops.length - 1;
  let lo = 0;
  let hi = n;
  while (lo < hi) {
    const m = (lo + hi + 1) >> 1;
    if (tops[m] <= scrollTop) lo = m;
    else hi = m - 1;
  }
  let b = lo;
  while (b < n && tops[b + 1] < scrollTop + height) b++;
  return [Math.max(0, lo - 10), Math.min(n - 1, b + 10)];
};

export const rowTops = (rows, laneH, secH) => {
  const t = [0];
  for (const r of rows) t.push(t[t.length - 1] + (r.k === 'lane' ? laneH : secH));
  return t;
};

// ---- time helpers (callers pass the zone offset: minutes east of UTC) ----------------------

const local = (t, off = 0) => new Date((t + off * 60) * 1000);
export const clock = (t, off = 0) => {
  const d = local(t, off);
  return pad(d.getUTCHours()) + ':' + pad(d.getUTCMinutes());
};
export const clockS = (t, off = 0) => clock(t, off) + ':' + pad(local(t, off).getUTCSeconds());
export const dayKey = (t, off = 0) => local(t, off).toISOString().slice(0, 10);
export const stamp = (t, off = 0) => dayKey(t, off).slice(5) + ' ' + clock(t, off);
export const fmtDur = (s) =>
  s < 90
    ? Math.round(s) + 's'
    : s < 5400
      ? Math.round(s / 60) + 'm'
      : s < 172800
        ? (s / 3600).toFixed(s < 36000 ? 1 : 0).replace(/\.0$/, '') + 'h'
        : Math.round(s / 86400) + 'd';

export function dayLabel(day, nowDay) {
  const diff = Math.round((Date.parse(nowDay) - Date.parse(day)) / 86400000);
  if (diff === 0) return 'Today';
  if (diff === 1) return 'Yesterday';
  const names = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  return names[new Date(day + 'T00:00:00Z').getUTCDay()] + ' ' + day.slice(5);
}

// ---- lanes ----------------------------------------------------------------------------------

export function lastLE(a, t) {
  let lo = 0;
  let hi = a.length - 1;
  let r = -1;
  while (lo <= hi) {
    const m = (lo + hi) >> 1;
    if (a[m][0] <= t) {
      r = m;
      lo = m + 1;
    } else hi = m - 1;
  }
  return r;
}
export function segAt(seg, t) {
  const i = lastLE(seg, t);
  return i >= 0 && t < seg[i][0] + seg[i][1] ? seg[i][2] : null;
}
export function densityAt(lanes, t) {
  const o = {};
  for (const l of lanes) {
    const c = segAt(l.seg, t);
    if (c) o[c] = (o[c] || 0) + 1;
  }
  return o;
}

export function hit(lane, t, tolS) {
  const mk = lane.mk || [];
  const i = lastLE(mk, t);
  let best = null;
  let bd = tolS + 1e-9;
  for (const j of [i, i + 1]) {
    if (j >= 0 && j < mk.length && Math.abs(mk[j][0] - t) <= bd) {
      bd = Math.abs(mk[j][0] - t);
      best = mk[j];
    }
  }
  if (best) return best;
  const seg = lane.seg || [];
  const k = lastLE(seg, t);
  return k >= 0 && t < seg[k][0] + seg[k][1] + 1e-9 ? { seg: seg[k] } : null;
}

// what a place on a lane shows when several kinds meet there, most telling first
const IMPORTANT = [
  'agent.removed',
  'agent.deleted',
  'agent.started',
  'agent.handoff',
  'agent.duplicated',
  'agent.revived',
  'agent.continued',
  'agent.sent',
  'agent.answered',
  'agent.message',
  'x.',
  'agent.published',
  'agent.uploaded',
  'agent.model',
  'agent.renamed',
];
const rankOf = (kind) => {
  const at = IMPORTANT.indexOf(kind.startsWith('x.') ? 'x.' : kind);
  return at < 0 ? IMPORTANT.length : at;
};

/**
 * Marks closer than `gap` seconds become one, placed at the first of them, with the kind that
 * tells most and the count of all. Two that are given out are at least `gap` apart.
 * @returns [t, kind, id of the first mark of that kind, count, ids][]
 */
export function clusterMarkers(mk, gap) {
  const out = [];
  let last = null;
  for (const m of mk) {
    if (last && m[0] - last[0] < gap) {
      last[3] += m[3] || 1;
      last[4].push(m[2]);
      if (rankOf(m[1]) < rankOf(last[1])) [last[1], last[2]] = [m[1], m[2]];
    } else {
      last = [m[0], m[1], m[2], m[3] || 1, [m[2]]];
      out.push(last);
    }
  }
  return out;
}

const active = (l, a, b) =>
  l.seg.some((s) => s[0] < b && s[0] + s[1] > a && s[2] !== 'i' && s[2] !== 'd') ||
  l.mk.some((m) => m[0] >= a && m[0] <= b);

const first = (l) => (l.seg.length ? l.seg[0][0] : l.mk.length ? l.mk[0][0] : l.last || 0);
export const sectionOf = (l) => (l.gone ? GONE : (l.group ?? UNGROUPED));

/** Words a lane is found by: what its label and its card say. */
export function textOf(lane, card, groupName) {
  return [
    lane.ref,
    lane.host,
    groupName,
    card?.name,
    card?.title,
    card?.sid,
    card?.kind,
    card?.model,
    card?.cwd,
    card?.word,
    lane.title,
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase();
}

/**
 * The rows: section heads ({k: 'sec'}) and lanes ({k: 'lane'}) by group, the agents that did
 * nothing in [a, b] folded into one row, the newest activity first within a section.
 * @param {any[]} lanes drawn lanes
 * @param {{groups?: any[], collapsed?: Set<string>, filter?: string, text?: (l: any) => string,
 *   quiet?: boolean, byStart?: boolean, flat?: boolean, a?: number, b?: number}} o
 */
export function rowsOf(lanes, o = {}) {
  const act = [];
  const quiet = [];
  const q = String(o.filter || '')
    .trim()
    .toLowerCase();
  for (const l of lanes) {
    if (q && !(o.text ? o.text(l) : l.ref.toLowerCase()).includes(q)) continue;
    (o.quiet !== false && o.a != null && !active(l, o.a, o.b) ? quiet : act).push(l);
  }
  act.sort(o.byStart ? (x, y) => first(y) - first(x) : (x, y) => (y.last || 0) - (x.last || 0));
  // one group, machine or agent chosen: its lanes alone, with no section heads
  if (o.flat)
    return withQuiet(
      act.map((lane) => ({ k: 'lane', lane })),
      quiet,
    );
  const collapsed = o.collapsed ?? new Set();
  const secs = new Map();
  for (const l of act) {
    const id = sectionOf(l);
    if (!secs.has(id)) secs.set(id, []);
    secs.get(id).push(l);
  }
  const heads = /** @type {any[]} */ (layoutRows(act, { groups: o.groups }));
  const rows = /** @type {any[]} */ ([]).concat(
    ...heads.map((row) => {
      if (row.type === 'lane') {
        return collapsed.has(sectionOf(row.lane)) ? [] : [{ k: 'lane', lane: row.lane }];
      }
      const open = !collapsed.has(row.group);
      const held = secs.get(row.group);
      return [{ k: 'sec', id: row.group, name: row.name, n: row.count, open, lanes: held }];
    }),
  );
  return withQuiet(rows, quiet);
}

const withQuiet = (rows, quiet) =>
  quiet.length ? [...rows, { k: 'quiet', n: quiet.length }] : rows;

// ---- text ------------------------------------------------------------------------------------

export function tooltip(who, h, off = 0) {
  if (!h) return '';
  if (Array.isArray(h)) {
    return `${who} · ${h[1]}${h[3] > 1 ? ' ×' + h[3] : ''} · ${clock(h[0], off)}`;
  }
  const [t, d, c] = h.seg;
  return `${who} · ${WORD_OF[c] ?? c} · ${clock(t, off)} (${fmtDur(d)})`;
}

// ---- the Feed ----------------------------------------------------------------------------------

const isMajor = (e) =>
  e.kind === 'agent.state'
    ? BLOCKING.has(e.data?.to)
    : MAJOR_EV.has(e.kind) || e.kind.startsWith('x.');

/**
 * @param {any[]} events TimelineEvents of the server
 * @param {{all?: boolean, text?: string, off?: number, say?: (e: any) => string,
 *   find?: (e: any) => string}} [filters] `say` words an event, `find` what it is found by
 */
export function feedRows(events, filters = {}) {
  const off = filters.off || 0;
  const q = String(filters.text || '').toLowerCase();
  const cur = new Map();
  const rows = [];
  const at = new Map(events.map((e) => [e, Date.parse(e.ts) / 1000]));
  for (const e of events.slice().sort((a, b) => at.get(a) - at.get(b))) {
    if (e.kind === 'agent.state') cur.set(e.ref, STATE_CODES[e.data?.to] || null);
    if (!filters.all && !isMajor(e)) continue;
    const text = filters.say ? filters.say(e) : e.kind;
    const hay = `${text} ${filters.find ? filters.find(e) : (e.ref ?? '')}`.toLowerCase();
    if (q && !hay.includes(q)) continue;
    rows.push({ kind: 'event', t: at.get(e), ref: e.ref, e, text, rail: cur.get(e.ref) || null });
  }
  rows.reverse();
  const out = [];
  let day = null;
  for (const r of rows) {
    const d = dayKey(r.t, off);
    if (d !== day) {
      day = d;
      out.push({ kind: 'day', day: d, t: r.t });
    }
    out.push(r);
  }
  return out;
}
