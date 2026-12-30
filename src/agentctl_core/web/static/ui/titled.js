// Sections that plugins add under their own titles: at the foot of the list (`core.rail_sections`)
// and in a group (`core.group_sections`). One that fails says so and leaves the others alone.

import { loadCss } from '../kernel/css.js';
import { h } from '../kernel/dom.js';
import { mountSlot } from './slot.js';

const orderOf = (item) => (Number.isFinite(item.order) ? item.order : 100);

/** The items of a point that have a title, in order. */
export function titledItems(sdk, point) {
  return /** @type {any[]} */ ([...sdk.points.items(point)])
    .filter((item) => ['string', 'function'].includes(typeof item.title) && item.title)
    .filter((item) => item.mount)
    .sort((a, b) => orderOf(a) - orderOf(b));
}

let made = 0; // headings are named apart

/** A title may be a function of the context; one that fails names the item. */
function titleOf(item, ctx) {
  if (typeof item.title !== 'function') return item.title;
  try {
    return String(item.title(ctx));
  } catch (error) {
    console.warn(`the title of ${item.id} failed`, error);
    return item.id;
  }
}

/**
 * @param {HTMLElement} el @param {any[]} items of `titledItems` @param {any} ctx of `mount`
 * @param {{heading?: string, first?: any}} [opts] `first`: what the update after the mount gets
 * @returns {{update: (next?: any) => void, destroy: () => void}}
 */
export function mountTitled(el, items, ctx, { heading = 'h2', first = undefined } = {}) {
  loadCss('css/titled.css');
  const mounted = items.map((item) => {
    const id = `titled-${++made}`;
    const title = h(heading, { class: 'titled-head', id }, titleOf(item, first ?? ctx));
    const section = h('section', { class: 'titled', 'aria-labelledby': id }, title);
    el.append(section); // a slot may measure itself
    const slot = mountSlot(item, ctx);
    section.append(slot.el);
    return { section, slot, item, title };
  });
  const update = (next) => {
    for (const { slot, item, title } of mounted) {
      if (next && typeof item.title === 'function') title.textContent = titleOf(item, next);
      slot.update(next);
    }
  };
  update(first);
  return {
    update,
    destroy() {
      for (const { section, slot } of mounted) {
        slot.destroy();
        section.remove();
      }
    },
  };
}
