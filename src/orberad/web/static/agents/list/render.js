// Puts rows on the page by their keys: nodes are reused, moved as little as possible, and what
// the reader looks at stays where it is.

import { h, icon, set, text } from '../../kernel/dom.js';
import { nav, ui } from '../../sdk/index.js';
import { emptyState } from './card.js';
import { UNGROUPED } from './model.js';
import { anchorDelta, reorderPlan } from './reorder.js';

export const START_COMMAND = 'orberad new -C ~/project "first task"';
const UNFOLD_MS = 150;
// value, name, icon
const VIEWS = [
  ['group', 'By group', 'folder'],
  ['rank', 'By rank', 'list'],
];
const FOLDS = [
  ['collapsed', 'All sections closed', 'chevron-right'],
  ['active', 'Sections with something going on open', 'dot'],
  ['expanded', 'All sections open', 'chevron-down'],
];

const still = () => globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
const topOf = (el) => el.getBoundingClientRect?.().top ?? 0;

/** The first cards and the first header in view, with where they are now. */
function anchors(parent, scroller) {
  if (!scroller?.getBoundingClientRect) return [];
  const edge = scroller.getBoundingClientRect().top;
  const cards = [];
  let header = null;
  for (const el of parent.children) {
    if (el.getBoundingClientRect().bottom <= edge) continue;
    const key = el.getAttribute('data-key');
    if (key.startsWith('section:')) header ??= { el, top: topOf(el) };
    else cards.push({ el, top: topOf(el) });
    if (cards.length >= 3) break;
  }
  return header ? [...cards, header] : cards;
}

function unfold(el) {
  if (still() || !el.animate) return;
  const height = `${el.getBoundingClientRect().height}px`;
  el.animate(
    [
      { height: '0px', overflow: 'hidden' },
      { height, overflow: 'hidden' },
    ],
    {
      duration: UNFOLD_MS,
      easing: 'ease-out',
    },
  );
}

/**
 * @param {HTMLElement} parent the list @param {HTMLElement|null} scroller what scrolls it
 */
export function createRows(parent, scroller) {
  const held = new Map(); // key -> item, shown or not

  return {
    held,
    /**
     * @param {any[]} rows
     * @param {{make: (row: any) => any, update: (item: any, row: any) => void,
     *   pin?: string|null, animate?: boolean}} how `make` returns an item with an `el`;
     *   `pin`: the key to keep in place; `animate`: the reader unfolded something
     */
    patch(rows, { make, update, pin = null, animate = false }) {
      const pinned = pin === null ? null : held.get(pin);
      const marks = pinned?.el.parentNode
        ? [{ el: pinned.el, top: topOf(pinned.el) }]
        : // at the very top the reader sees what arrives
          scroller?.scrollTop
          ? anchors(parent, scroller)
          : [];
      const focused = globalThis.document?.activeElement;
      const old = [...parent.children].map((el) => el.getAttribute('data-key'));
      const fresh = [];
      for (const row of rows) {
        const before = held.get(row.key);
        let item = before;
        if (!item || (row.type === 'card' && item.depth !== row.depth)) {
          item = make(row);
          item.depth = row.depth;
          item.el.setAttribute('data-key', row.key);
          held.set(row.key, item);
          if (before?.el.parentNode === parent) parent.insertBefore(item.el, before.el);
          before?.el.remove();
          if (!before) fresh.push(item.el);
        }
        update(item, row);
      }
      const plan = reorderPlan(
        old,
        rows.map((row) => row.key),
      );
      for (const key of plan.remove) held.get(key)?.el.remove();
      for (const { key, before } of plan.moves) {
        parent.insertBefore(held.get(key).el, before === null ? null : held.get(before).el);
      }
      // moving a node takes the focus off it
      if (focused && focused !== globalThis.document.activeElement && parent.contains?.(focused)) {
        /** @type {HTMLElement} */ (focused).focus({ preventScroll: true });
      }
      const anchor = marks.find((mark) => mark.el.parentNode === parent);
      if (anchor) scroller.scrollTop += anchorDelta(anchor.top, topOf(anchor.el));
      if (animate && old.length) fresh.forEach(unfold);
    },
    /** Forget the items whose key fails the test. */
    prune(keep) {
      for (const [key, item] of held) {
        if (keep(key)) continue;
        item.el.remove();
        held.delete(key);
      }
    },
  };
}

const placeholders = () =>
  h(
    'div',
    { class: 'list-loading', 'aria-busy': 'true', 'aria-label': 'Loading' },
    [0, 1, 2].map(() => h('div', { class: 'list-ghost' })),
  );

const said = (words, button, run) =>
  h(
    'div',
    { class: 'empty' },
    h('p', {}, words),
    h('button', { type: 'button', class: 'btn', onclick: run }, button),
  );

/**
 * What to say above the list, and a name for it, so that it is made only when it changes.
 * @param {{fleet: any, failure: string, matched: number, canNew: boolean,
 *   filter: {text: string, test: any}, retry: () => void, clear: () => void}} about
 * @returns {[string, () => Node|null]}
 */
export function emptyNote({ fleet, failure, matched, canNew, filter, retry, clear }) {
  if (failure) {
    return [
      'error',
      () => {
        const box = said('Could not load agents.', 'Retry', retry);
        set(box, 'role', 'alert');
        return box;
      },
    ];
  }
  if (!fleet.loaded) return ['loading', placeholders];
  if (!fleet.order.length) {
    if (canNew) {
      return ['new', () => said('No agents yet.', 'New agent', () => nav.go('/app/new'))];
    }
    const copy = async () => ui.toast((await ui.copy(START_COMMAND)) ? 'Copied' : 'Could not copy');
    return ['empty', () => emptyState(START_COMMAND, copy)];
  }
  if (matched) return ['', () => null];
  if (filter.test) {
    return [
      `filter ${filter.text}`,
      () => said(`No agent matches ${filter.text}.`, 'Clear filter', clear),
    ];
  }
  return ['ended', () => h('p', { class: 'empty' }, 'No running agents.')];
}

/**
 * One row of icon buttons, one per value. Where there is room for only the pressed one, it is
 * the only one shown, and pressing it goes on to the next value.
 */
function iconChoice(label, options, choose) {
  let now = '';
  const buttons = options.map(([value, name, symbol], at) =>
    h(
      'button',
      {
        type: 'button',
        class: 'btn icon-btn',
        'aria-label': name,
        title: name,
        onclick: () => choose(value === now ? options[(at + 1) % options.length][0] : value),
      },
      icon(symbol),
    ),
  );
  return {
    el: h('div', { class: 'icon-choice', role: 'group', 'aria-label': label }, buttons),
    show(value) {
      now = value;
      buttons.forEach((button, at) =>
        set(button, 'aria-pressed', String(options[at][0] === value)),
      );
    },
  };
}

/** The order and fold controls. */
export function createTools(host, { setMode, setFoldMode }) {
  const order = iconChoice('Order', VIEWS, setMode);
  const fold = iconChoice('Sections', FOLDS, setFoldMode);
  host.append(order.el, fold.el);
  return {
    paint(grouped, mode, foldMode) {
      order.el.hidden = !grouped;
      fold.el.hidden = mode !== 'group';
      order.show(mode);
      fold.show(foldMode);
    },
  };
}

function sectionItem(section) {
  const grip = h('span', { class: 'sec-grip', 'aria-hidden': 'true' });
  const tool = (act, symbol) =>
    h(
      'button',
      { type: 'button', class: 'btn icon-btn', 'data-act': act, 'data-section': section },
      icon(symbol),
    );
  const [add, more] = [tool('groupnew', 'plus'), tool('groupmenu', 'more')];
  const name = h('span', { class: 'sec-name' });
  const needs = h('span', { class: 'sec-needs' });
  const total = h('span', { class: 'sec-total' });
  const mark = h('span', { class: 'sec-mark' });
  const swatch = h('span', { class: 'sec-swatch', 'aria-hidden': 'true' });
  const button = h(
    'button',
    { type: 'button', class: 'sec-head', 'data-act': 'fold', 'data-section': section },
    section !== UNGROUPED && grip,
    mark,
    swatch,
    name,
    needs,
    total,
  );
  set(button, 'data-gid', section);
  const tools = h('span', { class: 'sec-tools' }, section !== UNGROUPED && [add, more]);
  const el = h('li', { class: 'sec' }, button, tools);
  if (section !== UNGROUPED) set(el, 'data-group', section);
  let open = null;
  return {
    el,
    update(row) {
      set(add, 'aria-label', `New agent in ${row.name}`);
      set(more, 'aria-label', `Actions of the group ${row.name}`);
      add.hidden = !row.canNew;
      tools.hidden = !row.canWrite;
      grip.hidden = !row.canWrite;
      text(name, row.name);
      text(needs, row.needs || '');
      needs.hidden = !row.needs;
      set(needs, 'title', row.needs ? `${row.needs} need you` : false);
      text(total, row.total);
      set(button, 'aria-expanded', String(row.open));
      if (open !== row.open) {
        open = row.open;
        mark.replaceChildren(icon(open ? 'chevron-down' : 'chevron-right'));
      }
      swatch.hidden = !row.hex || row.section === UNGROUPED;
      if (!swatch.hidden) el.style.setProperty('--g', row.hex);
    },
  };
}

/** A section header, the row of quiet agents, or the number of hidden ones. */
export function rowItem({ type, section }) {
  if (type === 'section') return sectionItem(section);
  const button = h('button', {
    type: 'button',
    class: type === 'rest' ? 'list-rest' : 'chip list-hidden',
    'data-act': type === 'rest' ? 'rest' : 'all',
    'data-section': section,
  });
  return {
    el: h('li', { class: 'list-line' }, button),
    update(row) {
      if (type === 'hidden') return text(button, `+${row.count} hidden`);
      const parts = [row.asleep && `${row.asleep} asleep`, row.ended && `${row.ended} ended`];
      text(button, parts.filter(Boolean).join(', '));
      set(button, 'aria-expanded', String(row.open));
    },
  };
}

/**
 * The fixed parts of a list: header, filter, scroller and footer.
 * @param {HTMLElement} el
 * @param {{select: () => void, ended: (on: boolean) => void, purge: (event: Event) => void,
 *   dismissed: () => void}} on
 */
export function createFrame(el, on) {
  const count = h('span', { class: 'list-count' });
  const select = h(
    'button',
    {
      type: 'button',
      class: 'btn icon-btn list-select',
      'aria-label': 'Select',
      'aria-pressed': 'false',
      onclick: on.select,
    },
    icon('check-square'),
  );
  const tools = h('div', { class: 'list-tools' });
  const filterHost = h('div', { class: 'list-filter' });
  const items = h('ul', { class: 'cards', 'aria-label': 'Agents' });
  const note = h('div', { class: 'list-note' });
  // shown by the style sheet while a card is dragged
  const newDrop = h('div', { class: 'sec-newdrop' }, icon('plus'), 'New group');
  const scroller = h('div', { class: 'scroll' }, note, items, newDrop);
  const ended = /** @type {HTMLInputElement} */ (
    h('input', { type: 'checkbox', onchange: () => on.ended(ended.checked) })
  );
  const link = (name, run) =>
    h('button', { type: 'button', class: `btn quiet ${name}`, onclick: run });
  const purge = link('list-purge', on.purge);
  const dismissed = link('list-dismissed', on.dismissed);
  el.append(
    h('header', { class: 'pane-head list-head' }, h('h1', {}, 'Agents'), count, tools, select),
    filterHost,
    scroller,
    h(
      'footer',
      { class: 'list-foot' },
      h('label', { class: 'check' }, ended, h('span', {}, 'Show ended')),
      purge,
      dismissed,
    ),
  );
  return {
    count,
    select,
    tools,
    filterHost,
    items,
    note,
    scroller,
    newDrop,
    /** @param {{ended: boolean, dead: number, dismissed: number}} now */
    foot(now) {
      ended.checked = now.ended;
      purge.hidden = !now.dead;
      text(purge, `Delete ${now.dead} ended…`);
      dismissed.hidden = !now.dismissed;
      text(dismissed, `${now.dismissed} dismissed`);
    },
  };
}
