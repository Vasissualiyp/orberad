// The rail of a wide screen: the pages, what waits on them, and About.

import { h, icon, set } from '../kernel/dom.js';
import { router } from '../kernel/router.js';
import { showAbout } from './about.js';
import { badgeText } from './phone-contract.js';

/** Pages by `order`, as the rail and the More sheet list them; those with a closed gate not. */
export function openPages(sdk) {
  const session = sdk.state.get().session;
  return /** @type {any[]} */ ([...sdk.points.items('core.pages')])
    .filter((page) => page.gate?.(session) !== false)
    .sort((a, b) => (a.order ?? 100) - (b.order ?? 100));
}

/** The docks of `core.docks` in order, each as the page that a phone shows it as. */
export function dockPages(sdk) {
  return /** @type {any[]} */ ([...sdk.points.items('core.docks')])
    .filter((d) => d.id && typeof d.title === 'string' && d.title && typeof d.load === 'function')
    .sort((a, b) => (a.order ?? 100) - (b.order ?? 100))
    .map((dock) => ({
      id: `dock:${dock.id}`,
      dock,
      title: dock.title,
      icon: dock.icon,
      route: `/app/dock/${encodeURIComponent(dock.id)}`,
    }));
}

/** A page's icon; one that an earlier page of the list has too carries the title's first letter. */
export function pageIcon(page, pages) {
  const same = (other) => JSON.stringify(other.icon) === JSON.stringify(page.icon);
  if (pages.findIndex(same) === pages.indexOf(page)) return icon(page.icon);
  const letter = h('span', { class: 'nav-letter', 'aria-hidden': 'true' }, [...page.title][0]);
  return h('span', { class: 'nav-glyph' }, icon(page.icon), letter);
}

/** A link that stays in the page unless the browser is asked for a new tab. */
export function pageLink(page, attrs, ...children) {
  return h(
    'a',
    {
      href: page.route,
      'data-page': page.id,
      onclick: (event) => {
        if (event.ctrlKey || event.metaKey || event.shiftKey) return;
        event.preventDefault();
        router().go(page.route);
      },
      ...attrs,
    },
    ...children,
  );
}

/** @returns {number} the page's count, 0 when it has none */
export function pageCount(page, state) {
  try {
    return page.count?.(state) ?? 0;
  } catch (error) {
    console.warn(`the count of page ${page.id} failed`, error);
    return 0;
  }
}

/**
 * Run `fn` when a plugin's own slice of the state changes, at most once a frame.
 * @returns {() => void}
 */
export function followPlugins(sdk, fn) {
  let queued = 0;
  const stop = sdk.state.subscribe(
    (s) => s.x,
    () => {
      queued ||= requestAnimationFrame(() => {
        queued = 0;
        fn();
      });
    },
  );
  return () => {
    cancelAnimationFrame(queued);
    stop();
  };
}

/** @param {HTMLElement} el @param {any} sdk */
export function createRail(el, sdk) {
  let shown = [];
  let key = null;

  function build(pages) {
    const link = (page) => {
      const pill = h('span', { class: 'rail-count', 'aria-hidden': 'true', hidden: true });
      const attrs = { class: 'nav-item', title: page.title, 'aria-label': page.title };
      const made = pageLink(page, attrs, pageIcon(page, pages), pill);
      return { page, el: made, pill };
    };
    shown = pages.map(link);
    const main = shown.filter((item) => item.page.section === 'main');
    el.replaceChildren(
      ...main.map((item) => item.el),
      h('div', { class: 'rail-space' }),
      ...shown.filter((item) => !main.includes(item)).map((item) => item.el),
      h(
        'button',
        {
          type: 'button',
          class: 'nav-item',
          title: 'About',
          'aria-label': 'About',
          onclick: showAbout,
        },
        icon('info'),
      ),
    );
  }

  function update() {
    const state = sdk.state.get();
    const pages = openPages(sdk);
    const wanted = pages.map((page) => page.id).join();
    if (wanted !== key) {
      key = wanted;
      build(pages);
    }
    const path = state.ui.route;
    for (const { page, el: link, pill } of shown) {
      const here = path === page.route || path.startsWith(`${page.route}/`);
      set(link, 'aria-current', here ? 'page' : false);
      const count = badgeText(pageCount(page, state));
      pill.textContent = count;
      pill.hidden = !count;
      set(link, 'aria-description', count ? `${count} waiting` : false);
    }
  }

  const stops = [
    ...['fleet', 'pending', 'session'].map((name) => sdk.state.subscribe((s) => s[name], update)),
    sdk.state.subscribe((s) => s.ui.route, update),
    sdk.events.on('notify.count', update),
    followPlugins(sdk, update),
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
