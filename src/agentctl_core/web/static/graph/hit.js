// What lies under a point, pure, in world coordinates. Circles, nodes and rhombi come as a Map by
// id or as a list with `id`, each with `x` and `y`.

import { NODE_R, RHOMB } from './layout.js';

/** @returns {[string, any][]} */
const entries = (things) =>
  things instanceof Map ? [...things] : [...things].map((thing) => [thing.id, thing]);

/** The id with the lowest score; a tie goes to the later one, which is drawn on top. */
function lowest(things, score) {
  let best = null;
  let low = Infinity;
  for (const [id, thing] of entries(things)) {
    const s = score(thing);
    if (s !== null && s <= low) {
      low = s;
      best = id;
    }
  }
  return best;
}

const far = (p, c) => Math.hypot(p.x - c.x, p.y - c.y);

/** The circle that holds the point, the one it is deepest in. */
export function hitGroup(p, circles, { exclude = null } = {}) {
  const found = entries(circles).filter(([id]) => id !== exclude);
  return lowest(new Map(found), (c) => (far(p, c) <= c.r ? far(p, c) / c.r : null));
}

/** The circle whose outline is within `band` of the point. */
export function hitRing(p, circles, band = 12) {
  return lowest(circles, (c) => {
    const off = Math.abs(far(p, c) - c.r);
    return off <= band ? off : null;
  });
}

/** The node the point is on or `slop` beside; `rad` (or `r`) is its radius. */
export function hitNode(p, nodes, slop = 6) {
  return lowest(nodes, (n) => {
    const rad = n.rad ?? n.r ?? NODE_R;
    const d = far(p, n);
    return d <= rad + slop ? d / rad : null;
  });
}

/** The rhombus (a square on its tip, `rad` its half-diagonal) the point is in. */
export function hitRhombus(p, projects) {
  return lowest(projects, (r) => {
    const d = (Math.abs(p.x - r.x) + Math.abs(p.y - r.y)) / (r.rad ?? RHOMB);
    return d <= 1 ? d : null;
  });
}
