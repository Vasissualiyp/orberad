// Conversation and whatever `core.chat_slots` adds as a tab. A tab is mounted when it is first
// opened, and stays until the chat leaves the agent.

import { h, set } from '../kernel/dom.js';
import { mountSlot, slotItems } from './slots.js';

export const CONVERSATION = 'conversation';

const labelOf = (item) =>
  item.label ?? item.title ?? item.id.charAt(0).toUpperCase() + item.id.slice(1);

/**
 * @param {{ctx: any, card: () => any, conversation: HTMLElement,
 *   changed: (id: string) => void, pick: (id: string) => void}} deps
 *   `pick`: the person chose a tab; `changed`: another one is shown now
 */
export function createTabs({ ctx, card, conversation, changed, pick }) {
  const items = slotItems('tab');
  const ids = [CONVERSATION, ...items.map((item) => item.id)];
  const buttons = new Map();
  for (const id of ids) {
    const item = items.find((one) => one.id === id);
    buttons.set(
      id,
      h(
        'button',
        { type: 'button', role: 'tab', class: 'chat-tab', onclick: () => pick(id) },
        item ? labelOf(item) : 'Conversation',
      ),
    );
  }
  const bar = h('div', { class: 'tabs', role: 'tablist' }, [...buttons.values()]);
  const panels = h('div', { class: 'tab-panels', hidden: true });
  const mounted = new Map();
  let current = '';

  function show(wanted) {
    const id = ids.includes(wanted) ? wanted : CONVERSATION;
    if (id === current) return;
    current = id;
    for (const [key, button] of buttons) set(button, 'aria-selected', String(key === id));
    conversation.hidden = id !== CONVERSATION;
    panels.hidden = id === CONVERSATION;
    for (const [key, slot] of mounted) slot.el.hidden = key !== id;
    const item = items.find((one) => one.id === id);
    if (item) {
      let slot = mounted.get(id);
      if (!slot) {
        slot = mountSlot(item, ctx);
        mounted.set(id, slot);
        panels.append(slot.el);
      }
      slot.el.hidden = false;
      slot.update(card());
    }
    changed(id);
  }

  return {
    bar,
    panels,
    show,
    ids: () => ids,
    current: () => current,
    text: () => mounted.get(current)?.el.querySelector('.screen')?.textContent ?? '',
    update(value) {
      mounted.get(current)?.update(value);
    },
    destroy() {
      for (const slot of mounted.values()) slot.destroy();
    },
  };
}
