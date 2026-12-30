// Tweens of numbers over time, pure: the caller says what time it is. A value is a number or a
// flat object of numbers; the key `r` (and a bare value set with `spring`) springs a little.

export const MOVE_MS = 250;

const easeOut = (t) => 1 - (1 - t) ** 3;
// Overshoots by at most 3.7 % of the change.
const spring = (t) => 1 + 2 * (t - 1) ** 3 + (t - 1) ** 2;

function mix(from, to, t, springy) {
  if (typeof to === 'number') return from + (to - from) * (springy ? spring(t) : easeOut(t));
  return Object.fromEntries(
    Object.entries(to).map(([key, end]) => [key, mix(from?.[key] ?? end, end, t, key === 'r')]),
  );
}

/**
 * @param {{reduced?: boolean|(() => boolean)}} [opts] reduced motion: every tween ends in its
 *   first step
 */
export function createTweens({ reduced = false } = {}) {
  const running = new Map(); // id -> {from, to, ms, start, springy}
  const values = new Map();
  const still = () => (typeof reduced === 'function' ? reduced() : reduced);
  return {
    /** Start from `from` (null: from where it is now) towards `to`. */
    set(id, from, to, ms = MOVE_MS, { springy = false } = {}) {
      const start = from ?? values.get(id) ?? to;
      running.set(id, { from: start, to, ms, start: null, springy });
      values.set(id, start);
    },
    /** @param {number} now @returns {string[]} the ids whose value changed */
    step(now) {
      const changed = [];
      for (const [id, tween] of running) {
        tween.start ??= now;
        const t = still() || tween.ms <= 0 ? 1 : Math.min(1, (now - tween.start) / tween.ms);
        values.set(id, t === 1 ? tween.to : mix(tween.from, tween.to, t, tween.springy));
        changed.push(id);
        if (t === 1) running.delete(id);
      }
      return changed;
    },
    active: () => running.size > 0,
    get: (id) => values.get(id),
    /** Forget a thing that is gone. */
    drop(id) {
      running.delete(id);
      values.delete(id);
    },
  };
}
