// What the person does to the shown workspace, as operations on its tree: opening an agent,
// adding, closing and changing panes, drops and the keys.

import { groupList } from '../kernel/cards.js';
import { choiceOf, openAgentPicker, openChooser } from './chooser.js';
import { phoneAdd } from './phone.js';
import { FULL_LABEL, dropPlan, isChat, isFollow, openAgent } from './plan.js';
import * as tree from './tree.js';

const SIDE_OF = { left: 'left', down: 'bottom', up: 'top', right: 'right' };
const NO_PANE = "No agent-view pane: set one from a chat's menu";

/** The state of a chat that takes another agent: the old one's place in it does not move over. */
function shows(state, ref, turn) {
  const rest = { ...state };
  delete rest.around;
  delete rest.tab;
  return turn ? { ...rest, ref, around: turn } : { ...rest, ref };
}

/**
 * @param {{sdk: any, ws: () => any, view: () => any, area: HTMLElement,
 *   change: (ops: any, opts?: {keys?: boolean}) => boolean, canWrite: () => boolean,
 *   phone: () => boolean, toggleEdit: () => void, openSwitcher: () => void,
 *   openHelp: () => void, switchTo: (n: number) => void}} page
 */
export function createActions(page) {
  const { sdk } = page;
  const toast = (text, opts) => sdk.ui.toast(text, opts);
  const full = () => toast(FULL_LABEL, { tone: 'warn' });
  const item = (type) => sdk.points.get('core.panels', type);
  // a panel that has a page of the same name can be opened there
  const pageOf = (node) => node && sdk.points.get('core.pages', node.panel);
  const nodeOf = (id) => (page.ws() ? tree.find(page.ws().root, id)?.node : null);
  const count = () => tree.panels(page.ws().root).length;
  const setState = (id, state) => ({ op: 'state', id, state });
  const focusOps = (node) => [
    { op: 'focus', id: node.id },
    ...(isChat(node) ? [{ op: 'target', id: node.id }] : []),
  ];

  function focusPane(id, opts = { keys: true }) {
    const node = nodeOf(id);
    if (node) page.change(focusOps(node), opts);
  }

  /** A click on an agent in a panel.
   * @param {string} ref @param {{turn?: string, split?: boolean}} [opts] */
  function openRef(ref, { turn, split = false } = {}) {
    const ws = page.ws();
    const found = openAgent(ws, ref, { split, rand: Math.random });
    if (found.action === 'none') {
      if (split) full();
      else toast(NO_PANE);
      return;
    }
    const node = tree.find(found.ws.root, found.focus).node;
    const state = shows(node.state, ref, turn);
    let ops;
    if (found.action === 'split') {
      const panel = { ...node, state };
      const at = ws.focus && nodeOf(ws.focus);
      ops = at
        ? [{ op: 'split', id: at.id, dir: 'h', side: 'after', panel }]
        : [{ op: 'root', side: 'right', panel }];
    } else if (found.action === 'focus' && !turn) ops = [];
    else ops = [setState(node.id, state)];
    page.change([...ops, ...focusOps(node)]);
  }

  /** Put a new panel beside `from`, else the focused pane.
   * @param {any} choice @param {{from?: string, dir?: string}} [where] */
  function add(choice, { from, dir = 'h' } = {}) {
    if (!choice) return;
    if (choice.focus) return focusPane(choice.focus);
    const ws = page.ws();
    if (count() >= tree.LIMITS.panels) return full();
    const panel = tree.makePanel(choice.type, choice.state, Math.random);
    const at = from && nodeOf(from) ? from : ws.focus;
    let first;
    if (!ws.root) first = { op: 'load', root: panel };
    else if (page.phone()) first = { op: 'load', root: phoneAdd(ws.root, panel) };
    else if (at && nodeOf(at)) first = { op: 'split', id: at, dir, side: 'after', panel };
    else first = { op: 'root', side: dir === 'h' ? 'right' : 'bottom', panel };
    const ops = /** @type {any[]} */ ([first, ...focusOps(panel)]);
    if (choice.follow) ops.push({ op: 'mode', id: panel.id, mode: 'follow' });
    // too deep a tree is as full as one with too many panels
    if (first.root === null || !page.change(ops, { keys: true })) full();
  }

  function choose(opts) {
    if (!page.canWrite()) return;
    openChooser({
      sdk,
      ws: page.ws(),
      full: count() >= tree.LIMITS.panels,
      onPick: (choice) => add(choice, opts),
    });
  }

  function retype(id) {
    openChooser({
      sdk,
      ws: page.ws(),
      full: false,
      title: 'Change panel type',
      onPick(choice) {
        if (choice.focus) return focusPane(choice.focus);
        const panel = tree.makePanel(choice.type, choice.state, Math.random);
        const ops = [{ op: 'replace', id, panel }, ...focusOps(panel)];
        if (choice.follow) ops.push({ op: 'mode', id: panel.id, mode: 'follow' });
        page.change(ops, { keys: true });
      },
    });
  }

  function close(id) {
    const before = page.ws().root;
    const closed = nodeOf(id);
    if (!closed || !page.change({ op: 'close', id }, { keys: true })) return;
    const after = page.ws().root;
    const restore = () => {
      const now = page.ws();
      if (!now || tree.find(now.root, id)) return;
      // nothing else moved: everything goes back where it was; else the panel comes back beside
      const op = tree.sameShape(now.root, after)
        ? { op: 'load', root: before }
        : { op: 'root', side: 'right', panel: closed };
      page.change([op, ...focusOps(closed)], { keys: true });
    };
    const take = sdk.services.get('core.undo', '>=1,<2')?.push({
      label: 'Panel closed',
      run: restore,
    });
    toast('Panel closed', take && { action: { label: 'Undo', run: take } });
  }

  function toggleFollow(id) {
    const node = nodeOf(id);
    if (isChat(node)) page.change({ op: 'mode', id, mode: isFollow(node) ? 'pinned' : 'follow' });
  }

  function fill(id, ref) {
    const node = nodeOf(id);
    if (node) page.change([setState(id, shows(node.state, ref)), ...focusOps(node)]);
  }

  function menuItems(id) {
    const ws = page.ws();
    const node = nodeOf(id);
    if (!node) return [];
    const write = page.canWrite();
    const desktop = write && !page.phone();
    const chat = isChat(node);
    const rows = [
      [desktop, 'split-h', 'Split right…'],
      [desktop, 'split-v', 'Split down…'],
      [write, 'retype', 'Change type…'],
      [desktop && tree.find(ws.root, id).path.length, 'equalize', 'Equalize'],
      [write && chat, 'follow', 'Follow the agent I click', { checked: isFollow(node) }],
      [write && chat && node.state.ref, 'clear', 'Clear agent'],
      [(chat && node.state.ref) || pageOf(node), 'open-page', 'Open in its page'],
      [write, 'close', 'Close', { danger: true }],
    ];
    return rows
      .filter(([applies]) => applies)
      .map(([, ident, label, more]) => ({ id: ident, label, ...more }));
  }

  const ACTS = {
    add: () => choose({}),
    'split-h': (id) => choose({ from: id, dir: 'h' }),
    'split-v': (id) => choose({ from: id, dir: 'v' }),
    close,
    retype,
    follow: toggleFollow,
    equalize(id) {
      const found = tree.find(page.ws().root, id);
      if (found?.parent) page.change({ op: 'equalize', path: found.path.slice(0, -1) });
    },
    clear: (id) => fill(id, null),
    choose: (id) => openAgentPicker({ sdk, onPick: (ref) => fill(id, ref) }),
    'open-page'(id) {
      const node = nodeOf(id);
      const route = isChat(node) ? sdk.nav.agent(node.state.ref) : pageOf(node)?.route;
      if (route) sdk.nav.go(route);
    },
  };

  /** A button or menu row of a pane, or of the page (`id` null). */
  function act(id, name) {
    if (!page.ws() || !Object.hasOwn(ACTS, name)) return;
    if (name !== 'open-page' && !page.canWrite()) return;
    ACTS[name](id);
  }

  function neighbourOf(dir) {
    const { width, height } = page.area.getBoundingClientRect();
    const ws = page.ws();
    return ws.focus && tree.neighbour(ws.root, ws.focus, dir, width || 1, height || 1);
  }

  /** The actions of the keys behind the prefix. */
  function key(action) {
    const ws = page.ws();
    if (!ws) return;
    const [verb, arg] = action.split(' ');
    const id = ws.focus;
    if (action === 'switcher') page.openSwitcher();
    else if (action === 'help') page.openHelp();
    else if (action === 'leave') sdk.nav.go('/app/agents');
    else if (verb === 'switch') page.switchTo(Number(arg));
    else if (action === 'edit mode') page.toggleEdit();
    else if (verb === 'focus') {
      const to = neighbourOf(arg);
      if (to) focusPane(to);
    } else if (!page.canWrite() || page.phone()) return;
    else if (action === 'equalize') page.change({ op: 'equalize', path: null });
    else if (!id) return;
    else if (verb === 'split') choose({ from: id, dir: arg === 'down' ? 'v' : 'h' });
    else if (action === 'close') close(id);
    else if (action === 'follow') toggleFollow(id);
    else if (verb === 'move') {
      const to = neighbourOf(arg);
      if (to) page.change({ op: 'move', id, to, zone: SIDE_OF[arg] }, { keys: true });
    }
  }

  /** What a panel in a pane is given. */
  const paneApi = (id) => ({
    sdk,
    id,
    setState(patch) {
      const node = nodeOf(id);
      if (node) page.change(setState(id, { ...node.state, ...patch }));
    },
    close: () => act(id, 'close'),
    open(ref, opts) {
      focusPane(id, { keys: false });
      openRef(ref, opts);
    },
    beside(ref) {
      focusPane(id, { keys: false });
      openRef(ref, { split: true });
    },
  });

  // -- drops

  const context = {
    rand: Math.random,
    multiple: (type) => item(type)?.multiple !== false,
    known: (type) => Boolean(item(type)),
    get groupPanel() {
      return item('graph') ? 'graph' : null;
    },
  };

  /** A payload of the drag controller as the plan knows it; null: not known while it hovers. */
  function dragged(kind, payload) {
    if (kind === 'agent') return { kind, ref: payload?.ref ?? null };
    if (kind === 'ws-pane') return payload && { kind, ref: payload.id };
    if (kind === 'group') {
      const known = payload && groupList(sdk.state.get()).find((g) => g.id === payload.id);
      return { kind, ref: payload?.id ?? null, name: payload?.name ?? known?.name };
    }
    return payload && { kind, ref: payload.type, state: payload.state };
  }

  /** What a tile or a rail button of this type drags; null when there is no such panel. */
  function typeDrag(type) {
    const choice = choiceOf(sdk, type, { root: null });
    if (!choice) return null;
    const title = choice.follow ? 'Agent view' : item(type).title;
    return { type: choice.type, state: choice.state, follow: choice.follow, title };
  }

  function plan(kind, payload, hit) {
    const what = dragged(kind, payload);
    if (!what || !page.ws() || !page.canWrite()) return null;
    return dropPlan(page.ws(), what, hit, context);
  }

  function drop(kind, payload, x, y) {
    const hit = page.view()?.hitAt(x, y);
    const found = hit && plan(kind, payload, hit);
    if (!found) return;
    if (found.act === 'full') return full();
    const ops = found.ops.map((op) => {
      if (op.op !== 'state' || kind !== 'agent') return op;
      return setState(op.id, shows(op.state, op.state.ref));
    });
    const made = ops[0]?.panel ?? ops[0]?.root;
    if (made && payload.follow) ops.push({ op: 'mode', id: made.id, mode: 'follow' });
    page.change(ops, { keys: false });
  }

  return { openRef, add, act, key, menuItems, focusPane, paneApi, plan, drop, typeDrag };
}
