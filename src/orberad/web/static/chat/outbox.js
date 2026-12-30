// The files an agent has put out for its owner: a "Files (n)" chip and their download links.

import { agentPath } from '../kernel/api.js';
import { hostDown } from '../kernel/cards.js';
import { h, icon, text } from '../kernel/dom.js';
import { age } from '../kernel/time.js';
import { openPopover } from '../ui/popover.js';
import { grabFile } from './agent-file.js';
import { sizeText } from './attach.js';

const MAX_ROWS = 50;
const PAUSE_MS = 2000;

/** The files of an answer, newest first. @returns {{name: string, size: number, mtime: number}[]} */
export function outboxRows(answer) {
  return (Array.isArray(answer?.files) ? answer.files : [])
    .filter((file) => typeof file?.name === 'string' && file.name)
    .map((file) => ({ name: file.name, size: file.size || 0, mtime: file.mtime || 0 }))
    .sort((a, b) => b.mtime - a.mtime || a.name.localeCompare(b.name))
    .slice(0, MAX_ROWS);
}

/**
 * @param {any} sdk @param {string} ref
 */
export function createOutbox(sdk, ref) {
  const label = h('span', {});
  const el = h(
    'button',
    {
      type: 'button',
      class: 'btn outbox-chip',
      hidden: true,
      'aria-haspopup': 'true',
      onclick: () => toggle(),
    },
    icon('download'),
    label,
  );
  const list = h('ul', { class: 'outbox-list' });
  let files = [];
  let popover = null;
  let timer = null;
  let asked = 0;
  let gone = false;

  const grab = (file) => (event) => {
    const path = `.orberad/outbox/${file.name}`;
    grabFile(sdk, event, ref, path, /** @type {Element} */ (event.currentTarget));
  };

  function row(file) {
    const href = agentPath(ref, `/outbox/${encodeURIComponent(file.name)}`);
    const when = file.mtime ? ` · ${age(new Date(file.mtime * 1000).toISOString())}` : '';
    return h(
      'li',
      {},
      h(
        'a',
        { class: 'outbox-row', href, download: '', rel: 'noopener', onpointerdown: grab(file) },
        h('span', { class: 'outbox-name' }, file.name),
        h('span', { class: 'outbox-note' }, `${sizeText(file.size)}${when}`),
      ),
    );
  }

  function paint() {
    el.hidden = !files.length;
    text(label, `Files (${files.length})`);
    list.replaceChildren(...files.map(row));
    if (!files.length) popover?.close();
    popover?.reposition();
  }

  function toggle() {
    if (popover) return popover.close();
    popover = openPopover(el, list, { placement: 'above', onClose: () => (popover = null) });
  }

  async function fetchNow() {
    timer = null;
    asked = Date.now();
    try {
      const answer = await sdk.api.get(agentPath(ref, '/outbox'));
      if (gone) return;
      files = outboxRows(answer);
      paint();
    } catch (error) {
      console.warn('cannot list the files', error.message);
    }
  }

  return {
    el,
    /** Ask again, at most every two seconds; a request made meanwhile is not lost. */
    refresh() {
      const { features, role, read_only } = sdk.state.get().session;
      // a device that only looks gets no controls
      if (timer || gone || !features?.outbox || role === 'viewer' || read_only) return;
      if (hostDown(sdk.state.get(), ref)) return; // asked again when the machine is back
      const wait = asked + PAUSE_MS - Date.now();
      if (wait <= 0) fetchNow();
      else timer = setTimeout(fetchNow, wait);
    },
    destroy() {
      gone = true;
      clearTimeout(timer);
      popover?.close();
    },
  };
}
