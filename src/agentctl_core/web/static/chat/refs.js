// References in the message box: the list that completes `@`, and one pill per token.

import { tokenPrefixes } from '../kernel/tokens.js';
import { titleOf } from '../kernel/cards.js';
import { h, set, text } from '../kernel/dom.js';
import { shapeOf, wordOf } from '../kernel/words.js';
import { listKey, moveActive } from '../ui/listbox.js';
import { openPopover } from '../ui/popover.js';
import {
  insertAt,
  parseToken,
  refQuery,
  refRows,
  removeToken,
  resolveToken,
  tokensIn,
} from './compose-logic.js';
import { labelOf } from './reference.js';

/** @param {{card?: any, group?: any}} row */
function mark({ card, group }) {
  if (card) {
    return h('span', {
      class: 'dot',
      'data-word': card.word,
      'data-shape': shapeOf(card),
      'aria-hidden': 'true',
    });
  }
  const swatch = h('span', { class: 'refs-swatch', 'aria-hidden': 'true' });
  if (group.colour_hex) swatch.style.setProperty('--g', group.colour_hex);
  return swatch;
}

function option(row, id, accept) {
  const name = row.card ? titleOf(row.card) : row.group.name;
  const hint = row.card ? `${wordOf(row.card.word).label} · ${row.card.sid}` : 'group';
  const el = h(
    'li',
    { role: 'option', id, class: 'refs-row', onclick: () => accept(row) },
    mark(row),
    h('span', { class: 'refs-name' }, name),
    h('span', { class: 'refs-hint' }, hint),
  );
  // the box keeps the focus, and with it the keyboard of a phone
  el.addEventListener('pointerdown', (event) => event.preventDefault());
  return el;
}

/** The list that completes the `@word` at the caret. */
function createCompletion({ box, fleet, change }) {
  const id = `refs-${Math.random().toString(36).slice(2, 8)}`;
  const list = h('ul', { class: 'refs-list', role: 'listbox', id, 'aria-label': 'References' });
  let popover = null;
  let rows = [];
  let active = 0;
  let dismissed = null; // where the query was that Escape closed

  const queryStart = () => refQuery(box.value, box.selectionStart)?.start ?? null;

  function forget() {
    popover = null;
    set(box, 'aria-controls', false);
    set(box, 'aria-activedescendant', false);
  }

  function close() {
    const open = popover;
    forget();
    open?.close();
  }

  function highlight() {
    [...list.children].forEach((row, at) => set(row, 'aria-selected', String(at === active)));
    set(box, 'aria-activedescendant', `${id}-${active}`);
    list.children[active]?.scrollIntoView?.({ block: 'nearest' });
  }

  function accept(row) {
    const caret = box.selectionStart;
    const query = refQuery(box.value, caret);
    close();
    if (!query) return;
    const space = /^\s/.test(box.value.slice(caret)) ? '' : ' ';
    const made = insertAt(box.value, query.start, caret, row.token + space);
    change(made.value, made.caret + 1 - space.length);
  }

  function open() {
    const opened = openPopover(box, list, {
      placement: 'above',
      onClose() {
        if (popover !== opened) return;
        dismissed = queryStart(); // Escape or a press outside closed it
        forget();
      },
    });
    popover = opened;
    set(box, 'aria-controls', id);
  }

  return {
    close,
    /** Show what completes the word at the caret, or nothing. */
    suggest() {
      const query = refQuery(box.value, box.selectionStart);
      if (!query) dismissed = null;
      rows = query && query.start !== dismissed ? refRows(query.query, fleet()) : [];
      if (!rows.length) return close();
      active = 0;
      list.replaceChildren(...rows.map((row, at) => option(row, `${id}-${at}`, accept)));
      if (!popover) open();
      popover.reposition();
      highlight();
    },
    /** @returns {boolean} whether the open list took the key */
    key(event) {
      if (!popover || event.ctrlKey || event.metaKey || event.altKey) return false;
      const what = listKey(event, { open: true, active, count: rows.length });
      if (!what) return false;
      event.preventDefault();
      if (what === 'close') {
        dismissed = queryStart();
        close();
      } else if (what === 'up' || what === 'down') {
        active = moveActive(rows.length, active, what === 'up' ? -1 : 1);
        highlight();
      } else accept(rows[Math.max(0, active)]);
      return true;
    },
  };
}

/** The pill of one token; `own`: a plugin's, which only the server knows. */
function pill(token, fleet, remove, own) {
  const found = own ? null : resolveToken(token, fleet);
  let name = own ? (labelOf(token) ?? token.slice(1)) : parseToken(token).value;
  if (found) name = found.card ? titleOf(found.card) : found.group.name;
  const button = h('button', {
    type: 'button',
    class: 'pill-remove',
    'aria-label': `Remove ${name}`,
    onclick: () => remove(token),
  });
  text(button, '×');
  return h(
    'li',
    { class: found || own ? 'pill refs-pill' : 'pill refs-pill unknown', title: token },
    found && mark(found),
    h('span', { class: 'refs-name' }, name),
    !found && !own && h('span', { class: 'refs-hint' }, 'unknown'),
    button,
  );
}

/** One pill for each distinct token of the text. */
function createPills({ box, fleet, change, points }) {
  const el = h('ul', { class: 'refs-pills', 'aria-label': 'References', hidden: true });
  let signature = '';
  const remove = (token) => {
    const value = removeToken(box.value, token, tokenPrefixes(points));
    change(value, value.length);
  };
  return {
    el,
    render() {
      const prefixes = tokenPrefixes(points);
      const tokens = tokensIn(box.value ?? '', prefixes);
      const own = (token) => prefixes.some((prefix) => token.startsWith(prefix));
      const next = JSON.stringify(
        tokens.map((token) => {
          const { card, group } = resolveToken(token, fleet()) ?? {};
          return [token, card?.word, card && titleOf(card), group?.colour_hex, labelOf(token)];
        }),
      );
      if (next === signature) return;
      signature = next;
      el.replaceChildren(...tokens.map((token) => pill(token, fleet(), remove, own(token))));
      el.hidden = !tokens.length;
    },
  };
}

/**
 * @param {{box: HTMLTextAreaElement, sdk: any,
 *   change: (value: string, caret: number) => void}} opts `change`: the box gets a new text
 */
export function createRefs({ box, sdk, change }) {
  const fleet = () => sdk.state.get().fleet;
  const completion = createCompletion({ box, fleet, change });
  const pills = createPills({ box, fleet, change, points: sdk.points });
  box.addEventListener('input', completion.suggest);
  box.addEventListener('click', completion.suggest);
  box.addEventListener('keyup', (event) => {
    if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) completion.suggest();
  });
  box.addEventListener('blur', completion.close);
  return { pills: pills.el, render: pills.render, close: completion.close, key: completion.key };
}
