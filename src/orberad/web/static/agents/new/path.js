// The directory field: a text box that completes like a shell, with a list under it.

import { h, set } from '../../kernel/dom.js';
import { listKey, moveActive } from '../../ui/listbox.js';
import { openPopover } from '../../ui/popover.js';
import { deleteSegment, isNewFolder, isPath, splitPath, suggest, tabComplete } from './logic.js';

const DEBOUNCE_MS = 150;
const CACHE_MS = 30000;

/**
 * @param {{sdk: any, host: () => string,
 *   data: () => {frequent: string[], projects: any[]}}} opts
 */
export function createPathField({ sdk, host, data }) {
  const id = `dirs-${Math.random().toString(36).slice(2, 8)}`;
  const box = /** @type {HTMLInputElement} */ (
    h('input', {
      type: 'text',
      role: 'combobox',
      'aria-expanded': 'false',
      'aria-autocomplete': 'list',
      autocomplete: 'off',
      autocapitalize: 'off',
      spellcheck: 'false',
      placeholder: '/path, ~ or a word',
    })
  );
  const list = h('ul', { class: 'listbox new-dirs', role: 'listbox', id, 'aria-label': 'Paths' });
  const note = h('p', { class: 'field-hint', role: 'status', hidden: true });
  const cache = new Map(); // "host dir" -> {at, listing: Promise}
  let popover = null;
  let rows = [];
  let active = -1;
  let shown = null; // the listing of the directory typed, when it has come
  let timer = null;
  let asked = 0;
  let quiet = false; // a row was taken or the list sent away: closed until the next key

  function listingOf(dir) {
    const key = `${host()} ${dir}`;
    let held = cache.get(key);
    if (!held || Date.now() - held.at > CACHE_MS) {
      const listing = sdk.api.get('/api/new/complete', { host: host(), path: dir }).catch(() => {
        cache.delete(key);
        return null; // completion is a help; without it the field is a plain one
      });
      held = { at: Date.now(), listing };
      cache.set(key, held);
    }
    return held.listing;
  }

  function close() {
    const open = popover;
    popover = null;
    active = -1;
    set(box, 'aria-expanded', 'false');
    set(box, 'aria-activedescendant', false);
    open?.close();
  }

  function highlight() {
    [...list.children].forEach((row, at) => set(row, 'aria-selected', String(at === active)));
    set(box, 'aria-activedescendant', active >= 0 && `${id}-${active}`);
    list.children[active]?.scrollIntoView?.({ block: 'nearest' });
  }

  function option(row, at) {
    const el = h(
      'li',
      { role: 'option', id: `${id}-${at}`, onclick: () => accept(row) },
      h('span', { class: 'new-dir' }, row.value),
      row.note && h('span', { class: 'muted' }, row.note),
    );
    // the box keeps the focus, and with it the keyboard of a phone
    el.addEventListener('pointerdown', (event) => event.preventDefault());
    return el;
  }

  function draw() {
    const name = isPath(box.value) ? isNewFolder(box.value, shown) : '';
    note.textContent = name ? `New folder ${name} will be created` : '';
    note.hidden = !name;
    rows = suggest(box.value, { ...data(), listing: shown });
    if (quiet || !rows.length || document.activeElement !== box) return close();
    active = Math.min(active, rows.length - 1);
    list.replaceChildren(...rows.map(option));
    if (!popover) {
      const opened = openPopover(box, list, {
        onClose() {
          if (popover !== opened) return; // closed by this module
          quiet = true;
          close();
        },
      });
      popover = opened;
      set(box, 'aria-expanded', 'true');
      set(box, 'aria-controls', id);
    }
    popover.reposition();
    highlight();
  }

  /** Ask for the directory typed, then show what there is. */
  async function refresh(delay = 0) {
    clearTimeout(timer);
    const turn = (asked += 1);
    shown = null;
    draw();
    if (!isPath(box.value)) return;
    if (delay) await new Promise((resolve) => (timer = setTimeout(resolve, delay)));
    if (turn !== asked) return;
    const listing = await listingOf(splitPath(box.value).dir);
    if (turn !== asked) return;
    shown = listing;
    draw();
  }

  function write(value) {
    box.value = value;
    box.setSelectionRange?.(value.length, value.length);
  }

  function accept(row) {
    write(row.value);
    quiet = true;
    refresh(); // for the note about a new folder
  }

  async function tab() {
    const text = box.value;
    if (!isPath(text)) {
      if (rows.length) accept(rows[Math.max(0, active)]);
      return;
    }
    const { dir, prefix } = splitPath(text);
    const listing = await listingOf(dir);
    if (box.value !== text) return;
    const names = (listing?.entries ?? []).filter((name) => name.startsWith(prefix));
    const found = tabComplete(
      text,
      names.map((name) => `${dir}${name}`),
    );
    write(found.text);
    active = -1;
    quiet = !found.list;
    await refresh();
  }

  box.addEventListener('input', () => {
    quiet = false;
    active = -1;
    refresh(DEBOUNCE_MS);
  });
  const show = () => {
    quiet = false;
    if (!popover) refresh();
  };
  box.addEventListener('focus', show);
  box.addEventListener('click', show);
  box.addEventListener('blur', () => close());
  box.addEventListener('keydown', (event) => {
    // Ctrl+W would close the browser's tab: Alt+Backspace takes the last segment
    if (event.altKey && event.key === 'Backspace') {
      event.preventDefault();
      write(deleteSegment(box.value));
      quiet = false;
      refresh();
      return;
    }
    if (event.key === 'Tab' && !event.shiftKey && box.value && isPath(box.value)) {
      event.preventDefault();
      tab();
      return;
    }
    const what = listKey(event, { open: Boolean(popover), active, count: rows.length });
    if (!what) return;
    if (what === 'acceptFirst') return; // Tab of an empty field goes on to the next one
    event.preventDefault();
    if (what === 'close') {
      quiet = true;
      close();
    } else if (what === 'accept') accept(rows[active]);
    else {
      active = moveActive(rows.length, active, what === 'up' ? -1 : 1, { none: true });
      highlight();
    }
  });

  return {
    box,
    note,
    get value() {
      return box.value.trim();
    },
    set value(next) {
      write(next);
      shown = null;
      note.hidden = true;
    },
    /** The host or what is known about it changed. */
    reset() {
      cache.clear();
      shown = null;
      if (document.activeElement === box) refresh();
    },
    destroy() {
      clearTimeout(timer);
      asked += 1;
      close();
    },
  };
}
