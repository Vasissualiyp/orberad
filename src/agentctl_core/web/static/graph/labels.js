// Where the names go, pure. Names keep one size on the screen whatever the zoom, so all of this
// is worked out in screen pixels: a circle's name above it, else below, else nowhere until the
// pointer is on it; a node's name under it unless that would lie on a node or another name.

const CIRCLE_PX = 13;
const CHAR = 0.58; // the width of a letter in its height
const GAP = 6;
export const NAME_PX = 12;
const LINE = 15; // the height of a line of names
const BELOW = 3; // between a node and its name
export const NAME_MAX = 20;

const overlaps = (a, b) => a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;

/** Whether a box meets the disc of a circle (screen coordinates). */
function meets(box, c) {
  const x = Math.min(Math.max(c.x, box.x0), box.x1);
  const y = Math.min(Math.max(c.y, box.y0), box.y1);
  return Math.hypot(c.x - x, c.y - y) < c.r - 1;
}

export const short = (text, max = NAME_MAX) =>
  text.length > max ? `${text.slice(0, max - 1).trimEnd()}…` : text;

/**
 * The names under nodes and projects that would lie on a node or on a name placed before them;
 * they show only on hover or selection. Given in the order of their right to a name; `lines` is
 * how many lines a name takes (a master: its own and its project's).
 * @param {{id: string, x: number, y: number, rad: number, text: string, lines?: number}[]} nodes
 * @param {number} k the camera's scale
 * @param {{namePx?: number, nameMax?: number, groups?: object[]}} [sizes] of the names, in the chosen
 *   look; `groups`: the boxes of the circles' names, which no other name may lie on
 * @returns {Set<string>}
 */
export function tuckNames(nodes, k, { namePx = NAME_PX, nameMax = NAME_MAX, groups = [] } = {}) {
  const line = (LINE * namePx) / NAME_PX;
  const discs = nodes.map((n) => ({ id: n.id, x: n.x * k, y: n.y * k, r: n.rad * k }));
  const taken = [...groups];
  const tucked = new Set();
  for (const node of nodes) {
    const half = (short(node.text, nameMax).length * namePx * CHAR) / 2;
    const y0 = (node.y + node.rad) * k + BELOW;
    const x = node.x * k;
    const box = { x0: x - half, x1: x + half, y0, y1: y0 + line * (node.lines ?? 1) };
    const clash =
      taken.some((other) => overlaps(box, other)) ||
      discs.some((disc) => disc.id !== node.id && meets(box, disc));
    if (clash) tucked.add(node.id);
    else taken.push(box);
  }
  return tucked;
}

/**
 * @param {{id: string, x: number, y: number, r: number, text: string}[]} circles in the world
 * @param {number} k the camera's scale
 * @returns {Map<string, {x: number, y: number, size: number, tucked: boolean, box: object|null}>}
 *   in the world, but `box`, the room a shown name takes, is in screen pixels
 */
export function placeLabels(circles, k) {
  const px = CIRCLE_PX;
  const discs = circles.map((c) => ({ id: c.id, x: c.x * k, y: c.y * k, r: c.r * k }));
  const taken = [];
  const out = new Map();
  for (const circle of circles) {
    const half = (circle.text.length * px * CHAR) / 2;
    const free = (cy) => {
      const x = circle.x * k;
      const box = { x0: x - half, x1: x + half, y0: cy - px / 2, y1: cy + px / 2 };
      const clear =
        !taken.some((other) => overlaps(box, other)) &&
        !discs.some((disc) => disc.id !== circle.id && meets(box, disc));
      return clear ? box : null;
    };
    const above = (circle.y - circle.r) * k - GAP - px / 2;
    const below = (circle.y + circle.r) * k + GAP + px / 2;
    const box = free(above) ?? free(below);
    if (box) taken.push(box);
    const cy = box ? (box.y0 + box.y1) / 2 : above;
    out.set(circle.id, { x: circle.x, y: cy / k, size: px / k, tucked: !box, box });
  }
  return out;
}
