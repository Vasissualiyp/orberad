// The tree of a workspace: splits with panels at their leaves. Every function returns a new tree
// and shares what did not change. In the browser the empty workspace is null, on the wire {}.
//
// A run is a maximal set of nested splits of one direction: the binary tree's way of writing a row
// or column of several slots. h(a, h(b, c)) is one run of three.

export const LIMITS = { workspaces: 30, panels: 12, bytes: 65536, depth: 8 };
export const MIN = 0.08;
const STATE_BYTES = 16384;
const PANEL_ID = /^p-[a-z0-9]{6,12}$/;
const TYPE = /^[a-z][a-z0-9_.-]{0,63}$/;
const ALPHABET = 'abcdefghijklmnopqrstuvwxyz0123456789';
const EPSILON = 1e-9;

/** @typedef {{type:'panel', id:string, panel:string, state:Record<string, any>, x?:any}} PanelNode
 *  @typedef {{type:'split', dir:'h'|'v', ratio:number, a:any, b:any, x?:any}} SplitNode
 *  @typedef {any} Node a PanelNode or a SplitNode
 *  @typedef {('a'|'b')[]} Path */

export function fromWire(root) {
  return root && root.type ? root : null;
}

export function toWire(root) {
  return root ?? {};
}

export function newId(rand) {
  let id = 'p-';
  for (let i = 0; i < 8; i += 1) id += ALPHABET[Math.min(35, Math.floor(rand() * 36))];
  return id;
}

/** @returns {PanelNode} */
export function makePanel(type, state, rand) {
  return { type: 'panel', id: newId(rand), panel: type, state: structuredClone(state ?? {}) };
}

/** @returns {PanelNode[]} in reading order */
export function panels(root) {
  if (!root) return [];
  if (root.type === 'panel') return [root];
  return [...panels(root.a), ...panels(root.b)];
}

/** @returns {{node: PanelNode, path: Path, parent: SplitNode|null}|null} */
export function find(root, id, path = [], parent = null) {
  if (!root) return null;
  if (root.type === 'panel') return root.id === id ? { node: root, path, parent } : null;
  return find(root.a, id, [...path, 'a'], root) ?? find(root.b, id, [...path, 'b'], root);
}

export function nodeAt(root, path) {
  let node = root;
  for (const side of path) node = node?.type === 'split' ? node[side] : null;
  return node ?? null;
}

export function depth(root) {
  if (!root || root.type !== 'split') return 0;
  return 1 + Math.max(depth(root.a), depth(root.b));
}

function utf8(value) {
  return new TextEncoder().encode(JSON.stringify(value)).length;
}

/** @returns {string[]} the server's reasons, without the checks that panel types make */
export function validate(root) {
  const found = new Set();
  const ids = new Set();
  const visit = (node, level) => {
    if (!node || (node.type !== 'split' && node.type !== 'panel')) return found.add('not a node');
    if (level > LIMITS.depth) return found.add('too deep');
    if (node.type === 'split') {
      if (!['h', 'v'].includes(node.dir) || !Number.isFinite(node.ratio) || !node.a || !node.b) {
        return found.add('bad split');
      }
      visit(node.a, level + 1);
      return visit(node.b, level + 1);
    }
    const state = node.state;
    const object = state !== null && typeof state === 'object' && !Array.isArray(state);
    if (!PANEL_ID.test(node.id) || !TYPE.test(node.panel) || !object) found.add('bad panel');
    if (ids.has(node.id)) found.add('duplicate panel id');
    ids.add(node.id);
    if (ids.size > LIMITS.panels) found.add('too many panels');
    if (object && utf8(state) > STATE_BYTES) found.add('state too large');
    return null;
  };
  if (root) visit(root, 0);
  return [...found];
}

const checked = (root) => (validate(root).length ? null : root);

/** The tree with the node at `path` replaced by `fn(node)`. */
function update(root, path, fn) {
  if (!path.length) return fn(root);
  const [side, ...rest] = path;
  return { ...root, [side]: update(root[side], rest, fn) };
}

const split2 = (dir, ratio, a, b) => ({ type: 'split', dir, ratio, a, b });

export function split(root, id, dir, side, panel) {
  const at = find(root, id);
  if (!at) return null;
  const pair = side === 'before' ? [panel, at.node] : [at.node, panel];
  return checked(update(root, at.path, () => split2(dir, 0.5, pair[0], pair[1])));
}

/** The slots under `node` in the run of `dir`, with their share of `size`. */
function slotsOf(node, dir, size, path) {
  if (node.type !== 'split' || node.dir !== dir) return [{ path, size, node }];
  return [
    ...slotsOf(node.a, dir, size * node.ratio, [...path, 'a']),
    ...slotsOf(node.b, dir, size * (1 - node.ratio), [...path, 'b']),
  ];
}

/** The path of the top split of the run that the split at `path` belongs to, or null. */
function topOf(root, path) {
  const at = nodeAt(root, path);
  if (at?.type !== 'split') return null;
  let length = path.length;
  while (length > 0 && nodeAt(root, path.slice(0, length - 1)).dir === at.dir) length -= 1;
  return path.slice(0, length);
}

export function runOf(root, path) {
  const top = topOf(root, path);
  if (!top) return null;
  const node = nodeAt(root, top);
  const slots = slotsOf(node, node.dir, 1, top).map(({ path: p, size }) => ({ path: p, size }));
  return { top, dir: node.dir, slots };
}

/**
 * The run under `node` with each slot given by `slot(slot number) -> [node or null, size]`,
 * the ratios recomputed from the sizes. A removed slot (null) leaves its sibling in its place.
 */
function rebuild(node, dir, slot) {
  let number = 0;
  const visit = (part) => {
    if (part.type !== 'split' || part.dir !== dir) return slot(number++, part);
    const [a, sizeA] = visit(part.a);
    const [b, sizeB] = visit(part.b);
    if (!a) return [b, sizeB];
    if (!b) return [a, sizeA];
    return [{ ...part, ratio: sizeA / (sizeA + sizeB), a, b }, sizeA + sizeB];
  };
  return visit(node)[0];
}

export function close(root, id) {
  const at = find(root, id);
  if (!at) return root;
  if (!at.parent) return null;
  const top = /** @type {Path} */ (topOf(root, at.path.slice(0, -1)));
  const node = nodeAt(root, top);
  const sizes = slotsOf(node, node.dir, 1, []).map((s) => s.size);
  return update(root, top, () =>
    rebuild(node, node.dir, (i, part) =>
      part.type === 'panel' && part.id === id ? [null, 0] : [part, sizes[i]],
    ),
  );
}

export function swap(root, a, b) {
  const one = find(root, a);
  const two = find(root, b);
  if (!one || !two || a === b) return root;
  return update(
    update(root, one.path, () => two.node),
    two.path,
    () => one.node,
  );
}

const SIDES = {
  left: ['h', 'before'],
  right: ['h', 'after'],
  top: ['v', 'before'],
  bottom: ['v', 'after'],
};

export function move(root, id, to, zone) {
  if (id === to) return root;
  const from = find(root, id);
  if (!from || !find(root, to)) return null;
  if (zone === 'center') return swap(root, id, to);
  if (!SIDES[zone]) return null;
  const [dir, side] = SIDES[zone];
  return split(close(root, id), to, /** @type {'h'|'v'} */ (dir), side, from.node);
}

export function rootSplit(root, side, panel, share = 1 / 3) {
  if (!SIDES[side]) return null;
  if (!root) return checked(panel);
  const [dir, where] = SIDES[side];
  const before = where === 'before';
  const [a, b] = before ? [panel, root] : [root, panel];
  return checked(split2(dir, before ? share : 1 - share, a, b));
}

export function moveRoot(root, id, side) {
  const at = find(root, id);
  if (!at || !SIDES[side]) return null;
  if (!at.parent) return root;
  return rootSplit(close(root, id), side, at.node);
}

export function replace(root, id, panel) {
  const at = find(root, id);
  return at ? checked(update(root, at.path, () => panel)) : null;
}

export function setState(root, id, state) {
  const at = find(root, id);
  return at ? update(root, at.path, (node) => ({ ...node, state })) : null;
}

const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

export function setRatio(root, path, ratio) {
  if (nodeAt(root, path)?.type !== 'split') return null;
  return update(root, path, (node) => ({ ...node, ratio: clamp(ratio, MIN, 1 - MIN) }));
}

/** `delta` is a share of the whole run; returns `root` itself when nothing moves. */
export function moveDivider(root, path, delta) {
  const run = runOf(root, path);
  if (!run) return null;
  const inside = (slot, side) => [...path, side].every((part, i) => slot.path[i] === part);
  const left = run.slots.findLastIndex((slot) => inside(slot, 'a'));
  const sizes = run.slots.map((slot) => slot.size);
  const low = Math.min(0, MIN - sizes[left]);
  const high = Math.max(0, sizes[left + 1] - MIN);
  const moved = clamp(delta, low, high);
  if (!Number.isFinite(moved) || Math.abs(moved) < EPSILON) return root;
  sizes[left] += moved;
  sizes[left + 1] -= moved;
  const node = nodeAt(root, run.top);
  return update(root, run.top, () => rebuild(node, run.dir, (i, part) => [part, sizes[i]]));
}

/** All slots of the run under `node` the same size; `inner` does so for what the slots hold. */
function even(node, inner) {
  if (node.type !== 'split') return node;
  return rebuild(node, node.dir, (_i, part) => [inner ? even(part, true) : part, 1]);
}

export function equalize(root, path) {
  if (path === null) return root ? even(root, true) : null;
  const top = topOf(root, path);
  return top ? update(root, top, (node) => even(node, false)) : null;
}

/** @returns {Map<string, {x:number, y:number, w:number, h:number}>} */
export function rects(root, w, h) {
  const out = new Map();
  const visit = (node, x, y, width, height) => {
    if (node.type === 'panel') return void out.set(node.id, { x, y, w: width, h: height });
    if (node.dir === 'h') {
      const first = width * node.ratio;
      visit(node.a, x, y, first, height);
      return visit(node.b, x + first, y, width - first, height);
    }
    const first = height * node.ratio;
    visit(node.a, x, y, width, first);
    return visit(node.b, x, y + first, width, height - first);
  };
  if (root) visit(root, 0, 0, w, h);
  return out;
}

export function neighbour(root, id, dir, w = 1000, h = 1000) {
  const all = rects(root, w, h);
  const from = all.get(id);
  if (!from) return null;
  const across = dir === 'left' || dir === 'right';
  const [pos, len, other, span] = across ? ['x', 'w', 'y', 'h'] : ['y', 'h', 'x', 'w'];
  const back = dir === 'left' || dir === 'up';
  const centre = (r) => [r.x + r.w / 2, r.y + r.h / 2];
  const [cx, cy] = centre(from);
  let best = null;
  for (const [key, to] of all) {
    const edge = back ? to[pos] + to[len] - from[pos] : from[pos] + from[len] - to[pos];
    const overlap =
      Math.min(from[other] + from[span], to[other] + to[span]) - Math.max(from[other], to[other]);
    if (key === id || Math.abs(edge) > 1e-6 || overlap <= 1e-6) continue;
    const [x, y] = centre(to);
    const far = Math.hypot(x - cx, y - cy);
    const more = best ? overlap - best.overlap : 1;
    if (more > 1e-6 || (more > -1e-6 && far < best.far - 1e-6)) best = { key, overlap, far };
  }
  return best?.key ?? null;
}

export function sameShape(a, b) {
  if (!a || !b) return !a && !b;
  if (a.type !== b.type) return false;
  if (a.type === 'panel') return a.id === b.id && a.panel === b.panel;
  return a.dir === b.dir && sameShape(a.a, b.a) && sameShape(a.b, b.b);
}

export function sameValue(a, b) {
  if (a === b) return true;
  if (!a || !b || typeof a !== 'object' || typeof b !== 'object') return false;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  const keys = Object.keys(a);
  if (keys.length !== Object.keys(b).length) return false;
  return keys.every((key) => Object.hasOwn(b, key) && sameValue(a[key], b[key]));
}

export function bytes(name, root) {
  return utf8({ name, root: toWire(root) });
}
