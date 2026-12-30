// The sheets of the Plugins page: a question, the form that adds a plugin, and the notice a person
// agrees to. Everything a plugin or an index says goes in as text.

import { viaOf } from '../actions/errors.js';
import { h } from '../kernel/dom.js';
import { errorText, isHttps, noticeLines } from './logic.js';

/** An https address as a link, anything else as text. */
export function address(url) {
  if (!isHttps(url)) return h('span', { class: 'plugin-url' }, url);
  return h(
    'a',
    { class: 'plugin-url', href: url, target: '_blank', rel: 'noopener noreferrer' },
    url,
  );
}

const button = (label, more = {}) => h('button', { type: 'button', class: 'btn', ...more }, label);

/**
 * @param {any} sdk
 * @param {{title: string, text: string, label: string, danger?: boolean, check?: string}} question
 * @returns {Promise<{via: any, checked: boolean}|null>} null when the person says no
 */
export function ask(sdk, { title, text, label, danger = false, check }) {
  return new Promise((resolve) => {
    let answer = null;
    const box = /** @type {HTMLInputElement} */ (h('input', { type: 'checkbox' }));
    const yes = button(label, { class: danger ? 'btn danger' : 'btn primary' });
    const no = button('Cancel', { 'data-autofocus': true });
    const content = h(
      'div',
      { class: 'plugins-sheet' },
      h('p', {}, text),
      check && h('label', { class: 'check' }, box, check),
      h('div', { class: 'sheet-actions' }, no, yes),
    );
    const sheet = sdk.ui.sheet(title, content, { onClose: () => resolve(answer) });
    no.addEventListener('click', () => sheet.close());
    yes.addEventListener('click', (event) => {
      answer = { via: viaOf(event), checked: box.checked };
      sheet.close();
    });
  });
}

/**
 * The notice, word for word, and the button that agrees to it.
 * @param {any} sdk @param {any} notice
 * @param {(via: any) => Promise<void>} agree the sheet stays, with the reason, when it rejects
 * @param {() => void} [onClose]
 */
export function openNotice(sdk, notice, agree, onClose) {
  const update = notice.kind === 'update';
  const error = h('p', { class: 'field-error', role: 'alert' });
  const yes = button(update ? 'Update' : 'Install', { class: 'btn primary' });
  const no = button('Cancel', { 'data-autofocus': true });
  const content = h(
    'div',
    { class: 'plugins-sheet' },
    h(
      'div',
      { class: 'plugin-notice' },
      // one block for each line: a long value wraps under it and cannot pass for a new one
      noticeLines(notice).map(({ text, warn, prose }) =>
        h('div', { class: 'notice-line', 'data-warn': warn, 'data-prose': prose }, text),
      ),
    ),
    error,
    h('div', { class: 'sheet-actions' }, no, yes),
  );
  const title = `${update ? 'Update' : 'Add'} ${notice.name}?`;
  const sheet = sdk.ui.sheet(title, content, { wide: true, onClose });
  no.addEventListener('click', () => sheet.close());
  yes.addEventListener('click', async (event) => {
    yes.setAttribute('disabled', '');
    error.textContent = '';
    try {
      await agree(viaOf(event));
      sheet.close();
    } catch (problem) {
      error.textContent = errorText(problem);
      yes.removeAttribute('disabled');
    }
  });
  return sheet;
}

/**
 * The form that adds a plugin: a git address, or one of the list the indexes give.
 * @param {any} sdk
 * @param {{indexes: any[], configured: boolean, via: any,
 *   fetch: (body: object, via: any) => Promise<void>,
 *   refresh: (via: any) => Promise<{indexes: any[], errors: string[]}|null>,
 *   onClose?: () => void}} how
 *   `fetch` rejects when the server refuses the address; the sheet then stays
 */
export function openAdd(sdk, { indexes, configured, via, fetch, refresh, onClose }) {
  const url = /** @type {HTMLInputElement} */ (
    h('input', {
      id: 'plugin-url',
      type: 'text',
      required: true,
      autocomplete: 'off',
      autocapitalize: 'none',
      spellcheck: 'false',
      placeholder: 'https://example.com/plugin.git',
      'data-autofocus': true,
    })
  );
  const ref = /** @type {HTMLInputElement} */ (
    h('input', {
      id: 'plugin-ref',
      type: 'text',
      autocomplete: 'off',
      autocapitalize: 'none',
      spellcheck: 'false',
    })
  );
  const error = h('p', { class: 'field-error', role: 'alert' });
  // Enter in a field clicks this button too, so its click says who sent the form
  let sent = null;
  const show = h('button', { class: 'btn primary' }, 'Show plugin');
  show.addEventListener('click', (event) => (sent = viaOf(event)));
  const form = h(
    'form',
    { novalidate: true },
    h('div', { class: 'field' }, h('label', { for: 'plugin-url' }, 'Git address'), url),
    h(
      'details',
      {},
      h('summary', {}, 'A certain version'),
      h('div', { class: 'field' }, h('label', { for: 'plugin-ref' }, 'Tag, branch or commit'), ref),
    ),
    h('div', { class: 'sheet-actions' }, show),
  );
  const list = h('ul', { class: 'plugin-offers' });
  const status = h('p', { class: 'muted', role: 'status' });
  const reload = button('Refresh the list', { class: 'btn quiet' });
  const content = h(
    'div',
    { class: 'plugins-sheet' },
    h('p', { class: 'muted' }, 'You see what a plugin is before anything is installed.'),
    error,
    form,
    configured && h('section', {}, h('h3', {}, 'From your list'), status, list, reload),
  );
  const sheet = sdk.ui.sheet('Add plugin', content, { onClose });

  async function look(body, how) {
    error.textContent = '';
    try {
      await fetch(body, how);
      sheet.close();
    } catch (problem) {
      error.textContent = errorText(problem);
    }
  }

  function draw(entries) {
    list.replaceChildren(
      ...entries.map((entry) => {
        const add = button('Add', { 'aria-label': `Add ${entry.name}` });
        add.addEventListener('click', (e) => look({ index_id: entry.id }, viaOf(e)));
        return h(
          'li',
          {},
          h('div', {}, h('strong', {}, entry.name), ` (${entry.id})`),
          h('div', {}, entry.description),
          h('div', {}, address(entry.url)),
          add,
        );
      }),
    );
  }

  async function load(how) {
    status.textContent = 'Loading the list…';
    try {
      const answer = await refresh(how);
      if (!answer) return;
      draw(answer.indexes);
      const none = answer.indexes.length ? '' : 'The list is empty.';
      status.textContent = [none, ...answer.errors].filter(Boolean).join(' ');
    } catch (problem) {
      status.textContent = errorText(problem);
    }
  }

  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const from = url.value.trim();
    if (!from) {
      error.textContent = 'Give the git address of the plugin.';
      url.focus();
      return;
    }
    const wanted = ref.value.trim();
    look(wanted ? { url: from, ref: wanted } : { url: from }, sent);
  });
  draw(indexes);
  reload.addEventListener('click', (event) => load(viaOf(event)));
  if (configured && !indexes.length) load(via);
  return sheet;
}
