// The sheets that confirm what cannot be taken back, and the rename form.

import { cardOf, titleOf } from '../kernel/cards.js';
import { h } from '../kernel/dom.js';
import { age } from '../kernel/time.js';
import { wordOf } from '../kernel/words.js';
import { field } from '../ui/form.js';
import { deleteDead, kill, label, name, remove, revive } from './agent.js';
import { viaOf } from './errors.js';
import { needsTyping, sidMatches } from './kill-logic.js';

const facts = (pairs) =>
  h(
    'dl',
    { class: 'kill-facts' },
    pairs
      .filter(([, value]) => value)
      .map(([term, value]) => [h('dt', {}, term), h('dd', {}, value)]),
  );

/** The row of buttons under a form: Cancel and what the sheet is for. */
function buttons(close, submit, ...more) {
  return h(
    'div',
    { class: 'sheet-actions' },
    more,
    h('button', { type: 'button', class: 'btn', onclick: close }, 'Cancel'),
    submit,
  );
}

export function killSheet(card, sdk) {
  const typed = needsTyping(card);
  const input = /** @type {HTMLInputElement} */ (
    h('input', {
      type: 'text',
      autocomplete: 'off',
      autocapitalize: 'none',
      spellcheck: 'false',
      'data-autofocus': true,
    })
  );
  const go = /** @type {HTMLButtonElement} */ (
    h('button', { type: 'submit', class: 'btn danger' }, 'Kill agent')
  );
  go.disabled = typed;
  let sheet = null;
  const form = h(
    'form',
    { class: 'kill' },
    h('p', {}, 'The agent and its terminal pane are stopped. The conversation is kept.'),
    facts([
      ['Agent', titleOf(card)],
      ['Kind', card.kind],
      ['Host', card.host],
      ['Place', card.place],
      ['State', wordOf(card.word).label],
      ['Last activity', age(card.last_event_at || card.state_since)],
    ]),
    typed && field(`Type ${card.sid} to confirm`, input),
    buttons(() => sheet.close(), go),
  );
  const submit = async (event) => {
    event.preventDefault();
    if (go.disabled) return;
    go.disabled = true;
    sheet.close();
    const outcome = await kill(sdk, card.ref, { confirmSid: card.sid, via: viaOf(event) });
    if (outcome.ok) sdk.ui.toast(`${titleOf(card)} ended`);
  };
  input.addEventListener('input', () => (go.disabled = !sidMatches(input.value, card)));
  input.addEventListener('keydown', (event) => event.key === 'Enter' && submit(event));
  go.addEventListener('click', submit);
  form.addEventListener('submit', (event) => event.preventDefault());
  sheet = sdk.ui.sheet(`Kill ${titleOf(card)}?`, form);
  if (!typed) go.focus();
}

export async function deleteSheet(card, sdk, event) {
  const via = viaOf(event);
  const yes = await sdk.ui.confirm({
    title: `Delete ${titleOf(card)} for good?`,
    body: 'Its record and history go; the conversation files stay.',
    confirmLabel: 'Delete',
    danger: true,
  });
  if (yes) await remove(sdk, card.ref, { via });
}

export async function reviveSheet(card, sdk, event) {
  const via = viaOf(event);
  const yes = await sdk.ui.confirm({
    title: `Revive ${titleOf(card)}?`,
    body: 'It continues its last conversation.',
    confirmLabel: 'Revive',
  });
  if (!yes) return;
  const outcome = await revive(sdk, card.ref, { via });
  if (!outcome.ok) return;
  const ref = outcome.card?.ref ?? card.ref;
  sdk.ui.toast(`Revived ${titleOf(card)}`, {
    action: { label: 'Open', run: () => sdk.nav.go(sdk.nav.agent(ref)) },
  });
}

export function renameSheet(card, sdk) {
  const nameBox = /** @type {HTMLInputElement} */ (
    h('input', { type: 'text', autocomplete: 'off', value: card.name_derived ? '' : card.name })
  );
  const labelBox = /** @type {HTMLInputElement} */ (
    h('input', { type: 'text', maxlength: '120', value: card.label })
  );
  const before = [nameBox.value, labelBox.value];
  let sheet = null;
  const send = async (newName) => {
    sheet.close();
    const held = cardOf(sdk.state.get(), card.ref) ?? card;
    const rename = newName === null ? !held.name_derived : newName !== before[0];
    if (rename) await name(sdk, card.ref, newName === null ? null : newName.trim());
    if (labelBox.value !== before[1]) await label(sdk, card.ref, labelBox.value.trim());
  };
  const auto = h(
    'button',
    { type: 'button', class: 'btn rename-auto', onclick: () => send(null) },
    'Use automatic name',
  );
  const form = h(
    'form',
    { class: 'rename' },
    field('Name', nameBox, { hint: 'A letter, then letters, digits or dashes' }),
    field('Label', labelBox),
    buttons(() => sheet.close(), h('button', { class: 'btn primary' }, 'Save'), auto),
  );
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    send(nameBox.value);
  });
  sheet = sdk.ui.sheet('Rename', form);
}

/** What a dry run says would happen. */
function planned(results) {
  const eligible = results.filter((result) => result.eligible).map((result) => result.ref);
  const kept = results.filter((result) => !result.eligible);
  const reasons = [...new Set(kept.map((result) => result.why))];
  return { eligible, kept: kept.length, reasons };
}

/** Asks first what would go, then deletes it. */
export async function deleteEndedSheet(cards, sdk, event) {
  const via = viaOf(event);
  const said = h('p', { role: 'status' }, 'Checking…');
  const why = h('ul', { class: 'kill-why' });
  const go = /** @type {HTMLButtonElement} */ (
    h('button', { type: 'button', class: 'btn danger' }, 'Delete')
  );
  go.disabled = true;
  let sheet = null;
  const body = h(
    'div',
    { class: 'kill' },
    said,
    why,
    buttons(() => sheet.close(), go),
  );
  sheet = sdk.ui.sheet('Delete ended agents', body);
  const refs = cards.map((card) => card.ref);
  const plan = await deleteDead(sdk, refs, { dryRun: true, via });
  if (!plan.ok) return sheet.close();
  const { eligible, kept, reasons } = planned(plan.results);
  said.textContent = `${eligible.length} will be deleted, ${kept} kept`;
  why.replaceChildren(...reasons.map((reason) => h('li', {}, reason)));
  go.disabled = !eligible.length;
  go.addEventListener('click', async (click) => {
    go.disabled = true;
    const done = await deleteDead(sdk, eligible, {
      via: viaOf(click),
      onProgress: (at, of) => (said.textContent = `Deleting ${at} of ${of}…`),
    });
    sheet.close();
    if (done.ok) sdk.ui.toast(`Deleted ${done.deleted}`);
  });
}
