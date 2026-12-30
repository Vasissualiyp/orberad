// Every key there is, by help group, with the scope it works in; two commands on one key in one
// scope are marked. A device with only a finger is shown the gestures instead.

import { loadCss } from '../kernel/css.js';
import { h } from '../kernel/dom.js';
import { points } from '../kernel/points.js';
import { GESTURES, keyText } from './help.js';
import { conflicts } from './keys-logic.js';
import { commandList } from './keys.js';

// a pane's scope is named as its kind: "timeline" is "Timeline"; a page's by its title
function where(scope) {
  if (scope === 'global') return 'Everywhere';
  if (!scope.startsWith('page:')) return scope.charAt(0).toUpperCase() + scope.slice(1);
  const id = scope.slice('page:'.length);
  return `On ${points.get('core.pages', id)?.title ?? id}`;
}

/** One row for each label and scope with all its keys, by help group. */
export function keyRows(commands) {
  const clashing = new Set(conflicts(commands).map(([key]) => key));
  const groups = new Map();
  for (const command of commands) {
    const keys = (command.keys ?? []).filter(Boolean);
    if (!keys.length) continue;
    const name = command.group || 'Other';
    if (!groups.has(name)) groups.set(name, new Map());
    const rows = groups.get(name);
    const id = `${command.scope} ${command.label}`;
    const row = rows.get(id) ?? { label: command.label, scope: command.scope, keys: [] };
    row.keys = [...new Set([...row.keys, ...keys])];
    row.clash = row.keys.some((key) => clashing.has(key));
    rows.set(id, row);
  }
  return [...groups].map(([name, rows]) => ({ name, rows: [...rows.values()] }));
}

function table(title, head, rows) {
  return h(
    'table',
    { class: 'keymap-table' },
    h('caption', {}, title),
    h(
      'thead',
      {},
      h(
        'tr',
        {},
        head.map((text) => h('th', { scope: 'col' }, text)),
      ),
    ),
    h('tbody', {}, rows),
  );
}

const keyTable = ({ name, rows }) =>
  table(
    name,
    ['Keys', 'Does', 'Where'],
    rows.map((row) =>
      h(
        'tr',
        { class: row.clash && 'keymap-clash' },
        h(
          'td',
          {},
          row.keys.map((key) => h('kbd', {}, keyText(key))),
        ),
        h('td', {}, row.label, row.clash && h('strong', {}, ' (key used twice)')),
        h('td', { class: 'muted' }, where(row.scope)),
      ),
    ),
  );

const gestureTable = () =>
  table(
    'Gestures',
    ['Gesture', 'Does'],
    GESTURES.map(([gesture, does]) => h('tr', {}, h('td', {}, gesture), h('td', {}, does))),
  );

/** @type {import('../sdk/types.js').ViewFactory} */
export function createKeymapPage(el) {
  loadCss('css/settings.css');
  const fine = window.matchMedia('(any-pointer: fine)').matches;
  const coarse = window.matchMedia('(any-pointer: coarse)').matches;
  const tables = fine ? keyRows(commandList()).map(keyTable) : [];
  el.append(h('div', { class: 'keymap' }, tables, (coarse || !fine) && gestureTable()));
  return { update() {}, focus() {}, destroy: () => el.replaceChildren() };
}
