// The keyboard handle of one list: it keeps the cursor and moves it over the rows that are drawn.

import { dnd } from '../../sdk/index.js';

const PAGE_ROW_PX = 64;

/**
 * @param {{refs: () => string[], selected: () => string|null, link: (ref: string) => any,
 *   scroller: HTMLElement, card: (ref: string) => any, paint: () => void,
 *   open: (ref: string) => void, menu: (ref: string) => void, kids: (ref: string) => void,
 *   fold: (ref: string|null) => void, foldMode: () => void, byGroup: (mode?: string) => void,
 *   picking: () => boolean, select: (on?: boolean) => void, toggle: (ref: string) => void,
 *   focusFilter: () => void}} view
 */
export function createHandle(view) {
  let cursor = null;
  let at = 0; // where it was, for when its row goes away

  const current = () => cursor ?? view.selected();

  function place(ref, focus = true) {
    cursor = ref;
    at = Math.max(0, view.refs().indexOf(ref));
    view.paint();
    if (!focus) return;
    const link = view.link(ref);
    link?.focus({ preventScroll: true });
    link?.scrollIntoView?.({ block: 'nearest' });
  }

  function move(delta) {
    const refs = view.refs();
    if (!refs.length) return;
    const from = refs.indexOf(current());
    const next = from < 0 ? (delta > 0 ? 0 : refs.length - 1) : from + delta;
    place(refs[Math.min(refs.length - 1, Math.max(0, next))]);
  }

  return {
    cursor: () => (view.refs().includes(current()) ? current() : null),
    /** The card the keys act on: under the cursor, else the open one. */
    target: () => (current() ? view.card(current()) : null),
    move,
    moveTo(where) {
      const refs = view.refs();
      if (refs.length) place(where === 'first' ? refs[0] : refs.at(-1));
    },
    page(dir) {
      move(dir * Math.max(1, Math.floor(view.scroller.clientHeight / 2 / PAGE_ROW_PX)));
    },
    open: () => current() && view.open(current()),
    menu: () => current() && view.menu(current()),
    toggleKids: () => current() && view.kids(current()),
    /** Space: tick the cursor row while selecting, else open or close its subagents. */
    space() {
      if (!current()) return;
      if (view.picking()) view.toggle(current());
      else view.kids(current());
    },
    fold: () => view.fold(current()),
    foldMode: () => view.foldMode(),
    byGroup: (mode) => view.byGroup(mode),
    picking: () => view.picking(),
    pick: () => view.select(),
    leave: () => view.select(false),
    focusFilter: () => view.focusFilter(),
    /** The focus went to a card by other means: the cursor follows. */
    follow(ref) {
      if (ref !== cursor) place(ref, false);
    },
    /** After the rows changed: a cursor whose row is gone moves to the one in its place. */
    settle(lostFocus) {
      if (!cursor) return;
      const refs = view.refs();
      const found = refs.indexOf(cursor);
      if (found >= 0) at = found;
      else if (refs.length) {
        const next = refs[Math.min(at, refs.length - 1)];
        if (lostFocus) place(next);
        else {
          cursor = next;
          view.paint();
        }
      }
    },
    at: () => cursor,
  };
}

/**
 * What the pointer and the few keys of the list's own elements do. Buttons on rows name what
 * they do in `data-act`.
 */
export function bindList(el, items, list) {
  const linkOf = (event) => /** @type {HTMLElement} */ (event.target).closest?.('a.card');
  items.addEventListener('click', (event) => {
    const hit = /** @type {HTMLElement} */ (event.target).closest('[data-act]');
    if (hit) list.act[hit.getAttribute('data-act')](hit, event);
  });
  items.addEventListener('focusin', (event) => {
    const link = linkOf(event);
    if (link) list.follow(link.getAttribute('data-ref'));
  });
  items.addEventListener('contextmenu', (event) => {
    const link = linkOf(event);
    if (!link || list.viewer()) return;
    event.preventDefault();
    if (list.touching()) return;
    const at = { x: event.clientX, y: event.clientY };
    // the key that asks for a menu gives no position
    list.menu(link.getAttribute('data-ref'), at.x ? at : link);
  });
  items.addEventListener('dragstart', (event) => {
    const link = linkOf(event);
    const card = link && list.card(link.getAttribute('data-ref'));
    if (card) dnd.start('agent', { ref: card.ref, sid: card.sid }, event);
  });
  el.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || event.defaultPrevented || !list.picking()) return;
    if (/** @type {HTMLElement} */ (event.target).closest('.list-filter')) return;
    event.preventDefault();
    event.stopPropagation();
    list.leave();
  });
}
