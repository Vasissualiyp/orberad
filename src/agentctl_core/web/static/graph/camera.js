// The graph's one camera, pure. A view is {x, y, k}: screen = world * k + (x, y).

/** @typedef {{x: number, y: number, k: number}} View */
/** @typedef {{x: number, y: number}} Point */

/** @param {View} view @param {number} sx @param {number} sy @returns {Point} */
export const screenToWorld = (view, sx, sy) => ({
  x: (sx - view.x) / view.k,
  y: (sy - view.y) / view.k,
});

/** @param {View} view @param {number} wx @param {number} wy @returns {Point} */
export const worldToScreen = (view, wx, wy) => ({
  x: wx * view.k + view.x,
  y: wy * view.k + view.y,
});

/**
 * The view scaled by `factor` with the screen point (sx, sy) kept in place. A view already beyond
 * a limit (a fit of a huge fleet) is not pulled back by it, only kept from going further.
 * @param {View} view @param {number} factor @param {number} sx @param {number} sy
 * @returns {View}
 */
export function zoomAt(view, factor, sx, sy, { min = 0.15, max = 4 } = {}) {
  const k = Math.min(Math.max(max, view.k), Math.max(Math.min(min, view.k), view.k * factor));
  const scale = k / view.k;
  return { x: sx - (sx - view.x) * scale, y: sy - (sy - view.y) * scale, k };
}

/**
 * Two fingers moved from a0, b0 to a1, b1 (screen points): zoom by the change of their distance
 * and keep what was between them between them.
 * @param {View} view @param {Point} a0 @param {Point} b0 @param {Point} a1 @param {Point} b1
 * @returns {View}
 */
export function pinch(view, a0, b0, a1, b1) {
  const before = Math.hypot(b0.x - a0.x, b0.y - a0.y);
  const after = Math.hypot(b1.x - a1.x, b1.y - a1.y);
  const factor = before > 0 && after > 0 ? after / before : 1;
  const from = { x: (a0.x + b0.x) / 2, y: (a0.y + b0.y) / 2 };
  const zoomed = zoomAt(view, factor, from.x, from.y);
  return {
    x: zoomed.x + (a1.x + b1.x) / 2 - from.x,
    y: zoomed.y + (a1.y + b1.y) / 2 - from.y,
    k: zoomed.k,
  };
}
