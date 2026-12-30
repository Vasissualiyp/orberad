// The tiling view: a workspace drawn as panes and dividers, every one a child of the area for its
// whole life and placed by --x --y --w --h. Moving one is a change of four properties, so no panel
// is ever re-parented: scroll places, drafts, carets, focus and frames survive every change.
// It knows nothing about what a panel shows; callbacks let the page drive it.

import { needsYou, titleOf } from '../kernel/cards.js';
import { loadCss } from '../kernel/css.js';
import { h, icon } from '../kernel/dom.js';
import { createDividers } from './dividers.js';
import { createPane } from './pane.js';
import { isChat, isFollow } from './plan.js';
import { createPreview } from './preview.js';
import { panels, rects } from './tree.js';

const AT_BOTTOM_PX = 4;
const logOf = (pane) => pane.el.querySelector('.wsp-b .log');

/** The title of a pane: a chat takes its agent's name. */
function titleFor(node, item, cardOf) {
  if (!item) return node.panel;
  if (!isChat(node)) {
    const group = /^group:"?([^"|]+)"?$/.exec(node.state.filter ?? '')?.[1];
    return group ? `${item.title} · ${group}` : item.title;
  }
  const ref = node.state.ref;
  return ref ? titleOf(cardOf(ref)) || ref : 'Chat';
}

/** The strip of a phone: one tab per pane, and one to add. */
function createTabs(host, { pick, add }) {
  const el = h('div', { class: 'ws-tabs', role: 'tablist', 'aria-label': 'Panels' });
  let drawn = '';
  host.before(el);
  return {
    render(list, shown, canWrite) {
      const key = JSON.stringify([list, shown, canWrite]);
      if (key === drawn) return;
      drawn = key;
      const active = /** @type {HTMLElement} */ (document.activeElement);
      const held = el.contains(active) && active.dataset.pid;
      const tabs = list.map(({ id, title, symbol, follow, waits }) => {
        const tab = h(
          'button',
          {
            type: 'button',
            class: id === shown ? 'ws-tab on' : 'ws-tab',
            role: 'tab',
            'data-pid': id,
            'aria-selected': String(id === shown),
            onclick: () => pick(id),
          },
          icon(symbol),
          h('span', { class: 'ws-tab-t' }, title),
          follow &&
            h('span', { class: 'ws-tab-follow', title: 'Follows the agent you click' }, '◉'),
          waits && h('span', { class: 'ws-tab-dot', role: 'img', 'aria-label': 'needs you' }),
        );
        return tab;
      });
      const plus = canWrite
        ? h(
            'button',
            { type: 'button', class: 'ws-tab-add', 'aria-label': 'Add a panel', onclick: add },
            '+',
          )
        : null;
      el.replaceChildren(...tabs, ...(plus ? [plus] : []));
      const on = el.querySelector('.ws-tab.on');
      on?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      if (held) /** @type {HTMLElement|null} */ (el.querySelector(`[data-pid="${held}"]`))?.focus();
    },
    remove: () => el.remove(),
  };
}

const emptyNote = (canWrite, add) =>
  h(
    'div',
    { class: 'ws-empty' },
    h(
      'p',
      {},
      canWrite
        ? 'Empty workspace. Add a panel (+ Panel), or drag an agent or a panel type here.'
        : 'Empty workspace.',
    ),
    canWrite &&
      h(
        'button',
        { type: 'button', class: 'btn primary', onclick: add },
        icon('plus'),
        'Add a panel',
      ),
  );

/** Where each pane stands: its share of the area, or on a phone all of it for every pane. */
function place(panes, root, phone) {
  for (const [id, rect] of rects(root, 100, 100)) {
    const style = panes.get(id).el.style;
    const at = phone ? { x: 0, y: 0, w: 100, h: 100 } : rect;
    for (const side of ['x', 'y', 'w', 'h']) style.setProperty(`--${side}`, at[side]);
  }
}

/**
 * @param {HTMLElement} host the area, in the document; the phone's tabs are put before it
 * @param {{panelItem: (type: string) => any, makeApi: (id: string) => any,
 *   onFocus: (id: string) => void, onDivider: (path: string[], delta: number, done: boolean) => void,
 *   onEqualize: (path: string[]) => void, onAction: (id: string|null, act: string) => void,
 *   menuItems: (id: string) => {id: string, label: string, danger?: boolean, checked?: boolean}[],
 *   canWrite: () => boolean, phone: () => boolean, cardOf: (ref: string) => any}} cb
 */
export function createView(host, cb) {
  // unstyled, a pane has no place yet: the area shows once its sheets are there
  host.style.setProperty('visibility', 'hidden');
  void Promise.all(['css/workspaces.css', 'css/workspaces-small.css'].map(loadCss)).then(() =>
    host.style.removeProperty('visibility'),
  );
  host.classList.add('ws-area');
  host.dataset.tiled = '';
  const panes = new Map(); // id -> pane
  let ws = null;
  let root = null;
  let focused = null;
  let empty = null;
  let veil = null;

  const phone = () => cb.phone();
  const order = () => panels(root).map((p) => p.id);
  const preview = createPreview(host, {
    panes: () => order().map((id) => [id, panes.get(id).el]),
    blocked: () => phone() || !cb.canWrite(),
    empty: () => !root,
  });
  const dividers = createDividers(host, {
    ...cb,
    live(next) {
      root = next;
      place(panes, root, phone());
      dividers.render(root);
    },
  });
  const tabs = createTabs(host, {
    pick: (id) => focus(id, true),
    add: () => cb.onAction(null, 'add'),
  });

  /** The focus mark, and on a phone which pane is seen. The others keep their size. */
  function applyFocus() {
    const small = phone();
    for (const [id, pane] of panes) {
      const on = id === focused;
      pane.el.classList.toggle('focus', on);
      pane.el.classList.toggle('ws-phone-shown', small && on);
      pane.el.inert = small && !on;
    }
    drawTabs();
  }

  function drawTabs() {
    if (!phone()) return tabs.render([], null, false);
    const list = panels(root).map((node) => {
      const item = cb.panelItem(node.panel);
      const ref = isChat(node) && node.state.ref;
      const card = ref ? cb.cardOf(ref) : null;
      const title = titleFor(node, item, cb.cardOf);
      const symbol = item?.icon ?? 'warn';
      const waits = Boolean(card && needsYou(card));
      return { id: node.id, title, symbol, follow: isFollow(node), waits };
    });
    tabs.render(list, focused, cb.canWrite());
  }

  function focus(id, notify) {
    if (!panes.has(id)) return;
    const changed = focused !== id;
    focused = id;
    applyFocus();
    if (notify && changed) cb.onFocus(id);
  }

  // a pane's own listeners say which one the person is at
  const paneCb = { ...cb, onFocus: (id) => focus(id, true) };

  function sync(list) {
    const wanted = new Map(list.map((node) => [node.id, node]));
    for (const [id, pane] of panes) {
      if (wanted.get(id)?.panel === pane.type) continue;
      pane.destroy();
      panes.delete(id);
    }
    for (const node of list) {
      let pane = panes.get(node.id);
      const item = cb.panelItem(node.panel);
      if (!pane) {
        pane = createPane(node, { item, api: cb.makeApi(node.id), cb: paneCb });
        panes.set(node.id, pane);
        host.append(pane.el);
      }
      pane.setTitle(titleFor(node, item, cb.cardOf), isFollow(node));
      pane.update(node);
    }
  }

  function render(next) {
    ws = next;
    root = dividers.hold(ws?.root ?? null);
    const list = panels(root);
    sync(list);
    place(panes, root, phone());
    dividers.render(phone() ? null : root);
    empty?.remove();
    empty = null;
    if (ws && !root) {
      empty = emptyNote(cb.canWrite(), () => cb.onAction(null, 'add'));
      host.append(empty);
    }
    if (!focused || !panes.has(focused)) {
      focused = ws?.focus && panes.has(ws.focus) ? ws.focus : (list[0]?.id ?? null);
    }
    applyFocus();
    preview.layoutGutters();
    preview.showPreview(null);
  }

  function setEdit(on) {
    const edit = Boolean(on) && !phone() && cb.canWrite();
    host.classList.toggle('ws-edit', edit);
    host.toggleAttribute('data-edit', edit);
    preview.layoutGutters();
    preview.showPreview(null);
  }

  function setVeil(on) {
    if (!on) {
      veil?.remove();
      veil = null;
    } else if (!veil) {
      veil = h('div', { class: 'ws-veil' });
      host.append(veil);
    }
  }

  return {
    render,
    /** Names, dots and titles again, after the fleet changed; no panel is updated. */
    retitle() {
      for (const node of panels(root)) {
        const item = cb.panelItem(node.panel);
        panes.get(node.id)?.setTitle(titleFor(node, item, cb.cardOf), isFollow(node));
      }
      drawTabs();
    },
    setFocus(id, { focusInstance = false } = {}) {
      focus(id, false);
      if (focusInstance) panes.get(id)?.focus();
    },
    hitAt: preview.hitAt,
    showPreview: preview.showPreview,
    setEdit,
    setVeil,
    /** Which chats show their newest message: a change of size must not lose it. */
    atBottom() {
      const found = new Map();
      for (const [id, pane] of panes) {
        const log = logOf(pane);
        if (log) {
          const at = log.scrollHeight - AT_BOTTOM_PX;
          found.set(id, log.scrollTop + log.clientHeight >= at);
        }
      }
      return found;
    },
    restoreBottom(map) {
      requestAnimationFrame(() => {
        for (const [id, bottom] of map) {
          const log = bottom && panes.has(id) && logOf(panes.get(id));
          if (log) log.scrollTop = log.scrollHeight;
        }
      });
    },
    paneEl: (id) => panes.get(id)?.el ?? null,
    headerEl: (id) => panes.get(id)?.header ?? null,
    destroy() {
      for (const pane of panes.values()) pane.destroy();
      panes.clear();
      dividers.destroy();
      preview.destroy();
      tabs.remove();
      setVeil(false);
      empty?.remove();
      host.classList.remove('ws-area', 'ws-edit');
      host.removeAttribute('data-edit');
      delete host.dataset.tiled;
    },
  };
}
