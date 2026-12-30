// A fresh agent with the settings of another one. No conversation is copied.

import { agentPath } from '../kernel/api.js';
import { titleOf } from '../kernel/cards.js';
import { loadCss } from '../kernel/css.js';
import { h } from '../kernel/dom.js';
import { sendOnEnter } from '../kernel/enter.js';
import { field } from '../ui/form.js';
import { explain, viaOf } from './errors.js';
import { modelField, options } from './handoff.js';

export function duplicateSheet(sdk, card) {
  loadCss('css/handoff.css');
  let sheet = null;
  const prompt = /** @type {HTMLTextAreaElement} */ (
    h('textarea', { rows: '4', 'data-autofocus': true })
  );
  const name = /** @type {HTMLInputElement} */ (
    h('input', { type: 'text', autocomplete: 'off', maxlength: '24' })
  );
  const cwd = /** @type {HTMLInputElement} */ (
    h('input', { type: 'text', autocomplete: 'off', value: card.cwd })
  );
  const host = /** @type {HTMLSelectElement} */ (h('select'));
  const up = sdk.state.get().fleet.hosts.filter((one) => !one.stale);
  const names = [...new Set([card.host, ...up.map((one) => one.name)])];
  options(host, names, card.host);
  const model = modelField(sdk, () => ({ kind: card.kind, host: host.value }), card.model);
  const said = h('p', { class: 'field-error', role: 'status' });
  const start = /** @type {HTMLButtonElement} */ (
    h('button', { type: 'button', class: 'btn primary' }, 'Start')
  );
  const cancel = h('button', { type: 'button', class: 'btn' }, 'Cancel');

  async function run(event) {
    if (start.disabled) return;
    start.disabled = true;
    const via = viaOf(event);
    try {
      const { expandRefs } = await import('../chat/compose-logic.js');
      const words = prompt.value.trim();
      const body = {
        confirm: true,
        via,
        prompt: words ? expandRefs(words, sdk.state.get().fleet) : undefined,
        model: model.value() || undefined,
        name: name.value.trim() || undefined,
        host: host.value,
        cwd: cwd.value.trim() || undefined,
        expect_since: card.state_since,
      };
      const answer = await sdk.api.post(agentPath(card.ref, '/duplicate'), body, { via });
      sheet.close();
      sdk.nav.go(sdk.nav.agent(answer.card.ref));
    } catch (error) {
      said.textContent = explain(error, 'Duplicate', { host: host.value });
      start.disabled = false;
    }
  }

  start.addEventListener('click', run);
  cancel.addEventListener('click', () => sheet.close());
  sendOnEnter(prompt, run);
  const body = h(
    'div',
    { class: 'handoff' },
    field('Prompt', prompt),
    model.el,
    field('Name (optional)', name),
    names.length > 1 && field('Machine', host),
    field('Directory', cwd),
    said,
    h('div', { class: 'sheet-actions' }, cancel, start),
  );
  sheet = sdk.ui.sheet(`Duplicate ${titleOf(card)}`, body);
}
