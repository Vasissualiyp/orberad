// The panes that have a keyboard handle. A view binds its own element; the key dispatcher asks
// which pane holds the focus.

/** @typedef {{el: HTMLElement, scope: string, handle: any}} Pane */

/** @type {Map<Element, Pane>} */
const bound = new Map();

/**
 * @param {HTMLElement} el
 * @param {'list'|'inbox'|'chat'|'graph'|'timeline'} scope @param {object} handle
 * @returns {() => void} unbinds
 */
export function bindPane(el, scope, handle) {
  const pane = { el, scope, handle };
  bound.set(el, pane);
  return () => {
    if (bound.get(el) === pane) bound.delete(el);
  };
}

/** The pane of the nearest bound ancestor of `el`. @returns {Pane|null} */
export function paneOf(el) {
  for (let node = el; node; node = /** @type {any} */ (node.parentNode)) {
    const pane = bound.get(node);
    if (pane) return pane;
  }
  return null;
}

const shown = (el) =>
  el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden';

/** The visible panes under `root`, in document order. @returns {Pane[]} */
export function panes(root = document) {
  return [...bound.values()]
    .filter((pane) => root.contains(pane.el) && shown(pane.el))
    .sort((a, b) =>
      a.el.compareDocumentPosition(b.el) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1,
    );
}
