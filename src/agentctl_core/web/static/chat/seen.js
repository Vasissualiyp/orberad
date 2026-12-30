// A finished agent counts as looked at once its chat has been on screen for a moment. A refusal
// for being too fast, or a lost connection, is tried again while the chat is still shown.

const DWELL_MS = 1000;
const PAUSE_S = [2, 5, 10, 30];

/**
 * @param {{card: () => any, shown: () => boolean,
 *   post: (ref: string) => Promise<{ok: boolean, error?: any}>,
 *   timers?: {set: (fn: () => void, ms: number) => any, clear: (id: any) => void}}} deps
 *   `card` is null for a viewer and for a chat that must never mark
 */
export function createSeen({
  card,
  shown,
  post,
  timers = { set: (fn, ms) => setTimeout(fn, ms), clear: (id) => clearTimeout(id) },
}) {
  let timer = null;
  let busy = '';
  let refused = '';
  let failures = 0;
  let alive = true;

  const wanted = () => {
    const current = card();
    if (!current?.unseen || current.sub || current.main === false || !shown()) return null;
    return current;
  };
  const stateOf = (current) => `${current.ref} ${current.state_since}`;

  function wait(ms) {
    timer = timers.set(() => {
      timer = null;
      send();
    }, ms);
  }

  async function send() {
    const current = alive ? wanted() : null;
    if (!current || stateOf(current) === refused) return;
    busy = current.ref;
    const outcome = await post(current.ref);
    // another agent may be shown by now: its wait is its own
    if (!alive || busy !== current.ref) return;
    busy = '';
    if (outcome.ok) {
      failures = 0;
      return check();
    }
    const { status, retryAfter } = outcome.error ?? {};
    if (status && status !== 429 && status !== 408 && status < 500) {
      refused = stateOf(current);
      return;
    }
    const seconds = retryAfter || PAUSE_S[Math.min(failures, PAUSE_S.length - 1)];
    failures += 1;
    if (timer !== null) timers.clear(timer);
    wait(seconds * 1000);
  }

  /** Look again; does nothing while a wait or a request is under way. */
  function check() {
    const current = alive && timer === null && !busy ? wanted() : null;
    if (current && stateOf(current) !== refused) wait(DWELL_MS);
  }

  function stop() {
    if (timer !== null) timers.clear(timer);
    timer = null;
    busy = '';
    failures = 0;
  }

  return {
    check,
    /** Another agent: forget the wait for the last one. */
    reset: stop,
    destroy() {
      alive = false;
      stop();
    },
  };
}
