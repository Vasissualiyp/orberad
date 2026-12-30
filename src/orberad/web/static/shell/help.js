// The keyboard help, written from the registry of commands; on a touch screen, the gestures too.

import { h } from '../kernel/dom.js';
import { openSheet } from '../ui/sheet.js';

const GROUPS = ['Move', 'Open', 'Marks', 'Views', 'Conversation', 'Compose', 'Go to', 'Other'];
const SHOWN = { ArrowDown: '↓', ArrowUp: '↑', ArrowLeft: '←', ArrowRight: '→', Escape: 'Esc' };
// what a finger does; the keyboard help shows these on a touch screen, the keymap page too
export const GESTURES = [
  ['Swipe a card right', 'Mark done'],
  ['Swipe a card left', 'Move, idle, open'],
  ['Hold a card', 'Its actions'],
  ['Pull the list down', 'Reload it'],
  ['Swipe from the left edge', 'Back'],
  ['Drag a sheet down', 'Close it'],
  ['Tap an agent in the graph', 'Open its conversation'],
  ['Hold an agent in the graph', 'Select it'],
  ['Drag an agent in the graph', 'Move it'],
  ['Tap twice, then drag a circle or project', 'Move it'],
  ['Pinch the graph', 'Zoom'],
  ['Tap twice on empty space', 'Fit the graph to the screen'],
];

export const keyText = (key) => SHOWN[key] ?? key;

/** Commands with keys by group, one row for each label with all its keys. */
export function helpGroups(commands) {
  const groups = new Map();
  for (const command of commands) {
    const keys = (command.keys ?? []).filter(Boolean);
    if (!keys.length) continue;
    const name = command.group || 'Other';
    if (!groups.has(name)) groups.set(name, new Map());
    const rows = groups.get(name);
    const known = rows.get(command.label)?.keys ?? [];
    const all = [...new Set([...known, ...keys])];
    rows.set(command.label, { keys: all, label: command.label });
  }
  const rank = (name) => (GROUPS.includes(name) ? GROUPS.indexOf(name) : GROUPS.length);
  return [...groups]
    .sort(([a], [b]) => rank(a) - rank(b))
    .map(([name, rows]) => ({ name, rows: [...rows.values()] }));
}

function section(title, rows) {
  return h(
    'section',
    { class: 'help-group' },
    h('h3', {}, title),
    h(
      'dl',
      { class: 'keys' },
      rows.map(([term, does]) => [h('dt', {}, term), h('dd', {}, does)]),
    ),
  );
}

export function openHelp(commands) {
  const sections = helpGroups(commands).map(({ name, rows }) =>
    section(
      name,
      rows.map(({ keys, label }) => [keys.map((key) => h('kbd', {}, keyText(key))), label]),
    ),
  );
  if (window.matchMedia('(any-pointer: coarse)').matches) {
    sections.push(section('Gestures', GESTURES));
  }
  return openSheet('Keyboard', h('div', { class: 'help' }, sections), { wide: true });
}
