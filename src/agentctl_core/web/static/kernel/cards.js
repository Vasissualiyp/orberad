// What views read cards through: the fleet's card with the optimistic overlay laid over it.

/** Display words of an agent that wants attention or is at work. */
export const ACTIVE_WORDS = new Set([
  'needs_permission',
  'waiting_input',
  'error',
  'limited',
  'working',
  'background',
]);
const NEEDS_YOU = new Set(['needs_permission', 'waiting_input', 'error']);

const overlaid = new WeakMap(); // card -> {entry, card}: one object while neither changes

/** The card as the page shows it while `entry` is pending. @returns {any} */
export function merged(card, entry) {
  if (!card || !entry) return card;
  const held = overlaid.get(card);
  if (held?.entry === entry) return held.card;
  const made = { ...card, ...entry.patch };
  overlaid.set(card, { entry, card: made });
  return made;
}

/** @param {any} state the store's state @param {string} ref @returns {any} the card or null */
export function cardOf(state, ref) {
  const card = state.fleet.cards[ref];
  return card ? merged(card, state.pending?.[ref]) : null;
}

/**
 * The cards in the fleet's order. Subagents and pane leftovers, ended and dismissed agents are
 * left out unless asked for.
 * @param {any} state @param {{all?: boolean, ended?: boolean, dismissed?: boolean}} [opts]
 * @returns {any[]}
 */
export function cardList(state, { all = state.ui.all, ended = false, dismissed = false } = {}) {
  const found = [];
  for (const ref of state.fleet.order) {
    const card = cardOf(state, ref);
    if (!card || (!all && (card.sub || card.main === false))) continue;
    if ((!ended && card.word === 'dead') || (!dismissed && card.dismissed)) continue;
    found.push(card);
  }
  return found;
}

/** What an agent is called: its name, else its title, else its short id. */
export const titleOf = (card) => card?.name || card?.title || card?.sid || card?.ref || '';

/** The tooltip of a title: the title, and the whole first prompt when the title is short of it. */
export const titleHint = (card) =>
  [...new Set([card?.title, card?.task].filter(Boolean))].join('\n');

const byOrder = (a, b) => a.order - b.order || a.name.localeCompare(b.name);

/**
 * The live groups in their order, with those still on their way to the server (`pending`).
 * @param {any} state the store's state @returns {any[]}
 */
export function groupList(state) {
  const rows = [...state.fleet.groups];
  const known = new Set(rows.map((group) => group.id));
  for (const row of Object.values(state.pendingGroups ?? {})) {
    if (!known.has(row.id)) rows.push(row);
  }
  return rows.sort(byOrder);
}

/** @param {any} state @returns {any[]} the projects of the fleet */
export const projectList = (state) => state.fleet.projects ?? [];

export const needsYou = (card) => NEEDS_YOU.has(card.word);

export const isActive = (card) =>
  ACTIVE_WORDS.has(card.word) || (card.word === 'done' && Boolean(card.unseen));

export const needsYouCount = (state) => cardList(state, { all: false }).filter(needsYou).length;

/** How many rows the inbox has: needs you, limited, or finished and not seen. */
export const inboxCount = (state) =>
  cardList(state, { all: false }).filter(
    (card) => needsYou(card) || card.word === 'limited' || (card.word === 'done' && card.unseen),
  ).length;

/** The agent's machine is offline: its host row says so, or its card does. Ask it nothing then. */
export function hostDown(state, ref) {
  const card = state.fleet?.cards?.[ref];
  if (!card) return false;
  if (card.host_stale) return true;
  return (state.fleet.hosts ?? []).some((row) => row.name === card.host && row.up === false);
}
