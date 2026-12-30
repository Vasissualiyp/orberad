// The docks of plugins (`core.docks`), one open at a time: on a wide screen an edge tab and a
// region beside the page, on a phone the page /app/dock/<id>. Loaded only when one is contributed.

import { loadCss } from '../kernel/css.js';
import { h, icon, set } from '../kernel/dom.js';
import { router } from '../kernel/router.js';
import { load, save } from '../kernel/storage.js';
import { sdkFor } from '../sdk/index.js';
import { dockPages } from './rail.js';

const OPEN_KEY = 'orberad.dock'; // of this tab: the dock that is open
const WIDTH = { min: 280, max: 720, first: 360, step: 16 };
const PAGE_MIN = 480; // what a wider dock leaves to the page
const BESIDE = 56 + 40; // the rail and the tabs

/** The dock this tab has open, or ''. */
function kept() {
  try {
    return sessionStorage.getItem(OPEN_KEY) ?? '';
  } catch {
    return '';
  }
}

function keep(id) {
  try {
    if (id) sessionStorage.setItem(OPEN_KEY, id);
    else sessionStorage.removeItem(OPEN_KEY);
  } catch {
    // without storage a dock stays open until the page is loaded again
  }
}

/**
 * One dock's view in `host`. A load or a factory that fails says so there; a view that throws
 * later is logged and passed over.
 */
function mountView(dock, host, { close, focus }) {
  let view = null;
  let alive = true;
  const call = (name, arg) => {
    try {
      view?.[name]?.(arg);
    } catch (error) {
      console.warn(`dock ${dock.id} failed`, error);
    }
  };
  const say = (words, role) => host.replaceChildren(h('p', { class: 'placeholder', role }, words));
  const api = {
    sdk: sdkFor(dock.id),
    id: dock.id,
    setState: (patch) => call('update', patch),
    close: () => {
      if (alive) close();
    },
  };
  say('Loading…', 'status');
  async function build() {
    const factory = await dock.load();
    if (!alive) return;
    host.replaceChildren();
    view = factory(host, { route: api.sdk.nav.current() }, api);
    if (!alive) {
      // closed by its own factory
      call('destroy');
      host.replaceChildren();
    } else if (focus) call('focus');
  }
  build().catch((error) => {
    console.warn(`dock ${dock.id} failed`, error);
    if (alive) say(`Could not open ${dock.title}.`, 'alert');
  });
  return {
    update: () => call('update', { route: api.sdk.nav.current() }),
    destroy() {
      alive = false;
      call('destroy');
      view = null;
      host.replaceChildren();
    },
  };
}

/** The side region of a wide screen, with the handle that gives it its width. */
function sideRegion({ resized }) {
  const title = h('h2', {});
  const close = h(
    'button',
    { type: 'button', class: 'btn icon-btn dock-close', 'aria-label': 'Close' },
    icon('close'),
  );
  const handle = h('div', {
    class: 'dock-handle',
    role: 'separator',
    tabindex: '0',
    'aria-orientation': 'vertical',
  });
  const body = h('div', { class: 'dock-body' });
  const head = h('header', { class: 'pane-head' }, title, close);
  const el = h('aside', { class: 'dock', hidden: true }, handle, head, body);
  let width = Number(load('dock.width', WIDTH.first)) || WIDTH.first;

  const most = () =>
    Math.max(WIDTH.min, Math.min(WIDTH.max, window.innerWidth - BESIDE - PAGE_MIN));
  const fitted = () => Math.round(Math.max(WIDTH.min, Math.min(most(), width)));

  function paint() {
    el.style.setProperty('width', `${fitted()}px`);
    handle.setAttribute('aria-valuemin', String(WIDTH.min));
    handle.setAttribute('aria-valuemax', String(most()));
    handle.setAttribute('aria-valuenow', String(fitted()));
  }

  /** `live`: a drag goes on, whose end tells the page once (its graph may take long to fit). */
  function resize(next, { live = false } = {}) {
    const before = fitted();
    width = Math.max(WIDTH.min, Math.min(most(), next));
    paint();
    save('dock.width', fitted());
    if (fitted() !== before) resized({ live });
  }

  handle.addEventListener('keydown', (event) => {
    const to = {
      ArrowLeft: fitted() + WIDTH.step,
      ArrowRight: fitted() - WIDTH.step,
      Home: WIDTH.min,
      End: WIDTH.max,
    }[event.key];
    if (to === undefined) return;
    event.preventDefault();
    resize(to);
  });
  handle.addEventListener('pointerdown', (down) => {
    if (down.button !== 0) return;
    down.preventDefault();
    const right = el.getBoundingClientRect().right;
    const from = fitted();
    const move = (event) => resize(right - event.clientX, { live: true });
    const done = () => {
      handle.removeEventListener('pointermove', move);
      handle.removeEventListener('lostpointercapture', done);
      if (fitted() !== from) resized({ live: false });
    };
    handle.setPointerCapture(down.pointerId);
    handle.addEventListener('pointermove', move);
    handle.addEventListener('lostpointercapture', done);
  });

  function show(dock) {
    title.textContent = dock.title;
    el.setAttribute('aria-label', dock.title);
    handle.setAttribute('aria-label', `Width of ${dock.title}`);
    el.hidden = false;
    paint();
  }

  return { el, body, close, show, paint, width: () => (el.hidden ? 0 : fitted()) };
}

/** A phone's page of a dock; Back leads to what it was opened on. */
function phonePage() {
  const title = h('h1', {});
  const back = h(
    'button',
    { type: 'button', class: 'btn icon-btn topbar-back', 'aria-label': 'Back' },
    icon('back'),
  );
  const body = h('div', { class: 'dock-body' });
  const head = h('header', { class: 'pane-head' }, back, title);
  const el = h('section', { class: 'page dock-page', hidden: true }, head, body);
  function show(dock) {
    title.textContent = dock.title;
    el.setAttribute('aria-label', dock.title);
    el.hidden = false;
  }
  return { el, body, back, show };
}

/**
 * @param {HTMLElement} app the frame @param {HTMLElement} outlet the pages @param {any} sdk
 * @returns {{destroy: () => void}}
 */
export function createDocks(app, outlet, sdk) {
  const docks = new Map(dockPages(sdk).map((page) => [String(page.dock.id), page]));
  if (!docks.size) return { destroy() {} };
  loadCss('css/dock.css');
  let shown = null; // {id, place, view}

  const side = sideRegion({ resized: tellSize });
  const page = phonePage();
  const tabs = [...docks].map(([id, { dock }]) =>
    h(
      'button',
      {
        type: 'button',
        class: 'dock-tab',
        'data-dock': id,
        title: dock.title,
        'aria-label': dock.title,
        onclick: () => toggle(id),
      },
      icon(dock.icon),
    ),
  );
  const strip = h('nav', { class: 'dock-tabs', 'aria-label': 'Docks' }, tabs);
  const ribbon = app.querySelector(':scope > .ribbon');
  app.insertBefore(side.el, ribbon);
  app.insertBefore(strip, ribbon);
  app.classList.add('has-docks');
  outlet.append(page.el);

  const phone = () => Boolean(sdk.state.get().ui.phone);
  /** The dock whose page the address names, or ''. */
  const asked = () => {
    const route = router().current();
    return route.page === 'dock' && docks.has(route.rest) ? route.rest : '';
  };

  /**
   * What shows the page beside the region may have a new size. While the handle is dragged the
   * boxes follow, but `window` hears of it only at the end.
   */
  function tellSize({ live = false } = {}) {
    app.style.setProperty('--dock-inset', `${side.width() + (phone() ? 0 : 40)}px`);
    if (!live) window.dispatchEvent(new Event('resize'));
  }

  function end() {
    if (!shown) return;
    shown.view.destroy();
    shown = null;
    side.el.hidden = true;
    page.el.hidden = true;
  }

  function start(id, place, focus = false) {
    const { dock } = docks.get(id);
    const holder = place === 'side' ? side : page;
    holder.show(dock);
    shown = { id, place, view: mountView(dock, holder.body, { close, focus }) };
  }

  function paint() {
    for (const tab of tabs) {
      set(tab, 'aria-expanded', String(shown?.id === tab.getAttribute('data-dock')));
    }
  }

  /** Make what is shown fit the screen and the address. */
  function sync() {
    const here = asked();
    if (here && !phone()) {
      // a dock's page on a wide screen: the dock beside the page it lies over
      keep(here);
      router().go(router().behindPath(), { replace: true });
      return;
    }
    const wanted = phone() ? here : docks.has(kept()) ? kept() : '';
    const place = phone() ? 'page' : 'side';
    const changed =
      (shown ? `${shown.id} ${shown.place}` : '') !== (wanted && `${wanted} ${place}`);
    if (!changed) shown?.view.update();
    else {
      end();
      if (wanted) start(wanted, place);
    }
    paint();
    if (changed) tellSize();
  }

  function close() {
    if (!shown) return;
    if (shown.place === 'page') {
      if (asked()) router().back(router().behindPath());
      return;
    }
    const focused = side.el.contains(document.activeElement);
    const { id } = shown;
    keep('');
    end();
    paint();
    tellSize();
    if (focused) tabs.find((tab) => tab.getAttribute('data-dock') === id)?.focus();
  }

  function toggle(id) {
    if (!docks.has(id)) return;
    if (phone()) {
      if (asked() === id) close();
      else router().go(docks.get(id).route, { replace: router().current().page === 'dock' });
      return;
    }
    if (shown?.id === id) return close();
    end();
    keep(id);
    start(id, 'side', true);
    paint();
    tellSize();
  }

  side.close.addEventListener('click', close);
  page.back.addEventListener('click', close);
  window.addEventListener('resize', side.paint);
  const stops = [
    router().onChange(sync),
    sdk.state.subscribe((s) => s.ui.phone, sync),
    sdk.events.on('shell.dock', (data) => toggle(String(data?.id))),
  ];
  sync();
  tellSize();
  return {
    destroy() {
      for (const stop of stops) stop();
      window.removeEventListener('resize', side.paint);
      end();
      side.el.remove();
      strip.remove();
      page.el.remove();
      app.classList.remove('has-docks');
    },
  };
}
