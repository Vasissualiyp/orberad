// Which rows the list shows, decided from cards and what the reader chose. No DOM here.

import { isActive, needsYou } from '../../kernel/cards.js';

export const UNGROUPED = '__none';
const FOLD_MODES = ['collapsed', 'active', 'expanded'];

/**
 * @typedef {{type: 'section'|'card'|'rest'|'hidden', key: string, ref?: string, depth: number,
 *   section?: string, name?: string, hex?: string, needs?: number, total?: number,
 *   open?: boolean, kids?: number, orphan?: boolean, asleep?: number, ended?: number,
 *   count?: number, project?: {id: string, name: string, count: number,
 *   collapsed: boolean}}} Row  `project`: on the card of a master, whose project it folds
 * @typedef {{mode: 'group'|'rank', fold?: {m: string, o: {[id: string]: boolean}},
 *   kids?: Set<string>, all?: boolean, ended?: boolean, dismissed?: boolean,
 *   filterTest?: ((card: any) => boolean)|null, groups?: any[], picking?: boolean,
 *   hidden?: number, keep?: Set<string>, restOpen?: Set<string>,
 *   projects?: any[]}} RowOptions
 *   `keep`: cards that are never folded into the quiet row
 */

/** @param {string} mode @returns {string} the fold mode after this one */
export const nextFoldMode = (mode) =>
  FOLD_MODES[(FOLD_MODES.indexOf(mode) + 1) % FOLD_MODES.length];

/** @param {any} card @param {RowOptions} opts */
const matches = (card, { all, ended, dismissed, filterTest }) =>
  (all || card.main !== false) &&
  (dismissed || !card.dismissed) &&
  (ended || card.word !== 'dead') &&
  (!filterTest || filterTest(card));

/** Ended agents go last; the server's order is kept otherwise. */
const endedLast = (cards) => [
  ...cards.filter((card) => card.word !== 'dead'),
  ...cards.filter((card) => card.word === 'dead'),
];

/**
 * One section's state. While a filter is set every section shown is open; otherwise the reader's
 * own choice wins over the fold mode.
 */
function sectionView(id, members, { fold, filterTest }) {
  if (filterTest) return { open: true };
  const mode = fold?.m ?? 'expanded';
  const busy = members.some(isActive);
  const open = fold?.o?.[id] ?? (mode === 'expanded' || (mode === 'active' && busy));
  return { open, tuck: mode === 'active' && busy };
}

/**
 * @param {any[]} cards in the server's order @param {RowOptions} opts
 * @returns {Row[]}
 */
export function buildRows(cards, opts) {
  const shown = cards.filter((card) => matches(card, opts));
  const present = new Set(shown.map((card) => card.ref));
  const children = new Map();
  const tops = [];
  for (const card of shown) {
    const parent = card.main === false && present.has(card.parent) ? card.parent : null;
    if (!parent) tops.push(card);
    else children.set(parent, [...(children.get(parent) ?? []), card]);
  }
  const rows = /** @type {Row[]} */ ([]);
  const folds = opts.mode === 'group' ? projectFolds(tops, opts.projects ?? []) : new Map();
  const claimed = new Map();
  for (const [master, fold] of folds) {
    for (const member of fold.members) claimed.set(member.ref, master);
  }
  const emit = (card, depth, section) => {
    const kids = children.get(card.ref) ?? [];
    const fold = folds.get(card.ref);
    const open = kids.length > 0 && Boolean(opts.filterTest || opts.kids?.has(card.ref));
    const orphan = depth === 0 && card.main === false;
    const row = { type: /** @type {const} */ ('card'), key: card.ref, ref: card.ref };
    const project = fold && {
      id: fold.project.id,
      name: fold.project.name,
      count: fold.members.length,
      collapsed: Boolean(fold.project.collapsed) && !opts.filterTest,
    };
    rows.push({ ...row, depth, section, kids: kids.length, open, orphan, project });
    if (open) for (const kid of kids) emit(kid, depth + 1, section);
    if (project && !project.collapsed) {
      for (const member of fold.members) emit(member, depth + 1, section);
    }
  };
  const ordered = endedLast(tops);
  if (opts.mode === 'group') grouped(rows, ordered, opts, emit, claimed);
  else for (const card of ordered) emit(card, 0);
  if (!opts.all && opts.hidden > 0) {
    rows.push({ type: 'hidden', key: 'hidden:', depth: 0, count: opts.hidden });
  }
  return rows;
}

/** The members that a project's master folds, by the master's ref. */
function projectFolds(tops, projects) {
  const byRef = new Map(tops.map((card) => [card.ref, card]));
  const folds = new Map();
  for (const project of projects) {
    if (!byRef.has(project.master)) continue;
    const members = tops.filter(
      (card) => card.ref !== project.master && project.members.includes(card.ref),
    );
    if (members.length) folds.set(project.master, { project, members });
  }
  return folds;
}

function grouped(rows, tops, opts, emit, claimed) {
  const groups = [...(opts.groups ?? [])].sort((a, b) => a.order - b.order);
  const known = new Set(groups.map((group) => group.id));
  const byRef = new Map(tops.map((card) => [card.ref, card]));
  // a folded member stands in the section of its master
  const of = (card) => {
    const { group_id } = byRef.get(claimed.get(card.ref)) ?? card;
    return known.has(group_id) ? group_id : UNGROUPED;
  };
  for (const group of [...groups, { id: UNGROUPED, name: 'Ungrouped' }]) {
    const members = tops.filter((card) => of(card) === group.id);
    if (!members.length && (opts.filterTest || group.id === UNGROUPED)) continue;
    const { open, tuck } = sectionView(group.id, members, opts);
    rows.push({
      type: 'section',
      key: `section:${group.id}`,
      depth: 0,
      section: group.id,
      name: group.name,
      hex: group.colour_hex,
      needs: members.filter(needsYou).length,
      total: members.length,
      open,
    });
    if (!open) continue;
    const quiet = (card) => !isActive(card) && !card.pinned && !opts.keep?.has(card.ref);
    const shown = members.filter((card) => !claimed.has(card.ref));
    // a master stays in view while anything of its project is going on
    const busy = (ref) => members.some((card) => claimed.get(card.ref) === ref && !quiet(card));
    const tucked = tuck ? shown.filter((card) => quiet(card) && !busy(card.ref)) : [];
    for (const card of shown) if (!tucked.includes(card)) emit(card, 0, group.id);
    if (!tucked.length) continue;
    const ended = tucked.filter((card) => card.word === 'dead').length;
    const unfolded = Boolean(opts.restOpen?.has(group.id));
    rows.push({
      type: 'rest',
      key: `rest:${group.id}`,
      depth: 0,
      section: group.id,
      asleep: tucked.length - ended,
      ended,
      open: unfolded,
    });
    if (unfolded) for (const card of tucked) emit(card, 0, group.id);
  }
}

/**
 * The newest hit of a conversation search, whatever way the hits of one agent are held.
 * @param {any} entry @returns {{count: number, snippet: string, turn: string}|null}
 */
export function grepOf(entry) {
  if (!entry) return null;
  const hits = Array.isArray(entry) ? entry : (entry.hits ?? [entry]);
  if (!hits.length) return null;
  const newest = hits.reduce((a, b) => (String(b.ts ?? '') > String(a.ts ?? '') ? b : a));
  const count = Array.isArray(entry) ? entry.length : (entry.count ?? hits.length);
  return { count, snippet: newest.snippet ?? '', turn: newest.turn ?? '' };
}
