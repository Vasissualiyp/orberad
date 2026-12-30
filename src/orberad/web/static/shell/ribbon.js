// The ribbon at the bottom of a phone: seven slots that never change places. It steps aside for
// the keyboard in a chat.

import { h, icon, set } from '../kernel/dom.js';
import { inboxCount, needsYouCount } from '../kernel/cards.js';
import { router } from '../kernel/router.js';
import { agentViews, nextView } from '../kernel/views.js';
import { openSheet } from '../ui/sheet.js';
import { applies, commandCtx, commandList, runCommand } from './keys.js';
import { openMore } from './more.js';
import { PHONE_CONTRACT, ribbonSlots } from './phone-contract.js';
import { toast } from './ui.js';

const FILTERED = { agents: 'agents', inbox: 'inbox' };
const TEXT_FIELD = 'textarea, input:not([type=checkbox], [type=radio]), [contenteditable]';

/** The filter of a page, as this tab keeps it. @param {string} page */
export function filterText(page) {
  try {
    return sessionStorage.getItem(`orberad.filter.${page}`) ?? '';
  } catch {
    return '';
  }
}

/** Keep a page's filter and tell its filter bar. */
export function setFilter(sdk, page, text) {
  try {
    if (text) sessionStorage.setItem(`orberad.filter.${page}`, text);
    else sessionStorage.removeItem(`orberad.filter.${page}`);
  } catch {
    // without storage the filter lasts as long as the views that hold it
  }
  sdk.events.emit('filter.set', { page, text });
}

/** The page's filter bar in a sheet. */
async function filterSheet(sdk, page, onClose) {
  const holder = h('div', { class: 'filter-holder' });
  const { createFilterBar } = await import('../filter/bar.js');
  let bar = null;
  let text = filterText(page);
  const sheet = openSheet('Filter', holder, {
    className: 'filter-sheet',
    onClose: () => {
      bar?.destroy();
      onClose();
    },
  });
  bar = createFilterBar(holder, {
    value: text,
    page,
    sdk,
    onChange: (result) => {
      if (result.text === text) return; // also the echo of what we told it
      text = result.text;
      setFilter(sdk, page, text);
    },
  });
  bar.focus();
  return sheet;
}

/** @returns {'fleet'|'inbox'|'chat'|'graph'|'page'} what a route and the view mode show */
export function viewOf(route, viewMode) {
  if (route.page !== 'agents' && route.page !== 'inbox') return 'page';
  if (route.rest) return 'chat';
  if (route.page === 'inbox') return 'inbox';
  return viewMode === 'graph' ? 'graph' : 'fleet';
}

/** Hides the ribbon while the soft keyboard is up under a text field of a chat. */
function stepsAside(el, view) {
  const viewport = window.visualViewport;
  if (!viewport) return () => {};
  let width = 0;
  let tallest = 0;
  function check() {
    if (viewport.width !== width) {
      width = viewport.width;
      tallest = 0;
    }
    tallest = Math.max(tallest, viewport.height);
    const { shrink, pointer, views } = PHONE_CONTRACT.stepAside;
    el.hidden =
      // a dock on its own page may hold a chat, so it gets the room too
      (views.includes(view()) || router().current().page === 'dock') &&
      window.matchMedia(`(pointer: ${pointer})`).matches &&
      Boolean(document.activeElement?.matches(TEXT_FIELD)) &&
      tallest - viewport.height > shrink;
  }
  const later = () => queueMicrotask(check);
  viewport.addEventListener('resize', check);
  document.addEventListener('focusin', check);
  document.addEventListener('focusout', later);
  check();
  return () => {
    viewport.removeEventListener('resize', check);
    document.removeEventListener('focusin', check);
    document.removeEventListener('focusout', later);
  };
}

/** @param {HTMLElement} el @param {any} sdk */
export function createRibbon(el, sdk) {
  const open = { filter: false, more: false };
  const view = () => viewOf(router().current(), sdk.state.get().ui.view);
  const views = () => agentViews(sdk.points.items('core.panels'));

  const newPage = () => {
    const page = sdk.points.get('core.pages', 'new');
    return page && page.gate?.(sdk.state.get().session) !== false ? page : null;
  };

  function context() {
    const state = sdk.state.get();
    const route = router().current();
    const { session } = state;
    return {
      view: view(),
      page: route.page,
      viewMode: state.ui.view,
      filterSet: Boolean(filterText(FILTERED[route.page] ?? route.page)),
      needsYou: needsYouCount(state),
      inboxCount: inboxCount(state),
      unread: sdk.services.get('core.notify', '>=1,<2')?.count() ?? 0,
      canNew: Boolean(newPage()),
      graph: views().length > 1,
      nextView: views().length > 1 ? nextView(views(), state.ui.view).label : undefined,
      viewer: session.role === 'viewer' || Boolean(session.read_only),
      newActive: route.page === 'new',
      filterOpen: open.filter,
      moreOpen: open.more,
    };
  }

  const toggle = (name) => (on) => {
    open[name] = on;
    update();
  };

  const PRESS = {
    fleet: () => router().go(sdk.points.get('core.pages', 'agents').route),
    inbox: () => router().go(sdk.points.get('core.pages', 'inbox').route),
    new: () => router().go(newPage().route),
    async filter() {
      toggle('filter')(true);
      try {
        await filterSheet(sdk, router().current().page, () => toggle('filter')(false));
      } catch (error) {
        console.warn('cannot open the filter', error);
        toggle('filter')(false);
        toast('Could not open the filter.', { tone: 'error' });
      }
    },
    view: () =>
      sdk.state.slice('ui').update((ui) => ({ ...ui, view: nextView(views(), ui.view).value })),
    fit() {
      const command = commandList().find((one) => one.id === 'graph.fit');
      const ctx = commandCtx(null, { via: 'palette' });
      if (command && applies(command, ctx)) runCommand(command, ctx);
    },
    more() {
      toggle('more')(true);
      openMore(sdk, { onClose: () => toggle('more')(false) });
    },
  };

  const slots = PHONE_CONTRACT.slots.map((id) => {
    const glyph = h('span', { class: 'ribbon-icon' }, icon(PHONE_CONTRACT.icons[id]));
    const label = h('span', { class: 'ribbon-label' });
    const button = h(
      'button',
      {
        type: 'button',
        class: 'ribbon-slot',
        'data-slot': id,
        onclick: () => button.getAttribute('aria-disabled') !== 'true' && PRESS[id](),
      },
      glyph,
      label,
    );
    return { button, label, glyph };
  });
  el.replaceChildren(...slots.map((slot) => slot.button));

  function update() {
    ribbonSlots(context()).forEach((slot, index) => {
      const { button, label, glyph } = slots[index];
      label.textContent = slot.label;
      set(button, 'aria-label', slot.badge ? `${slot.label}, ${slot.badge}` : slot.label);
      set(button, 'aria-disabled', slot.enabled ? false : 'true');
      const sheet = slot.id === 'filter' || slot.id === 'more';
      set(button, 'aria-pressed', sheet ? String(slot.active) : false);
      set(button, 'aria-current', !sheet && slot.active ? 'page' : false);
      glyph.querySelector('.ribbon-badge')?.remove();
      glyph.querySelector('.ribbon-dot')?.remove();
      if (slot.badge) glyph.append(h('span', { class: 'ribbon-badge' }, slot.badge));
      if (slot.dot) glyph.append(h('span', { class: 'ribbon-dot' }));
    });
  }

  const stops = [
    ...['fleet', 'pending', 'session'].map((name) => sdk.state.subscribe((s) => s[name], update)),
    sdk.state.subscribe((s) => s.ui.view, update),
    sdk.state.subscribe((s) => s.ui.route, update),
    sdk.events.on('filter.set', update),
    sdk.events.on('notify.count', update),
    stepsAside(el, view),
  ];
  update();
  return {
    update,
    destroy() {
      for (const stop of stops) stop();
      el.replaceChildren();
    },
  };
}
