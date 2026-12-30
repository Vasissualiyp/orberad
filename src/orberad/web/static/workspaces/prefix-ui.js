// The Ctrl-b keys on the page: a listener ahead of every field, the chip that says the prefix is
// held, and the sheet that lists what may follow it.

import { h } from '../kernel/dom.js';
import { PREFIX_MS, createPrefix } from './keys.js';

const HELP = [
  ['h j k l, arrows', 'Focus the pane on that side'],
  ['H J K L', 'Move the pane to that side'],
  ['v / s', 'Split right / down'],
  ['x', 'Close the pane'],
  ['=', 'Make the panes even'],
  ['f', 'Follow the agent you click'],
  ['e', 'Work or edit mode'],
  ['w', 'Switch workspace'],
  ['1 … 9', 'Workspace by number'],
  ['c', 'Leave for the agents'],
  ['?', 'This list'],
];

export function openHelp(sdk) {
  const rows = HELP.flatMap(([keys, what]) => [h('dt', {}, `Ctrl-b ${keys}`), h('dd', {}, what)]);
  sdk.ui.sheet('Workspace keys', h('dl', { class: 'ws-keys' }, ...rows));
}

/**
 * @param {{onAction: (action: string) => void, chip: HTMLElement, active: () => boolean}} opts
 * @returns {() => void} detaches
 */
export function attachPrefix({ onAction, chip, active }) {
  const prefix = createPrefix();
  let timer = null;

  function show(armed) {
    clearTimeout(timer);
    chip.hidden = !armed;
    if (armed) timer = setTimeout(() => (chip.hidden = true), PREFIX_MS);
  }

  function onKey(event) {
    if (event.isComposing || !active()) return;
    const { key, code, ctrlKey: ctrl, altKey: alt, metaKey: meta, shiftKey: shift } = event;
    // the prefix is found by the key's place too, so that other keyboard layouts have it
    const named = ctrl && code === 'KeyB' ? 'b' : key;
    const found = prefix.feed({ key: named, ctrl, alt, meta, shift }, event.timeStamp);
    if (!found.consumed) {
      if (!found.armed) show(false);
      return;
    }
    event.preventDefault();
    event.stopImmediatePropagation();
    show(found.armed);
    if (found.action) onAction(found.action);
  }

  window.addEventListener('keydown', onKey, true);
  return () => {
    clearTimeout(timer);
    window.removeEventListener('keydown', onKey, true);
  };
}
