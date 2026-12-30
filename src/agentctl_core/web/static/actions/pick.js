// The agents picked for a bulk action. One selection for the whole page.

/** @returns {Set<string>} */
export const picked = (state) => new Set(state.ui.picked);

export function setPicked(sdk, refs) {
  sdk.state.slice('ui').update({ picked: [...new Set(refs)] });
}

export function togglePick(sdk, ref) {
  const held = picked(sdk.state.get());
  if (!held.delete(ref)) held.add(ref);
  setPicked(sdk, held);
}

/** Add everything between two rows of the shown order. */
export function pickRange(sdk, order, fromRef, toRef) {
  const a = order.indexOf(fromRef);
  const b = order.indexOf(toRef);
  if (b < 0) return;
  const range = order.slice(Math.min(a < 0 ? b : a, b), Math.max(a, b) + 1);
  setPicked(sdk, [...sdk.state.get().ui.picked, ...range]);
}

export const clearPicked = (sdk) => setPicked(sdk, []);
