// The bar over the timeline: the scope, the ranges, Now, the lane filter and the phone's tabs.

import { titles } from './data.js';
import { cardOf, groupList, titleOf } from '../kernel/cards.js';
import { h, set, text } from '../kernel/dom.js';
import { PRESETS } from './scale.js';
import { stamp, clock, dayKey } from './logic.js';

const button = (cls, label, run, more = {}) =>
  h('button', { type: 'button', class: cls, onclick: run, ...more }, label);

/**
 * @param {any} p the instance: what the controls call
 * @returns the bar and what must be painted again when the state changes
 */
export function createHead(p) {
  const scope = /** @type {HTMLSelectElement} */ (
    h('select', {
      class: 'tl-scope',
      'aria-label': 'Scope',
      onchange: () => p.setScope(scope.value || null),
    })
  );
  const presets = h(
    'div',
    { class: 'tl-seg tl-presets', role: 'group', 'aria-label': 'Range' },
    Object.entries(PRESETS).map(([name, span]) =>
      button('', name, () => p.fitNow(span), { 'data-r': name, 'data-s': span }),
    ),
  );
  const nowButton = button('btn tl-now', 'Now', () => p.fitNow(p.span(), true), {
    title: 'Follow now (t)',
  });
  const zoom = h(
    'span',
    { class: 'tl-nav' },
    button('btn tl-zoom', '−', () => p.handle.zoom(-1), { 'aria-label': 'Zoom out', title: '-' }),
    button('btn tl-zoom', '+', () => p.handle.zoom(1), { 'aria-label': 'Zoom in', title: '+' }),
    button('btn tl-fit', 'Fit', () => p.handle.fit(), { title: 'Fit everything loaded (0)' }),
    nowButton,
  );
  const tabs = h(
    'div',
    { class: 'tl-seg tl-tabs', role: 'group', 'aria-label': 'Layout', hidden: true },
    [
      ['feed', 'Feed'],
      ['lanes', 'Lanes'],
    ].map(([key, label]) => button('', label, () => p.setTab(key), { 'data-t': key })),
  );
  const filter = /** @type {HTMLInputElement} */ (
    h('input', {
      class: 'tl-text',
      type: 'search',
      placeholder: 'Filter lanes  /',
      'aria-label': 'Filter lanes',
      autocomplete: 'off',
      oninput: () => p.setFilter(filter.value),
      onkeydown: (event) => {
        if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          filter.blur();
          p.root.focus({ preventScroll: true });
        }
      },
    })
  );
  const check = (label, cls, onchange) => {
    const box = /** @type {HTMLInputElement} */ (
      h('input', { type: 'checkbox', onchange: () => onchange(box.checked) })
    );
    const tick = h('label', { class: `tl-chk ${cls}` }, box, ` ${label}`);
    return /** @type {const} */ ([tick, box]);
  };
  const [quietLabel, quiet] = check('Only active', 'tl-quiet', (on) => p.setOption('quiet', on));
  const [startLabel, byStart] = check('By start', 'tl-start', (on) => p.setOption('byStart', on));
  const all = button('btn tl-all', 'All events', () => p.toggleAll(), {
    'aria-pressed': 'false',
    hidden: true,
  });
  const range = h('span', { class: 'tl-range muted' });
  const more = button(
    'btn tl-fbtn',
    'Filters',
    () => more.setAttribute('aria-expanded', String(p.root.classList.toggle('fopen'))),
    { 'aria-expanded': 'false' },
  );
  const el = h(
    'div',
    { class: 'tl-head' },
    scope,
    presets,
    zoom,
    tabs,
    more,
    h('div', { class: 'tl-filters' }, filter, quietLabel, startLabel, all),
    range,
  );
  let optionsKey = '';

  /** The groups and hosts that can be chosen, and the one that is. */
  function scopes(state, chosen) {
    const options = [['', 'All groups']];
    for (const g of groupList(state)) options.push([`group:${g.id}`, g.name]);
    const hosts = state.fleet.hosts ?? [];
    if (hosts.length > 1) for (const x of hosts) options.push([`host:${x.name}`, `on ${x.name}`]);
    if (chosen && !options.some(([value]) => value === chosen)) {
      const card = cardOf(state, chosen);
      options.push([chosen, card ? titleOf(card) : (titles.get(chosen) ?? chosen)]);
    }
    const key = JSON.stringify(options);
    if (key !== optionsKey) {
      optionsKey = key;
      scope.replaceChildren(...options.map(([value, label]) => h('option', { value }, label)));
    }
    scope.value = chosen ?? '';
  }

  /** What follows the view: the pressed preset, Now and the times shown. */
  function paint({ view, follow, filter: words, quiet: q, byStart: s, all: every }) {
    const span = view.end - view.start;
    for (const b of presets.children) {
      set(b, 'aria-pressed', String(Math.abs(Number(b.getAttribute('data-s')) - span) < 2));
    }
    set(nowButton, 'aria-pressed', String(follow));
    if (filter.value !== words && document.activeElement !== filter) filter.value = words;
    quiet.checked = q;
    byStart.checked = s;
    all.setAttribute('aria-pressed', String(every));
    const off = -new Date().getTimezoneOffset();
    const sameDay = dayKey(view.start, off) === dayKey(view.end, off);
    const from = sameDay ? clock(view.start, off) : stamp(view.start, off);
    const to = sameDay ? clock(view.end, off) : stamp(view.end, off);
    text(range, `${from} – ${to}`);
  }

  /** @param {string} tab @param {boolean} phone */
  function tabbed(tab, phone) {
    tabs.hidden = !phone;
    all.hidden = tab !== 'feed';
    for (const b of tabs.children) set(b, 'aria-pressed', String(b.getAttribute('data-t') === tab));
  }

  return { el, paint, scopes, tabbed, filter };
}
