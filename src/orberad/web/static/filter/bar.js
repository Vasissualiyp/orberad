// The filter field of a list: completion while typing, conversation search, a hint under it.

import { h, icon, text } from '../kernel/dom.js';
import { cardList } from '../kernel/cards.js';
import { drafts } from '../kernel/drafts.js';
import { paneOf } from '../kernel/panes.js';
import { load } from '../kernel/storage.js';
import { listKey, moveActive } from '../ui/listbox.js';
import { openPopover } from '../ui/popover.js';
import { complete, completionData, applyCompletion } from './complete.js';
import { createGrep } from './grep.js';
import { compile, grepWords, hasField } from './query.js';

const APPLY_MS = 80;
const BLUR_MS = 150;
const HINT = 'Filter: words, host:, group:, state:…';
let counter = 0;

const stored = (page) => {
  try {
    return sessionStorage.getItem(`orberad.filter.${page}`) ?? '';
  } catch {
    return '';
  }
};

function keep(page, value) {
  try {
    sessionStorage.setItem(`orberad.filter.${page}`, value);
  } catch {
    // the filter lasts as long as the field
  }
}

/**
 * The completion list of one field.
 * @param {HTMLInputElement} box @param {() => any} data @param {(value: string) => void} chosen
 */
function completer(box, data, chosen) {
  counter += 1;
  const id = `filter-ac-${counter}`;
  const list = h('ul', { class: 'listbox ac', role: 'listbox', id, 'aria-label': 'Completions' });
  let pop = null;
  let found = { mode: null, rows: [], active: -1 };

  function paint() {
    list.replaceChildren(
      ...found.rows.map((row, i) =>
        h(
          'li',
          {
            role: 'option',
            id: `${id}-${i}`,
            'aria-selected': String(i === found.active),
            onpointerdown: (event) => event.preventDefault(),
            onclick: () => accept(i),
          },
          row,
        ),
      ),
    );
    if (found.active < 0) box.removeAttribute('aria-activedescendant');
    else box.setAttribute('aria-activedescendant', `${id}-${found.active}`);
  }

  function close() {
    pop?.close();
  }

  function refresh() {
    found = complete(box.value, box.selectionStart ?? box.value.length, data());
    if (!found.mode) return close();
    paint();
    if (pop) return pop.reposition();
    pop = openPopover(box, list, {
      onClose: () => {
        pop = null;
        box.setAttribute('aria-expanded', 'false');
        box.removeAttribute('aria-activedescendant');
      },
    });
    pop.el.style.setProperty('min-width', `${box.offsetWidth}px`);
    box.setAttribute('aria-expanded', 'true');
  }

  function accept(index) {
    const caret = box.selectionStart ?? box.value.length;
    const next = applyCompletion(box.value, caret, found.rows[index], found.mode);
    box.value = next.text;
    box.setSelectionRange(next.caret, next.caret);
    close();
    chosen(box.value);
    if (next.reopen) refresh();
  }

  /** @returns {boolean} whether the key was the list's */
  function key(event) {
    const meant = listKey(event, {
      open: Boolean(pop),
      active: found.active,
      count: found.rows.length,
    });
    if (!meant) return false;
    if (meant === 'close') close();
    else if (meant === 'accept') accept(found.active);
    else if (meant === 'acceptFirst') accept(0);
    else {
      const dir = meant === 'up' ? -1 : 1;
      found.active = moveActive(found.rows.length, found.active, dir, {
        none: found.mode === 'op',
      });
      paint();
    }
    return true;
  }

  box.setAttribute('aria-controls', id);
  return { refresh, close, key };
}

/**
 * @param {HTMLElement} el
 * @param {{value?: string, page: string, sdk: any, kept?: boolean,
 *   onChange: (result: {text: string, test: (card: any) => boolean,
 *     grep: Map<string, import('./grep.js').GrepHit>, hint: string}) => void}} opts
 *   `kept` false: whoever made the bar keeps its words, not the tab
 * @returns {{set: (text: string) => void, focus: () => void, destroy: () => void}}
 */
export function createFilterBar(el, { value = '', page, sdk, onChange, kept = true }) {
  const box = /** @type {HTMLInputElement} */ (
    h('input', {
      type: 'text',
      role: 'combobox',
      'aria-label': 'Filter',
      'aria-expanded': 'false',
      'aria-autocomplete': 'list',
      placeholder: HINT,
      autocomplete: 'off',
      autocapitalize: 'off',
      spellcheck: 'false',
      enterkeyhint: 'search',
    })
  );
  const button = (name, label, run) =>
    h(
      'button',
      { type: 'button', class: `btn icon-btn filter-${name}`, 'aria-label': label, onclick: run },
      icon(name === 'clear' ? 'close' : 'help'),
    );
  const clear = button('clear', 'Clear the filter', () => {
    set('');
    box.focus();
  });
  const help = button('help', 'How to filter', () =>
    import('./help.js').then((module) => module.openHelp(sdk)),
  );
  const hint = h('p', { class: 'filter-hint', role: 'status' });
  const root = h(
    'div',
    { class: 'filter' },
    h('div', { class: 'filter-line' }, box, clear, help),
    hint,
  );
  el.append(root);

  let found = { state: '', hits: new Map(), partial: false };
  let timer = null;
  let blur = null;

  const context = () => ({ state: sdk.state.get, drafts: (ref) => drafts(sdk).has(ref) });
  const fields = () => sdk.points.items('core.filter_fields');
  const ac = completer(
    box,
    () => completionData(fields(), context()),
    () => changed(),
  );

  /** How many of the cards shown match only by their conversation. */
  function extra(words, test, plain) {
    const cards = cardList(sdk.state.get(), {
      ended: load('list.ended', false) || hasField(words, 'is', 'ended'),
      dismissed: hasField(words, 'is', 'dismissed'),
    });
    return cards.filter((card) => test(card) && !plain(card)).length;
  }

  function hintFor(words, test) {
    if (!grepWords(words).length) return '';
    if (found.state === 'searching') return 'searching conversations…';
    if (found.state === 'off') return 'conversation search is off';
    if (found.state !== 'done') return '';
    const more = extra(words, test, compile(words, fields(), context()));
    const partial = found.partial ? '(partial)' : '';
    return [more && `+${more} from conversations`, partial].filter(Boolean).join(' ');
  }

  function publish() {
    const words = box.value;
    const test = compile(words, fields(), { ...context(), grep: found.hits });
    const said = hintFor(words, test);
    text(hint, said);
    hint.hidden = !said;
    onChange({ text: words, test, grep: found.hits, hint: said });
  }

  const grep = createGrep(sdk, {
    onResult(result) {
      found = result;
      publish();
    },
  });

  /** Apply what the field holds now. `by` the person: a bar in a sheet tells the page's. */
  function changed(by = true) {
    clearTimeout(timer);
    timer = null;
    const words = box.value;
    clear.hidden = !words;
    if (kept) keep(page, words);
    const wanted = grepWords(words).join(' ');
    // a new search says so itself and publishes; the same one publishes here
    const before = found;
    grep.query(wanted ? wanted.split(' ') : []);
    if (found === before) publish();
    if (by && el.closest('dialog')) sdk.events.emit('filter.set', { page, text: words });
  }

  function set(next, by = true) {
    box.value = next;
    ac.close();
    changed(by);
  }

  function leave(event) {
    event.preventDefault();
    changed();
    ac.close();
    box.blur();
    // Enter goes on to the first match
    if (event.key === 'Enter') paneOf(el)?.handle.moveTo?.('first');
  }

  box.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(changed, APPLY_MS);
    ac.refresh();
  });
  box.addEventListener(
    'keydown',
    (event) => {
      if (ac.key(event)) event.preventDefault();
      // in a sheet, Escape is the sheet's
      else if (event.key === 'Escape' && !el.closest('dialog')) leave(event);
      else if (event.key === 'Enter' && !event.isComposing) leave(event);
      else return;
      event.stopPropagation();
    },
    true,
  );
  box.addEventListener('keyup', (event) => {
    if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) ac.refresh();
  });
  box.addEventListener('click', ac.refresh);
  box.addEventListener('focus', () => clearTimeout(blur));
  box.addEventListener('blur', () => (blur = setTimeout(ac.close, BLUR_MS)));

  const stop = sdk.events.on('filter.set', (data) => {
    if (data.page === page && data.text !== box.value) set(data.text, false);
  });
  clear.hidden = true;
  hint.hidden = true;
  const first = value || (kept ? stored(page) : '');
  if (first) set(first, false);

  return {
    set: (next) => set(next),
    focus: () => box.focus(),
    destroy() {
      clearTimeout(timer);
      clearTimeout(blur);
      grep.destroy();
      ac.close();
      stop();
      root.remove();
    },
  };
}
