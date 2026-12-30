// Choosing a model: the list of a harness on a machine, searchable, with favourites.

import { h, icon, set } from '../kernel/dom.js';
import { load, save } from '../kernel/storage.js';

const FAVOURITES = 'models.fav';
const nameOf = (info) => info.label || info.id;

/** Favourites first, then by provider, keeping the server's order within each. */
export function modelGroups(models, favourites, search = '') {
  const needle = search.trim().toLowerCase();
  const found = models.filter(
    (m) => !needle || `${m.id} ${nameOf(m)} ${m.provider ?? ''}`.toLowerCase().includes(needle),
  );
  const groups = new Map();
  const starred = found.filter((m) => favourites.includes(m.id));
  if (starred.length) groups.set('Favourites', starred);
  for (const m of found) {
    if (favourites.includes(m.id)) continue;
    const provider = m.provider || 'Other';
    if (!groups.has(provider)) groups.set(provider, []);
    groups.get(provider).push(m);
  }
  return [...groups];
}

/**
 * @typedef {{kind: string, host?: string, current?: string|null, label?: string,
 *   onPick: (id: string, info: import('../sdk/types.js').ModelInfo) =>
 *     boolean|void|Promise<boolean|void>}} PickerOptions
 *   `label` names the button; `onPick` answering false keeps the picker open for another try
 */

/**
 * The picker as a form, for a view that shows it in place.
 * @param {any} sdk @param {PickerOptions} options @returns {HTMLElement}
 */
export function createModelPicker(sdk, { kind, host, current, label = 'Choose', onPick }) {
  let models = [];
  let chosen = current;
  const saved = load(FAVOURITES, []);
  let favourites = Array.isArray(saved) ? saved : [];

  const search = /** @type {HTMLInputElement} */ (
    h('input', { type: 'search', 'aria-label': 'Search models', placeholder: 'Search models' })
  );
  const list = h('div', { class: 'model-list', role: 'radiogroup', 'aria-label': 'Models' });
  const go = h('button', { type: 'submit', class: 'btn primary', disabled: true }, label);
  const form = h(
    'form',
    { class: 'model' },
    search,
    list,
    h('div', { class: 'sheet-actions' }, go),
  );
  list.append(h('p', { class: 'muted' }, 'Loading…'));

  function star(info) {
    const on = favourites.includes(info.id);
    const button = h(
      'button',
      {
        type: 'button',
        class: 'btn icon-btn model-star',
        'aria-pressed': String(on),
        'aria-label': `Favourite ${nameOf(info)}`,
      },
      icon(on ? 'star-filled' : 'star'),
    );
    button.addEventListener('click', () => {
      favourites = on ? favourites.filter((id) => id !== info.id) : [...favourites, info.id];
      save(FAVOURITES, favourites);
      draw();
    });
    return button;
  }

  function row(info) {
    const radio = /** @type {HTMLInputElement} */ (
      h('input', { type: 'radio', name: 'model', value: info.id, disabled: info.denied })
    );
    radio.checked = info.id === chosen;
    radio.addEventListener('change', () => {
      chosen = info.id;
      set(go, 'disabled', chosen === current);
    });
    return h(
      'div',
      { class: 'model-row' },
      h(
        'label',
        {},
        radio,
        h('span', {}, nameOf(info)),
        info.id === current && h('span', { class: 'model-note' }, 'current'),
        info.denied && h('span', { class: 'model-note' }, 'not allowed here'),
      ),
      star(info),
    );
  }

  function draw() {
    const groups = modelGroups(models, favourites, search.value);
    list.replaceChildren(
      ...groups.flatMap(([title, found]) => [h('h3', {}, title), ...found.map(row)]),
    );
    if (!groups.length) list.append(h('p', { class: 'muted' }, 'No model matches.'));
  }

  search.addEventListener('input', draw);
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (!chosen || chosen === current) return;
    const info = models.find((m) => m.id === chosen);
    set(go, 'disabled', true);
    if ((await onPick(chosen, info)) === false) set(go, 'disabled', false);
  });

  sdk.api.get('/api/models', { kind, host }).then(
    (answer) => {
      models = answer.models;
      draw();
    },
    (error) => {
      list.replaceChildren(
        h('p', { class: 'muted' }, `Could not load the models: ${error.message}.`),
      );
    },
  );
  return form;
}

/**
 * The picker in a sheet of its own, which closes when `onPick` accepts. Only one sheet is open
 * at a time: from inside another sheet use createModelPicker.
 * @param {any} sdk @param {PickerOptions} options
 * @returns {{close: () => void}}
 */
export function openModelPicker(sdk, options) {
  let sheet = null;
  const onPick = async (id, info) => {
    const done = (await options.onPick(id, info)) !== false;
    if (done) sheet.close();
    return done;
  };
  sheet = sdk.ui.sheet('Model', createModelPicker(sdk, { ...options, onPick }));
  return sheet;
}
