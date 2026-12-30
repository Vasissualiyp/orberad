// What stands around the tiling area: the bar with its picker and mode switch, and the palette of
// edit mode.

import { h, icon } from '../kernel/dom.js';
import { panes } from '../kernel/panes.js';
import { isOpen, panelTypes } from './chooser.js';
import * as tree from './tree.js';

/** Focus goes where the typing and the keys should: into the pane, not left in the last one. */
export function focusInto(pane) {
  if (!pane || pane.contains(document.activeElement)) return;
  const view = panes(pane)[0]?.el;
  const found = view?.querySelector('[data-card], [data-log]') ?? view ?? pane;
  if (found.tabIndex < 0) found.tabIndex = -1;
  found.focus({ preventScroll: true });
}

function build() {
  const pick = h('button', { type: 'button', class: 'ws-pick', disabled: true }, 'Workspaces');
  const add = h(
    'button',
    { type: 'button', class: 'btn ws-add', 'aria-label': 'Add a panel', hidden: true },
    icon('plus'),
    h('span', {}, 'Panel'),
  );
  const mode = (name, label) => h('button', { type: 'button', 'data-mode': name }, label);
  const modes = h(
    'div',
    { class: 'ws-mode', role: 'group', 'aria-label': 'Workspace mode', hidden: true },
    mode('work', 'Work'),
    mode('edit', 'Edit'),
  );
  const chip = h('span', { class: 'ws-prefix', hidden: true }, 'C-b');
  const offline = h(
    'span',
    { class: 'ws-note ws-offline', hidden: true, role: 'status' },
    'Offline: changes are kept and saved when back',
  );
  const stale = h(
    'span',
    { class: 'ws-note ws-stale', hidden: true, role: 'status' },
    'Saved layouts are read from a copy: the machine that keeps them does not answer',
  );
  const bar = h('div', { class: 'ws-bar' }, pick, add, modes, chip, offline, stale);
  const palette = h('div', {
    class: 'ws-pal',
    role: 'toolbar',
    'aria-label': 'Panel types',
    hidden: true,
  });
  const area = h('div', {});
  const root = h('div', { class: 'ws-page' }, bar, palette, area);
  return { root, pick, add, modes, chip, offline, stale, palette, area };
}

/**
 * @param {{sdk: any, ws: () => any, canWrite: () => boolean, phone: () => boolean,
 *   editing: () => boolean}} page
 */
export function createChrome(page) {
  const { sdk, ws, canWrite, phone, editing } = page;
  const ui = build();
  let tiles = '';

  function paintBar() {
    const current = ws();
    const arrange = Boolean(current) && canWrite() && !phone();
    ui.pick.textContent = current?.name ?? 'Workspaces';
    ui.pick.toggleAttribute('disabled', !current);
    ui.add.hidden = !current || !canWrite() || phone();
    ui.modes.hidden = !arrange;
    for (const button of ui.modes.children) {
      const on = (button.getAttribute('data-mode') === 'edit') === editing();
      button.setAttribute('aria-pressed', String(on));
    }
    ui.offline.hidden = sdk.state.get().conn.sse !== 'down';
  }

  function paintPalette() {
    const current = ws();
    ui.palette.hidden = !editing();
    if (!editing()) return;
    const items = panelTypes(sdk);
    const dimmed = items.map((item) => isOpen(sdk, item.type, current));
    const count = tree.panels(current.root).length;
    const key = JSON.stringify([items.map((item) => item.type), dimmed, count]);
    if (key === tiles) return;
    tiles = key;
    ui.palette.replaceChildren(
      ...items.map((item, at) =>
        h(
          'button',
          {
            type: 'button',
            class: 'ws-tile',
            'data-type': item.type,
            'aria-disabled': dimmed[at] ? 'true' : false,
            title: dimmed[at] ? 'Already open: click to go there' : false,
          },
          icon(item.icon),
          h('span', {}, item.title),
        ),
      ),
      h('span', { class: 'ws-count' }, `${count}/${tree.LIMITS.panels}`),
      h('span', { class: 'ws-hint' }, 'Drag onto a panel edge or into the margin'),
    );
  }

  return {
    ...ui,
    paint() {
      paintBar();
      paintPalette();
    },
  };
}
