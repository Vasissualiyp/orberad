// The reply box of a row: what is typed is the agent's draft, the same as in its chat.

import { h } from '../../kernel/dom.js';
import { sendOnEnter } from '../../kernel/enter.js';
import { drafts } from '../../kernel/drafts.js';
import { viaOf } from '../../actions/errors.js';
import { mark, send } from '../../actions/agent.js';

/**
 * @param {any} sdk @param {string} ref
 * @param {{onSent: () => void}} opts
 * @returns {{el: HTMLElement, box: HTMLTextAreaElement}}
 */
export function createReply(sdk, ref, { onSent }) {
  const held = drafts(sdk);
  const box = /** @type {HTMLTextAreaElement} */ (
    h('textarea', { rows: 1, 'aria-label': 'Reply', placeholder: 'Reply…' })
  );
  const submit = /** @type {HTMLButtonElement} */ (
    h('button', { type: 'submit', class: 'btn primary' }, 'Send')
  );
  const done = h(
    'button',
    {
      type: 'button',
      class: 'btn',
      onclick: (event) => {
        // a row with the focus in it stays: let go first, so that it can leave
        event.currentTarget.blur();
        mark(sdk, ref, 'done', { via: viaOf(event) });
      },
    },
    'Done',
  );
  let busy = false;

  function grow() {
    box.style.removeProperty('height');
    if (box.value) box.style.setProperty('height', `${box.scrollHeight + 2}px`);
  }
  const ready = () => (submit.disabled = busy || !box.value.trim());

  async function deliver() {
    const text = box.value;
    if (busy || !text.trim()) return;
    busy = true;
    ready();
    const outcome = await send(sdk, ref, text.trim());
    busy = false;
    // what was typed meanwhile stays
    if (outcome.ok && box.value === text) {
      box.value = '';
      held.clear(ref);
      grow();
    }
    ready();
    if (outcome.ok) onSent();
  }

  box.value = held.get(ref);
  box.addEventListener('input', () => {
    held.set(ref, box.value);
    grow();
    ready();
  });
  sendOnEnter(box, deliver);
  ready();
  const el = h(
    'form',
    {
      class: 'row-reply',
      onsubmit: (event) => {
        event.preventDefault();
        deliver();
      },
    },
    box,
    submit,
    done,
  );
  return { el, box };
}
