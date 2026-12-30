// A quick message to one agent or several, with ready-made ones.

import { agentPath } from '../kernel/api.js';
import { titleOf } from '../kernel/cards.js';
import { loadCss } from '../kernel/css.js';
import { h } from '../kernel/dom.js';
import { load } from '../kernel/storage.js';
import { field } from '../ui/form.js';
import { explain, viaOf } from './errors.js';

const PRESETS = ["What's the status?", 'Continue', 'Summarize what you did so far'];

/** The presets of this device; digits alone would answer a prompt, so they are refused. */
export function presets(saved) {
  const list = Array.isArray(saved) && saved.length ? saved : PRESETS;
  return list.filter((one) => typeof one === 'string' && !/^\s*\d*\s*$/.test(one));
}

export function askSheet(sdk, cards) {
  loadCss('css/handoff.css');
  const box = /** @type {HTMLInputElement} */ (
    h('input', { type: 'text', autocomplete: 'off', 'data-autofocus': true })
  );
  const said = h('p', { class: 'field-error', role: 'status' });
  const go = /** @type {HTMLButtonElement} */ (
    h('button', { type: 'submit', class: 'btn primary' }, 'Send')
  );
  const anyway = h('button', { type: 'button', class: 'btn', hidden: true }, 'Send anyway');
  let sheet = null;
  let refused = [];
  let sent = 0;

  async function send(targets, force, event) {
    const text = box.value.trim();
    if (!text) return;
    go.disabled = true;
    anyway.hidden = true;
    refused = [];
    for (const card of targets) {
      const body = { text, ...(!force && { expect_since: card.state_since }) };
      try {
        await sdk.api.post(agentPath(card.ref, '/send'), body, { via: viaOf(event) });
        sent += 1;
      } catch (error) {
        if (error.code === 'stale') refused.push(card);
        else sdk.ui.toast(explain(error, 'Send', { host: card.host }), { tone: 'error' });
      }
    }
    go.disabled = false;
    if (refused.length) {
      said.textContent = 'The agent changed state';
      anyway.hidden = false;
      return;
    }
    if (sent) sdk.ui.toast(sent === 1 ? 'Sent' : `Sent to ${sent} agents`);
    sheet.close();
  }

  anyway.addEventListener('click', (event) => send(refused, true, event));
  const chips = presets(load('ask.presets')).map((words) =>
    h(
      'button',
      {
        type: 'button',
        class: 'chip',
        onclick: () => {
          box.value = words;
          box.focus();
        },
      },
      words,
    ),
  );
  const form = h(
    'form',
    { class: 'ask' },
    h('div', { class: 'ask-presets' }, chips),
    field('Message', box),
    said,
    h('div', { class: 'sheet-actions' }, anyway, go),
  );
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    send(cards, false, event);
  });
  const name = titleOf(cards[0]);
  sheet = sdk.ui.sheet(cards.length > 1 ? `Ask ${cards.length} agents` : `Ask ${name}`, form);
}
