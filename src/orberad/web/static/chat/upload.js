// Files on their way to an agent: the chips of the next message, how files get there (picker,
// paste, drop) and the uploads themselves. The chips live in the store, so they survive a change
// of agent.

import { explain } from '../actions/errors.js';
import { h, icon, set, text } from '../kernel/dom.js';
import { placeOf, targetOn } from '../ui/drag.js';
import { createChips, isImage, MAX_FILES, pastedName, serverChips, sizeText } from './attach.js';

const DRAGGED = 'application/x-orberad+json';

/** The chips of one agent in the store. */
function chipStore(sdk, ref) {
  const slice = sdk.state.slice('chat');
  const chips = () => slice.get()?.chips?.[ref] ?? [];
  const put = (next) => slice.update((x) => ({ ...x, chips: { ...x?.chips, [ref]: next } }));
  return {
    chips,
    put,
    find: (id) => chips().find((c) => c.id === id),
    patch: (id, fields) => put(chips().map((c) => (c.id === id ? { ...c, ...fields } : c))),
  };
}

/** One file after another; false at the first that fails or is taken away. */
async function uploadAll({ sdk, ref, store }, ids) {
  const { find, patch } = store;
  let dir = store.chips().find((c) => c.result?.dir)?.result.dir;
  for (const id of ids) {
    const chip = find(id);
    if (!chip) return false;
    if (chip.state === 'done') continue;
    const abort = new AbortController();
    patch(id, { cancel: () => abort.abort() });
    try {
      const result = await sdk.api.upload(ref, chip.file, {
        dir,
        signal: abort.signal,
        onProgress: (progress) => patch(id, { progress }),
      });
      dir ??= result.dir;
      patch(id, { state: 'done', progress: 1, result });
    } catch (error) {
      if (!find(id)) return false;
      console.warn('upload failed', error.message);
      const why = explain(error, 'Upload') || error.message;
      patch(id, { state: 'failed', error: why });
      sdk.ui.toast(`${chip.name}: ${why}`, { tone: 'error' });
      return false;
    }
  }
  return true;
}

/**
 * The chips of one agent's next message.
 * @param {any} sdk @param {string} ref
 */
export function createUploads(sdk, ref) {
  const store = chipStore(sdk, ref);
  const { chips, put, find } = store;

  function add(files) {
    const model = createChips(chips());
    const { added, refused } = model.add(files);
    for (const made of added) if (isImage(made.file)) made.thumb = URL.createObjectURL(made.file);
    if (added.length) put(model.items());
    if (refused.length) {
      const names = refused.map((r) => `${r.name} (${r.why})`).join(', ');
      sdk.ui.toast(`Not attached: ${names}`, { tone: 'error' });
    }
  }

  /** Files that are on the agent's machine already, uploaded by a plugin's server. */
  function attach(files) {
    const made = serverChips(files, chips());
    const room = MAX_FILES - chips().length;
    if (made.length > room) {
      sdk.ui.toast(`Not attached: more than ${MAX_FILES} files`, { tone: 'error' });
    }
    if (made.length && room > 0) put([...chips(), ...made.slice(0, room)]);
  }

  function remove(id) {
    const chip = find(id);
    if (!chip) return;
    chip.cancel?.();
    if (chip.thumb) URL.revokeObjectURL(chip.thumb);
    put(chips().filter((c) => c.id !== id));
  }

  /**
   * Upload what is not yet there.
   * @param {number[]} [ids] @returns {Promise<number[]|null>} the chips that are all done
   */
  async function run(ids = chips().map((c) => c.id)) {
    if (createChips(chips()).busy()) return null;
    const waits = (c) => ids.includes(c.id) && c.state !== 'done';
    // all at once, so that nothing can be sent in the gap between two files
    const started = { state: 'uploading', progress: 0, error: null };
    put(chips().map((c) => (waits(c) ? { ...c, ...started } : c)));
    if (await uploadAll({ sdk, ref, store }, ids)) return ids;
    put(chips().map((c) => (c.state === 'uploading' ? { ...c, state: 'queued' } : c)));
    return null;
  }

  return {
    chips,
    add,
    attach,
    remove,
    run,
    /** The chips of a message on its way leave the box. */
    take(ids) {
      const taken = chips().filter((c) => ids.includes(c.id));
      put(chips().filter((c) => !ids.includes(c.id)));
      return taken;
    },
    restore(back) {
      if (back.length) put([...back, ...chips()]);
    },
  };
}

/** The row of chips above the box. */
/**
 * @param {any} uploads of `createUploads`
 * @param {(event: PointerEvent, rel: string|undefined, row: Element) => void} [grab] a file that
 *   is on the machine was pressed
 */
export function createChipRow(uploads, grab = () => {}) {
  const el = h('ul', { class: 'chips', 'aria-label': 'Attached files', hidden: true });
  const rows = new Map();

  function make(chip) {
    const note = h('span', { class: 'chip-file-note' });
    const bar = h('progress', { class: 'chip-file-progress', max: '1', value: '0' });
    const retry = h(
      'button',
      { type: 'button', class: 'btn quiet', onclick: () => uploads.run([chip.id]) },
      'Retry',
    );
    const remove = h(
      'button',
      {
        type: 'button',
        class: 'btn icon-btn',
        'aria-label': `Remove ${chip.name}`,
        onclick: () => uploads.remove(chip.id),
      },
      icon('close'),
    );
    const row = h(
      'li',
      { class: 'chip-file' },
      chip.thumb ? h('img', { class: 'chip-file-thumb', src: chip.thumb, alt: '' }) : icon('file'),
      h(
        'span',
        { class: 'chip-file-text' },
        h('span', { class: 'chip-file-name', title: chip.name }, chip.name),
        note,
        bar,
      ),
      retry,
      remove,
    );
    // a file that is on the machine can be dragged; its buttons are pressed
    row.addEventListener('pointerdown', (event) => {
      if (/** @type {Element} */ (event.target).closest('button')) return;
      const rel = uploads.chips().find((c) => c.id === chip.id)?.result?.rel;
      grab(event, rel, row);
    });
    return { row, note, bar, retry };
  }

  return {
    el,
    render() {
      const chips = uploads.chips();
      for (const [id, made] of rows) {
        if (chips.some((c) => c.id === id)) continue;
        made.row.remove();
        rows.delete(id);
      }
      for (const chip of chips) {
        let made = rows.get(chip.id);
        if (!made) rows.set(chip.id, (made = make(chip)));
        set(made.row, 'data-state', chip.state);
        text(made.note, chip.error || sizeText(chip.size));
        made.bar.hidden = chip.state !== 'uploading';
        set(made.bar, 'value', chip.progress);
        set(made.bar, 'aria-label', `Uploading ${chip.name}`);
        made.retry.hidden = chip.state !== 'failed';
        if (made.row.parentNode !== el) el.append(made.row);
      }
      el.hidden = !chips.length;
    },
  };
}

/** The file picker; on a phone a photo or a file is asked for first. */
export function createPicker({ sdk, add }) {
  const input = /** @type {HTMLInputElement} */ (
    h('input', { type: 'file', multiple: true, hidden: true, class: 'composer-files' })
  );
  input.addEventListener('change', () => {
    add([...(input.files ?? [])]);
    input.value = '';
  });
  const pick = (accept) => {
    set(input, 'accept', accept);
    input.click();
  };
  return {
    el: input,
    open(anchor) {
      if (!sdk.state.get().ui.phone) return pick(false);
      sdk.ui.menu(
        anchor,
        [
          { label: 'Photo', icon: 'image', run: () => pick('image/*') },
          { label: 'File', icon: 'file', run: () => pick(false) },
        ],
        { title: 'Attach' },
      );
    },
  };
}

/** Pasted images and other files become chips; pasted text stays text. */
export function pasteFiles(event, { uploads, allowed }) {
  const data = event.clipboardData;
  if (!data?.files.length || data.getData('text/plain') || !allowed()) return;
  event.preventDefault();
  const taken = uploads.chips().map((c) => c.name);
  const files = [...data.files].map((file) => {
    if (!isImage(file)) return file;
    const name = pastedName(file, Date.now(), taken);
    taken.push(name);
    return new File([file], name, { type: file.type, lastModified: file.lastModified });
  });
  uploads.add(files);
}

/**
 * Files and cards dropped anywhere on the chat. Files become chips; a card goes to the drop
 * target of the registry whose zone it was dropped on.
 * @param {HTMLElement} root
 * @param {{sdk: any, files: () => boolean, cards: () => boolean,
 *   add: (files: File[]) => void}} opts `files`, `cards`: what may be dropped now
 * @returns {() => void} removes it all
 */
export function installDrop(root, { sdk, files, cards, add }) {
  const veil = h('div', { class: 'veil', hidden: true, 'aria-hidden': 'true' });
  root.append(veil);
  root.classList.add('composer-drop');

  const kindOf = (event) => {
    const types = [...(event.dataTransfer?.types ?? [])];
    if (types.includes(DRAGGED)) return 'card';
    return types.includes('Files') ? 'files' : null;
  };

  function over(event) {
    const kind = kindOf(event);
    if (!kind) return;
    // without this the browser would open a dropped file in place of the page
    event.preventDefault();
    const may = kind === 'files' ? files() : cards();
    event.dataTransfer.dropEffect = may ? 'copy' : 'none';
    veil.hidden = !may;
    text(veil, kind === 'files' ? 'Drop to attach' : 'Drop to reference');
  }

  function left(event) {
    if (!root.contains(event.relatedTarget)) veil.hidden = true;
  }

  function drop(event) {
    const kind = kindOf(event);
    if (!kind) return;
    event.preventDefault();
    veil.hidden = true;
    if (kind === 'files') {
      if (files()) add([...event.dataTransfer.files]);
    } else if (cards()) hand(event);
  }

  function hand(event) {
    let dragged;
    try {
      dragged = JSON.parse(event.dataTransfer.getData(DRAGGED));
    } catch {
      return;
    }
    const targets = sdk.points.items('core.drop_targets');
    for (let el = event.target; el && root.contains(el); el = el.parentElement) {
      const item = targetOn(targets, el, dragged.kind);
      if (!item) continue;
      const { clientX: x, clientY: y } = event;
      const where = { el, x, y, sdk, event, kind: dragged.kind, ...placeOf(el) };
      item.drop(dragged.payload, where);
      return;
    }
  }

  const listeners = { dragenter: over, dragover: over, dragleave: left, drop };
  for (const [name, fn] of Object.entries(listeners)) root.addEventListener(name, fn);
  return () => {
    for (const [name, fn] of Object.entries(listeners)) root.removeEventListener(name, fn);
    veil.remove();
  };
}
