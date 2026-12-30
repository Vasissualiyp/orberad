// The keys of a list that is chosen from while the focus stays in a text field.

/**
 * @param {number} count @param {number} active -1 when no row is active @param {1|-1} dir
 * @param {{wrap?: boolean, none?: boolean}} [opts] `none`: "no row" is one of the stops
 * @returns {number} the row that is active next, or -1
 */
export function moveActive(count, active, dir, { wrap = true, none = false } = {}) {
  if (count <= 0) return -1;
  const first = none ? -1 : 0;
  if (active < 0 && !none) return dir > 0 ? 0 : count - 1;
  const next = active + dir;
  if (next >= first && next < count) return next;
  if (!wrap) return active;
  return dir > 0 ? first : count - 1;
}

/**
 * What a key means while the list is `open`; null: it is not the list's.
 * @param {{key: string, shiftKey?: boolean, isComposing?: boolean}} e
 * @param {{open: boolean, active: number, count: number}} list
 * @returns {'up'|'down'|'accept'|'acceptFirst'|'close'|null}
 */
export function listKey(e, { open, active, count }) {
  if (!open || e.isComposing) return null;
  if (e.key === 'Escape') return 'close';
  if (!count) return null;
  if (e.key === 'ArrowUp') return 'up';
  if (e.key === 'ArrowDown') return 'down';
  if (e.key === 'Enter' && !e.shiftKey) return active >= 0 ? 'accept' : null;
  if (e.key === 'Tab' && !e.shiftKey) return active >= 0 ? 'accept' : 'acceptFirst';
  return null;
}
