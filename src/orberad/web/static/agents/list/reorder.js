// The fewest moves that turn one order of rows into another, and how far to scroll back.

/** The keys that may stay where they are: a longest run that is already in the new order. */
function staying(oldKeys, newKeys) {
  const was = new Map(oldKeys.map((key, at) => [key, at]));
  const tails = []; // tails[n]: the best last element of a run of n + 1
  const back = new Map();
  for (const key of newKeys) {
    if (!was.has(key)) continue;
    let low = 0;
    let high = tails.length;
    while (low < high) {
      const mid = (low + high) >> 1;
      if (was.get(tails[mid]) < was.get(key)) low = mid + 1;
      else high = mid;
    }
    back.set(key, low ? tails[low - 1] : null);
    tails[low] = key;
  }
  const kept = new Set();
  for (let key = tails.at(-1) ?? null; key !== null; key = back.get(key)) kept.add(key);
  return kept;
}

/**
 * Removals first, then the moves and insertions in the order given: each one goes before a key
 * that is already in its place (null: at the end).
 * @param {string[]} oldKeys @param {string[]} newKeys
 * @returns {{remove: string[], moves: {key: string, before: string|null}[]}}
 */
export function reorderPlan(oldKeys, newKeys) {
  const wanted = new Set(newKeys);
  const kept = staying(oldKeys, newKeys);
  const moves = [];
  for (let at = newKeys.length - 1; at >= 0; at -= 1) {
    if (!kept.has(newKeys[at])) moves.push({ key: newKeys[at], before: newKeys[at + 1] ?? null });
  }
  return { remove: oldKeys.filter((key) => !wanted.has(key)), moves };
}

/** How far the anchor moved down; less than half a pixel is nothing. */
export function anchorDelta(before, after) {
  const delta = after - before;
  return Math.abs(delta) < 0.5 ? 0 : delta;
}
