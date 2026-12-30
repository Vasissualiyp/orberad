// One control for each field of a settings schema.

import { h } from '../kernel/dom.js';
import { field as labelled, segmented } from '../ui/form.js';
import { toRaw } from './logic.js';

function control(entry, value, { onChange, locked }) {
  const { kind, rule } = entry;
  const raw = toRaw(entry, value);
  if (kind === 'switch') {
    const box = /** @type {HTMLInputElement} */ (
      h('input', { type: 'checkbox', role: 'switch', class: 'switch', disabled: locked })
    );
    box.checked = Boolean(raw);
    box.addEventListener('change', onChange);
    return { el: box, read: () => box.checked };
  }
  if (kind === 'segmented') {
    let chosen = raw;
    const rows = rule.enum.map((v) => ({ value: v, label: v }));
    const el = segmented(rows, raw, (v) => ((chosen = v), onChange()), { label: entry.label });
    for (const radio of el.querySelectorAll('input')) radio.disabled = locked;
    return { el, read: () => chosen };
  }
  if (kind === 'select') {
    const el = /** @type {HTMLSelectElement} */ (
      h(
        'select',
        { disabled: locked },
        rule.enum.map((v) => h('option', { value: v }, v)),
      )
    );
    el.value = raw;
    el.addEventListener('change', onChange);
    return { el, read: () => el.value };
  }
  const area = kind === 'lines' || kind === 'json';
  const attrs = {
    disabled: locked,
    spellcheck: 'false',
    autocomplete: 'off',
    autocapitalize: 'off',
    ...(area ? { rows: '4', class: 'mono' } : {}),
    ...(kind === 'secret' ? { type: 'password', autocomplete: 'new-password' } : {}),
    ...(kind === 'text' ? { type: 'text', maxlength: rule.maxLength } : {}),
    ...(kind === 'number'
      ? { type: 'number', min: rule.minimum, max: rule.maximum, step: rule.multipleOf ?? 'any' }
      : {}),
    ...(kind === 'secret' && value ? { placeholder: 'set' } : {}),
  };
  const el = /** @type {HTMLInputElement} */ (h(area ? 'textarea' : 'input', attrs));
  el.value = raw;
  el.addEventListener('change', onChange);
  return { el, read: () => el.value };
}

const fileNote = (some) =>
  some
    ? 'The locked ones can only be changed in the config file'
    : 'Can only be changed in the config file';

/**
 * @param {any[]} fields from fieldsOf @param {{[name: string]: any}} held
 * @param {{locked?: boolean, viewer?: boolean, onChange?: () => void}} [opts]
 * @returns {{nodes: Node[], raw: () => object, cleared: Set<string>,
 *   fail: (name: string, message: string) => boolean, reset: () => void}}
 */
export function buildFields(fields, held, opts = {}) {
  const { locked = false, viewer = false, onChange = () => {} } = opts;
  const readers = new Map();
  const notes = new Map(); // name, "outer.inner" for an object's -> the line under it
  const cleared = new Set();

  /** `said`: its object's note already says that it is the config file's. */
  function row(entry, value, key, said = false) {
    // a viewer is not sent what only the config file changes: a line, not an empty control
    if (viewer && entry.fileOnly) {
      return h(
        'div',
        { class: 'field', 'data-setting': key },
        h('span', { class: 'field-name' }, entry.label),
        h('p', { class: 'field-hint' }, "Set in the owner's config file"),
      );
    }
    if (entry.kind === 'object') {
      const filed = (inner) => entry.fileOnly || inner.fileOnly;
      const count = entry.fields.filter(filed).length;
      const nodes = entry.fields.map((inner) => {
        const own = { ...inner, fileOnly: filed(inner) };
        return row(own, value?.[inner.name], `${key}.${inner.name}`, own.fileOnly);
      });
      const some = count < entry.fields.length;
      const note = count > 0 && !viewer && h('p', { class: 'field-hint' }, fileNote(some));
      return h('fieldset', {}, h('legend', {}, entry.label), note, nodes);
    }
    const fixed = locked || entry.fileOnly;
    const made = control(entry, value, { onChange, locked: fixed });
    readers.set(key, made.read);
    const error = h('p', { class: 'field-error', role: 'alert', hidden: true });
    notes.set(key, error);
    const told = /takes effect after (a )?restart/i.test(entry.hint);
    const hint = [
      entry.hint,
      entry.fileOnly
        ? !said && fileNote(false)
        : entry.restart && !told && 'Takes effect after a restart',
    ]
      .filter(Boolean)
      .join(' · ');
    const el =
      entry.kind === 'segmented'
        ? h(
            'div',
            { class: 'field' },
            h('span', { class: 'field-name' }, entry.label),
            made.el,
            hint && h('p', { class: 'field-hint' }, hint),
          )
        : labelled(entry.label, made.el, { hint });
    el.classList.add(`setting-${entry.kind}`);
    el.dataset.setting = key;
    if (entry.kind === 'secret' && value && !fixed) {
      const clear = h('button', { type: 'button', class: 'btn' }, 'Clear');
      clear.addEventListener('click', () => {
        cleared.add(key);
        /** @type {HTMLInputElement} */ (made.el).value = '';
        made.el.setAttribute('placeholder', 'will be cleared');
        onChange();
      });
      el.append(clear);
    }
    el.append(error);
    return el;
  }

  const nodes = fields.map((entry) => row(entry, held[entry.name], entry.name));

  return {
    nodes,
    cleared,
    raw() {
      const out = {};
      for (const [key, read] of readers) {
        const entry = fields.find((f) => f.name === key);
        if (entry) out[key] = read();
        else {
          const outer = fields.find((f) => f.kind === 'object' && key.startsWith(`${f.name}.`));
          (out[outer.name] ??= {})[key.slice(outer.name.length + 1)] = read();
        }
      }
      return out;
    },
    fail(name, message) {
      const note = notes.get(name);
      if (!note) return false;
      note.textContent = message;
      note.hidden = false;
      return true;
    },
    reset() {
      for (const note of notes.values()) note.hidden = true;
    },
  };
}
