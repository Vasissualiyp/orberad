// An agent, a group or a plugin's thing put into a message box as a reference token: what a drop
// there does, and what the local event `composer.insert` asks of the box the person sees.

import { tokenPrefix } from '../kernel/tokens.js';
import { agentToken, groupToken, OWN_ID_RE } from './compose-logic.js';

const text = (value) => typeof value === 'string' && value !== '';

// what the pill of a plugin's token says, as told by the drag that put it there
const labels = new Map();
const LABELS = 200;

export const labelOf = (token) => labels.get(token) ?? null;

function ownToken(kind, payload, drags) {
  const prefix = tokenPrefix(drags.find((item) => item.id === kind));
  const id = payload?.id;
  if (!prefix || typeof id !== 'string' || !OWN_ID_RE.test(id)) return null;
  const token = `${prefix}${id}`;
  if (text(payload.label)) {
    labels.delete(token);
    labels.set(token, payload.label.slice(0, 80));
    if (labels.size > LABELS) labels.delete(labels.keys().next().value);
  }
  return token;
}

/**
 * The token of a dragged or named thing; null when there is none for it.
 * @param {string} kind @param {any} payload `{ref, sid}` of an agent, `{id, name}` of a group,
 *   `{id, label?}` of a plugin's kind
 * @param {{cards: Record<string, any>, groups: any[]}} fleet
 * @param {any[]} [drags] the items of core.drag_kinds, for a plugin's kind
 */
export function tokenOf(kind, payload, { cards, groups }, drags = []) {
  if (kind === 'agent') {
    const sid = payload?.sid ?? cards[payload?.ref]?.sid;
    return text(sid) ? agentToken(sid) : null;
  }
  if (kind === 'group') {
    const name = payload?.name ?? groups.find((g) => g.id === payload?.id)?.name;
    return text(name) ? groupToken(name) : null;
  }
  return ownToken(kind, payload, drags);
}

/** @type {HTMLElement|null} the box that had the focus last */
let lastBox = null;

/** @param {HTMLElement} box */
const seen = (box) =>
  Boolean(box.isConnected ?? true) &&
  (box.checkVisibility?.({ visibilityProperty: true }) ?? true) &&
  Boolean(box.clientWidth);

/** Note each time `box` gets the focus, so that a `composer.insert` goes to it. */
export function watchFocus(box) {
  box.addEventListener('focus', () => {
    lastBox = box;
  });
}

/**
 * Take a `composer.insert` if `box` is shown and nobody has taken it; where the box that had
 * the focus last is shown too, only that one takes it.
 * @param {any} data the event's `{kind, payload, handled}` @param {HTMLElement} box
 * @param {any} sdk @param {(token: string) => void} put
 */
export function takeInsert(data, box, sdk, put) {
  if (!data || typeof data !== 'object' || data.handled) return;
  if (!seen(box)) return;
  // of two boxes side by side, the one the person was writing in last
  if (lastBox && lastBox !== box && seen(lastBox)) return;
  const token = tokenOf(data.kind, data.payload, sdk.state.get().fleet);
  if (!token) return;
  put(token);
  data.handled = true;
}
