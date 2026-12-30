// The lanes of the timeline: rows, hit tests, live updates and words. Pure.
//
// A lanes object is {start, end, res, lanes: [{ref, host, group, gone, segs, marks}]}. A segment
// is [offset, duration, word] and a mark [offset, kind, count, firstId], offsets in seconds
// from `start` and in order.

export const LANE_PX = 24;
export const HEAD_PX = 28;
export const LABEL_PX = 220;
export const GLYPH = {
  'agent.started': '▸',
  'agent.sent': '●',
  'agent.answered': '√',
  'agent.handoff': '⇢',
  'agent.duplicated': '⧉',
  'agent.removed': '×',
  'agent.deleted': '×',
  'agent.revived': '↪',
  'agent.continued': '↪',
  'agent.model': '◆',
  'agent.renamed': '≈',
  'agent.uploaded': '+',
  'agent.published': '+',
  'group.changed': '◇',
  'host.up': '▲',
  'host.down': '▼',
  'agent.message': '•',
};
export const NEUTRAL = '·';
export const UNGROUPED = '__none';
export const GONE = '__gone';
const SUMMARY_MAX = 160;

export function glyphOf(kind, pluginGlyphs = {}) {
  const own = (table) => (Object.hasOwn(table, kind) ? table[kind] : undefined);
  return own(GLYPH) || own(pluginGlyphs) || NEUTRAL;
}

const sectionKey = (lane) => (lane.gone ? GONE : (lane.group ?? UNGROUPED));

/** Section heads and lanes with their `y`. `groups` are the fleet's group rows {id, name};
 * `collapsed` holds group ids, UNGROUPED or GONE. */
export function layoutRows(lanes, { groups = [], collapsed = new Set(), filter = '' } = {}) {
  const names = new Map(groups.map((g) => [g.id, g.name]));
  names.set(UNGROUPED, 'Ungrouped').set(GONE, 'Removed agents');
  const wanted = filter.trim().toLowerCase();
  const sections = new Map();
  for (const lane of Array.isArray(lanes) ? lanes : lanes.lanes) {
    const key = sectionKey(lane);
    const text = `${lane.ref} ${names.get(key) ?? key}`.toLowerCase();
    if (wanted && !text.includes(wanted)) continue;
    if (!sections.has(key)) sections.set(key, []);
    sections.get(key).push(lane);
  }
  const last = (key) => (key === GONE ? 2 : key === UNGROUPED ? 1 : 0);
  const name = (key) => names.get(key) ?? key;
  const keys = [...sections.keys()].sort(
    (a, b) => last(a) - last(b) || name(a).localeCompare(name(b)) || a.localeCompare(b),
  );
  const rows = [];
  let y = 0;
  for (const key of keys) {
    const held = sections.get(key);
    rows.push({ type: 'head', group: key, name: name(key), count: held.length, y });
    y += HEAD_PX;
    if (collapsed.has(key)) continue;
    for (const lane of held) {
      rows.push({ type: 'lane', lane, y });
      y += LANE_PX;
    }
  }
  return rows;
}

/** The first index whose item fails `before`; items that pass come first. */
function search(items, before) {
  let low = 0;
  let high = items.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if (before(items[middle])) low = middle + 1;
    else high = middle;
  }
  return low;
}

export function visibleRows(rows, top, height, pad = 10) {
  const bottom = (row) => row.y + (row.type === 'head' ? HEAD_PX : LANE_PX);
  const first = search(rows, (row) => bottom(row) <= top);
  const end = search(rows, (row) => row.y < top + height);
  return rows.slice(Math.max(0, first - pad), end + pad);
}

export function segAt(row, t) {
  const segs = (row.lane ?? row).segs;
  const found = segs[search(segs, (seg) => seg[0] <= t) - 1];
  return found && t < found[0] + found[1] ? found : null;
}

/** The segments after the card's state: the open one is extended, or closed where the new
 * state began. null when nothing changes. */
function advance(lane, card, at, until) {
  const segs = lane.segs.slice();
  const last = segs[segs.length - 1];
  const dead = card.word === 'dead';
  if (last && !lane.closed) {
    const same = last[2] === card.word;
    const end = same ? Math.max(until, last[0] + last[1]) : Math.max(at, last[0]);
    if (end !== last[0] + last[1]) segs[segs.length - 1] = [last[0], end - last[0], last[2]];
    if (same) return segs[segs.length - 1] === last ? null : { segs };
  }
  if (dead) return lane.closed ? null : { segs, closed: true };
  const from = last ? Math.max(at, last[0]) : Math.max(at, 0);
  segs.push([from, Math.max(until - from, 0), card.word]);
  return { segs, closed: false };
}

/** A card of a fleet update, applied to loaded lanes. Gives a new object, or the same one when
 * nothing changes. */
export function mergeLive(lanes, card, now) {
  if (card.sub || card.main === false) return lanes;
  const since = Date.parse(card.state_since || '') / 1000;
  const until = Math.min(now, lanes.end) - lanes.start;
  const at = Math.max((Number.isFinite(since) ? since : now) - lanes.start, 0);
  if (at > lanes.end - lanes.start) return lanes;
  const index = lanes.lanes.findIndex((lane) => lane.ref === card.ref);
  const next = lanes.lanes.slice();
  if (index < 0) {
    if (card.word === 'dead') return lanes;
    next.push({
      ref: card.ref,
      host: card.host,
      group: card.group_id ?? null,
      gone: false,
      segs: [[at, Math.max(until - at, 0), card.word]],
      marks: [],
    });
  } else {
    const lane = next[index];
    const group = card.group_id === undefined ? lane.group : card.group_id;
    const change = advance(lane, card, at, until);
    if (!change && group === lane.group && !lane.gone) return lanes;
    next[index] = { ...lane, ...change, group, gone: false };
  }
  return { ...lanes, lanes: next };
}

/** One line for an event, in the words the command line uses. */
export function describe(ev) {
  const data = ev.data ?? {};
  let line;
  if (ev.kind === 'agent.state') {
    line = `${data.from} -> ${data.to}${data.event ? ` (${data.event})` : ''}`;
  } else if (ev.kind === 'agent.sent') {
    line = `sent: ${data.text ?? ''}`;
  } else if (ev.kind === 'agent.answered') {
    line = `answered ${data.what ?? ''}`;
  } else {
    const pairs = Object.keys(data)
      .sort()
      .map((key) => `${key}=${data[key]}`);
    line = [ev.kind, ...pairs].join(' ');
  }
  return line.replace(/\s+/g, ' ').trim().slice(0, SUMMARY_MAX);
}

const two = (n) => String(n).padStart(2, '0');
const stamp = (t) => {
  const d = new Date(t * 1000);
  const day = `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
  return `${day} ${two(d.getHours())}:${two(d.getMinutes())}`;
};

/** The words for the whole drawing: what lies inside the view. */
export function summary(lanes, view) {
  const low = view.start - lanes.start;
  const high = view.end - lanes.start;
  let agents = 0;
  let events = 0;
  for (const lane of lanes.lanes) {
    const segs = lane.segs.filter(([at, length]) => at < high && at + length > low).length;
    const marks = lane.marks
      .filter(([at]) => at >= low && at < high)
      .reduce((sum, mark) => sum + mark[2], 0);
    if (segs + marks) agents += 1;
    events += segs + marks;
  }
  return `${agents} agents, ${events} events, ${stamp(view.start)} to ${stamp(view.end)}`;
}
