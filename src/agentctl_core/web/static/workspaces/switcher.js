// The switcher: every workspace in order, renamed, moved and deleted in place, and new ones made
// from the templates.

import { h } from '../kernel/dom.js';
import { LIMITS, panels, fromWire } from './tree.js';

const find = (root, selector) => /** @type {HTMLElement|null} */ (root.querySelector(selector));
const count = (ws) => panels(fromWire(ws.root)).length;
const button = (label, act, onclick, cls = 'btn') =>
  h('button', { type: 'button', class: cls, 'data-act': act, onclick }, label);

/**
 * @param {{sdk: any, list: any[], active: string, canWrite: boolean, templates: any[],
 *   onOpen: (id: string) => void, onRename: (ws: any, name: string) => void,
 *   onMove: (id: string, by: number) => void, onDelete: (ws: any) => void,
 *   onNew: (template: any) => void, onClose?: () => void}} opts
 * @returns {{update: (list: any[], active: string) => void, close: () => void}}
 */
export function openSwitcher({ sdk, list, active, canWrite, templates, onClose, ...on }) {
  const body = h('div', { class: 'ws-switcher' });
  let renaming = null;
  let sheet = null;

  const close = () => sheet.close();
  const open = (id) => {
    close();
    on.onOpen(id);
  };

  function nameField(ws) {
    const input = /** @type {HTMLInputElement} */ (
      h('input', { value: ws.name, maxlength: '80', 'aria-label': 'Name' })
    );
    const done = (save) => {
      const name = input.value.trim();
      renaming = null;
      if (save && name && name !== ws.name) on.onRename(ws, name);
      paint(ws.id);
    };
    return h(
      'form',
      {
        class: 'ws-rename',
        onsubmit: (event) => {
          event.preventDefault();
          done(true);
        },
        onkeydown: (event) => {
          if (event.key !== 'Escape') return;
          event.preventDefault();
          event.stopPropagation();
          done(false);
        },
      },
      input,
      h('button', { type: 'submit', class: 'btn primary' }, 'Save'),
    );
  }

  function rename(ws) {
    renaming = ws.id;
    paint();
    const input = /** @type {HTMLInputElement} */ (find(body, '.ws-rename input'));
    input.focus();
    input.select();
  }

  function row(ws, at) {
    const shown = ws.id === active;
    const n = count(ws);
    const main =
      renaming === ws.id
        ? nameField(ws)
        : h(
            'button',
            {
              type: 'button',
              class: 'ws-row-open',
              'aria-current': shown ? 'true' : false,
              onclick: () => open(ws.id),
            },
            h('b', {}, ws.name),
            h('small', {}, `${n} panel${n === 1 ? '' : 's'}`),
          );
    const up = button('Up', 'up', () => on.onMove(ws.id, -1), 'btn quiet');
    const down = button('Down', 'down', () => on.onMove(ws.id, 1), 'btn quiet');
    up.toggleAttribute('disabled', at === 0);
    down.toggleAttribute('disabled', at === list.length - 1);
    return h(
      'div',
      { class: shown ? 'ws-row on' : 'ws-row', 'data-id': ws.id },
      main,
      canWrite &&
        h(
          'div',
          { class: 'ws-row-acts' },
          button('Rename', 'rename', () => rename(ws), 'btn quiet'),
          up,
          down,
          button('Delete', 'delete', () => on.onDelete(ws), 'btn quiet ws-delete'),
        ),
    );
  }

  /** @param {string} [keep] the row that gets the focus */
  function paint(keep) {
    const full = list.length >= LIMITS.workspaces;
    const made = templates.map((template) => {
      const add = button(template.label, template.id, () => {
        close();
        on.onNew(template);
      });
      add.toggleAttribute('disabled', full);
      return add;
    });
    body.replaceChildren(
      h('div', { class: 'ws-rows' }, ...list.map(row)),
      ...(canWrite
        ? [h('div', { class: 'ws-new' }, h('span', {}, 'New:'), ...made)]
        : [h('p', { class: 'ws-note' }, 'This device can only look.')]),
      ...(full ? [h('p', { class: 'ws-note' }, `At most ${LIMITS.workspaces} workspaces`)] : []),
    );
    if (keep) find(body, `[data-id="${CSS.escape(keep)}"] .ws-row-open`)?.focus();
  }

  body.addEventListener('keydown', (event) => {
    const target = /** @type {Element} */ (event.target);
    if (target.closest('input')) return;
    const rows = [...body.querySelectorAll('.ws-row')];
    const held = target.closest('.ws-row');
    const at = rows.indexOf(held);
    const step = { j: 1, ArrowDown: 1, k: -1, ArrowUp: -1 }[event.key];
    const ws = list[at];
    if (step) {
      const next = rows[(Math.max(at, 0) + step + rows.length) % rows.length];
      if (next) find(next, '.ws-row-open')?.focus();
    } else if (event.key === 'r' && ws && canWrite) rename(ws);
    else if (event.key === 'Delete' && ws && canWrite) on.onDelete(ws);
    else return;
    event.preventDefault();
    event.stopPropagation();
  });

  paint();
  sheet = sdk.ui.sheet('Workspaces', body, { onClose });
  find(body, '.ws-row.on .ws-row-open')?.focus();
  return {
    update(next, shown) {
      if (!body.isConnected) return;
      const held = document.activeElement?.closest('.ws-row')?.getAttribute('data-id');
      list = next;
      active = shown;
      if (!renaming) paint(held);
    },
    close,
  };
}
