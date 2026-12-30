// The drawn sizes of the graph, which the chosen look may change. The layout keeps the base's
// radii, so circles and saved places are the same in every look.

import { NODE_R, RHOMB, SUB_R } from './layout.js';

export const BASE_SIZES = Object.freeze({
  nodeR: NODE_R, // drawn radii, in world units
  subR: SUB_R,
  rhombR: RHOMB,
  namePx: 12, // a name's size on the screen
  nameMax: 20, // characters before "…"
  namesFrom: 0.5, // the camera's scale under which names hide
  initialsFrom: 1.2, // the scale from which the kind's letter shows
  fitMaxK: 1.8, // the highest scale of a fit
});

const RADIUS = [4, 40];
const SCALE = [0.1, 4];
const RANGES = {
  nodeR: RADIUS,
  subR: RADIUS,
  rhombR: RADIUS,
  namePx: [9, 18],
  nameMax: [4, 60],
  namesFrom: SCALE,
  initialsFrom: SCALE,
  fitMaxK: SCALE,
};

/** @param {any} graph a look's `graph`: numbers are clamped, everything else is passed over */
export function sizesOf(graph) {
  const out = { ...BASE_SIZES };
  for (const [name, [low, high]] of Object.entries(RANGES)) {
    const value = graph?.[name];
    if (Number.isFinite(value)) out[name] = Math.min(high, Math.max(low, value));
  }
  return out;
}

/** The sizes of the look that is shown. */
export function lookSizes(sdk) {
  const look = sdk.state.get().ui.look;
  try {
    const item = look && look !== 'base' ? sdk.points.get('core.themes', look) : null;
    return sizesOf(item?.graph);
  } catch (error) {
    console.warn(`the graph sizes of the look ${look} cannot be read`, error);
    return BASE_SIZES;
  }
}
