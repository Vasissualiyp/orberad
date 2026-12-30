// What a click or a drop does to a workspace: operations on the tree, and the plan of a drag.
import * as tree from './tree.js';

/** @typedef {{id:string, name:string, rev:number, root:any, focus:string|null,
 *             target:string|null}} Ws */

export const EDGE_LABEL = {
  left: 'Split left',
  right: 'Split right',
  top: 'Split up',
  bottom: 'Split down',
};
export const GUTTER_LABEL = {
  left: 'New column left',
  right: 'New column right',
  top: 'New row top',
  bottom: 'New row bottom',
};
export const FULL_LABEL = 'Workspace is full (12 panels)';
const NAME_MAX = 80;

export function isChat(node) {
  return node?.type === 'panel' && node.panel === 'chat';
}

export function isEmptyChat(node) {
  return isChat(node) && !node.state.ref;
}

export function isFollow(node) {
  return isChat(node) && node.state.mode === 'follow';
}

/** @param {Record<string, any>} state */
const pinned = ({ mode: _mode, ...state }) => state;

export function settleFollow(root, prefer = null) {
  const found = tree.panels(root).filter(isFollow);
  const keep = found.find((p) => p.id === prefer) ?? found[0];
  return found
    .filter((p) => p !== keep)
    .reduce((out, p) => tree.setState(out, p.id, pinned(p.state)), root);
}

const has = (ws, id) => tree.find(ws.root, id) !== null;
const node = (ws, id) => tree.find(ws.root, id)?.node ?? null;
const full = (ws) => tree.panels(ws.root).length >= tree.LIMITS.panels;

/** The workspace with a new root: follow settled, focus and target on panels that exist. */
function rooted(ws, root, prefer = null) {
  const out = { ...ws, root: settleFollow(root, prefer) };
  if (out.focus && !has(out, out.focus)) out.focus = null;
  if (out.target && !has(out, out.target)) out.target = null;
  return out;
}

const changed = (ws, root) => (root === null || root === ws.root ? null : rooted(ws, root));

const OPS = {
  split: (ws, op) =>
    has(ws, op.id) ? changed(ws, tree.split(ws.root, op.id, op.dir, op.side, op.panel)) : null,
  close(ws, op) {
    if (!has(ws, op.id)) return null;
    const root = tree.close(ws.root, op.id);
    const out = rooted(ws, root);
    if (ws.focus === op.id) {
      const next = tree.neighbour(ws.root, op.id, 'left');
      out.focus = next ?? tree.panels(out.root)[0]?.id ?? null;
    }
    return out;
  },
  move: (ws, op) =>
    op.id === op.to ? null : changed(ws, tree.move(ws.root, op.id, op.to, op.zone)),
  root: (ws, op) => (full(ws) ? null : changed(ws, tree.rootSplit(ws.root, op.side, op.panel))),
  moveroot: (ws, op) =>
    tree.panels(ws.root).length < 2 ? null : changed(ws, tree.moveRoot(ws.root, op.id, op.side)),
  replace(ws, op) {
    const out = has(ws, op.id) ? changed(ws, tree.replace(ws.root, op.id, op.panel)) : null;
    if (!out) return null;
    if (ws.focus === op.id) out.focus = op.panel.id;
    if (ws.target === op.id && isChat(op.panel)) out.target = op.panel.id;
    return out;
  },
  ratio: (ws, op) => changed(ws, tree.setRatio(ws.root, op.path, op.ratio)),
  divider: (ws, op) => changed(ws, tree.moveDivider(ws.root, op.path, op.delta)),
  equalize: (ws, op) => {
    if (op.path === null && ws.root?.type !== 'split') return null;
    const root = tree.equalize(ws.root, op.path);
    return root ? rooted(ws, root) : null;
  },
  state(ws, op) {
    const found = node(ws, op.id);
    if (!found || tree.sameValue(found.state, op.state)) return null;
    return rooted(ws, tree.setState(ws.root, op.id, op.state), op.id);
  },
  mode(ws, op) {
    const found = node(ws, op.id);
    if (!isChat(found) || !['follow', 'pinned'].includes(op.mode)) return null;
    const state = op.mode === 'follow' ? { ...found.state, mode: 'follow' } : pinned(found.state);
    return rooted(ws, tree.setState(ws.root, op.id, state), op.id);
  },
  focus: (ws, op) => (has(ws, op.id) ? { ...ws, focus: op.id } : null),
  target: (ws, op) => (isChat(node(ws, op.id)) ? { ...ws, target: op.id } : null),
  rename(ws, op) {
    const name = String(op.name ?? '')
      .replace(/\s+/g, ' ')
      .trim();
    return name && name.length <= NAME_MAX ? { ...ws, name } : null;
  },
  load: (ws, op) => rooted(ws, tree.fromWire(op.root)),
};

/** @returns {Ws|null} null when the operation does not apply */
export function applyOp(ws, op) {
  return Object.hasOwn(OPS, op.op) ? OPS[op.op](ws, op) : null;
}

export function openAgent(ws, ref, { split = false, rand }) {
  const done = (next, focus, action) => ({ ws: { ...next, focus }, focus, action });
  const nothing = { ws, focus: null, action: 'none' };
  const chats = tree.panels(ws.root).filter(isChat);
  if (split) {
    if (full(ws)) return nothing;
    const panel = tree.makePanel('chat', { ref }, rand);
    const at = ws.focus && has(ws, ws.focus) ? ws.focus : null;
    const root = at
      ? tree.split(ws.root, at, 'h', 'after', panel)
      : tree.rootSplit(ws.root, 'right', panel, 0.5);
    return root ? done(rooted(ws, root), panel.id, 'split') : nothing;
  }
  const shown = chats.find((p) => p.state.ref === ref);
  if (shown) return done(ws, shown.id, 'focus');
  const follow = chats.find(isFollow);
  const target = chats.find((p) => p.id === ws.target && isEmptyChat(p));
  const into = follow ?? target;
  if (!into) return nothing;
  const next = rooted(ws, tree.setState(ws.root, into.id, { ...into.state, ref }), follow?.id);
  return done(next, into.id, follow ? 'repin' : 'fill');
}

export function groupFilter(name) {
  return 'group:' + (/[\s"|]/.test(name) ? '"' + name.replaceAll('"', '') + '"' : name);
}

/** The panel a dragged item would become; null when it cannot become one. */
function newPanel(item, ctx) {
  if (item.kind === 'ws-type') {
    return ctx.known(item.ref) ? tree.makePanel(item.ref, item.state, ctx.rand) : null;
  }
  if (item.kind === 'agent') return tree.makePanel('chat', { ref: item.ref }, ctx.rand);
  if (item.kind !== 'group' || !ctx.groupPanel) return null;
  const state = item.name == null ? {} : { filter: groupFilter(item.name) };
  return tree.makePanel(ctx.groupPanel, state, ctx.rand);
}

const focusOn = (id) => ({ op: 'focus', id });

/** The operations that put `panel` beside the pane or along the gutter that was hit. */
function insert(hit, panel) {
  const first = hit.gutter
    ? { op: 'root', side: hit.zone, panel }
    : {
        op: 'split',
        id: hit.to,
        dir: hit.zone === 'left' || hit.zone === 'right' ? 'h' : 'v',
        side: hit.zone === 'left' || hit.zone === 'top' ? 'before' : 'after',
        panel,
      };
  const ops = [first, focusOn(panel.id)];
  if (isChat(panel)) ops.push({ op: 'target', id: panel.id });
  return ops;
}

const label = (hit) => (hit.gutter ? GUTTER_LABEL : EDGE_LABEL)[hit.zone];
const FULL = { act: 'full', label: FULL_LABEL, ops: [] };

/** The plan for a new panel at an edge or gutter. */
function create(ws, hit, panel) {
  if (!panel) return null;
  if (full(ws)) return FULL;
  return { act: hit.gutter ? 'root' : 'split', label: label(hit), ops: insert(hit, panel) };
}

const DROPS = {
  'ws-pane'(ws, item, hit) {
    if (!hit.gutter && hit.to === item.ref) return null;
    const id = item.ref;
    if (!hit.gutter && hit.zone === 'center') {
      const ops = [{ op: 'move', id, to: hit.to, zone: 'center' }];
      return { act: 'swap', label: 'Swap', hl: hit.to, ops };
    }
    const first = hit.gutter
      ? { op: 'moveroot', id, side: hit.zone }
      : { op: 'move', id, to: hit.to, zone: hit.zone };
    return { act: first.op, label: label(hit), ops: [first, focusOn(id)] };
  },
  'ws-type'(ws, item, hit, ctx) {
    if (!hit.gutter && hit.zone === 'center') return null;
    const open = tree.panels(ws.root).some((p) => p.panel === item.ref);
    if (open && !ctx.multiple(item.ref)) return null;
    return create(ws, hit, newPanel(item, ctx));
  },
  agent(ws, item, hit, ctx) {
    if (hit.gutter || hit.zone !== 'center') return create(ws, hit, newPanel(item, ctx));
    const pane = node(ws, hit.to);
    if (!isChat(pane)) return null;
    const empty = isEmptyChat(pane);
    const ops = [focusOn(hit.to), { op: 'target', id: hit.to }];
    // the agent it shows already: the chat comes forward
    if (item.ref !== null && pane.state.ref === item.ref) {
      return { act: 'focus', label: 'Show here', hl: hit.to, ops };
    }
    // while an outside drag hovers, the agent is not known yet: either it replaces or it is there
    const known = item.ref !== null;
    if (known) ops.unshift({ op: 'state', id: hit.to, state: { ...pane.state, ref: item.ref } });
    const label = empty ? 'Open here' : known ? 'Replace agent' : 'Show here';
    return { act: empty ? 'fill' : 'repin', label, hl: hit.to, ops };
  },
  group(ws, item, hit, ctx) {
    if (!ctx.groupPanel) return null;
    const centre = !hit.gutter && hit.zone === 'center';
    const panel = centre
      ? node(ws, hit.to)
      : tree.panels(ws.root).find((p) => p.panel === ctx.groupPanel);
    if (centre && panel?.panel !== ctx.groupPanel) return null;
    if (!panel) return create(ws, hit, newPanel(item, ctx));
    const ops = [focusOn(panel.id)];
    if (item.name != null) {
      const state = { ...panel.state, filter: groupFilter(item.name) };
      ops.unshift({ op: 'state', id: panel.id, state });
    }
    return { act: 'group', label: 'Show group', hl: panel.id, ops };
  },
};

/** @returns {{act:string, label:string, zone:string, to:string|null, gutter:boolean,
 *             hl:string|null, ops:any[]}|null} */
export function dropPlan(ws, item, hit, ctx) {
  if (!Object.hasOwn(DROPS, item.kind)) return null;
  let found;
  if (hit.empty) {
    const panel = item.kind === 'ws-pane' ? null : newPanel(item, ctx);
    // the new panel is the only one: it gets the focus, and a chat becomes the target
    const ops = panel && [{ op: 'load', root: panel }, focusOn(panel.id)];
    if (panel && isChat(panel)) ops.push({ op: 'target', id: panel.id });
    found = panel && { act: 'place', label: 'Open here', ops };
  } else {
    found = DROPS[item.kind](ws, item, hit, ctx);
  }
  if (!found) return null;
  if (found.ops.reduce((now, op) => now && applyOp(now, op), ws) === null) return null;
  return { hl: null, ...found, zone: hit.zone, to: hit.to, gutter: !!hit.gutter };
}
