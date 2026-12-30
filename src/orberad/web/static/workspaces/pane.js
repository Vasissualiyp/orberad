// One pane: the header with its buttons and menu, and the panel instance or what stands in for it.
// The element is made once and never moved; what changes is its state.

import { h, icon } from '../kernel/dom.js';
import * as sdk from '../sdk/index.js';
import { isEmptyChat } from './plan.js';
import { sameValue } from './tree.js';

const NS = 'http://www.w3.org/2000/svg';
const IC = {
  splitH: 'M4 5h16v14H4zM12 5v14',
  splitV: 'M4 5h16v14H4zM4 12h16',
  follow: 'M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12zM12 9a3 3 0 1 0 .01 0z',
  grip: 'M9 6h.01M15 6h.01M9 12h.01M15 12h.01M9 18h.01M15 18h.01',
};

const svg = (d, cls = '') => {
  const s = document.createElementNS(NS, 'svg');
  s.setAttribute('viewBox', '0 0 24 24');
  s.setAttribute('aria-hidden', 'true');
  s.setAttribute('class', `icon wsp-ic ${cls}`.trim());
  const p = document.createElementNS(NS, 'path');
  p.setAttribute('d', d);
  s.append(p);
  return s;
};

// the page reads who follows; the panel itself has no use for it
function shown({ mode: _mode, ...state }) {
  return state;
}

/** The panel instance of a pane, loaded when first needed and dropped with it. */
function mounting(body, item, api) {
  let instance = null;
  let given = null; // the state the instance last had, or is to be made with
  let turn = 0;

  function drop() {
    turn += 1;
    instance?.destroy();
    instance = given = null;
    body.replaceChildren();
    // the classes the panel gave its host go with it
    body.className = 'wsp-b';
  }

  function show(state) {
    if (given) {
      if (sameValue(given, state)) return;
      given = structuredClone(state);
      instance?.update(structuredClone(state));
      return;
    }
    body.replaceChildren();
    given = structuredClone(state);
    const mine = (turn += 1);
    item
      .load()
      .then((factory) => {
        if (mine !== turn) return;
        instance = factory(body, structuredClone(given), api);
      })
      .catch((error) => {
        if (mine !== turn) return;
        console.warn(`panel ${item.type} failed`, error);
        body.replaceChildren(h('p', { class: 'placeholder' }, 'Could not open this panel.'));
      });
  }

  return { show, drop, focus: () => instance?.focus?.() };
}

const note = (cls, text, ...buttons) =>
  h('div', { class: cls }, h('p', {}, text), buttons.length ? h('div', {}, ...buttons) : null);

/**
 * @param {any} node a panel node of the tree
 * @param {{item: any, api: any, cb: any}} opts `item` of core.panels, or undefined when the plugin
 *   that has the panel is missing
 */
export function createPane(node, { item, api, cb }) {
  const id = node.id;
  const iconEl = h('span', { class: 'wsp-i' }, icon(item?.icon ?? 'warn'));
  const titleEl = h('span', { class: 'wsp-t' });
  const slot = h('span', { class: 'wsp-slot' });
  const header = h('header', { class: 'wsp-h' }, iconEl, titleEl, slot);
  const body = h('div', { class: 'wsp-b' });
  const el = h('section', { class: 'wsp', role: 'region' }, header, body);
  el.dataset.pid = id;
  el.dataset.type = node.panel;
  const panel = item ? mounting(body, item, api) : null;
  let buttons = [];
  let buttonsKey = '';
  let title = '';
  let marked = false;
  let gone = null;
  let stand = null; // what is shown instead of a panel

  const gripOf = () => header.querySelector('.wsp-grip');

  /** @param {any} [at] the grip, or a point */
  function openMenu(at = gripOf()) {
    const items = cb.menuItems(id).map((it) => ({
      label: it.label,
      icon: it.checked ? 'check' : undefined,
      danger: it.danger,
      run: () => cb.onAction(id, it.id),
    }));
    if (items.length) sdk.ui.menu(at, items, { title });
  }

  function button(act, label, glyph) {
    return h(
      'button',
      {
        type: 'button',
        class: 'wsp-btn',
        'data-act': act,
        'aria-label': label,
        title: label,
        onclick: (event) => {
          event.stopPropagation();
          cb.onAction(id, act);
        },
      },
      glyph,
    );
  }

  function makeGrip() {
    let pointer = 'mouse';
    return h(
      'button',
      {
        type: 'button',
        class: 'wsp-btn wsp-grip',
        'data-act': 'grip',
        'aria-label': 'Move panel',
        'aria-haspopup': 'menu',
        title: 'Drag to move · right-click for options',
        onpointerdown: (event) => (pointer = event.pointerType || 'mouse'),
        // a mouse click only focuses: the menu is on the right button, a key or a tap
        onclick: (event) => {
          event.stopPropagation();
          if (event.detail === 0 || pointer !== 'mouse') openMenu();
        },
      },
      svg(IC.grip, 'grip'),
    );
  }

  function syncButtons() {
    const phone = cb.phone();
    const write = cb.canWrite();
    const key = `${phone}|${write}`;
    if (key === buttonsKey) return;
    buttonsKey = key;
    for (const b of buttons) b.remove();
    buttons = [];
    if (write && !phone) {
      buttons.push(button('split-h', 'Split right', svg(IC.splitH)));
      buttons.push(button('split-v', 'Split down', svg(IC.splitV)));
    }
    buttons.push(makeGrip());
    if (write) buttons.push(button('close', 'Close', icon('close')));
    header.append(...buttons);
  }

  function missing() {
    const close = h(
      'button',
      { type: 'button', class: 'btn', onclick: () => cb.onAction(id, 'close') },
      'Close panel',
    );
    const text = `This panel needs the plugin that provides “${node.panel}”. It is kept as it is.`;
    return note('ws-missing', text, ...(cb.canWrite() ? [close] : []));
  }

  function emptyChat() {
    const choose = h(
      'button',
      { type: 'button', class: 'btn primary', onclick: () => cb.onAction(id, 'choose') },
      'Choose an agent',
    );
    const text = 'Empty chat. Click an agent in a list or the graph, or drop one here.';
    return note('ws-emptychat', text, ...(cb.phone() && cb.canWrite() ? [choose] : []));
  }

  function content(next) {
    const wanted = !item ? 'missing' : isEmptyChat(next) ? 'empty' : 'panel';
    const key = `${wanted}|${cb.phone()}|${cb.canWrite()}`;
    if (wanted === 'panel') {
      stand = null;
      panel.show(next.panel === 'chat' ? shown(next.state) : next.state);
      return;
    }
    if (stand === key) return;
    panel?.drop();
    stand = key;
    body.replaceChildren(wanted === 'missing' ? missing() : emptyChat());
  }

  /** `x.gone` is set in memory by the page, never saved: the agent of this chat is no more. */
  function goneNote(on) {
    if (!on) {
      gone?.remove();
      gone = null;
      return;
    }
    if (gone) return;
    const act = (text, name, cls) =>
      h('button', { type: 'button', class: cls, onclick: () => cb.onAction(id, name) }, text);
    const offer = cb.canWrite()
      ? [act('Choose another agent', 'clear', 'btn primary'), act('Close panel', 'close', 'btn')]
      : [];
    gone = note('ws-gone', 'This agent is gone.', ...offer);
    el.append(gone);
  }

  el.addEventListener('pointerdown', () => cb.onFocus(id));
  el.addEventListener('focusin', () => cb.onFocus(id));
  header.addEventListener('contextmenu', (event) => {
    if (cb.phone()) return;
    event.preventDefault();
    openMenu({ x: event.clientX, y: event.clientY });
  });
  header.addEventListener('keydown', (event) => {
    if (event.key !== 'ContextMenu' && !(event.key === 'F10' && event.shiftKey)) return;
    event.preventDefault();
    openMenu();
  });

  return {
    el,
    header,
    type: node.panel,
    update(next) {
      syncButtons();
      content(next);
      goneNote(Boolean(next.x?.gone));
    },
    setTitle(text, follow) {
      if (text === title && follow === marked) return;
      title = text;
      marked = follow;
      titleEl.replaceChildren(text);
      titleEl.title = text;
      el.setAttribute('aria-label', text);
      if (!follow) return;
      const label = 'Follows the agent you click';
      const eye = h('span', { class: 'wsp-follow', title: label, 'aria-label': label });
      eye.append(svg(IC.follow));
      titleEl.append(eye);
    },
    title: () => title,
    focus: () => panel?.focus(),
    destroy() {
      panel?.drop();
      el.remove();
    },
  };
}
