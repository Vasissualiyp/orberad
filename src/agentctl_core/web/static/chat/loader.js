// Runs what sync.js asks for and puts the pages into the store. Once destroyed it writes
// nothing, whatever is still on its way.

import { agentPath } from '../kernel/api.js';
import { hostDown } from '../kernel/cards.js';
import { applyTurns } from '../kernel/fleet.js';
import { createSync } from './sync.js';

const PAGE = 40;

/** The query of one request. */
const query = (request) => {
  if (request.kind === 'since') return { since: request.cursor };
  if (request.kind === 'before') return { before: request.cursor, limit: PAGE };
  if (request.kind === 'around') return { around: request.cursor, limit: PAGE };
  return { limit: PAGE };
};

/**
 * The conversation with a page laid over it. The page goes onto what was held when it was asked
 * for; turns that the stream brought since are newer than the answer and go on top, so that the
 * order stays.
 */
export function merge(now, start, page, request) {
  if (request.kind === 'before' && !page.reset) return applyTurns(now, page, 'older');
  if (request.kind === 'around') return applyTurns(undefined, { ...page, reset: true });
  const known = new Set(page.turns.map((turn) => turn.id));
  const whole =
    page.reset ||
    (request.kind === 'first' && (request.reset || !start?.turns.some((t) => known.has(t.id))));
  const next = applyTurns(start, { ...page, reset: whole });
  if (!now || now === start) return next;
  const before = new Set(start?.turns);
  const streamed = now.turns.filter((turn) => !before.has(turn) && (!whole || known.has(turn.id)));
  return streamed.length ? applyTurns(next, { turns: streamed, cursor: now.cursor }) : next;
}

/**
 * @param {{sdk: any, ref: string, around?: string, changed: () => void,
 *   settled: () => void, missing: () => void}} deps  `settled`: the first pages came, or failed
 */
export function createLoader({ sdk, ref, around, changed, settled, missing }) {
  const sync = createSync({ around });
  const transcripts = sdk.state.slice('transcripts');
  let alive = true;
  let failure = '';
  let opened = false;

  async function run(request) {
    const start = transcripts.get()[ref];
    let page = null;
    try {
      page = await sdk.api.get(agentPath(ref, '/transcript'), query(request));
    } catch (error) {
      if (!alive) return;
      // a turn that is gone, or a server that cannot start at one: the newest page instead
      if (request.kind === 'around') page = null;
      else if (error.status === 404) missing();
      else if (request.kind === 'before') {
        sdk.ui.toast(`Could not load earlier messages: ${error.message}`, { tone: 'error' });
      } else failure = `Could not load the conversation: ${error.message}.`;
    }
    if (!alive) return;
    sync.done(request, page);
    if (page) {
      failure = '';
      transcripts.update((all) => ({ ...all, [ref]: merge(all[ref], start, page, request) }));
    }
    // the stream's turns follow only once the pages reach the newest: a page that starts at an
    // old turn is caught up first
    if (!opened && sync.idle()) {
      opened = true;
      settled();
    }
    changed();
    pump();
  }

  function pump() {
    // nothing is asked of a machine that is offline: what is wanted waits for it to come back
    if (hostDown(sdk.state.get(), ref)) return;
    const request = alive ? sync.next() : null;
    if (request) run(request);
  }

  const act = (name, value) => {
    if (!alive) return;
    sync[name](value);
    pump();
  };

  return {
    failure: () => failure,
    open: () => act('open'),
    frame: (frame) => act('onFrame', frame),
    state: (card) => act('onState', card),
    reconnect: () => act('onReconnect'),
    visible: () => act('onVisible'),
    dropped: () => act('onDropped'),
    older: () => act('olderRequest'),
    destroy() {
      alive = false;
    },
  };
}
