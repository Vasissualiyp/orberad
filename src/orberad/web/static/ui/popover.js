// A small box at an anchor, without a scrim: completion lists and pickers.

import { h } from '../kernel/dom.js';
import { holdOverlay, hostFor } from './overlay.js';

const GAP = 4;
const EDGE = 8;

/**
 * Put a fixed element at an anchor, inside what is visible (above the soft keyboard). It goes
 * to the other side when the wanted one has too little room.
 * @param {HTMLElement} el @param {Element|{x: number, y: number}} at
 * @param {'below'|'above'} [placement]
 */
export function place(el, at, placement = 'below') {
  const view = window.visualViewport;
  const top = view?.offsetTop ?? 0;
  const width = view?.width ?? window.innerWidth;
  const bottom = top + (view?.height ?? window.innerHeight);
  const box =
    at instanceof Element
      ? at.getBoundingClientRect()
      : { left: at.x, right: at.x, top: at.y, bottom: at.y };
  el.style.removeProperty('max-height');
  const { offsetWidth, offsetHeight } = el;
  const under = bottom - box.bottom - GAP - EDGE;
  const over = box.top - top - GAP - EDGE;
  let below = placement === 'below';
  if (below ? offsetHeight > under && over > under : offsetHeight > over && under > over) {
    below = !below;
  }
  const height = Math.min(offsetHeight, Math.max(0, below ? under : over));
  const left = Math.max(EDGE, Math.min(box.left, width - offsetWidth - EDGE));
  el.style.setProperty('left', `${left}px`);
  el.style.setProperty('top', `${below ? box.bottom + GAP : box.top - GAP - height}px`);
  el.style.setProperty('max-height', `${height}px`);
}

/**
 * @param {Element} anchor @param {Node} content
 * @param {{placement?: 'below'|'above', onClose?: () => void}} [opts]
 * @returns {{el: HTMLElement, close: () => void, reposition: () => void}}
 */
export function openPopover(anchor, content, { placement = 'below', onClose } = {}) {
  const el = h('div', { class: 'popover' }, content);
  let release = null;
  const reposition = () => place(el, anchor, placement);
  const outside = (event) => {
    if (!el.contains(event.target) && !anchor.contains(event.target)) close();
  };
  const escape = (event) => {
    if (event.key !== 'Escape') return;
    event.preventDefault();
    event.stopPropagation();
    close();
  };
  // a list that scrolls inside the box must not be put back to its top
  const scrolled = (event) => el.contains(event.target) || reposition();
  const listeners = /** @type {[any, string, any][]} */ ([
    [document, 'pointerdown', outside],
    [document, 'keydown', escape],
    [document, 'scroll', scrolled],
    [window, 'resize', reposition],
    [window.visualViewport, 'resize', reposition],
    [window.visualViewport, 'scroll', reposition],
  ]);
  function close() {
    if (!el.isConnected) return;
    for (const [target, name, fn] of listeners) target?.removeEventListener(name, fn, true);
    el.remove();
    release();
    onClose?.();
  }
  hostFor(anchor).append(el);
  release = holdOverlay(close);
  reposition();
  for (const [target, name, fn] of listeners) target?.addEventListener(name, fn, true);
  return { el, close, reposition };
}
