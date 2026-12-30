// What to ask the server for, so that a conversation stays whole: one request at a time, what is
// wanted meanwhile is asked once afterwards, and a hole behind a stream frame is noticed. No
// effects here; loader.js runs the requests.

/**
 * @typedef {{kind: 'first'|'since'|'before'|'around', cursor?: string, reset?: boolean}} Request
 *   `reset`: the answer replaces what is held, because that has a hole; `around`: the page
 *   around the turn named by `cursor`
 */

/**
 * @param {{around?: string}} [opts] `around`: a turn to open at, however old. A server that
 *   cannot start there gets the newest page and older ones until the turn is held.
 */
export function createSync({ around = '' } = {}) {
  let start = around; // the turn of the first request, until it was tried
  let ids = new Set();
  let cursor = '';
  let first = '';
  let truncated = false;
  let loaded = false;
  let busy = false;
  let wanted = { first: false, reset: false, since: false, before: false };

  const overlaps = (turns) => turns.some((turn) => ids.has(turn.id));
  const add = (turns) => turns.forEach((turn) => ids.add(turn.id));

  /** Take a page or frame for what is held from now on. */
  function replace(page) {
    ids = new Set();
    add(page.turns);
    cursor = page.cursor ?? '';
    first = page.first ?? '';
    truncated = Boolean(page.truncated_before);
  }

  function refresh() {
    if (loaded) wanted.since = true;
    else wanted.first = true;
  }

  return {
    open() {
      wanted.first = true;
    },
    /** A `turns` frame of this agent, already applied to the store. */
    onFrame(frame) {
      if (!loaded) return; // the first page says where the conversation stands
      if (frame.reset) return replace(frame);
      if (frame.from !== undefined && frame.from !== cursor) {
        wanted.since = true;
        return;
      }
      // the opening frame of a newly watched agent is its newest turns: none of them held
      // means that there are turns in between
      if (frame.first !== undefined && ids.size && !overlaps(frame.turns)) {
        wanted.first = wanted.reset = true;
        return;
      }
      add(frame.turns);
      cursor = frame.cursor ?? cursor;
    },
    onState: refresh,
    onReconnect: refresh,
    onVisible: refresh,
    /** The store dropped the conversation. */
    onDropped() {
      loaded = false;
      ids = new Set();
      wanted = { first: true, reset: false, since: false, before: false };
    },
    olderRequest() {
      if (loaded && truncated && first) wanted.before = true;
    },
    /** Nothing under way and nothing wanted. */
    idle: () => !busy && !Object.values(wanted).some(Boolean),
    /** @returns {Request|null} null while one is under way, or nothing is wanted */
    next() {
      if (busy) return null;
      let request = null;
      if (wanted.first && start) {
        request = { kind: 'around', cursor: start };
        start = '';
        wanted.first = wanted.reset = wanted.since = false;
      } else if (wanted.first) {
        request = { kind: 'first', reset: wanted.reset };
        wanted.first = wanted.reset = wanted.since = false;
      } else if (wanted.since) {
        wanted.since = false;
        request = cursor ? { kind: 'since', cursor } : { kind: 'first', reset: false };
      } else if (wanted.before) {
        wanted.before = false;
        if (truncated && first) request = { kind: 'before', cursor: first };
      }
      busy = Boolean(request);
      return /** @type {Request|null} */ (request);
    },
    /** @param {Request} request @param {any} page the answer, or null when it failed */
    done(request, page) {
      busy = false;
      if (!page) {
        if (request.kind === 'around') wanted.first = true;
        return;
      }
      if (request.kind === 'around') {
        replace(page);
        // the page ends at the turn's neighbours: what follows is asked for from there
        wanted.since = Boolean(page.more);
      } else if (request.kind === 'before' && !page.reset) {
        add(page.turns);
        first = page.turns.length ? (page.first ?? '') : '';
        truncated = Boolean(page.truncated_before);
      } else if (request.kind === 'since' && !page.reset) {
        add(page.turns);
        cursor = page.cursor ?? cursor;
        if (page.more) wanted.since = true;
      } else if (
        request.kind === 'first' &&
        !request.reset &&
        !page.reset &&
        overlaps(page.turns)
      ) {
        add(page.turns); // older pages held by someone stay, and so does where history goes on
        cursor = page.cursor ?? cursor;
      } else replace(page);
      loaded = true;
      if (around && !ids.has(around) && truncated && first) wanted.before = true;
      else around = '';
    },
  };
}
