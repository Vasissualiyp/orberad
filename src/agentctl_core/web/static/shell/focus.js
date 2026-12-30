// Which pane the keys go to, and the dimming of the others. A pane is what a view bound with
// bindPane, the rail, or a panel's holder that has bound nothing.

import { paneOf, panes } from '../kernel/panes.js';
import { store } from '../kernel/store.js';

const HOLDERS = '.pane[data-pane]';
const TARGETS = {
  chat: ['[data-log]'],
  list: ['[data-card][aria-current="page"]', '[data-card]'],
  inbox: ['[data-card][aria-current="page"]', '[data-card]'],
  rail: ['[aria-current="page"]', 'a'],
};

const shown = (el) =>
  el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';

/** @returns {{el: HTMLElement, scope: string, handle: any}[]} the visible panes, in order */
function visible() {
  const bound = panes();
  const loose = /** @type {HTMLElement[]} */ ([...document.querySelectorAll(HOLDERS)])
    .filter((el) => shown(el) && !bound.some((pane) => el.contains(pane.el)))
    .map((el) => ({ el, scope: el.dataset.pane, handle: null }));
  return [...bound, ...loose].sort((a, b) =>
    a.el.compareDocumentPosition(b.el) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1,
  );
}

function paneAt(el) {
  const found = paneOf(el);
  if (found) return found;
  const holder = /** @type {HTMLElement|null} */ (el?.closest?.(HOLDERS));
  return holder ? { el: holder, scope: holder.dataset.pane, handle: null } : null;
}

export function createFocus() {
  let last = /** @type {HTMLElement|null} */ (null);
  let byKey = false; // whether the latest input was a key

  function setScope(scope) {
    store.slice('ui').update({ pane: scope });
  }

  function mark(pane, mode) {
    for (const { el } of visible()) {
      el.setAttribute('data-kpane', '');
      el.toggleAttribute('data-focus', el === pane.el);
    }
    document.body.dataset.kfocus = mode;
    last = pane.el;
    setScope(pane.scope);
  }

  const pressed = (event) => {
    byKey = false;
    const pane = paneAt(event.target);
    if (pane) mark(pane, 'mouse');
  };
  const typed = () => {
    byKey = true;
  };
  const moved = (event) => {
    const pane = byKey && paneAt(event.target);
    if (pane && pane.el !== last) mark(pane, 'key');
    else if (pane) setScope(pane.scope);
  };
  document.addEventListener('pointerdown', pressed, true);
  document.addEventListener('keydown', typed, true);
  document.addEventListener('focusin', moved);

  /** Give a pane the keys. */
  function give(pane) {
    const found = (TARGETS[pane.scope] ?? [])
      .map((selector) => pane.el.querySelector(selector))
      .find((el) => el && shown(el));
    if (!found) pane.el.tabIndex = -1;
    byKey = true;
    mark(pane, 'key');
    /** @type {HTMLElement} */ (found ?? pane.el).focus();
  }

  /** The pane that keys pressed on `target` are for. */
  function current(target) {
    const at = paneAt(target);
    // the rail has the keys only when they led there, not after a click on one of its icons
    if (at && (at.scope !== 'rail' || document.body.dataset.kfocus === 'key')) return at;
    const all = visible().filter((pane) => pane.scope !== 'rail');
    return all.find((pane) => pane.el === last) ?? all[0] ?? null;
  }

  return {
    current,
    /** @returns the visible pane of a scope, the focused one first */
    find(scope) {
      const all = visible().filter((pane) => pane.scope === scope);
      return all.find((pane) => pane.el === last) ?? all[0] ?? null;
    },
    /** @param {1|-1} dir to the pane on the right or left */
    move(dir) {
      const all = visible();
      const at = current(document.activeElement);
      const from = all.findIndex((pane) => pane.el === at?.el);
      const next = all[from + dir];
      if (next) give(next);
    },
    give,
    /** After the pages changed: a mark on a pane that is gone must not dim all the others. */
    refresh() {
      if (!last || (last.isConnected && shown(last))) return;
      delete document.body.dataset.kfocus;
      last = null;
    },
    destroy() {
      document.removeEventListener('pointerdown', pressed, true);
      document.removeEventListener('keydown', typed, true);
      document.removeEventListener('focusin', moved);
      delete document.body.dataset.kfocus;
    },
  };
}
