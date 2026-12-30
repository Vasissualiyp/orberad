// One holder at a time can take the keys before the commands do: a mode that reads every key until
// it ends. shell/keys.js offers them; whoever grabs says which pane the mode belongs to.

/** @typedef {{el: HTMLElement, fn: (event: KeyboardEvent|null) => boolean|void}} Grab */

/** @type {Grab|null} */
let held = null;

function tell(grab, event) {
  try {
    return grab.fn(event);
  } catch (error) {
    console.warn('a key grab failed', error);
    return false;
  }
}

/** The pane of the grab that is held, or null. */
export const grabbedBy = () => held?.el ?? null;

/** End the grab without its holder asking: it gets `fn(null)` once. */
export function endGrab() {
  const grab = held;
  held = null;
  if (grab) tell(grab, null);
}

/**
 * @param {HTMLElement} el the pane whose key focus the grab needs
 * @param {Grab['fn']} fn gets each key event; true takes it
 * @returns {(how?: {tell?: boolean}) => void} ends this grab, if it is still the one held
 */
export function grabKeys(el, fn) {
  endGrab();
  const grab = { el, fn };
  held = grab;
  return (how) => {
    if (held !== grab) return;
    if (how?.tell) endGrab();
    else held = null;
  };
}

/** @returns {boolean} whether the holder takes this event */
export function offerKey(event) {
  return held ? tell(held, event) === true : false;
}
