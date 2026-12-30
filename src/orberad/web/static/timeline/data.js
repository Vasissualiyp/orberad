// What the timeline asks the server, the adapter from its lanes answer to the shape the drawing
// uses, and the last answer of a scope, kept so that the next open paints at once.

import { STATE_CODES } from './logic.js';

const FEED_SPAN = 399 * 86400; // the server takes no window longer than 400 days
const KEEP_MS = 3600e3;
const KEEP_BYTES = 400e3;

export const iso = (t) => new Date(t * 1000).toISOString();

// ref -> the last known title, for the agents that have no card
export const titles = new Map();

export function remember(found) {
  for (const [ref, title] of Object.entries(found ?? {})) if (title) titles.set(ref, title);
}

// by the server's arrays, which a live update leaves in place when it changes nothing
const segsOf = new WeakMap();
const marksOf = new WeakMap();

function segments(segs, start) {
  let made = segsOf.get(segs);
  if (!made || made.start !== start) {
    made = segs.map(([at, dur, word]) => [at + start, dur, STATE_CODES[word] ?? 'i']);
    made.start = start;
    segsOf.set(segs, made);
  }
  return made;
}

function marks(list, start) {
  let made = marksOf.get(list);
  if (!made || made.start !== start) {
    made = list.map(([at, kind, count, id]) => [at + start, kind, id, count || 1]);
    made.start = start;
    marksOf.set(list, made);
  }
  return made;
}

/** The server's lanes object with absolute times and the drawing's codes. */
export function adapt(raw) {
  remember(Object.fromEntries(raw.lanes.map((lane) => [lane.ref, lane.title])));
  return raw.lanes.map((lane) => {
    const seg = segments(lane.segs, raw.start);
    const mk = marks(lane.marks, raw.start);
    const tail = seg[seg.length - 1];
    return {
      ref: lane.ref,
      host: lane.host,
      title: lane.title ?? '',
      group: lane.group,
      gone: Boolean(lane.gone),
      seg,
      mk,
      last: Math.max(tail ? tail[0] + tail[1] : 0, mk.length ? mk[mk.length - 1][0] : 0),
    };
  });
}

const keyOf = (scope) => 'orberad.tl:' + (scope ?? '');

export function cached(scope) {
  try {
    const c = JSON.parse(sessionStorage.getItem(keyOf(scope)) || 'null');
    if (c && c.d && Date.now() - c.at < KEEP_MS && c.d.res) return c.d;
  } catch {
    /* storage may be off */
  }
  return null;
}

export function keep(scope, d) {
  try {
    const j = JSON.stringify(d);
    if (j.length < KEEP_BYTES) {
      sessionStorage.setItem(keyOf(scope), JSON.stringify({ at: Date.now(), d }));
    }
  } catch {
    /* full or off */
  }
}

export const unavailable = (e) =>
  e.status === 501 || e.status === 404
    ? 'This server has no history.'
    : 'Could not load the history: ' + (e.message || e);

/** @param {{sdk: any, scope?: () => string|null}} parts */
export function createData({ sdk, scope = () => null }) {
  return {
    /** @param {{start: number, end: number}} win */
    lanes(win, res, of = scope()) {
      return sdk.api.get('/api/history/lanes', {
        scope: of,
        start: iso(win.start),
        end: iso(win.end),
        res,
      });
    },
    /** Newest first. @param {{scope?: string|null, start: number, end: number,
     *   cursor?: string, limit?: number}} q */
    events({ scope: of = scope(), start, end, cursor, limit = 100 }) {
      const query = { scope: of, start: iso(start), end: iso(end), cursor, limit };
      return sdk.api.get('/api/history', query);
    },
    /** The page of a feed before `cursor`. */
    feed(now, cursor, of = scope()) {
      const query = { scope: of, start: now - FEED_SPAN, end: now + 60, cursor };
      return this.events(query).then((page) => (remember(page.titles), page));
    },
    turnAt(ref, ts) {
      return sdk.api.get('/api/history/turn', { ref, ts: iso(ts) });
    },
  };
}
