// The frame around the pages: rail on wide screens, ribbon on a phone, one instance per page.

import { h, icon } from '../kernel/dom.js';
import { bindPane } from '../kernel/panes.js';
import { points } from '../kernel/points.js';
import { HOME, pageRoute, router } from '../kernel/router.js';
import { load, save } from '../kernel/storage.js';
import { store } from '../kernel/store.js';
import { sdkFor } from '../sdk/index.js';
import { chooseTheme } from './about.js';
import { chooseLook, lookChoices } from './look.js';
import { installEdgeBack } from './edge.js';
import { createFocus } from './focus.js';
import { setEnded, showsEnded } from './more.js';
import { createRail } from './rail.js';
import { createRibbon, filterText, setFilter } from './ribbon.js';
import { toast, toastRegion } from './ui.js';

const PHONE = '(max-width: 719px)';
const THEMES = ['system', 'light', 'dark'];

/** The page a path belongs to: the longest route that is a prefix of it. */
export function pageFor(pages, path) {
  const fitting = pages.filter((p) => path === p.route || path.startsWith(`${p.route}/`));
  fitting.sort((a, b) => b.route.length - a.route.length);
  return fitting[0] ?? pages.find((p) => p.route === HOME) ?? pages[0];
}

function noPage(el) {
  el.append(
    h('header', { class: 'pane-head' }, h('h1', {}, 'No such page')),
    h('p', { class: 'placeholder' }, 'No such page. ', h('a', { href: HOME }, 'Agents')),
  );
}

/** Follows the on-screen keyboard: the app is as tall as what is visible. */
function followViewport(app) {
  const viewport = window.visualViewport;
  if (!viewport) return;
  const apply = () => {
    const keyboard = window.innerHeight - viewport.height > 120;
    app.classList.toggle('keyboard', keyboard);
    if (keyboard) app.style.setProperty('height', `${viewport.height}px`);
    else app.style.removeProperty('height');
    if (keyboard) window.scrollTo(0, 0);
  };
  viewport.addEventListener('resize', apply);
  apply();
}

/** The head of a page that has none of its own; on a phone it leads back. */
function pageHead(page) {
  const back = h(
    'button',
    {
      type: 'button',
      class: 'btn icon-btn topbar-back',
      'aria-label': 'Back',
      onclick: () => router().back(),
    },
    icon('back'),
  );
  return h('header', { class: 'pane-head' }, back, h('h1', {}, page.title));
}

/** `\\` folds the column of a wide screen away; the edge it leaves brings it back. */
function column(app, focus) {
  const handle = h('button', {
    type: 'button',
    class: 'column-handle',
    'aria-label': 'Show the column',
    title: 'Show the column',
    onclick: () => keep(false),
  });
  function show(closed) {
    app.dataset.column = closed ? 'closed' : 'open';
    handle.hidden = !closed;
  }
  function keep(closed) {
    show(closed);
    save('column', closed ? 'closed' : 'open');
  }
  show(load('column', 'open') === 'closed');
  return {
    handle,
    toggle() {
      const closed = app.dataset.column !== 'closed';
      keep(closed);
      const next = focus.find(closed ? 'chat' : 'list') ?? focus.find('inbox');
      if (next) focus.give(next);
    },
  };
}

/** A phone says under the top bar what the list is narrowed to, with a way out. */
function filterPill(outlet, sdk) {
  const label = h('span', {});
  const pill = h(
    'button',
    {
      type: 'button',
      class: 'chip topbar-filter',
      onclick: () => {
        setFilter(sdk, router().current().page, '');
      },
    },
    label,
    icon('close'),
  );
  let waiting = null;
  function paint() {
    waiting?.disconnect();
    const { page, rest } = router().current();
    const text = rest ? '' : filterText(page);
    pill.remove();
    if (!text) return;
    label.textContent = text;
    pill.setAttribute('aria-label', `Clear the filter ${text}`);
    const place = () => {
      const head = outlet.querySelector('.page:not([hidden]) .pane-head');
      head?.after(pill);
      return Boolean(head);
    };
    if (place()) return;
    waiting = new MutationObserver(() => place() && waiting.disconnect());
    waiting.observe(outlet, { childList: true, subtree: true });
  }
  const stop = sdk.events.on('filter.set', paint);
  const destroy = () => {
    stop();
    waiting?.disconnect();
    pill.remove();
  };
  return { paint, destroy };
}

/**
 * What plugins add to the frame itself. Each part is loaded only where something is contributed
 * to its point, so that a page without such plugins loads what it did before.
 * @returns {() => void} ends them
 */
function pluginParts(app, outlet, sdk) {
  const made = [];
  let gone = false;
  const add = (point, load) => {
    if (!points.items(point).length) return;
    load()
      .then((create) => {
        if (!gone) made.push(create(app, outlet, sdk));
      })
      .catch((error) => console.warn(`cannot show ${point}`, error));
  };
  add('core.shell_slots', () => import('./status.js').then((module) => module.createStatus));
  add('core.docks', () => import('./dock.js').then((module) => module.createDocks));
  return () => {
    gone = true;
    for (const part of made) part.destroy();
  };
}

export function mountLayout(root, chip) {
  const pages = /** @type {any[]} */ ([...points.items('core.pages')]);
  const sdk = sdkFor('core');
  const outlet = h('main', { class: 'outlet' });
  const rail = h('nav', { class: 'rail', 'aria-label': 'Pages' });
  const ribbon = h('nav', { class: 'ribbon', 'aria-label': 'Sections' });
  const app = h('div', { class: 'app' }, chip, rail, outlet, ribbon, toastRegion());
  root.replaceChildren(app);
  followViewport(app);

  const phone = window.matchMedia(PHONE);
  const uiSlice = store.slice('ui');
  uiSlice.update({ phone: phone.matches, route: router().current().path });
  phone.addEventListener('change', () => uiSlice.update({ phone: phone.matches }));

  const focus = createFocus();
  const columns = column(app, focus);
  app.append(columns.handle);
  const parts = [createRail(rail, sdk), createRibbon(ribbon, sdk)];
  const stopPane = bindPane(rail, /** @type {any} */ ('rail'), {});
  const stopEdge = installEdgeBack(app, sdk);
  const pill = filterPill(outlet, sdk);
  const stops = [
    sdk.events.on('shell.column', columns.toggle),
    sdk.events.on('shell.theme', ({ theme }) => {
      if (THEMES.includes(theme)) chooseTheme(theme);
      else toast(`Themes: ${THEMES.join(', ')}`, { tone: 'warn' });
    }),
    sdk.events.on('shell.look', ({ look }) => {
      const known = lookChoices().map((one) => one.value);
      if (known.includes(look)) chooseLook(look);
      else toast(`Designs: ${known.join(', ')}`, { tone: 'warn' });
    }),
    sdk.events.on('shell.ended', () => setEnded(sdk, !showsEnded())),
  ];

  const endParts = pluginParts(app, outlet, sdk);
  const open = new Map(); // page id -> {el, instance}
  // before a page has loaded, so that a slow one cannot come over a page opened after it
  const reveal = (shown) => {
    for (const [id, other] of open) other.el.hidden = id !== shown;
    pill.paint();
    focus.refresh();
  };

  async function show(route) {
    const dock = route.page === 'dock' && points.get('core.docks', route.rest);
    if (dock) {
      // the dock's own module draws it
      document.title = `${dock.title} · agentctl-core`;
      uiSlice.update({ route: route.path });
      reveal(':dock');
      return;
    }
    const known = pages.some((p) => route.path === p.route || route.path.startsWith(`${p.route}/`));
    const page = known || route.path === HOME ? pageFor(pages, route.path) : null;
    const id = page?.id ?? ':none';
    document.title = `${page?.title ?? 'No such page'} · agentctl-core`;
    uiSlice.update({ route: route.path });
    let entry = open.get(id);
    if (!entry) {
      const el = h('section', { class: 'page', 'aria-label': page?.title ?? 'No such page' });
      entry = { el, instance: null, route: pageRoute(route, pages) };
      open.set(id, entry);
      outlet.append(el);
      if (!page) noPage(el);
      reveal(id);
      if (page) await build(page, entry);
    } else {
      entry.route = pageRoute(route, pages);
      reveal(id);
      if (entry.closed && page && !closed(page)) {
        entry.el.replaceChildren();
        await build(page, entry); // the session now lets it open
      } else entry.instance?.update({ route: entry.route });
    }
  }

  const closed = (page) => page.gate?.(sdk.state.get().session) === false;

  async function build(page, entry) {
    const { el } = entry;
    entry.closed = closed(page);
    if (entry.closed) {
      // a link to a page this server or device does not offer: said calmly, nothing is asked
      const { role, read_only } = sdk.state.get().session;
      const why =
        role === 'viewer' || read_only
          ? `This device can only look: ${page.title} is not for it. `
          : `This server does not offer ${page.title}. `;
      el.append(
        pageHead(page),
        h('p', { class: 'placeholder' }, why, h('a', { href: HOME }, 'Agents')),
      );
      return;
    }
    try {
      const factory = await page.load();
      const host = page.ownHeader ? el : h('div', { class: 'page-body' });
      if (!page.ownHeader) el.append(pageHead(page), host);
      const view = {
        sdk: sdkFor(page.id),
        id: page.id,
        setState: (patch) => entry.instance?.update(patch),
        close: () => router().back(),
      };
      entry.instance = factory(host, { route: entry.route }, view);
    } catch (error) {
      console.warn(`page ${page.id} failed`, error);
      el.append(h('p', { class: 'placeholder' }, `Could not open ${page.title}.`));
    }
  }

  router().onChange(show);
  show(router().current());

  return {
    focus,
    signedOut() {
      for (const part of parts) part.destroy();
      for (const stop of [...stops, stopPane, stopEdge, pill.destroy, endParts]) stop();
      focus.destroy();
      app.replaceChildren(
        h(
          'div',
          { class: 'signed-out', role: 'alert' },
          h('h1', {}, 'This browser was signed out'),
          h('p', {}, 'Sign in again to keep using it.'),
          h('a', { class: 'btn primary', href: '/login' }, 'Sign in'),
        ),
      );
      for (const box of document.querySelectorAll('dialog')) box.remove();
    },
  };
}
