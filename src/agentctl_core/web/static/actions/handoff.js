// Handing an agent's work to a new one: what would happen is shown before anything starts.

import { agentPath } from '../kernel/api.js';
import { cardOf, titleOf } from '../kernel/cards.js';
import { loadCss } from '../kernel/css.js';
import { h, set, text } from '../kernel/dom.js';
import { checkbox, field, segmented } from '../ui/form.js';
import { explain, viaOf } from './errors.js';
import { createModelPicker } from './models.js';

const WAIT_MS = 300;

/** A model field: what is chosen, and the picker in place of the button that asks for it. */
export function modelField(sdk, where, chosen, changed) {
  const value = h('span', { class: 'model-value' });
  const choose = h('button', { type: 'button', class: 'btn' }, 'Choose…');
  const holder = h('div');
  let id = chosen ?? '';
  const show = () => text(value, id || 'Default model');
  choose.addEventListener('click', () => {
    const picker = createModelPicker(sdk, {
      ...where(),
      current: id,
      label: 'Use this model',
      onPick: (picked) => {
        id = picked;
        show();
        holder.replaceChildren();
        changed?.();
      },
    });
    holder.replaceChildren(picker);
  });
  show();
  const el = h(
    'div',
    { class: 'field' },
    h('span', { class: 'field-label' }, 'Model'),
    h('div', { class: 'model-line' }, value, choose),
    holder,
  );
  return {
    el,
    value: () => id,
    reset() {
      id = '';
      show();
      holder.replaceChildren();
    },
  };
}

export function options(select, values, chosen) {
  select.replaceChildren(...values.map((value) => h('option', { value }, value)));
  select.value = chosen;
}

export function handoffSheet(sdk, card) {
  loadCss('css/handoff.css');
  let since = card.state_since;
  let asked = 0;
  let timer = null;
  let sheet = null;
  let preview = null;
  const choice = { kind: '', host: '', cwd: '' };

  const kinds = h('div');
  const host = /** @type {HTMLSelectElement} */ (h('select'));
  const cwd = /** @type {HTMLInputElement} */ (h('input', { type: 'text', autocomplete: 'off' }));
  const model = modelField(
    sdk,
    () => ({ kind: choice.kind, host: choice.host }),
    '',
    () => reload(),
  );
  const note = /** @type {HTMLTextAreaElement} */ (h('textarea', { rows: '2', maxlength: '4000' }));
  const include = checkbox('Include the conversation', { checked: true, onChange: () => reload() });
  const size = h('span', { class: 'muted' });
  const marks = h('div', { class: 'field', hidden: true });
  let markOld = 'done';
  const close = checkbox('Close this agent', { onChange: (on) => set(marks, 'hidden', !on) });
  marks.append(
    h('span', { class: 'field-label' }, 'Then mark it'),
    segmented(
      [
        { value: 'done', label: 'Done' },
        { value: 'idle', label: 'Idle' },
      ],
      markOld,
      (value) => (markOld = value),
      { label: 'Then mark it' },
    ),
  );
  const brief = h('pre', { class: 'brief' }, 'Loading…');
  const warnings = h('ul', { class: 'warnings' });
  const said = h('p', { class: 'field-error', role: 'status' });
  const start = /** @type {HTMLButtonElement} */ (
    h('button', { type: 'button', class: 'btn primary', disabled: true }, 'Start')
  );
  const cancel = h('button', { type: 'button', class: 'btn' }, 'Cancel');

  const including = () => include.querySelector('input').checked;

  /** Only the newest answer is shown. */
  async function load() {
    const n = (asked += 1);
    const query = { ...choice, model: model.value(), transcript: including() ? '1' : '0' };
    let next;
    try {
      next = await sdk.api.get(agentPath(card.ref, '/handoff'), query);
    } catch (error) {
      if (n === asked) said.textContent = explain(error, 'Preview');
      return;
    }
    if (n !== asked) return;
    const first = !preview;
    preview = next;
    if (first) {
      const { kind, host: machine, cwd: directory } = next.defaults;
      Object.assign(choice, { kind, host: machine, cwd: directory });
      cwd.value = choice.cwd;
      options(host, next.hosts, choice.host);
      const radios = next.kinds.map((value) => ({ value, label: value }));
      const pick = (kind) => {
        choice.kind = kind;
        model.reset();
        reload();
      };
      kinds.replaceChildren(segmented(radios, choice.kind, pick, { label: 'Harness' }));
    }
    text(brief, next.brief);
    const { turns, bytes } = next.transcript;
    text(size, including() ? `${turns} turns, ${Math.ceil(bytes / 1024)} KB` : '');
    warnings.replaceChildren(...next.warnings.map((warning) => h('li', {}, warning)));
    start.disabled = false;
  }

  function reload() {
    start.disabled = true;
    clearTimeout(timer);
    timer = setTimeout(load, WAIT_MS);
  }

  host.addEventListener('change', () => {
    choice.host = host.value;
    model.reset();
    reload();
  });
  cwd.addEventListener('input', () => {
    choice.cwd = cwd.value;
    reload();
  });

  start.addEventListener('click', async (event) => {
    start.disabled = true;
    said.textContent = '';
    const closing = close.querySelector('input').checked;
    const via = viaOf(event);
    const body = {
      confirm: true,
      via,
      ...choice,
      model: model.value() || undefined,
      note: note.value.trim(),
      transcript: including(),
      close_source: closing,
      ...(closing && { mark_old: markOld, expect_since: since }),
    };
    try {
      const answer = await sdk.api.post(agentPath(card.ref, '/handoff'), body, { via });
      sheet.close();
      const open = () => sdk.nav.go(sdk.nav.agent(answer.card.ref));
      sdk.ui.toast(`Handed off to ${answer.card.sid}`, { action: { label: 'Open', run: open } });
    } catch (error) {
      if (error.code === 'stale') {
        since = error.extra?.state_since ?? cardOf(sdk.state.get(), card.ref)?.state_since;
        said.textContent = 'The agent moved on';
        load();
      } else {
        said.textContent = explain(error, 'Hand off', { host: choice.host });
        start.disabled = false;
      }
    }
  });
  cancel.addEventListener('click', () => sheet.close());

  const body = h(
    'div',
    { class: 'handoff' },
    h('div', { class: 'field' }, h('span', { class: 'field-label' }, 'Harness'), kinds),
    model.el,
    field('Machine', host),
    field('Directory', cwd),
    field('Note (optional)', note),
    h('div', { class: 'handoff-line' }, include, size),
    close,
    marks,
    warnings,
    h('h3', {}, 'What the new agent is told'),
    brief,
    said,
    h('div', { class: 'sheet-actions' }, cancel, start),
  );
  sheet = sdk.ui.sheet(`Hand off ${titleOf(card)}`, body, {
    wide: true,
    onClose: () => clearTimeout(timer),
  });
  load();
}
