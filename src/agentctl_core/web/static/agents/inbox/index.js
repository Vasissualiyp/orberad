// The inbox: the agents that wait for the person, each answerable in its row.

import { h, icon, set, text } from '../../kernel/dom.js';
import { cardList, cardOf } from '../../kernel/cards.js';
import { drafts } from '../../kernel/drafts.js';
import { bindPane } from '../../kernel/panes.js';
import { openActionMenu } from '../../actions/menu.js';
import { mark } from '../../actions/agent.js';
import { answerKey } from '../../actions/answer/index.js';
import { clearPicked, pickRange, picked, setPicked, togglePick } from '../../actions/pick.js';
import { createFilterBar } from '../../filter/bar.js';
import { hasField } from '../../filter/query.js';
import * as sdk from '../../sdk/index.js';
import { createBulkBar, openBulk } from './bulk.js';
import { createHandle } from './handle.js';
import { inboxRows, SECTIONS } from './model.js';
import { arrange, pinnedOrder } from './order.js';
import { createRow } from './row.js';

const AGE_TICK_MS = 30000;
const LEAVE_MS = 150;

const route = (ref) => `/app/inbox/${ref.split('/').map(encodeURIComponent).join('/')}`;

export function createInbox(el, initial, api) {
  el.classList.add('inbox');
  const rows = new Map();
  const headers = new Map();
  let order = []; // the rows shown, by ref
  let keys = []; // headers and rows as they stand
  let selected = initial.selected;
  let cursor = null;
  let last = null; // where a range starts
  let selecting = false;
  /** @type {{text: string, test: (card: any) => boolean, grep: Map<string, any>}} */
  let filter = { text: '', test: () => true, grep: new Map() };

  const count = h('span', { class: 'list-count' });
  const select = h(
    'button',
    { type: 'button', class: 'btn icon-btn inbox-select', 'aria-label': 'Select' },
    icon('check-square'),
  );
  const items = h('ul', { class: 'inbox-rows', 'aria-label': 'Inbox' });
  const note = h('div', { class: 'inbox-note' });
  const scroller = h('div', { class: 'scroll', tabindex: '-1' }, note, items);
  const bulkBar = createBulkBar({
    onAll: () => setPicked(sdk, [...state().ui.picked, ...order]),
    onSend: () => openBulk(sdk, state().ui.picked),
    onDone: markDone,
    onCancel: () => pickMode(false),
  });
  const filterHost = h('div', { class: 'inbox-filter' });
  el.append(
    h('header', { class: 'pane-head' }, h('h1', {}, 'Inbox'), count, select),
    filterHost,
    scroller,
    bulkBar.el,
  );

  const state = () => sdk.state.get();
  /** A conversation search hit opens the chat at the turn it was found in. */
  const turnOf = (ref) => filter.grep.get(ref)?.turn || '';
  const href = (ref) =>
    route(ref) + (turnOf(ref) ? `?turn=${encodeURIComponent(turnOf(ref))}` : '');
  const viewer = () => state().session.role === 'viewer';
  const card = (ref) => cardOf(state(), ref);
  const picking = () => !viewer() && (selecting || state().ui.picked.length > 0);

  function open(ref, event) {
    const mouse = /** @type {MouseEvent|undefined} */ (event);
    if (picking()) {
      mouse?.preventDefault();
      return onPick(ref, Boolean(mouse?.shiftKey));
    }
    if (mouse?.ctrlKey || mouse?.metaKey || mouse?.shiftKey) return;
    mouse?.preventDefault();
    cursor = ref;
    if (api.open) api.open(ref, { turn: turnOf(ref) || undefined });
    else sdk.nav.go(href(ref), { replace: Boolean(selected) });
  }

  function onPick(ref, range) {
    if (range && last) pickRange(sdk, order, last, ref);
    else togglePick(sdk, ref);
    last = ref;
    cursor = ref;
  }

  function pickMode(on) {
    selecting = on;
    if (!on) clearPicked(sdk);
    paint();
  }

  async function markDone() {
    const refs = state().ui.picked.filter((ref) => card(ref) && card(ref).word !== 'dead');
    const outcomes = await Promise.all(refs.map((ref) => mark(sdk, ref, 'done', { undo: false })));
    const done = outcomes.filter((outcome) => outcome.ok);
    pickMode(false);
    if (!done.length) return;
    const back = () => Promise.all(done.map((outcome) => outcome.undo?.()));
    const stack = sdk.services.get('core.undo', '>=1,<2');
    const label = `Marked ${done.length} done`;
    const run = stack ? stack.push({ label, run: back }) : back;
    sdk.ui.toast(label, { action: { label: 'Undo', run } });
  }

  function menu(ref, at) {
    const row = rows.get(ref);
    if (!row || viewer()) return;
    openActionMenu(at ?? row.link, card(ref), sdk, {
      surface: /** @type {any} */ ('menu'), // the surface that items name in `surfaces`
      role: 'owner',
      features: state().session.features ?? {},
      via: at ? 'click' : 'key',
    });
  }

  function moveTo(ref) {
    cursor = ref;
    paint();
    const row = rows.get(ref);
    row?.link.focus({ preventScroll: true });
    row?.el.scrollIntoView({ block: 'nearest', behavior: 'instant' });
  }

  const handle = createHandle({
    order: () => order,
    cursor: () => (order.includes(cursor) ? cursor : null),
    move: moveTo,
    scroller,
    open,
    menu: (ref) => menu(ref),
    pick: () => !viewer() && pickMode(!picking()),
    toggle: (ref) => picking() && onPick(ref, false),
    reply: (ref) => rows.get(ref)?.reply()?.focus(),
    focusFilter: () => filterBar.focus(),
    answer: (ref, n, event) => answerKey(card(ref), n, sdk, event),
  });

  /** The row the person is busy in, if any. */
  const pinned = () => [...rows].find(([, row]) => row.held())?.[0] ?? null;

  function header(key) {
    let found = headers.get(key);
    if (!found) {
      found = h('li', { class: 'inbox-section' }, h('h2', {}, SECTIONS[key]));
      headers.set(key, found);
    }
    return found;
  }

  function leave(key, el_) {
    if (el_.classList.contains('leaving')) return;
    el_.style.setProperty('--h', `${el_.offsetHeight}px`);
    el_.classList.add('leaving');
    setTimeout(() => {
      // it may have come back meanwhile
      if (!el_.classList.contains('leaving')) return;
      el_.remove();
      rows.get(key)?.destroy();
      rows.delete(key);
    }, LEAVE_MS);
  }

  function emptyNote(current, wanted) {
    if (!current.fleet.loaded) return h('p', { class: 'empty' }, 'Loading…');
    if (wanted.length) return null;
    if (filter.text.trim()) {
      return h(
        'div',
        { class: 'empty' },
        h('p', {}, `No row matches ${filter.text.trim()}.`),
        h(
          'button',
          { type: 'button', class: 'btn', onclick: () => filterBar.set('') },
          'Clear filter',
        ),
      );
    }
    return h('div', { class: 'empty inbox-zero' }, icon('check'), h('p', {}, 'Nothing needs you.'));
  }

  let noteKey = '';

  function paintNote(current, wanted) {
    const key = `${current.fleet.loaded}:${wanted.length > 0}:${filter.text.trim()}`;
    if (key === noteKey) return;
    noteKey = key;
    const made = emptyNote(current, wanted);
    note.replaceChildren(...(made ? [made] : []));
  }

  function wantedRows(current) {
    const ended = hasField(filter.text, 'is', 'ended');
    const cards = cardList(current, { all: false, ended }).filter(filter.test);
    return inboxRows(cards);
  }

  function paint() {
    const current = state();
    const found = wantedRows(current);
    paintNote(current, found);
    const busy = pinned();
    const wanted = [];
    let section = null;
    for (const row of found) {
      if (row.section !== section) wanted.push(row.section);
      section = row.section;
      wanted.push(row.ref);
    }
    // the busy row stays where it is, even once it no longer belongs, until the person leaves it
    const at = order.indexOf(cursor);
    const held = rows.get(cursor)?.el.contains(document.activeElement);
    keys = pinnedOrder(keys, wanted, busy);
    order = keys.filter((key) => !(key in SECTIONS));
    // the row under the cursor left: the one that took its place is next
    const heir = at >= 0 && !order.includes(cursor) ? order[Math.min(at, order.length - 1)] : null;
    if (heir) cursor = heir;
    const top = busy ? rows.get(busy).el.offsetTop : 0;
    const badges = sdk.points.items('core.badges');
    const marked = picked(current);
    const elements = keys.map((key) => {
      if (key in SECTIONS) return header(key);
      let row = rows.get(key);
      if (!row) {
        row = createRow(key, { sdk, card, href, open, onPick });
        rows.set(key, row);
      }
      row.el.classList.remove('leaving');
      if (card(key)) {
        row.update(card(key), {
          badges,
          selected: key === selected,
          picking: picking(),
          picked: marked.has(key),
          cursor: key === cursor,
          grep: filter.grep.get(key),
        });
      }
      return row.el;
    });
    for (const [key, el_] of [...headers, ...[...rows].map(([k, r]) => [k, r.el])]) {
      if (keys.includes(key) || el_.parentNode !== items) continue;
      if (key in SECTIONS) el_.remove();
      else leave(key, el_);
    }
    arrange(items, elements, busy ? rows.get(busy).el : null);
    // the busy row stays where the person sees it
    if (busy) scroller.scrollTop += rows.get(busy).el.offsetTop - top;
    if (heir && held) rows.get(heir).link.focus({ preventScroll: true });
    text(count, current.fleet.loaded ? order.length || '' : '');
    select.hidden = viewer();
    set(select, 'aria-pressed', String(picking()));
    bulkBar.update(picking(), marked.size);
  }

  select.addEventListener('click', () => pickMode(!picking()));
  items.addEventListener('contextmenu', (event) => {
    const row = /** @type {Element} */ (event.target).closest('.row');
    if (!row || /** @type {Element} */ (event.target).closest('.row-controls') || viewer()) return;
    event.preventDefault();
    cursor = row.getAttribute('data-ref');
    menu(cursor, { x: event.clientX, y: event.clientY });
  });
  items.addEventListener('click', (event) => {
    const target = /** @type {Element} */ (event.target).closest('.qa');
    if (!target) return;
    event.preventDefault();
    const ref = target.closest('.row').getAttribute('data-ref');
    menu(ref, { x: event.clientX, y: event.clientY });
  });
  items.addEventListener('focusin', (event) => {
    const row = /** @type {Element} */ (event.target).closest('.row');
    if (row) cursor = row.getAttribute('data-ref');
  });
  // once the focus has left a row, it may move or go
  let settle = null;
  items.addEventListener('focusout', () => {
    clearTimeout(settle);
    settle = setTimeout(paint);
  });
  el.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || event.defaultPrevented || !picking()) return;
    event.preventDefault();
    pickMode(false);
  });

  const filterBar = createFilterBar(filterHost, {
    page: 'inbox',
    sdk,
    onChange(result) {
      filter = result;
      paint();
    },
  });
  const unbind = bindPane(el, 'inbox', handle);
  const stops = [
    sdk.state.subscribe((s) => s.fleet, paint),
    sdk.state.subscribe((s) => s.pending, paint),
    sdk.state.subscribe((s) => s.ui.picked, paint),
    sdk.state.subscribe((s) => s.session, paint),
    sdk.events.on('draft.changed', paint),
    sdk.events.on('badges.refresh', paint),
  ];
  const tick = setInterval(paint, AGE_TICK_MS);
  drafts(sdk);
  paint();

  return {
    update(next) {
      if (next.selected === undefined || next.selected === selected) return;
      selected = next.selected;
      if (selected) cursor = selected;
      paint();
    },
    focus: () => (rows.get(selected)?.link ?? rows.get(order[0])?.link ?? scroller).focus(),
    destroy() {
      clearInterval(tick);
      clearTimeout(settle);
      for (const stop of stops) stop();
      unbind();
      filterBar.destroy();
      for (const row of rows.values()) row.destroy();
      el.replaceChildren();
    },
  };
}
