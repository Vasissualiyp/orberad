// Find in the loaded turns. Matches are painted with the highlight API, so the server's HTML is
// never rewritten; without it the turn of the current match is outlined.

import { h, icon, set, text } from '../kernel/dom.js';

const ALL = 'orberad-find';
const NOW = 'orberad-find-now';
const LIMIT = 500;

/** Where `needle` begins in `value`, ignoring case. */
export function matches(value, needle) {
  const found = [];
  const hay = value.toLowerCase();
  const wanted = needle.toLowerCase();
  if (!wanted) return found;
  for (let at = hay.indexOf(wanted); at >= 0; at = hay.indexOf(wanted, at + wanted.length)) {
    found.push(at);
  }
  return found;
}

/** One highlight of the page, shared by the chats: each takes out only its own ranges. */
function highlight(name) {
  const registry = globalThis.CSS?.highlights;
  if (!registry) return null;
  let found = registry.get(name);
  if (!found) {
    found = new globalThis.Highlight();
    if (name === NOW) found.priority = 1;
    registry.set(name, found);
  }
  return found;
}

/** @param {{log: HTMLElement, older: () => boolean, closed: () => void}} deps */
export function createFind({ log, older, closed }) {
  const field = /** @type {HTMLInputElement} */ (
    h('input', { type: 'search', 'aria-label': 'Find in conversation', placeholder: 'Find' })
  );
  const count = h('span', { class: 'find-count', role: 'status' });
  const note = h('p', { class: 'find-note', hidden: true }, 'Only loaded turns are searched');
  const button = (name, label, run) =>
    h(
      'button',
      { type: 'button', class: 'btn icon-btn', 'aria-label': label, onclick: run },
      icon(name),
    );
  const el = h(
    'div',
    { class: 'find', role: 'search', hidden: true },
    h(
      'div',
      { class: 'find-row' },
      field,
      count,
      button('chevron-up', 'Previous match', () => step(-1)),
      button('chevron-down', 'Next match', () => step(1)),
      button('close', 'Close find', () => close()),
    ),
    note,
  );
  let ranges = [];
  let at = -1;

  const turnOf = (range) => range.startContainer.parentElement?.closest('[data-turn]');

  function unpaint() {
    for (const range of ranges) {
      highlight(ALL)?.delete(range);
      highlight(NOW)?.delete(range);
      turnOf(range)?.classList.remove('find-hit');
    }
  }

  function search() {
    const found = [];
    const needle = field.value;
    const walker = needle ? document.createTreeWalker(log.querySelector('.turns'), 4) : null;
    for (let node = walker?.nextNode(); node && found.length < LIMIT; node = walker.nextNode()) {
      for (const start of matches(node.nodeValue, needle)) {
        const range = document.createRange();
        range.setStart(node, start);
        range.setEnd(node, start + needle.length);
        found.push(range);
      }
    }
    return found;
  }

  function show(scroll) {
    text(count, field.value ? (ranges.length ? `${at + 1} of ${ranges.length}` : 'No match') : '');
    note.hidden = !older();
    const all = highlight(ALL);
    for (const range of ranges) all?.add(range);
    const now = ranges[at];
    if (!now) return;
    highlight(NOW)?.add(now);
    if (!all) turnOf(now)?.classList.add('find-hit');
    if (!scroll) return;
    const holder = now.startContainer.parentElement;
    for (let node = holder; node && node !== log; node = node.parentElement) {
      if (node.tagName === 'DETAILS') set(node, 'open', true);
    }
    holder?.scrollIntoView({ block: 'center', behavior: 'instant' });
  }

  /** Search again; the newest match first, for that is where the reader is. */
  function run() {
    unpaint();
    ranges = search();
    at = ranges.length - 1;
    show(true);
  }

  function step(dir) {
    if (!ranges.length) return;
    unpaint();
    at = (at + dir + ranges.length) % ranges.length;
    show(true);
  }

  function close() {
    if (el.hidden) return;
    unpaint();
    ranges = [];
    el.hidden = true;
    field.value = '';
    closed();
  }

  field.addEventListener('input', run);
  el.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') close();
    else if (event.key === 'Enter' && event.target === field) step(event.shiftKey ? -1 : 1);
    else return;
    event.preventDefault();
    event.stopPropagation();
  });

  return {
    el,
    open(value = '') {
      el.hidden = false;
      if (value) field.value = value;
      field.focus();
      field.select();
      run();
    },
    close,
    step,
    isOpen: () => !el.hidden,
    /** The turns changed: the old ranges point at nodes that may be gone. */
    refresh() {
      if (el.hidden) return;
      const before = at;
      unpaint();
      ranges = search();
      at = Math.min(before, ranges.length - 1);
      if (at < 0) at = ranges.length - 1;
      show(false);
    },
  };
}
