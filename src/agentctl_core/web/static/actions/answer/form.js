// A question with several parts, or one that takes several choices: nothing is sent until
// "Send answer".

import { h, text } from '../../kernel/dom.js';
import { field } from '../../ui/form.js';
import { viaOf } from '../errors.js';
import { bodyFor, formValid, rangeText } from './logic.js';

let counter = 0;

/**
 * One part: its controls write into `values[part.key]`.
 * @param {any} part @param {{[key: string]: any}} values @param {() => void} changed
 * @returns {{el: HTMLElement, choose: (n: number) => boolean, part: any}}
 */
function block(part, values, changed, quiet) {
  counter += 1;
  const name = `answer-${counter}`;
  const value = (values[part.key] ??= { values: [], text: '' });
  const inputs = [];
  const count = h('p', { class: 'answer-range' });
  let box = null;

  function read() {
    value.values = inputs.filter((i) => i.el.checked).map((i) => i.label);
    value.text = box?.value ?? '';
    if (part.multi) text(count, rangeText(part, value.values.length + (value.text.trim() ? 1 : 0)));
    changed();
  }

  const free = part.kind === 'text' || part.kind === 'number' || !part.options?.length;
  const rows = (free ? [] : part.options).map((option) => {
    const el = /** @type {HTMLInputElement} */ (
      h('input', {
        type: part.multi ? 'checkbox' : 'radio',
        name,
        onchange: () => {
          if (!part.multi && box) box.value = '';
          read();
        },
      })
    );
    el.checked = value.values.includes(option.label);
    inputs.push({ el, label: option.label, n: option.n });
    return h(
      'label',
      { class: 'check answer-check' },
      el,
      h(
        'span',
        {},
        `${option.n} · ${option.label}`,
        option.description && h('small', {}, option.description),
      ),
    );
  });
  if (free || part.custom) {
    box = /** @type {HTMLInputElement} */ (
      h('input', {
        type: part.kind === 'number' ? 'number' : 'text',
        inputmode: part.kind === 'number' ? 'numeric' : false,
        oninput: () => {
          if (!part.multi && box.value) for (const i of inputs) i.el.checked = false;
          read();
        },
      })
    );
    box.value = value.text;
  }
  const required = part.required !== false;
  const heading = part.title || (quiet ? '' : part.text);
  const el = h(
    'fieldset',
    { class: 'answer-part' },
    h('legend', {}, heading || 'Answer', required ? h('span', { class: 'answer-req' }, ' *') : ''),
    !quiet && part.title && h('p', { class: 'answer-question' }, part.text),
    rows,
    box && field(free ? 'Your answer' : 'Or type an answer', box),
    part.multi ? count : null,
  );
  if (part.multi) text(count, rangeText(part, value.values.length));

  /** A digit: toggle (several choices) or choose (one). */
  function choose(n) {
    const found = inputs.find((i) => i.n === n);
    if (!found) return false;
    found.el.checked = part.multi ? !found.el.checked : true;
    if (!part.multi && box) box.value = '';
    read();
    return true;
  }
  return { el, choose, part };
}

/**
 * @param {any} card
 * @param {{onSend: (body: object, via: 'click'|'key'|null) => void, quiet?: boolean}} opts
 *   `quiet`: the text of the single part is shown beside the form already
 * @returns {{el: HTMLElement, choose: (n: number) => boolean}}
 */
export function createForm(card, { onSend, quiet = false }) {
  const { question } = card;
  /** @type {{[key: string]: import('./logic.js').PartValue}} */
  const values = {};
  const send = /** @type {HTMLButtonElement} */ (
    h('button', { type: 'submit', class: 'btn primary lg' }, 'Send answer')
  );
  const changed = () => (send.disabled = !formValid(question, values));
  const alone = quiet && question.parts.length === 1;
  let pressed = null; // the press that submits
  const blocks = question.parts.map((part) => block(part, values, changed, alone));
  const el = h(
    'form',
    {
      class: 'answer-form',
      novalidate: true,
      onsubmit: (event) => {
        event.preventDefault();
        if (!formValid(question, values)) return;
        // a submit is made by a press of the button or of Enter in a field
        const via = viaOf(pressed);
        onSend(bodyFor(card, values), via);
      },
      onclick: (event) => event.target.closest?.('[type=submit]') && (pressed = event),
      onkeydown: (event) => event.key === 'Enter' && (pressed = event),
    },
    blocks.map((b) => b.el),
    // the button stays in sight while long parts scroll under it
    h('div', { class: 'answer-send' }, send),
  );
  changed();

  /** A digit goes to the first part that is not answered yet, else to the first that takes it. */
  function choose(n) {
    const open = blocks.filter((b) => !values[b.part.key]?.values.length);
    return [...open, ...blocks].some((b) => b.choose(n));
  }
  return { el, choose };
}
