// Where a drag points: the five zones of a panel, the four gutters around the content, and the
// shape that shows what a drop would do. Rectangles are {x, y, w, h}.

export const CENTER = 0.6;

export function gutterSize(w, h) {
  return Math.min(96, Math.max(56, Math.round(0.08 * Math.min(w, h))));
}

const inside = (r, x, y) => x >= r.x && x <= r.x + r.w && y >= r.y && y <= r.y + r.h;

/** Clockwise from the top left. */
const corners = ({ x, y, w, h }) => [
  [x, y],
  [x + w, y],
  [x + w, y + h],
  [x, y + h],
];

/** The centre rectangle, else the quadrant that the diagonals cut. */
export function zoneAt(rect, x, y, centre = CENTER) {
  if (!inside(rect, x, y)) return null;
  const dx = (x - rect.x - rect.w / 2) / (rect.w / 2);
  const dy = (y - rect.y - rect.h / 2) / (rect.h / 2);
  if (Math.abs(dx) <= centre && Math.abs(dy) <= centre) return 'center';
  if (Math.abs(dx) > Math.abs(dy)) return dx < 0 ? 'left' : 'right';
  return dy < 0 ? 'top' : 'bottom';
}

/** The four trapezoids between an outer and an inner rectangle, mitred at the corners. */
function frame(outer, inner) {
  const [a, b, c, d] = corners(outer);
  const [e, f, g, h] = corners(inner);
  return { left: [a, e, h, d], right: [f, b, c, g], top: [a, b, f, e], bottom: [h, g, c, d] };
}

export function gutterAt(area, content, x, y) {
  if (!inside(area, x, y) || inside(content, x, y)) return null;
  const across = Math.max(content.x - x, x - content.x - content.w, 0);
  const down = Math.max(content.y - y, y - content.y - content.h, 0);
  if (across >= down) return x < content.x ? 'left' : 'right';
  return y < content.y ? 'top' : 'bottom';
}

export function gutterPolys(area, content) {
  return frame(area, content);
}

/** The part of `r` along `side`, `share` of its width or height. */
function strip(r, side, share) {
  const w = side === 'left' || side === 'right' ? r.w * share : r.w;
  const h = side === 'top' || side === 'bottom' ? r.h * share : r.h;
  return {
    x: side === 'right' ? r.x + r.w - w : r.x,
    y: side === 'bottom' ? r.y + r.h - h : r.y,
    w,
    h,
  };
}

/** @returns {{points: number[][], box: {x:number, y:number, w:number, h:number}}|null} */
export function previewShape(plan, hit, geo) {
  if (!plan) return null;
  let box;
  if (plan.hl) box = geo.rectOf(plan.hl);
  else if (hit.empty) box = geo.content;
  else if (hit.gutter) box = strip(geo.content, hit.zone, 1 / 3);
  else {
    const pane = geo.rectOf(hit.to);
    box = pane && (hit.zone === 'center' ? pane : strip(pane, hit.zone, 1 / 2));
  }
  return box ? { points: corners(box), box } : null;
}
