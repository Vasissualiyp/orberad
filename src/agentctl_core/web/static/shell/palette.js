// The command palette: type a word, pick a command.

import { h, set } from '../kernel/dom.js';
import { load, save } from '../kernel/storage.js';
import { focusKeeper, holdOverlay } from '../ui/overlay.js';
import { moveActive } from '../ui/listbox.js';
import { applies, commandCtx, hereScope, runCommand } from './keys.js';
import {
  addHistory,
  completeWord,
  exactCommand,
  matchCommands,
  stepHistory,
} from './palette-logic.js';
import { toast } from './ui.js';

/** @param {any[]} commands @param {ReturnType<typeof import('./focus.js').createFocus>} focus */
export function openPalette(commands, focus) {
  // a command of a list or a chat needs one to be on the screen
  // the address is the one below the palette, which changes nothing about it
  const here = hereScope();
  const ofPage = (command) => String(command.scope).startsWith('page:');
  const anywhere = (command) => command.scope === 'global' || ofPage(command);
  const paneFor = (command) =>
    anywhere(command) ? focus.current(document.activeElement) : focus.find(command.scope);
  const offered = commands.filter((command) => {
    if (!command.palette || (ofPage(command) && command.scope !== here)) return false;
    const pane = paneFor(command);
    if (!anywhere(command) && !pane) return false;
    return applies(command, commandCtx(pane, { via: 'palette' }));
  });

  const restore = focusKeeper();
  const input = /** @type {HTMLInputElement} */ (
    h('input', {
      type: 'text',
      role: 'combobox',
      'aria-label': 'Command',
      'aria-expanded': 'true',
      'aria-controls': 'palette-rows',
      autocomplete: 'off',
      spellcheck: 'false',
    })
  );
  const list = h('ul', { id: 'palette-rows', class: 'listbox palette-rows', role: 'listbox' });
  const el = /** @type {any} */ (
    h('dialog', { class: 'palette', 'aria-label': 'Command palette' }, input, list)
  );

  let rows = [];
  let active = 0;
  let history = load('palette', []);
  let at = history.length;

  function paint() {
    list.replaceChildren(
      ...rows.map(({ command }, index) =>
        h(
          'li',
          {
            id: `palette-row-${index}`,
            role: 'option',
            'aria-selected': String(index === active),
            onpointerdown: (event) => event.preventDefault(),
            onclick: () => {
              active = index;
              run();
            },
          },
          h('span', { class: 'palette-word' }, command.palette),
          h('span', { class: 'palette-label' }, command.label),
          h(
            'span',
            { class: 'palette-keys' },
            (command.keys ?? []).filter(Boolean).map((key) => h('kbd', {}, key)),
          ),
        ),
      ),
    );
    set(input, 'aria-activedescendant', rows.length ? `palette-row-${active}` : false);
  }

  function match() {
    rows = matchCommands(offered, input.value);
    active = 0;
    paint();
  }

  let release = null;
  function close() {
    if (!el.isConnected) return;
    el.close();
    el.remove();
    release();
    restore();
  }

  function run() {
    const line = input.value;
    const found = rows[active] ?? exactCommand(offered, line);
    if (!found && !line.trim()) return close();
    close();
    if (!found) return toast(`No command ${line.trim().split(/\s+/)[0]}`, { tone: 'warn' });
    const used = `${found.command.palette} ${found.arg ?? ''}`;
    history = addHistory(history, used);
    save('palette', history);
    runCommand(found.command, commandCtx(paneFor(found.command), { via: 'palette' }), found.arg);
  }

  function recall(dir) {
    const next = stepHistory(history, at, dir);
    at = next.at;
    input.value = next.text;
    match();
  }

  input.addEventListener('input', () => {
    at = history.length;
    match();
  });
  input.addEventListener('keydown', (event) => {
    const up = event.key === 'ArrowUp';
    if (up || event.key === 'ArrowDown') {
      // in an empty box, or among the lines already recalled, the arrows walk the history
      if (at < history.length || (up && !input.value)) recall(up ? -1 : 1);
      else {
        active = moveActive(rows.length, active, up ? -1 : 1);
        paint();
      }
    } else if (event.key === 'Tab') {
      if (rows[active]) {
        input.value = completeWord(rows[active], input.value);
        match();
      }
    } else if (event.key === 'Enter' && !event.isComposing) run();
    else return;
    event.preventDefault();
  });
  el.addEventListener('cancel', (event) => {
    event.preventDefault();
    close();
  });
  el.addEventListener('pointerdown', (event) => event.target === el && close());
  document.body.append(el);
  release = holdOverlay(close);
  el.showModal();
  input.focus();
  match();
  return { close };
}
