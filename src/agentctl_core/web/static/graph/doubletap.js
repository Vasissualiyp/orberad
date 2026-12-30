// The touch rule for moving a circle or a rhombus: a single touch only pans; the thing can be
// moved after a double tap (a second touch soon and close to the first tap, on the same target).
// Pure; times are event timestamps in ms. `down` says what a touch does, `up` records taps.

/**
 * @param {{gap?: number, dist?: number, armMs?: number,
 *   onChange?: (now: string|null, before: string|null) => void}} [opts]
 */
export function createDoubleTap({ gap = 350, dist = 24, armMs = 2500, onChange = () => {} } = {}) {
  let last = null; // the tap before: {key, x, y, t}
  let armed = null; // {key, t}: the next touch on that target moves it
  const arm = (next) => {
    const before = armed?.key ?? null;
    armed = next;
    if (before !== (next?.key ?? null)) onChange(next?.key ?? null, before);
  };
  const lapse = (t) => {
    if (armed && t - armed.t > armMs) arm(null);
  };
  return {
    /**
     * A touch went down on `key` (null: on nothing). `drag`: it moves the target; `fresh`: it
     * was armed by this very touch.
     */
    down(key, x, y, t) {
      lapse(t);
      if (key != null && armed?.key === key) {
        armed.t = t;
        return { drag: true, fresh: false };
      }
      arm(null); // a touch elsewhere disarms
      const second =
        key != null &&
        last?.key === key &&
        t - last.t <= gap &&
        Math.hypot(x - last.x, y - last.y) <= dist;
      if (!second) return { drag: false, fresh: false };
      last = null;
      arm({ key, t });
      return { drag: true, fresh: true };
    },
    /**
     * The touch ended. `moved`: it dragged, so it was no tap. `keep`: what was armed and not
     * moved stays armed (circles yes, rhombi no).
     */
    up(key, x, y, t, moved, keep = true) {
      if (moved) {
        last = null;
        arm(null);
      } else if (armed && armed.key === key) {
        last = null;
        if (keep) armed.t = t;
        else arm(null);
      } else {
        last = key == null ? null : { key, x, y, t };
      }
    },
    /** Time passed without a touch. */
    tick: lapse,
    release() {
      last = null;
      arm(null);
    },
    armed: () => armed?.key ?? null,
  };
}
