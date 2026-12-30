// The workspaces page: which workspace is shown, what changes it, and keeping it the same as on
// the server and on the other devices.

import { cardOf } from '../kernel/cards.js';
import { loadCss } from '../kernel/css.js';
import { h, on } from '../kernel/dom.js';
import { dockCovers } from '../kernel/router.js';
import { createActions } from './actions.js';
import { createChrome, focusInto } from './chrome.js';
import * as dragdrop from './dragdrop.js';
import { createGone } from './gone.js';
import { createManager } from './manage.js';
import { attachPrefix, openHelp } from './prefix-ui.js';
import { createRemote, localWs } from './remote.js';
import { offerService } from './service.js';
import * as tree from './tree.js';
import { createView } from './view.js';

const pathOf = (id) => `/app/workspaces/${encodeURIComponent(id)}`;

let mounted = null; // for what comes from outside the page

let asked = false; // the switcher was asked for before the page was there

/** The palette word: the switcher of the page. */
export function askSwitcher() {
  if (mounted) mounted.switcher();
  else asked = true;
}

/** @param {HTMLElement} el @param {{route: any}} initial @param {any} holder the shell's view */
export function createWorkspacesPage(el, { route }, holder) {
  const sdk = holder.sdk;
  loadCss('css/workspaces-page.css');
  const kept = sdk.services.get('core.device_settings', '>=1,<2');
  const settings = () => kept?.get('workspaces') ?? {};
  const keep = (name, key, value) =>
    kept?.set('workspaces', { [name]: { ...settings()[name], [key]: value } });

  let sync = null;
  let view = null;
  let wanted = null; // the id that is shown or on its way
  let turn = 0;
  let edit = settings().mode === 'edit';
  let own = null; // what a drag started here carries
  let alive = true;

  const ws = () => sync?.ws() ?? null;
  const phone = () => Boolean(sdk.state.get().ui.phone);
  const canWrite = () => {
    const { role, read_only } = sdk.state.get().session;
    return role !== 'viewer' && !read_only;
  };
  const canArrange = () => Boolean(ws()) && canWrite() && !phone();
  const editing = () => edit && canArrange();
  // not while a phone's dock lies over it: a step of its own in the address would leave the dock
  const shown = () => alive && !dockCovers() && sdk.nav.current().page === 'workspaces';

  const chrome = createChrome({ sdk, ws, canWrite, phone, editing });
  el.append(chrome.root);
  const { area } = chrome;

  // -- drawing

  function draw() {
    const current = ws();
    if (!view || !current) return;
    const bottom = view.atBottom();
    view.render(gone.decorate(current));
    if (current.focus) view.setFocus(current.focus);
    view.setEdit(editing());
    view.restoreBottom(bottom);
    chrome.paint();
  }

  function setEdit(on) {
    if (document.body.dataset.dragging || !canArrange()) return;
    edit = on;
    kept?.set('workspaces', { mode: on ? 'edit' : 'work' });
    const bottom = view.atBottom();
    view.setEdit(on);
    view.restoreBottom(bottom);
    chrome.paint();
  }

  // -- changes

  /** Apply operations; true when any of them changed something. */
  function change(ops, { keys = false } = {}) {
    let current = ws();
    if (!current) return false;
    let layout = false;
    let done = false;
    for (const op of [ops].flat()) {
      if (op.op === 'focus' && current.focus === op.id) continue;
      if (op.op === 'target' && current.target === op.id) continue;
      const next = sync.op(current, op);
      if (!next) continue;
      current = next;
      done = true;
      layout ||= op.op !== 'focus' && op.op !== 'target';
    }
    if (layout) draw();
    else if (current.focus) view.setFocus(current.focus);
    if (current.focus) {
      keep(phone() ? 'phone' : 'focus', current.id, current.focus);
      if (keys) {
        view.setFocus(current.focus, { focusInstance: true });
        focusInto(view.paneEl(current.focus));
      }
    }
    if (layout) gone.check();
    return done;
  }

  const actions = createActions({
    sdk,
    ws,
    view: () => view,
    area,
    change,
    canWrite,
    phone,
    toggleEdit: () => setEdit(!editing()),
    openSwitcher: () => manager.open(),
    openHelp: () => openHelp(sdk),
    switchTo(n) {
      const found = remote.list()[n - 1];
      if (found) sdk.nav.go(pathOf(found.id));
    },
  });

  const gone = createGone({
    sdk,
    ws,
    follow(id, ref) {
      const node = tree.find(ws().root, id)?.node;
      if (node) change({ op: 'state', id, state: { ...node.state, ref } });
    },
    redraw: draw,
  });

  const remote = createRemote({
    sdk,
    alive: () => alive,
    onList(list, stale) {
      chrome.stale.hidden = !stale;
      manager.update();
    },
  });

  // -- which workspace

  function leaveView() {
    const leaving = view;
    view = null;
    leaving?.destroy(); // the panes write what they still hold before the last save goes out
    void sync?.flush();
    sync = null;
    area.replaceChildren();
    delete area.dataset.dragging;
  }

  const note = (text, ...more) =>
    area.replaceChildren(h('p', { class: 'placeholder' }, text, ...more));

  function show(server) {
    leaveView();
    wanted = server.id;
    sync = remote.sync({
      canSave: canWrite,
      current: (made) => made === sync,
      redraw: draw,
      refresh: () => void refresh(),
    });
    sync.reset(localWs(server, settings(), phone()));
    remote.replayUnsent(sync);
    view = createView(area, {
      panelItem: (type) => sdk.points.get('core.panels', type),
      makeApi: actions.paneApi,
      onFocus: (id) => actions.focusPane(id, { keys: false }),
      onDivider(path, delta, done) {
        if (done) change({ op: 'divider', path, delta });
      },
      onEqualize: (path) => change({ op: 'equalize', path }),
      onAction: actions.act,
      menuItems: actions.menuItems,
      canWrite,
      phone,
      cardOf: (ref) => cardOf(sdk.state.get(), ref),
    });
    draw();
    gone.check();
    kept?.set('workspaces', { active: server.id });
    if (shown() && sdk.nav.current().path !== pathOf(server.id)) {
      sdk.nav.go(pathOf(server.id), { replace: true });
    }
    manager.update();
  }

  /** Show the workspace of `id`, else the one last shown here, else the first. */
  async function open(id) {
    const mine = ++turn;
    wanted = id || wanted;
    let list;
    try {
      list = await remote.load();
      if (!list || mine !== turn) return;
      if (!list.length && canWrite()) {
        const made = await remote.createMain();
        if (mine !== turn || !made) return;
        list = remote.list();
      }
    } catch (error) {
      if (mine !== turn) return;
      const again = h('button', { type: 'button', class: 'btn', onclick: () => open(id) }, 'Retry');
      if (!view) note(`Could not load the workspaces: ${error.message} `, again);
      else sdk.ui.toast(error.message, { tone: 'error' });
      return;
    }
    if (!list.length) {
      leaveView();
      chrome.paint();
      return note('No workspaces yet');
    }
    const found = list.find((one) => one.id === id);
    if (id && !found) sdk.ui.toast(`No workspace ${id}`, { tone: 'warn' });
    const last = settings().active;
    show(found ?? list.find((one) => one.id === last) ?? list[0]);
  }

  /** The shown workspace is no more: on to `next`, or away when there is none. */
  function drop(next) {
    view.destroy();
    view = sync = null;
    wanted = null;
    sdk.nav.go(next ? pathOf(next) : '/app/agents');
  }

  /** What the other devices changed, taken in when nothing here is on its way. */
  async function refresh() {
    const before = sync;
    let list;
    try {
      list = await remote.load();
    } catch {
      return; // the next frame or reconnect asks again
    }
    if (!list || sync !== before) return;
    if (!sync) return list.length ? void open(null) : undefined;
    const server = list.find((one) => one.id === ws().id);
    if (!server) {
      sdk.ui.toast('This workspace was deleted on another device', { tone: 'warn' });
      view.destroy();
      view = sync = null;
      wanted = null;
      return void open(list[0]?.id ?? null);
    }
    if (server.rev <= ws().rev) return;
    const busy = sync.busy() || document.body.dataset.dragging || 'divider' in area.dataset;
    if (busy) return sync.setDirty();
    sync.take(server);
    draw();
    gone.check();
  }

  const manager = createManager({
    sdk,
    remote,
    ws,
    sync: () => sync,
    wanted: () => wanted,
    canWrite,
    change,
    go: (id) => sdk.nav.go(pathOf(id)),
    drop,
  });

  // -- listening

  chrome.pick.addEventListener('click', () => manager.open());
  chrome.add.addEventListener('click', () => actions.act(null, 'add'));
  /** @param {Event} event @param {string} selector @returns {HTMLElement|null} */
  const hit = (event, selector) => /** @type {Element} */ (event.target).closest(selector);
  chrome.modes.addEventListener('click', (event) => {
    const button = hit(event, 'button[data-mode]');
    if (button) setEdit(button.dataset.mode === 'edit');
  });
  // a click on a tile, or a tap, without a drag
  chrome.palette.addEventListener('click', (event) => {
    const tile = hit(event, '.ws-tile');
    if (!tile || !ws()) return;
    const type = tile.getAttribute('data-type');
    const there = tree.panels(ws().root).find((p) => p.panel === type);
    if (tile.getAttribute('aria-disabled')) return actions.focusPane(there.id);
    const made = actions.typeDrag(type);
    if (made) actions.add(made, { dir: 'h' });
  });

  let watched = null;
  function fleetChanged() {
    watched ??= requestAnimationFrame(() => {
      watched = null;
      view?.retitle();
      gone.check();
    });
  }

  let away = false; // the server was lost and is not back yet
  const stops = [
    // what is not saved yet is kept in the browser too, in case the last save does not land
    on(window, 'pagehide', () => void (remote.keepUnsent(sync), sync?.flush({ keepalive: true }))),
    attachPrefix({
      chip: chrome.chip,
      active: () => shown() && Boolean(ws()) && !document.querySelector('dialog[open]'),
      onAction: actions.key,
    }),
    dragdrop.attach({
      area,
      palette: chrome.palette,
      sdk,
      view: () => view,
      shown,
      canArrange,
      editing,
      plan: (kind, hit) => actions.plan(kind, own?.kind === kind ? own.payload : null, hit),
      drop: actions.drop,
      openBeside: (ref) => actions.openRef(ref, { split: true }),
      dragged: (item) => (own = item),
      dragEnded() {
        own = null;
        if (sync?.dirty() && !sync.busy()) void refresh();
      },
      paneDrag: (id) => ({ id, title: view.headerEl(id)?.querySelector('.wsp-t')?.textContent }),
      typeDrag: actions.typeDrag,
    }),
    // another tab of this browser has the same device: the rev tells what is new here, and a
    // deletion keeps the rev it had
    sdk.events.on('workspace', (frame) => {
      const shown = ws();
      if (!shown || frame.id !== shown.id || frame.deleted || frame.rev > shown.rev) void refresh();
    }),
    sdk.state.subscribe((s) => s.fleet, fleetChanged),
    sdk.state.subscribe((s) => s.pending, fleetChanged),
    sdk.state.subscribe((s) => s.ui.phone, draw),
    sdk.state.subscribe((s) => s.session, draw),
    sdk.state.subscribe(
      (s) => s.conn.sse,
      (now) => {
        chrome.paint();
        away ||= now === 'down';
        if (now !== 'open' || !away) return; // there is a step between down and open
        away = false;
        void sync?.flush().then(refresh);
      },
    ),
    sdk.nav.onChange(() => {
      if (!shown()) void sync?.flush();
    }),
  ];

  mounted = {
    switcher: () => manager.open(),
    open(ref, opts) {
      if (!ws()) return false;
      actions.openRef(ref, opts);
      return true;
    },
  };
  offerService(sdk, () => mounted);
  void open(route.rest || null).then(() => {
    if (asked && alive) void manager.open();
    asked = false;
  });

  return {
    update(next) {
      const id = next.route?.rest;
      if (id && id !== wanted) return void open(id);
      if (!ws()) return void open(id || null);
      // back on the page: its address names the workspace again
      if (!id && shown()) sdk.nav.go(pathOf(ws().id), { replace: true });
    },
    focus: () => ws()?.focus && focusInto(view?.paneEl(ws().focus)),
    destroy() {
      alive = false;
      turn += 1;
      mounted = null;
      for (const stop of stops) stop();
      if (watched !== null) cancelAnimationFrame(watched);
      leaveView();
      chrome.root.remove();
    },
  };
}
