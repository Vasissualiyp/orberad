// What plugins and the chat itself put into the chat: banners, header items and tabs.

import { points } from '../kernel/points.js';
import { mountSlot } from '../ui/slot.js';

export { mountSlot };

/** The items of one place of `core.chat_slots`, in order. */
export function slotItems(place, registry = points) {
  return /** @type {any[]} */ ([...registry.items('core.chat_slots')])
    .filter((item) => item.place === place)
    .sort((a, b) => (a.order ?? 100) - (b.order ?? 100));
}

/** Every item of a place, appended to `el`; an item that leaves its element empty is hidden. */
export function mountSlots(el, place, ctx, registry = points) {
  const mounted = slotItems(place, registry).map((item) => mountSlot(item, ctx));
  el.append(...mounted.map((slot) => slot.el));
  return {
    update(card) {
      for (const slot of mounted) slot.update(card);
    },
    destroy() {
      for (const slot of mounted) slot.destroy();
    },
  };
}
