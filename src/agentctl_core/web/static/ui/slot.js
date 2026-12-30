// What one item of a slot point draws, in an element of its own.

import { h, text } from '../kernel/dom.js';

/**
 * One slot in an element of its own, whose failures stay its own.
 * @returns {{el: HTMLElement, update: (card: any) => void, destroy: () => void}}
 */
export function mountSlot(item, ctx, tag = 'div') {
  const el = h(tag, { class: 'slot', 'data-slot': item.id });
  let view = null;
  const failed = (error) => {
    console.warn(`slot ${item.id} failed`, error);
    text(el, `A part of this page failed: ${item.id}`);
    view = null;
  };
  try {
    view = item.mount(el, ctx);
  } catch (error) {
    failed(error);
  }
  return {
    el,
    update(card) {
      try {
        view?.update?.(card);
      } catch (error) {
        failed(error);
      }
    },
    destroy() {
      try {
        view?.destroy?.();
      } catch (error) {
        console.warn(`slot ${item.id} failed`, error);
      }
      el.remove();
    },
  };
}
