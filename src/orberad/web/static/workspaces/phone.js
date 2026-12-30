// A phone shows one panel of a workspace at a time, in reading order.
import { LIMITS, depth, panels, validate } from './tree.js';

export function phoneOrder(root) {
  return panels(root).map((p) => p.id);
}

export function phonePick(root, wanted, last) {
  const order = phoneOrder(root);
  return [wanted, last].find((id) => order.includes(id)) ?? order[0] ?? null;
}

/** The slots of the row, as [node, share]. */
function row(node, size = 1) {
  if (node.type !== 'split' || node.dir !== 'h') return [[node, size]];
  return [...row(node.a, size * node.ratio), ...row(node.b, size * (1 - node.ratio))];
}

/** The same row as a tree of little depth. */
function balanced(slots) {
  if (slots.length === 1) return slots[0][0];
  const total = (part) => part.reduce((sum, [, size]) => sum + size, 0);
  const [a, b] = [slots.slice(0, slots.length >> 1), slots.slice(slots.length >> 1)];
  const ratio = total(a) / total(slots);
  return { type: 'split', dir: 'h', ratio, a: balanced(a), b: balanced(b) };
}

export function phoneAdd(root, panel) {
  if (!root) return panel;
  const n = panels(root).length;
  // one panel after another would nest deeper than a workspace may be
  const before = depth(root) < LIMITS.depth ? root : balanced(row(root));
  const out = { type: 'split', dir: 'h', ratio: n / (n + 1), a: before, b: panel };
  return validate(out).length ? null : out;
}
