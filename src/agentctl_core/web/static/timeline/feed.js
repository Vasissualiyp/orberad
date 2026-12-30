// The Feed: the events of a scope, newest first under day headers. The phone's default view and
// the accessible list of what the lanes draw.

import { h } from '../kernel/dom.js';
import { now } from '../kernel/time.js';
import { unavailable } from './data.js';
import { clock, dayKey, dayLabel, feedRows } from './logic.js';
import { agentInfo, offset } from './side.js';
import { sentence } from './words.js';

// what a button of the list was for, so that the focus finds it again in the next paint
const meant = new WeakMap();
const sameEvent = (e) => `${e.ts}|${e.kind}|${e.ref ?? ''}`;

/**
 * @param {any[]} rows of feedRows @param {{off?: number, name: (ref: string) => string,
 *   onRow?: (row: any) => void, onName?: (row: any) => void}} opts
 */
function feedList(rows, { off = 0, name, onRow, onName }) {
  const ol = h('ol', { class: 'tl-fl' });
  const today = dayKey(now() / 1000, off);
  for (const r of rows) {
    if (r.kind === 'day') {
      const label = dayLabel(r.day, today);
      // older days are labelled with their date already
      const known = label === 'Today' || label === 'Yesterday';
      const date = known ? h('span', { class: 'muted' }, ` ${r.day.slice(5)}`) : null;
      ol.append(h('li', { class: 'tl-day' }, label, date));
      continue;
    }
    const agent = r.ref && name(r.ref);
    const row = h(
      'button',
      { class: 'tl-frb', type: 'button', onclick: () => onRow?.(r) },
      h('time', { datetime: r.e.ts }, clock(r.t, off)),
      h('span', { class: 'tl-ft' }, r.text),
    );
    meant.set(row, `row ${sameEvent(r.e)}`);
    const who =
      agent && onName
        ? h(
            'button',
            {
              class: 'tl-sid',
              type: 'button',
              title: `Filter to ${agent}`,
              onclick: () => onName(r),
            },
            agent,
          )
        : null;
    if (who) meant.set(who, `name ${sameEvent(r.e)}`);
    ol.append(
      h(
        'li',
        { class: 'tl-fr', 'data-ev': r.e.kind },
        h('i', { class: 'tl-rail', 'data-c': r.rail || 'x', 'aria-hidden': 'true' }),
        row,
        who,
      ),
    );
  }
  return ol;
}

/**
 * @param {HTMLElement} el the scroller
 * @param {{sdk: any, data: any, scope: string|null, filter: () => string, all: () => boolean,
 *   onOpen: (row: any) => void, onName?: (name: string) => void,
 *   onError: (message: string) => void}} parts
 */
export function createFeed(el, { sdk, data, scope, filter, all, onOpen, onName, onError }) {
  let F = null;
  let watch = null;
  let dead = false;
  const name = (ref) => agentInfo(sdk, ref).name;

  function paint() {
    watch?.disconnect();
    if (dead || !F) return;
    const rows = feedRows(F.events, {
      all: all(),
      text: filter(),
      off: offset(),
      say: sentence,
      find: (e) => `${e.ref ?? ''} ${e.ref ? name(e.ref) : ''}`,
    });
    const label = F.busy
      ? 'Loading…'
      : F.done
        ? rows.length
          ? 'End of history'
          : 'No events in this scope'
        : 'Load older';
    // while it loads the button keeps the focus: it says so, and a press does nothing
    const more = h(
      'button',
      {
        class: 'btn tl-more',
        type: 'button',
        disabled: F.done,
        'aria-disabled': F.busy ? 'true' : null,
        onclick: () => next(),
      },
      label,
    );
    meant.set(more, 'more');
    const list = feedList(rows, {
      off: offset(),
      name,
      onRow: onOpen,
      onName: onName && ((r) => onName(name(r.ref))),
    });
    const held = el.contains(document.activeElement) && meant.get(document.activeElement);
    el.replaceChildren(list, more);
    if (held) {
      const all = [...el.querySelectorAll('button')];
      // at the end of the history the focus goes to the last row
      const rows = /** @type {HTMLButtonElement[]} */ ([...list.querySelectorAll('.tl-frb')]);
      const again = all.find((b) => meant.get(b) === held && !b.disabled) ?? rows.at(-1);
      again?.focus({ preventScroll: true });
    }
    if (F.done || F.busy || !globalThis.IntersectionObserver) return;
    watch = new IntersectionObserver(
      (entries) => {
        if (!entries.some((x) => x.isIntersecting)) return;
        watch.disconnect();
        void next();
      },
      { root: el, rootMargin: '300px' },
    );
    watch.observe(more);
  }

  async function next() {
    const mine = F;
    if (!mine || mine.busy || mine.done) return;
    mine.busy = true;
    try {
      const page = await data.feed(now() / 1000, mine.cursor, scope);
      if (dead || F !== mine) return;
      mine.events.push(...page.events);
      mine.cursor = page.cursor;
      mine.done = !page.more || !page.cursor;
      onError('');
    } catch (error) {
      if (dead || F !== mine) return;
      mine.done = true;
      onError(unavailable(error));
    }
    mine.busy = false;
    paint();
  }

  /** What happened since: the newest page again, and what it holds that is not here on top. */
  async function fresh() {
    const mine = F;
    if (dead || !mine || mine.busy || mine.fresh || !mine.events.length) return;
    mine.fresh = true;
    try {
      const page = await data.feed(now() / 1000, '', scope);
      if (dead || F !== mine) return;
      const known = new Set(mine.events.map(sameEvent));
      const added = page.events.filter((e) => !known.has(sameEvent(e)));
      // more news than a page: what lies between is not known, so it starts again
      if (page.more && added.length === page.events.length) return update();
      if (!added.length) return;
      mine.events.push(...added);
      const top = el.scrollTop;
      const tall = el.scrollHeight;
      paint();
      // a reader further down keeps the rows they read where they were
      if (top > 0) el.scrollTop = top + el.scrollHeight - tall;
    } catch {
      // the next news tries again
    } finally {
      mine.fresh = false;
    }
  }

  function update(value = scope) {
    scope = value;
    F = { events: [], cursor: '', busy: false, done: false };
    paint();
    void next();
  }

  return {
    update,
    paint,
    fresh,
    destroy() {
      dead = true;
      watch?.disconnect();
      el.replaceChildren();
    },
  };
}
