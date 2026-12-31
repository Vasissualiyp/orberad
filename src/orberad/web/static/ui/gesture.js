// What a finger did, decided from coordinates and times alone.

/** Which way a drag goes, once it has gone far enough; it keeps that way until it ends. */
export function createAxisLock({ threshold = 10, ratio = 1.3 } = {}) {
  let from = { x: 0, y: 0 };
  let axis = /** @type {'x'|'y'|null} */ (null);
  return {
    start(x, y) {
      from = { x, y };
      axis = null;
    },
    /** @returns {'x'|'y'|null} */
    move(x, y) {
      if (axis) return axis;
      const dx = Math.abs(x - from.x);
      const dy = Math.abs(y - from.y);
      if (Math.max(dx, dy) < threshold) return null;
      axis = dx > dy && dx >= ratio * dy ? 'x' : 'y'; // a tie is a scroll
      return axis;
    },
  };
}

/** A card let go after `dx`: far right marks it done, a little left opens its tray. */
export function swipeOutcome(dx, width) {
  if (dx > width * 0.35) return 'done';
  return dx < -60 ? 'tray' : null;
}

/** A swipe in from the left edge means "back". */
export const edgeBack = ({ x0, dx, dy }) => x0 < 24 && dx > 80 && Math.abs(dy) < 60;

const LATE_MS = 50;

/**
 * A finger held still. `end` says whether it fired, so that the click after it can be dropped.
 * `at` is the `timeStamp` of the event: a busy page hears of the finger late, and the timer then
 * starts late. By the times of both events a hold that was long enough still fires at its end.
 * A `timeStamp` of 0 says nothing. A timer that comes late waits a moment more: the page was
 * busy, and the end of a short tap may be next in line.
 */
export function createLongPress({
  ms = 520,
  slop = 10,
  timers = { set: (fn, t) => setTimeout(fn, t), clear: (id) => clearTimeout(id) },
  now = () => performance.now(),
} = {}) {
  let from = null;
  let timer = null;
  let fired = false;
  let act = null;
  const cancel = () => {
    timers.clear(timer);
    from = null;
  };
  return {
    /** @param {number} x @param {number} y @param {() => void} fire @param {number} [at] */
    start(x, y, fire, at = NaN) {
      cancel();
      fired = false;
      from = { x, y, at };
      act = () => {
        fired = true;
        cancel();
        fire();
      };
      const due = now() + ms;
      const ring = () => {
        if (now() - due < LATE_MS) act();
        else timer = timers.set(act, LATE_MS);
      };
      timer = timers.set(ring, ms);
    },
    move(x, y) {
      if (from && Math.hypot(x - from.x, y - from.y) > slop) cancel();
    },
    /** @param {number} [at] left out when the touch was taken away, not lifted */
    end(at = NaN) {
      if (from && from.at > 0 && at - from.at >= ms) act();
      cancel();
      return fired;
    },
    cancel,
  };
}

/** Whether a pull of `dy` at the top of a list refreshes it: far enough, and not too often. */
export const pullOutcome = (dy, lastAt, now) => dy > 80 && now - lastAt >= 5000;
