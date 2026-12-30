// Writes to groups and projects. They go one after another, so that they never race; moves and
// new groups show at once and are taken back when the server refuses them.

import { cardOf, groupList, titleOf } from '../kernel/cards.js';
import { hexOf } from '../kernel/colour.js';
import { explain } from './errors.js';
import { apply, rewrite, rollback } from './optimistic.js';

/** The colours offered for a group, as indices of the 256-colour palette. */
export const PALETTE = [39, 141, 214, 203, 120, 220, 81, 177, 208, 75, 160, 114];

const UNGROUPED = '__none';
const CONFIRM_MS = 30000;
const LAYOUT_MS = 600;
const RETRY_MS = 5000;
const GUARDED = new Set(['rename', 'rm', 'master']); // project writes that name a revision

let temps = 0;
const pages = new WeakMap(); // store -> what the writes of this page hold

function held(sdk) {
  let page = pages.get(sdk.state);
  if (!page) {
    page = {
      chain: Promise.resolve(),
      made: new Map(), // temporary group id -> real id, or null when it was not made
      projectsRev: 0,
      layout: {}, // entries waiting for their write
      stamps: new Map(), // key -> number of its last change, so that a retry drops old ones
      count: 0,
      timer: null,
    };
    pages.set(sdk.state, page);
  }
  return page;
}

/** Run `task` after every write before it, whether or not that one failed. */
function queue(sdk, task) {
  const page = held(sdk);
  const run = page.chain.then(task);
  page.chain = run.catch(() => {});
  return run;
}

const post = (sdk, body) => sdk.api.post('/api/groups', body);

/** @param {{id: string, colour?: number|null}[]} groups @returns {number} */
export function freeColour(groups) {
  const used = new Set(groups.map((group) => group.colour));
  const free = PALETTE.find((colour) => !used.has(colour));
  return free ?? PALETTE[groups.length % PALETTE.length];
}

/**
 * Any group operation, in its turn. Rejects like api.post; the caller says what went wrong.
 * @param {any} sdk @param {string} op @param {object} [args]
 * @param {{expectRev?: number}} [opts] @returns {Promise<any>} the Registry
 */
export function groupOp(sdk, op, args = {}, { expectRev } = {}) {
  const page = held(sdk);
  if (op === 'layout' && /** @type {any} */ (args).reset) {
    // what was still to be written belongs to the places that are being given up
    page.layout = {};
    page.stamps.clear();
  }
  const revision = expectRev === undefined ? {} : { expect_rev: expectRev };
  return queue(sdk, () => post(sdk, { op, ...args, ...revision }));
}

/**
 * A project operation; rename, rm and master are refused when the projects changed elsewhere.
 * @param {any} sdk @param {string} action @param {object} [args] @returns {Promise<any>}
 */
export function projectOp(sdk, action, args = {}) {
  return queue(sdk, async () => {
    const page = held(sdk);
    const known = Math.max(sdk.state.get().fleet.projects_rev ?? 0, page.projectsRev);
    const revision = GUARDED.has(action) ? { expect_rev: known } : {};
    try {
      const registry = await post(sdk, { op: 'project', action, ...args, ...revision });
      page.projectsRev = registry?.projects_rev ?? 0;
      return registry;
    } catch (error) {
      page.projectsRev = 0;
      throw error;
    }
  });
}

// -- moves

const groupOf = (state, ref) => cardOf(state, ref)?.group_id ?? null;

function whom(state, refs) {
  if (refs.length !== 1) return `${refs.length} agents`;
  return titleOf(cardOf(state, refs[0])) || refs[0];
}

const nameOf = (state, id) => groupList(state).find((group) => group.id === id)?.name ?? id;

/** Show the agents in `group` at once. @returns {Map<string, any>} ref -> token */
function show(sdk, refs, group) {
  const shown = refs.filter((ref) => sdk.state.get().fleet.cards[ref]);
  const how = { label: 'Move', ttl: CONFIRM_MS + 1000 };
  return new Map(shown.map((ref) => [ref, apply(sdk, ref, { group_id: group }, how)]));
}

/** The patches of `tokens` that no later move has taken over. */
const owned = (sdk, tokens) =>
  [...tokens].filter(([ref, token]) => sdk.state.get().pending[ref]?.owners.group_id === token.seq);

/** @returns {number} how many moves were still this one's to take back */
function takeBack(sdk, tokens) {
  const mine = owned(sdk, tokens);
  for (const [, token] of mine) rollback(token);
  return mine.length;
}

/** A move that no fleet frame has shown in time is dropped, with one line about it. */
function expire(sdk, tokens, name) {
  setTimeout(() => {
    const { fleet, pending } = sdk.state.get();
    const late = owned(sdk, tokens).filter(
      ([ref]) => (fleet.cards[ref]?.group_id ?? null) !== pending[ref].patch.group_id,
    );
    takeBack(sdk, tokens);
    if (late.length) sdk.ui.toast(`Move to ${name} not confirmed yet`, { tone: 'warn' });
  }, CONFIRM_MS);
}

function fail(sdk, error, what) {
  const message = explain(error, what);
  if (message) sdk.ui.toast(message, { tone: 'error' });
}

/** Say what was done; `back` also offers Undo, here and to `:undo`. */
function offer(sdk, label, back) {
  if (!back) return void sdk.ui.toast(label);
  const stack = sdk.services?.get('core.undo', '>=1,<2');
  const run = stack ? stack.push({ label, run: back }) : back;
  sdk.ui.toast(label, { action: { label: 'Undo', run } });
}

/** Put every agent back where it was: group by group, or to the rules when it had none. */
async function moveBack(sdk, before) {
  const groups = new Map();
  for (const [ref, group] of before) groups.set(group, [...(groups.get(group) ?? []), ref]);
  for (const [group, refs] of groups) {
    if (group) await moveAgents(sdk, refs, group, { undo: false });
    else await releaseAgents(sdk, refs, { undo: false });
  }
}

/**
 * Put agents into a group by hand. `__none` releases them instead.
 * @param {any} sdk @param {string[]} refs @param {string} groupId may be a temporary one
 * @param {{remember?: boolean, undo?: boolean, said?: string}} [opts]
 *   `remember`: future agents of their directory follow; `undo: false`: no toast at all;
 *   `said`: the toast's text
 * @returns {Promise<boolean>}
 */
export function moveAgents(sdk, refs, groupId, { remember = false, undo = true, said } = {}) {
  if (!groupId || groupId === UNGROUPED) return releaseAgents(sdk, refs, { undo });
  const state = sdk.state.get();
  const moving = refs.filter((ref) => groupOf(state, ref) !== groupId);
  const ids = remember ? refs : moving;
  if (!ids.length) return Promise.resolve(true);
  const before = new Map(moving.map((ref) => [ref, groupOf(state, ref)]));
  const name = nameOf(state, groupId);
  const label = said ?? `Moved ${whom(state, ids)} to ${name}`;
  const tokens = show(sdk, moving, groupId);
  expire(sdk, tokens, name);
  return queue(sdk, async () => {
    const made = held(sdk).made;
    const group = made.has(groupId) ? made.get(groupId) : groupId;
    if (!group) {
      takeBack(sdk, tokens); // its new group was not made
      return false;
    }
    try {
      await post(sdk, { op: 'set', ids, group, ...(remember && { remember: true }) });
    } catch (error) {
      if (takeBack(sdk, tokens) || !tokens.size) fail(sdk, error, 'Move');
      return false;
    }
    if (undo) offer(sdk, label, before.size ? () => moveBack(sdk, before) : null);
    return true;
  });
}

/**
 * Forget the assignment by hand, so that the grouping rules decide again.
 * @param {any} sdk @param {string[]} refs @param {{undo?: boolean}} [opts]
 *   `undo: false`: no toast at all
 * @returns {Promise<boolean>}
 */
export function releaseAgents(sdk, refs, { undo = true } = {}) {
  if (!refs.length) return Promise.resolve(true);
  const state = sdk.state.get();
  const before = new Map(refs.map((ref) => [ref, groupOf(state, ref)]));
  for (const [ref, group] of before) if (!group) before.delete(ref);
  // where the rules will put them is not known yet: show them in no group
  const tokens = show(sdk, [...before.keys()], null);
  return queue(sdk, async () => {
    let registry;
    try {
      registry = await post(sdk, { op: 'set', ids: refs, auto: true });
    } catch (error) {
      if (takeBack(sdk, tokens) || !tokens.size) fail(sdk, error, 'Move');
      return false;
    }
    for (const [ref] of owned(sdk, tokens)) {
      const group = registry?.assign?.[ref]?.group;
      if (group) apply(sdk, ref, { group_id: group }, { label: 'Move' });
    }
    const back = before.size ? () => moveBack(sdk, before) : null;
    if (undo) offer(sdk, 'Back to automatic grouping', back);
    return true;
  });
}

// -- new groups

function setTemp(sdk, id, row) {
  const slice = sdk.state.slice('pendingGroups');
  const next = { ...slice.get() };
  if (row) next[id] = row;
  else delete next[id];
  slice.set(next);
}

/** Keep the row of a new group until the fleet shows the group itself. */
function keepUntilSeen(sdk, row) {
  const seen = () => sdk.state.get().fleet.groups.some((group) => group.id === row.id);
  if (seen()) return;
  setTemp(sdk, row.id, row);
  let stop = () => {};
  const done = () => {
    stop();
    clearTimeout(timer);
    setTemp(sdk, row.id, null);
  };
  const timer = setTimeout(done, CONFIRM_MS);
  stop = sdk.state.subscribe(
    (state) => state.fleet.groups,
    () => seen() && done(),
  );
}

async function makeGroup(sdk, row, layout) {
  const registry = await post(sdk, { op: 'new', name: row.name, colour: row.colour });
  const wanted = row.name.toLowerCase();
  const id = registry?.groups.find((group) => group.name.toLowerCase() === wanted)?.id;
  if (!id) throw new Error('the new group is not in the answer');
  held(sdk).made.set(row.id, id);
  keepUntilSeen(sdk, { ...row, id });
  rewrite(sdk, 'group_id', row.id, id);
  setTemp(sdk, row.id, null);
  if (layout) {
    putLayout(sdk, { [row.id]: null });
    saveLayout(sdk, { [id]: layout });
  }
  return id;
}

/**
 * A new group, and the agents in it: shown at once as a temporary group. A live group of the
 * same name is used instead.
 * @param {any} sdk @param {string[]} refs may be empty @param {string} name
 * @param {{colour?: number, layout?: {x: number, y: number, r?: number},
 *   remember?: boolean}} [opts] `layout`: where its circle stands
 * @returns {Promise<string|null>} the group's id
 */
export function createGroupAndMove(sdk, refs, name, { colour, layout, remember = false } = {}) {
  const wanted = name.trim().replace(/\s+/g, ' ');
  if (!wanted) return Promise.resolve(null);
  const state = sdk.state.get();
  const groups = groupList(state);
  const known = groups.find((group) => group.name.toLowerCase() === wanted.toLowerCase());
  if (known) {
    const said = `Moved to the existing group ${known.name}`;
    const moved = moveAgents(sdk, refs, known.id, { remember, said });
    return moved.then((ok) => (ok ? known.id : null));
  }
  temps += 1;
  const tint = colour ?? freeColour(groups);
  const row = {
    id: `tmp:${temps}`,
    name: wanted,
    colour: tint,
    colour_hex: hexOf(tint),
    order: Math.max(0, ...groups.map((group) => group.order)) + 1,
    collapsed: false,
    source: 'manual',
    counts: {},
    empty: false,
    description: '',
    pending: true,
  };
  const before = new Map(refs.map((ref) => [ref, groupOf(state, ref)]));
  const said = `Moved ${whom(state, refs)} to ${wanted}`;
  setTemp(sdk, row.id, row);
  if (layout) putLayout(sdk, { [row.id]: layout });
  const tokens = show(sdk, refs, row.id);
  expire(sdk, tokens, wanted);
  return queue(sdk, async () => {
    let id;
    try {
      id = await makeGroup(sdk, row, layout);
    } catch (error) {
      held(sdk).made.set(row.id, null);
      takeBack(sdk, tokens);
      setTemp(sdk, row.id, null);
      if (layout) putLayout(sdk, { [row.id]: null });
      fail(sdk, error, 'New group');
      return null;
    }
    if (!refs.length) return id;
    try {
      await post(sdk, { op: 'set', ids: refs, group: id, ...(remember && { remember: true }) });
    } catch (error) {
      takeBack(sdk, tokens);
      fail(sdk, error, 'Move');
      return id; // the group stays, empty
    }
    offer(sdk, said, () => moveBack(sdk, before));
    return id;
  });
}

// -- layout

/** Show the places at once: what the server sends later replaces them. */
function putLayout(sdk, patch) {
  const fleet = sdk.state.slice('fleet');
  const layout = { ...fleet.get().layout };
  for (const [key, place] of Object.entries(patch)) {
    if (place) layout[key] = place;
    else delete layout[key];
  }
  fleet.set({ ...fleet.get(), layout });
}

/** A failed layout write is tried once more; the places stay as they are either way. */
function write(sdk, layouts, stamps) {
  return queue(sdk, () => post(sdk, { op: 'layout', layouts })).catch((error) => {
    if (!stamps) return console.warn('cannot keep the layout', error.message);
    setTimeout(() => {
      const page = held(sdk);
      const fresh = Object.entries(layouts).filter(
        ([key]) => page.stamps.get(key) === stamps.get(key),
      );
      if (fresh.length) write(sdk, Object.fromEntries(fresh), null);
    }, RETRY_MS);
  });
}

function flush(sdk) {
  const page = held(sdk);
  const layouts = page.layout;
  page.layout = {};
  const keys = Object.keys(layouts);
  if (keys.length) write(sdk, layouts, new Map(keys.map((key) => [key, page.stamps.get(key)])));
}

/**
 * Keep where circles and projects stand: shown at once, written together after a short pause,
 * the last writer wins.
 * @param {any} sdk
 * @param {{[key: string]: {x: number, y: number, r?: number}|null}} patch
 * @param {{freeze?: {id: string, x: number, y: number, r?: number}[]}} [opts] `freeze`: every
 *   circle shown; those without a stored place get theirs too, so that they stay where they are
 */
export function saveLayout(sdk, patch, { freeze = [] } = {}) {
  const page = held(sdk);
  const stored = sdk.state.get().fleet.layout ?? {};
  const all = { ...patch };
  for (const { id, x, y, r } of freeze) {
    if (!(id in stored) && !(id in all)) all[id] = { x, y, ...(r !== undefined && { r }) };
  }
  putLayout(sdk, all);
  for (const key of Object.keys(all)) page.stamps.set(key, (page.count += 1));
  Object.assign(page.layout, all);
  clearTimeout(page.timer);
  page.timer = setTimeout(() => flush(sdk), LAYOUT_MS);
}
