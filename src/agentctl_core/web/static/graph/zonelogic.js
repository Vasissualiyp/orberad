// Where the strip of quick zones goes while something is dragged, pure. Rectangles are
// {left, top, width, height} (a DOMRect will do) in the coordinates of the pointer.

const EDGES = ['bottom', 'top', 'left', 'right']; // a tie goes to the earlier one

/**
 * The edge of `rect` nearest the pointer. `prev`, the edge in use, stays while it is within
 * `hysteresis` px of the nearest, so the strip does not flicker near the diagonals.
 * @param {{x: number, y: number}} pointer
 * @param {{left: number, top: number, width: number, height: number}} rect
 * @param {string|null} [prev] @returns {string}
 */
export function zoneEdge(pointer, rect, prev = null, hysteresis = 40) {
  const d = {
    bottom: rect.top + rect.height - pointer.y,
    top: pointer.y - rect.top,
    left: pointer.x - rect.left,
    right: rect.left + rect.width - pointer.x,
  };
  const best = EDGES.reduce((a, b) => (d[b] < d[a] ? b : a));
  return prev && d[prev] <= d[best] + hysteresis ? prev : best;
}

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const meets = (a, b, gap) =>
  a.left < b.left + b.width + gap &&
  b.left < a.left + a.width + gap &&
  a.top < b.top + b.height + gap &&
  b.top < a.top + a.height + gap;

/**
 * The places of `n` zones along `edge`: a row on top or bottom, a column at the sides, centred on
 * the pointer's place along the edge and slid past any of the `avoid` rectangles. A zone is `min`
 * wide and `height` high, less when the edge is too short (`min: Infinity`: equal shares of it).
 * @returns {{left: number, top: number, width: number, height: number}[]}
 */
export function zoneSlots(
  n,
  edge,
  rect,
  pointer,
  { min = 120, gap = 8, height = 64, margin = 12, avoid = [] } = {},
) {
  if (n < 1) return [];
  const row = edge === 'top' || edge === 'bottom';
  const length = row ? rect.width : rect.height;
  const share = (length - 2 * margin - (n - 1) * gap) / n;
  const width = row ? Math.min(min, share) : Math.min(min, 120, rect.width - 2 * margin);
  const tall = row ? height : Math.min(height, share);
  const step = (row ? width : tall) + gap;
  const total = n * step - gap;
  const start = row ? rect.left : rect.top;
  const lo = start + margin;
  const hi = Math.max(lo, start + length - margin - total);
  const want = clamp((row ? pointer.x : pointer.y) - total / 2, lo, hi);
  const across = {
    top: rect.top + margin,
    bottom: rect.top + rect.height - margin - tall,
    left: rect.left + margin,
    right: rect.left + rect.width - margin - width,
  }[edge];
  const strip = (at) =>
    row
      ? { left: at, top: across, width: total, height: tall }
      : { left: across, top: at, width, height: total };
  const clear = (at) => !avoid.some((o) => meets(strip(at), o, gap));
  const beside = avoid.flatMap((o) => {
    const [from, size] = row ? [o.left, o.width] : [o.top, o.height];
    return [from + size + gap, from - gap - total];
  });
  const at =
    [
      want,
      ...beside
        .map((v) => clamp(v, lo, hi))
        .sort((a, b) => Math.abs(a - want) - Math.abs(b - want)),
    ].find(clear) ?? want;
  return Array.from({ length: n }, (_, i) =>
    row
      ? { left: at + i * step, top: across, width, height: tall }
      : { left: across, top: at + i * step, width, height: tall },
  );
}
