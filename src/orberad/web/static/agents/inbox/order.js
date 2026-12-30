// The DOM order of the inbox, and the pin that keeps the busy row where the person has it.

/**
 * The keys as they are to stand. Everything above the pinned key stays as it was (without what
 * has left); what is new goes below it.
 * @param {string[]} shown the keys as they stand @param {string[]} wanted the model's order
 * @param {string|null} pinned
 */
export function pinnedOrder(shown, wanted, pinned) {
  if (!pinned || !shown.includes(pinned)) return wanted;
  const still = new Set(wanted);
  const above = shown.slice(0, shown.indexOf(pinned)).filter((key) => still.has(key));
  const used = new Set([...above, pinned]);
  return [...above, pinned, ...wanted.filter((key) => !used.has(key))];
}

/**
 * Put the elements into `parent` in the order of `keys` without ever moving `still`: a moved
 * element loses the focus.
 * @param {Element} parent @param {Element[]} elements @param {Element|null} still
 */
export function arrange(parent, elements, still) {
  const at = still ? elements.indexOf(still) : -1;
  if (at < 0) {
    place(parent, elements, parent.firstChild);
    return;
  }
  for (const el of elements.slice(0, at)) parent.insertBefore(el, still);
  place(parent, elements.slice(at + 1), still.nextSibling);
}

/** A row that is on its way out stays where it is until it is gone. */
const leaving = (node) => /** @type {Element} */ (node)?.classList?.contains('leaving');

function place(parent, elements, from) {
  let next = from;
  for (const el of elements) {
    while (leaving(next)) next = next.nextSibling;
    if (el === next) next = next.nextSibling;
    else parent.insertBefore(el, next);
  }
}
