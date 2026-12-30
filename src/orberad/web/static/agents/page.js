// The Agents and Inbox pages: a column beside a chat panel. The Agents page takes its panels
// from a layout that this browser keeps. A panel type that is not installed stays in the layout and says so.

import { createFilterBar } from '../filter/bar.js';
import { loadCss } from '../kernel/css.js';
import { h, icon } from '../kernel/dom.js';
import { load, save } from '../kernel/storage.js';
import { agentViews } from '../kernel/views.js';
import * as sdk from '../sdk/index.js';
import { segmented } from '../ui/form.js';

const { points, events, state, ui, nav } = sdk;

export const DEFAULT_LAYOUT = [{ type: 'list' }, { type: 'chat' }];

export function readLayout(storage) {
  try {
    const saved = JSON.parse(storage.getItem('orberad.layout') || 'null');
    if (Array.isArray(saved) && saved.every((pane) => typeof pane?.type === 'string')) {
      return saved.length ? saved : DEFAULT_LAYOUT;
    }
  } catch {
    // an unreadable layout is replaced by the default
  }
  return DEFAULT_LAYOUT;
}

/** The panel type of one pane, or the text to show in its place. */
export function panelFor(registry, pane) {
  const panel = registry.get('core.panels', pane.type);
  return panel ? { panel } : { missing: `Plugin missing: ${pane.type}` };
}

/** A page with a column (the list or the inbox) beside a chat. @param {'list'|'inbox'} column */
export function createSplitPage(column) {
  return (el, initial, api) => splitPage(column, el, initial, api);
}

const WIDE = '(min-width: 1100px)';
const DRAWER = { width: 520, min: 360, share: 0.7, step: 24 };

/** The List | Graph switch, with the views of plugins; a choice made anywhere shows in it. */
function viewSwitch(options) {
  const pick = (view) => state.slice('ui').update({ view });
  const el = segmented(options, state.get().ui.view, pick, { label: 'View' });
  el.classList.add('view-seg');
  return el;
}

/** The close button and the resize edge of the chat that lies over the graph. */
function drawerParts(el) {
  const resize = (width) => {
    const max = Math.max(DRAWER.min, window.innerWidth * DRAWER.share);
    const px = Math.round(Math.min(max, Math.max(DRAWER.min, width)));
    el.style.setProperty('--drawer', `${px}px`);
    edge.setAttribute('aria-valuenow', String(px));
    return px;
  };
  const keep = (width) => save('drawer', resize(width));
  const now = () => Number(edge.getAttribute('aria-valuenow'));
  const edge = h('div', {
    class: 'drawer-edge',
    role: 'separator',
    tabindex: 0,
    'aria-orientation': 'vertical',
    'aria-label': 'Width of the chat',
    'aria-valuemin': DRAWER.min,
  });
  edge.addEventListener('pointerdown', (down) => {
    down.preventDefault();
    edge.setPointerCapture(down.pointerId);
    const from = now() + down.clientX;
    const move = (event) => resize(from - event.clientX);
    const up = () => {
      edge.removeEventListener('pointermove', move);
      keep(now());
    };
    edge.addEventListener('pointermove', move);
    edge.addEventListener('lostpointercapture', up, { once: true });
  });
  edge.addEventListener('dblclick', () => keep(DRAWER.width));
  edge.addEventListener('keydown', (event) => {
    const step = { ArrowLeft: DRAWER.step, ArrowRight: -DRAWER.step }[event.key];
    if (!step) return;
    event.preventDefault();
    event.stopPropagation();
    keep(now() + step);
  });
  resize(load('drawer', DRAWER.width));
  const close = h(
    'button',
    {
      type: 'button',
      class: 'btn icon-btn drawer-close',
      'aria-label': 'Close the chat',
      onclick: () => nav.back('/app/agents'),
    },
    icon('close'),
  );
  return [edge, close];
}

/** A view whose failures stay its own. */
function contained(instance, type) {
  const call = (name, ...args) => {
    try {
      instance?.[name]?.(...args);
    } catch (error) {
      console.warn(`view ${type} failed`, error);
    }
  };
  return {
    update: (next) => call('update', next),
    focus: () => call('focus'),
    destroy: () => call('destroy'),
  };
}

/** What a view over the whole fleet gets beside the usual: it opens an agent in the drawer. */
const fleetApi = {
  surface: 'fleet',
  open: (ref, { turn = undefined } = {}) =>
    nav.go(nav.agent(ref) + (turn ? `?turn=${encodeURIComponent(turn)}` : '')),
};

/**
 * The graph view of the agents page, and the plugins' views like it: one pane with the switch
 * and the filter, and the chat as a drawer over it.
 * @param {(view: string) => void} changed the other panes follow
 */
function fleetViews(el, views, mount, changed) {
  const known = (view) => views.some((one) => one.value === view);
  // the ribbon may have chosen a view while this page was loading
  const chosen = state.get().ui.view;
  const early = chosen !== 'list' && known(chosen);
  const wide = window.matchMedia(WIDE).matches && known('graph') ? 'graph' : 'list';
  const kept = load('view', wide);
  const first = early ? chosen : known(kept) ? kept : wide;
  if (early) save('view', chosen);
  state.slice('ui').update({ view: first });
  const switcher = viewSwitch(views);
  const filterHost = h('div', { class: 'graph-filter' });
  const holders = new Map(); // view -> its element, made when first shown
  const pane = h(
    'div',
    { class: 'pane pane-graph', 'data-pane': 'graph' },
    h('header', { class: 'pane-head' }, h('h1', {}, 'Agents'), filterHost, switcher),
  );
  let bar = null;

  function show(view) {
    loadCss('css/graph-page.css');
    el.dataset.mode = view === 'list' ? 'list' : 'graph';
    for (const input of switcher.querySelectorAll('input')) {
      input.checked = input.value === view;
    }
    for (const [type, holder] of holders) holder.hidden = type !== view;
    if (view !== 'list') {
      if (!pane.isConnected) {
        el.prepend(pane);
        bar = createFilterBar(filterHost, {
          page: 'agents',
          sdk,
          onChange: ({ text }) => events.emit('filter.set', { page: 'agents', text }),
        });
      }
      if (!holders.has(view)) {
        const holder = h('div', { class: 'graph-holder', 'data-view-type': view });
        holders.set(view, holder);
        pane.append(holder);
        mount({ type: view }, holder, view === 'graph' ? {} : fleetApi);
      }
    }
    changed(view);
  }

  const stop = state.subscribe(
    (s) => s.ui.view,
    (view) => {
      if (!known(view)) return show('list');
      save('view', view);
      show(view);
    },
  );
  return {
    start: () => show(state.get().ui.view),
    /**
     * The list gets a button to the graph in its head; with views of plugins it offers them all,
     * as the head has room for one button. @param {HTMLElement} listPane
     */
    listed(listPane) {
      const pick = (view) => state.slice('ui').update({ view });
      const only = views.length === 2 && views[1].value === 'graph';
      const label = only ? 'Graph' : 'Views';
      const button = h(
        'button',
        {
          type: 'button',
          class: 'btn icon-btn view-graph',
          'aria-label': label,
          title: only ? 'Graph (g v)' : label,
          'aria-haspopup': only ? false : 'menu',
          onclick: () => {
            if (only) return pick('graph');
            const rows = views.slice(1).map((view) => ({
              label: view.label,
              icon: view.value === 'graph' ? 'graph' : view.icon,
              run: () => pick(view.value),
            }));
            ui.menu(button, rows, { title: 'View' });
          },
        },
        icon('graph'),
      );
      listPane.querySelector('.pane-head')?.append(button);
    },
    destroy() {
      stop();
      bar?.destroy();
    },
  };
}

function splitPage(column, el, initial, api) {
  el.classList.add('agents-page');
  const instances = [];
  let gone = false;
  let ref = initial.route.rest || null;
  let around = initial.route.turn;

  const chosen = () => ref?.replace(/\/screen$/, '') ?? null;
  // how much of the graph the drawer covers; a phone shows one of the two
  let chatPane = null;
  const covered = () =>
    el.dataset.mode === 'graph' && !state.get().ui.phone ? (chatPane?.offsetWidth ?? 0) : 0;
  const views = agentViews(points.items('core.panels'));
  const overFleet = (type) => views.some((view) => view.value === type && type !== 'list');
  const stateFor = (type) => {
    if (type === 'chat') return { ref, around };
    return overFleet(type) ? { selected: chosen(), cover: covered() } : { selected: chosen() };
  };

  function show() {
    el.dataset.view = ref ? 'chat' : 'list';
    state.slice('ui').update({ selection: ref ? [chosen()] : [] });
    for (const { type, instance } of instances) instance.update(stateFor(type));
  }

  async function mount(pane, holder, more = {}) {
    const { panel, missing } = panelFor(points, pane);
    if (!panel) {
      holder.append(h('p', { class: 'placeholder' }, missing));
      return;
    }
    try {
      const factory = await panel.load();
      const view = {
        ...api,
        setState: (patch) => instances.forEach((i) => i.instance.update(patch)),
        ...more,
      };
      const instance = contained(factory(holder, stateFor(pane.type), view), pane.type);
      if (gone) return instance.destroy(); // the page went while the panel loaded
      instances.push({ type: pane.type, instance });
      instance.update(stateFor(pane.type));
      if (pane.type === 'list') graph?.listed(holder);
    } catch (error) {
      console.warn(`panel ${pane.type} failed`, error);
      ui.toast(`Could not open the ${pane.type} panel.`, { tone: 'error' });
    }
  }

  // only the agents page has a layout of its own to keep
  const layout =
    column === 'list' ? readLayout(globalThis.localStorage) : [{ type: column }, { type: 'chat' }];
  let waiting = []; // the list is made when it is first shown
  const tell = () => {
    el.style.setProperty('--cover', `${covered()}px`);
    for (const { type, instance } of instances) {
      if (overFleet(type)) instance.update(stateFor(type));
    }
  };
  const graph =
    column === 'list' && views.length > 1
      ? fleetViews(el, views, mount, (view) => {
          if (view === 'list') {
            for (const [pane, holder] of waiting) mount(pane, holder);
            waiting = [];
          }
          tell();
        })
      : null;
  for (const pane of layout) {
    const holder = h('div', { class: `pane pane-${pane.type}`, 'data-pane': pane.type });
    el.append(holder);
    if (pane.type === 'chat') chatPane = holder;
    if (graph && pane.type === 'list') waiting.push([pane, holder]);
    else mount(pane, holder);
  }
  let observer = null;
  if (graph && chatPane) {
    chatPane.append(...drawerParts(el));
    observer = new ResizeObserver(tell);
    observer.observe(chatPane);
  }
  graph?.start();
  el.dataset.view = ref ? 'chat' : 'list';

  return {
    update(next) {
      if (!next.route) return;
      ref = next.route.rest || null;
      around = next.route.turn;
      show();
    },
    focus() {
      instances[0]?.instance.focus();
    },
    destroy() {
      gone = true;
      observer?.disconnect();
      graph?.destroy();
      for (const { instance } of instances) instance.destroy();
      el.replaceChildren();
    },
  };
}
