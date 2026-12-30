// The rows of chips that fill the form: `StartOptions.sources`, what plugins know of to start
// from (a recent plan, a template). A chip only fills; nothing starts until Start.

import { h, text } from '../../kernel/dom.js';

const list = (value) => (Array.isArray(value) ? value : []);

function chip(option, pick) {
  const why = option.disabled || '';
  return h(
    'button',
    {
      type: 'button',
      class: 'new-chip new-source',
      title: why || option.detail || null,
      'aria-disabled': why ? 'true' : null,
      onclick: () => why || pick(option),
    },
    h('span', {}, option.label, why && h('small', {}, why)),
  );
}

/**
 * @param {(option: any) => Promise<string>|string} fill fills the form with an option and
 *   answers what to say about it
 */
export function createSources(fill) {
  const status = h('p', { class: 'hint', role: 'status' });
  const rows = h('div', { class: 'new-sources-rows' });
  const el = h('div', { class: 'new-sources', hidden: true }, rows, status);
  let made = '';

  async function pick(option) {
    text(status, (await fill(option)) || `Filled in from ${option.label}.`);
  }

  return {
    el,
    /** @param {any[]} sources */
    show(sources) {
      const shown = list(sources).filter((source) => list(source?.options).length);
      el.hidden = !shown.length;
      const next = JSON.stringify(shown);
      if (next === made) return; // the chip that has the focus stays where it is
      made = next;
      text(status, '');
      rows.replaceChildren(
        ...shown.map((source) =>
          h(
            'div',
            { class: 'field' },
            h('span', { class: 'field-name', 'aria-hidden': 'true' }, source.label),
            h(
              'div',
              { class: 'new-chips', role: 'group', 'aria-label': source.label },
              list(source.options).map((option) => chip(option, pick)),
            ),
          ),
        ),
      );
    },
  };
}
