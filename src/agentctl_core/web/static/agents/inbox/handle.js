// The keyboard handle of an inbox: a cursor over its rows.

/**
 * @param {{order: () => string[], cursor: () => string|null, move: (ref: string) => void,
 *   scroller: HTMLElement, open: (ref: string, event?: Event) => void,
 *   menu: (ref: string) => void, pick: () => void, toggle: (ref: string) => void,
 *   reply: (ref: string) => void, focusFilter: () => void,
 *   answer: (ref: string, n: number, event: Event) => boolean}} view
 */
export function createHandle(view) {
  const at = () => view.order().indexOf(view.cursor());
  const go = (index) => {
    const order = view.order();
    if (order.length) view.move(order[Math.max(0, Math.min(order.length - 1, index))]);
  };
  const on = (fn) => () => {
    const ref = view.cursor();
    if (ref) fn(ref);
  };
  return {
    cursor: view.cursor,
    move: (delta) => go(at() < 0 ? 0 : at() + delta),
    moveTo: (where) => go(where === 'first' ? 0 : Infinity),
    page(dir) {
      // half a screen, counted in rows of the average height
      const rows = view.order().length || 1;
      const height = view.scroller.scrollHeight / rows || 1;
      go(at() + dir * Math.max(1, Math.round(view.scroller.clientHeight / 2 / height)));
    },
    open: on((ref) => view.open(ref)),
    menu: on(view.menu),
    pick: view.pick,
    toggle: on(view.toggle),
    reply: on(view.reply),
    focusFilter: view.focusFilter,
    /** @param {number} n @param {Event} event @returns {boolean} */
    answer(n, event) {
      const ref = view.cursor();
      return Boolean(ref) && view.answer(ref, n, event);
    },
  };
}
