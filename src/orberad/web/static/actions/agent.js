// What can be done to one agent, the same from a menu, a key, a swipe and a bulk bar: show it at
// once, post, take it back when refused, and offer Undo where the action has an inverse.

import { agentPath } from '../kernel/api.js';
import { cardOf, titleOf } from '../kernel/cards.js';
import { applyAnswer } from '../kernel/fleet.js';
import { explain } from './errors.js';
import { apply, confirm, rollback } from './optimistic.js';

/**
 * @typedef {{ok: boolean, card?: any, error?: any, answer?: any,
 *   undo?: () => Promise<any>}} Outcome  `undo` is there when the action can be taken back
 * @typedef {{via?: 'click'|'key'|null, undo?: boolean}} ActOpts `undo: false`: no Undo toast
 */

const DELETE_MAX = 200;

const cardNow = (sdk, ref) => cardOf(sdk.state.get(), ref);

function upsert(sdk, card) {
  const fleet = sdk.state.slice('fleet');
  // a subagent does not join a list that leaves subagents out
  if (card.main === false && !sdk.state.get().ui.all && !fleet.get().cards[card.ref]) return;
  fleet.set(applyAnswer(fleet.get(), card));
}

/** @returns {Outcome} */
function failed(sdk, ref, what, error) {
  const host = cardNow(sdk, ref)?.host;
  const message = explain(error, what, { host });
  if (message) sdk.ui.toast(message, { tone: 'error' });
  return { ok: false, error };
}

/**
 * Post for one agent with its patch shown meanwhile.
 * @param {any} sdk @param {string} ref @param {string} action @param {object} body
 * @param {{what: string, patch?: object, via?: 'click'|'key'|null, quiet?: boolean}} how
 * @returns {Promise<Outcome>}
 */
async function act(sdk, ref, action, body, { what, patch, via, quiet = false }) {
  const token = patch ? apply(sdk, ref, patch, { label: what }) : null;
  try {
    const answer = await sdk.api.post(agentPath(ref, `/${action}`), body, { via });
    if (answer?.card) upsert(sdk, answer.card);
    if (token && answer?.card) confirm(token);
    return { ok: true, card: answer?.card, answer };
  } catch (error) {
    if (token) rollback(token);
    if (!quiet) return failed(sdk, ref, what, error);
    console.warn(`${what} failed`, error);
    return { ok: false, error };
  }
}

/** Say what was done and offer to take it back, in the toast and to `:undo`. */
function offerUndo(sdk, outcome, label, back, show) {
  if (!outcome.ok) return outcome;
  outcome.undo = back;
  if (!show) return outcome;
  const stack = sdk.services?.get('core.undo', '>=1,<2');
  const run = stack ? stack.push({ label, run: back }) : back;
  sdk.ui.toast(label, { action: { label: 'Undo', run } });
  return outcome;
}

/**
 * Refuse what only a person may do when no click or key of theirs is behind it.
 * @returns {Outcome|null}
 */
function unmarked(sdk, what, via) {
  if (via === 'click' || via === 'key') return null;
  const error = Object.assign(new Error('no click or key'), { status: 403, code: 'human_only' });
  return failed(sdk, '', what, error);
}

/**
 * @param {any} sdk @param {string} ref
 * @param {string|null} state 'done', 'idle', 'working' or null @param {ActOpts} [how]
 */
export async function mark(sdk, ref, state, { undo = true } = {}) {
  const before = cardNow(sdk, ref);
  const old = before?.mark ?? null;
  const patch = { mark: state };
  if (state) Object.assign(patch, { word: state }, state === 'done' && { unseen: false });
  const outcome = await act(sdk, ref, 'mark', { state }, { what: 'Mark', patch });
  const said = state ? `Marked ${state === 'working' ? 'in progress' : state}` : 'Unmarked';
  const back = () => mark(sdk, ref, old, { undo: false });
  return offerUndo(sdk, outcome, `${said}: ${titleOf(before) || ref}`, back, undo);
}

/** The agent has been looked at. Silent: nobody asked for it. */
export function seen(sdk, ref) {
  const expect_since = cardNow(sdk, ref)?.state_since;
  const opts = { what: 'Mark as seen', patch: { unseen: false }, quiet: true };
  return act(sdk, ref, 'seen', { expect_since }, opts);
}

export async function pin(sdk, ref, on, { undo = true } = {}) {
  const before = cardNow(sdk, ref);
  const opts = { what: on ? 'Pin' : 'Unpin', patch: { pinned: on } };
  const outcome = await act(sdk, ref, 'pin', { pinned: on }, opts);
  const said = `${on ? 'Pinned' : 'Unpinned'} ${titleOf(before) || ref}`;
  return offerUndo(sdk, outcome, said, () => pin(sdk, ref, !on, { undo: false }), undo);
}

export async function label(sdk, ref, text, { undo = true } = {}) {
  const old = cardNow(sdk, ref)?.label ?? null;
  const value = text || null;
  const patch = value ? { label: value, title: value } : { label: null };
  const outcome = await act(sdk, ref, 'label', { label: value }, { what: 'Label', patch });
  const back = () => label(sdk, ref, old, { undo: false });
  return offerUndo(sdk, outcome, value ? 'Label saved' : 'Label removed', back, undo);
}

export async function name(sdk, ref, value, { undo = true } = {}) {
  const before = cardNow(sdk, ref);
  const old = before?.name_derived ? null : (before?.name ?? null);
  const wanted = value || null;
  const opts = { what: 'Rename', patch: { name: wanted } };
  const outcome = await act(sdk, ref, 'name', { name: wanted }, opts);
  const back = () => name(sdk, ref, old, { undo: false });
  return offerUndo(sdk, outcome, wanted ? `Renamed to ${wanted}` : 'Name reset', back, undo);
}

export async function dismiss(sdk, ref, { undo = true } = {}) {
  const before = cardNow(sdk, ref);
  const body = { expect_since: before?.state_since };
  const opts = { what: 'Dismiss', patch: { dismissed: true } };
  const outcome = await act(sdk, ref, 'dismiss', body, opts);
  const back = () => undismiss(sdk, ref, { undo: false });
  return offerUndo(sdk, outcome, `Dismissed ${titleOf(before) || ref}`, back, undo);
}

export async function undismiss(sdk, ref, { undo = true } = {}) {
  const before = cardNow(sdk, ref);
  const opts = { what: 'Restore', patch: { dismissed: false } };
  const outcome = await act(sdk, ref, 'undismiss', {}, opts);
  const back = () => dismiss(sdk, ref, { undo: false });
  return offerUndo(sdk, outcome, `Restored ${titleOf(before) || ref}`, back, undo);
}

/** The card as the server has it now. */
async function refetch(sdk, ref) {
  try {
    const view = await sdk.api.get(agentPath(ref));
    if (view?.card) upsert(sdk, view.card);
    return view?.card ?? null;
  } catch (error) {
    console.warn('cannot read the agent again', error.message);
    return null;
  }
}

/**
 * End an agent. The person confirmed the agent, not its state: a refusal because it moved on
 * is tried once more with the state it is in now.
 * @param {any} sdk @param {string} ref
 * @param {{confirmSid?: string, via: 'click'|'key'|null}} how @returns {Promise<Outcome>}
 */
export async function kill(sdk, ref, { confirmSid, via }) {
  const refused = unmarked(sdk, 'Kill', via);
  if (refused) return refused;
  let since = cardNow(sdk, ref)?.state_since;
  const body = () => ({ confirm: true, expect_since: since, confirm_sid: confirmSid });
  const send = () => sdk.api.post(agentPath(ref, '/kill'), body(), { via });
  try {
    let answer;
    try {
      answer = await send();
    } catch (error) {
      if (error.code !== 'stale') throw error;
      since = (await refetch(sdk, ref))?.state_since ?? since;
      answer = await send();
    }
    if (answer?.card) upsert(sdk, answer.card);
    return { ok: true, card: answer?.card, answer };
  } catch (error) {
    return failed(sdk, ref, 'Kill', error);
  }
}

/**
 * Forget an ended agent.
 * @param {any} sdk @param {string} ref @param {{via: 'click'|'key'|null}} how
 */
export async function remove(sdk, ref, { via }) {
  const expect_since = cardNow(sdk, ref)?.state_since;
  const body = { confirm: true, expect_since };
  return unmarked(sdk, 'Delete', via) ?? act(sdk, ref, 'delete', body, { what: 'Delete', via });
}

/**
 * Continue the last conversation of an ended agent.
 * @param {any} sdk @param {string} ref @param {{via: 'click'|'key'|null}} how
 */
export async function revive(sdk, ref, { via }) {
  const expect_since = cardNow(sdk, ref)?.state_since;
  const body = { confirm: true, expect_since };
  return unmarked(sdk, 'Revive', via) ?? act(sdk, ref, 'revive', body, { what: 'Revive', via });
}

/**
 * Answer a permission prompt or a question.
 * @param {any} sdk @param {string} ref
 * @param {{expect_since: string, choice?: string, label?: string, parts?: object[]}} body
 * @param {{via: 'click'|'key'|null}} how
 */
export async function answer(sdk, ref, body, { via }) {
  const refused = unmarked(sdk, 'Answer', via);
  if (refused) return refused;
  const sent = { ...body, confirm: true };
  const outcome = await act(sdk, ref, 'answer', sent, { what: 'Answer', via });
  if (outcome.error?.code === 'stale') await refetch(sdk, ref);
  return outcome;
}

/**
 * A message always goes through, so it names no state.
 * @param {any} sdk @param {string} ref @param {string} text
 * @param {{attachments?: {rel: string, mime: string, bytes: number}[]}} [how]
 */
export function send(sdk, ref, text, { attachments } = {}) {
  const body = attachments?.length ? { text, attachments } : { text };
  return act(sdk, ref, 'send', body, { what: 'Send' });
}

export function model(sdk, ref, id) {
  return act(sdk, ref, 'model', { model: id }, { what: 'Switching the model' });
}

/** Continue every limited agent of one kind. */
export async function continueKind(sdk, kind) {
  try {
    return { ok: true, answer: await sdk.api.post('/api/continue', { kind }) };
  } catch (error) {
    return failed(sdk, '', 'Continue', error);
  }
}

/**
 * Delete several ended agents, or with `dryRun` ask what that would do.
 * @param {any} sdk @param {string[]} refs
 * @param {{dryRun?: boolean, via: 'click'|'key'|null,
 *   onProgress?: (done: number, total: number) => void}} how
 * @returns {Promise<Outcome & {results?: any[], deleted?: number}>}
 */
export async function deleteDead(sdk, refs, { dryRun = false, via, onProgress = null }) {
  const refused = unmarked(sdk, 'Delete', via);
  if (refused) return refused;
  const results = [];
  let deleted = 0;
  for (let from = 0; from < refs.length; from += DELETE_MAX) {
    const batch = refs.slice(from, from + DELETE_MAX);
    const body = { refs: batch, dry_run: dryRun, ...(!dryRun && { confirm: true }) };
    try {
      const done = await sdk.api.post('/api/agents/delete-dead', body, { via });
      results.push(...done.results);
      deleted += done.deleted;
    } catch (error) {
      return { ...failed(sdk, '', 'Delete', error), results, deleted };
    }
    onProgress?.(from + batch.length, refs.length);
  }
  return { ok: true, results, deleted };
}
