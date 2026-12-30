// A permission option is only sent after a second, deliberate press.

import { titleOf } from '../../kernel/cards.js';
import { h } from '../../kernel/dom.js';
import { answer } from '../agent.js';
import { viaOf } from '../errors.js';
import { bodyFor, sinceOf } from './logic.js';

/**
 * @param {any} card @param {{n: number, label: string}} option @param {any} sdk
 * @param {{via?: 'click'|'key'|null}} [how] a key-driven sheet starts on Confirm
 * @returns {Promise<boolean>} whether the answer was taken
 */
export function confirmPermission(card, option, sdk, { via } = {}) {
  return new Promise((resolve) => {
    let sending = false;
    const button = (label, kind, focus, run) =>
      h(
        'button',
        { type: 'button', class: `btn lg ${kind}`, 'data-autofocus': focus, onclick: run },
        label,
      );
    const cancel = button('Cancel', '', via !== 'key', () => shown.close());
    const yes = button('Confirm', 'primary', via === 'key', async (event) => {
      const pressed = viaOf(event);
      sending = true;
      // the prompt that was read, not whatever the card holds by now
      const body = { ...bodyFor(card, option.n), expect_since: sinceOf(card) };
      shown.close();
      resolve((await answer(sdk, card.ref, body, { via: pressed })).ok);
    });
    const agent = [titleOf(card), card.kind, card.host, card.place];
    const body = h(
      'div',
      { class: 'confirm' },
      h('p', { class: 'confirm-agent' }, agent.filter(Boolean).join(' · ')),
      h('h3', {}, 'The agent asks'),
      h('p', { class: 'confirm-prompt' }, card.permission.text),
      h('h3', {}, 'You send'),
      h('p', { class: 'confirm-choice' }, `${option.n} · ${option.label}`),
      h('div', { class: 'sheet-actions' }, cancel, yes),
    );
    const shown = sdk.ui.sheet('Answer the permission prompt', body, {
      onClose: () => sending || resolve(false),
    });
  });
}
