// Reducers of what the server sends: fleet frames change the cards, turns frames change one
// conversation. They never touch their arguments.

import { emptyFleet } from './store.js';

const RANK = {
  needs_permission: 0,
  waiting_input: 1,
  error: 2,
  limited: 3,
  done: 4,
  background: 5,
  working: 6,
  idle: 7,
  dead: 9,
};
const RANK_SEEN = 8;

/** The server's order: pinned first, then by urgency, then the most recently active. */
export function rankKey(card) {
  let bucket = RANK[card.word] ?? RANK.dead;
  if ((card.word === 'done' && !card.unseen) || (card.word === 'idle' && card.state === 'done')) {
    bucket = RANK_SEEN;
  }
  const at = Date.parse(card.last_event_at || '') || 0;
  return [card.pinned ? 0 : 1, bucket, -at, card.ref];
}

export function compareCards(a, b) {
  const left = rankKey(a);
  const right = rankKey(b);
  for (let i = 0; i < left.length; i += 1) {
    if (left[i] < right[i]) return -1;
    if (left[i] > right[i]) return 1;
  }
  return 0;
}

const META = ['groups', 'hosts', 'projects', 'projects_rev', 'layout', 'layout_rev'];
META.push('all', 'dismissed_count');

/** A `fleet` frame, or the answer of GET /api/fleet (cards in `cards`, and no `snapshot`). */
export function applyFleet(fleet, data, epoch = data.epoch ?? fleet.epoch) {
  const snapshot = data.snapshot ?? Array.isArray(data.cards);
  const next = snapshot && !data.same ? { ...emptyFleet(), all: fleet.all } : { ...fleet };
  next.loaded = true;
  next.epoch = epoch;
  next.rev = data.rev ?? fleet.rev;
  next.hidden_count = data.hidden_count ?? next.hidden_count;
  for (const name of META) if (data[name] !== undefined) next[name] = data[name];
  // a delta may name only the rows that changed, by id (groups) or name (hosts)
  for (const [name, key] of [
    ['groups', 'id'],
    ['hosts', 'name'],
  ]) {
    const rows = new Map((data[`${name}_changed`] ?? []).map((row) => [row[key], row]));
    if (rows.size) next[name] = next[name].map((row) => rows.get(row[key]) ?? row);
  }
  if (data.same) return next;
  const cards = snapshot ? {} : { ...fleet.cards };
  for (const card of data.cards ?? data.upsert ?? []) cards[card.ref] = card;
  for (const ref of data.remove ?? []) delete cards[ref];
  next.cards = cards;
  next.order = Object.values(cards)
    .sort(compareCards)
    .map((card) => card.ref);
  return next;
}

/**
 * The card that a request answered with. The event stream may have been faster: an answer older
 * than the card held is dropped, for the server would not send the newer one again.
 */
export function applyAnswer(fleet, card) {
  const held = fleet.cards[card.ref];
  const at = (one, name) => Date.parse(one[name] || '') || 0;
  for (const name of ['state_since', 'last_event_at']) {
    if (held && at(card, name) < at(held, name)) return fleet;
  }
  return applyFleet(fleet, { snapshot: false, upsert: [card] });
}

export function emptyTranscript() {
  return { turns: [], cursor: '', first: '', truncated_before: false, loading: false, error: '' };
}

/**
 * Turns are kept by id: one sent again replaces the one held (a streaming answer), a new one
 * goes at the end, so a replay after a reconnect never doubles anything.
 * @param {any} entry what is held, or undefined
 * @param {{turns: any[], cursor?: string, first?: string, reset?: boolean,
 *   truncated_before?: boolean}} page
 * @param {'newer'|'older'} [direction] older pages go in front
 */
export function applyTurns(entry, page, direction = 'newer') {
  const held = page.reset || !entry ? emptyTranscript() : entry;
  const turns = [...held.turns];
  const at = new Map(turns.map((turn, index) => [turn.id, index]));
  const fresh = [];
  for (const turn of page.turns) {
    const index = at.get(turn.id);
    if (index === undefined) {
      at.set(turn.id, turns.length + fresh.length);
      fresh.push(turn);
    } else if (index < turns.length) {
      turns[index] = turn;
    } else {
      fresh[index - turns.length] = turn;
    }
  }
  const next = {
    ...held,
    turns: direction === 'older' ? [...fresh, ...turns] : [...turns, ...fresh],
    error: '',
  };
  if (direction === 'older') {
    next.first = page.turns.length ? (page.first ?? '') : '';
    next.truncated_before = Boolean(page.truncated_before);
  } else {
    next.cursor = page.cursor ?? held.cursor;
    // the newest page says where history continues; later ones must not move that back
    if (!held.turns.length) {
      next.first = page.first ?? '';
      next.truncated_before = Boolean(page.truncated_before);
    }
  }
  return next;
}

/** Whether there are turns before the ones held. `first` only says where to ask. */
export function hasOlder(entry) {
  return Boolean(entry?.truncated_before && entry.first);
}
