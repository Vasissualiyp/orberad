// What the message box is made of: its elements, the text with its draft, and the buttons that
// others put beside it.

import { drafts } from '../kernel/drafts.js';
import { h, icon } from '../kernel/dom.js';

const MAX_ROWS_PX = 168; // eight lines of 20px and the padding

export function build() {
  const box = /** @type {HTMLTextAreaElement} */ (
    h('textarea', {
      rows: '1',
      'aria-label': 'Message',
      placeholder: 'Message',
      'data-composer': true,
      enterkeyhint: 'enter',
    })
  );
  const send = h(
    'button',
    { type: 'button', class: 'btn primary send', 'aria-label': 'Send' },
    icon('send'),
    h('span', {}, 'Send'),
  );
  const reason = h('p', { class: 'composer-reason', role: 'status', hidden: true });
  const actions = h('div', { class: 'composer-actions' });
  const row = h('div', { class: 'composer-row' }, actions, box, send);
  const top = h('div', { class: 'composer-top' });
  const el = h('div', { class: 'composer' }, reason, top, row);
  // pressing a button must not take the focus (and with it a phone's keyboard) from the box
  el.addEventListener('pointerdown', (event) => {
    if (/** @type {Element} */ (event.target).closest('button')) event.preventDefault();
  });
  return { el, box, send, reason, actions, row, top };
}

/** The buttons that other parts and plugins put left of the box. */
export function mountActions(host, ctx) {
  const slots = ctx.sdk.points
    .items('core.chat_slots')
    .filter((item) => item.place === 'composer-action')
    .sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
  const mounted = [];
  for (const item of slots) {
    const el = h('div', { class: 'composer-action' });
    try {
      mounted.push(item.mount(el, ctx));
      host.append(el);
    } catch (error) {
      console.warn(`composer action ${item.id} failed`, error);
    }
  }
  const each = (call) => {
    for (const slot of mounted) {
      try {
        call(slot);
      } catch (error) {
        console.warn('a composer action failed', error);
      }
    }
  };
  return {
    update: (card) => each((slot) => slot?.update?.(card)),
    destroy: () => each((slot) => slot?.destroy?.()),
  };
}

/** The text box: what it holds, how high it is, and the draft that follows it. */
export function createBox(box, { ref, sdk, changed }) {
  const kept = drafts(sdk);
  function grow() {
    box.style.setProperty('height', 'auto');
    const border = box.offsetHeight - box.clientHeight || 0;
    const height = Math.min(box.scrollHeight + border, MAX_ROWS_PX);
    if (height) box.style.setProperty('height', `${height}px`);
  }
  /** @param {string} value @param {{keep?: boolean, caret?: number}} [how] `keep` the draft */
  function write(value, { keep = false, caret } = {}) {
    box.value = value;
    if (!keep) kept.set(ref, value);
    if (caret !== undefined) box.setSelectionRange?.(caret, caret);
    grow();
    changed();
  }
  box.addEventListener('input', () => {
    kept.set(ref, box.value);
    grow();
    changed();
  });
  return { write, grow, kept };
}
