// Form controls, labelled.

import { h } from '../kernel/dom.js';

let counter = 0;
const nextId = () => `field-${(counter += 1)}`;

/**
 * A label over an input, with a hint and an error under it.
 * @param {string} label @param {HTMLElement} input
 * @param {{hint?: string, error?: string}} [opts]
 */
export function field(label, input, { hint, error } = {}) {
  input.id ||= nextId();
  const notes = [];
  const note = (text, kind) => {
    if (!text) return null;
    const id = `${input.id}-${kind}`;
    notes.push(id);
    return h('p', { id, class: `field-${kind}`, role: kind === 'error' ? 'alert' : false }, text);
  };
  const el = h(
    'div',
    { class: 'field' },
    h('label', { for: input.id }, label),
    input,
    note(hint, 'hint'),
    note(error, 'error'),
  );
  if (notes.length) input.setAttribute('aria-describedby', notes.join(' '));
  if (error) input.setAttribute('aria-invalid', 'true');
  return el;
}

/** @param {string} label @param {{checked?: boolean, onChange?: (on: boolean) => void}} [opts] */
export function checkbox(label, { checked = false, onChange } = {}) {
  const input = /** @type {HTMLInputElement} */ (
    h('input', { type: 'checkbox', onchange: () => onChange?.(input.checked) })
  );
  input.checked = checked;
  return h('label', { class: 'check' }, input, h('span', {}, label));
}

/**
 * One of a few values, side by side. Native radios, so the arrow keys work.
 * @param {{value: string, label: string}[]} options @param {string} value
 * @param {(value: string) => void} onChange
 * @param {{label?: string}} [opts] the name of the group
 */
export function segmented(options, value, onChange, { label } = {}) {
  const name = nextId();
  return h(
    'div',
    { class: 'seg', role: 'radiogroup', 'aria-label': label },
    options.map((option) => {
      const input = /** @type {HTMLInputElement} */ (
        h('input', {
          type: 'radio',
          name,
          value: option.value,
          onchange: () => onChange(option.value),
        })
      );
      input.checked = option.value === value;
      return h('label', {}, input, h('span', {}, option.label));
    }),
  );
}
