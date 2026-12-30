// The filter's words looked for inside the conversations too, a moment after the last change.

const DELAY_MS = 300;
const RETRY_MAX_S = 5;
const OFF = new Set([403, 404, 501]);

/** @typedef {{count: number, turn: string, snippet: string, words: Set<string>}} GrepHit
 *   what one agent's conversation holds; `turn` and `snippet` are of the newest hit */

/** Hits, newest first, by agent. @returns {Map<string, GrepHit>} */
export function byAgent(hits) {
  const found = new Map();
  for (const { ref, turn, snippet, words } of hits) {
    const held = found.get(ref);
    if (held) held.count += 1;
    else found.set(ref, { count: 1, turn, snippet, words: new Set() });
    for (const word of words ?? []) found.get(ref).words.add(word);
  }
  return found;
}

/**
 * @param {any} sdk
 * @param {{onResult: (result: {state: ''|'searching'|'done'|'off',
 *   hits: Map<string, GrepHit>, partial: boolean}) => void,
 *   timers?: {set: (fn: () => void, ms: number) => any, clear: (id: any) => void}}} opts
 * @returns {{query: (words: string[]) => void, destroy: () => void}}
 */
export function createGrep(sdk, { onResult, timers }) {
  const later = timers?.set ?? ((fn, ms) => setTimeout(fn, ms));
  const cancel = timers?.clear ?? ((id) => clearTimeout(id));
  let asked = '';
  let number = 0;
  let timer = null;
  let off = !sdk.state.get().session?.features?.search;

  const say = (state, hits = new Map(), partial = false) => onResult({ state, hits, partial });

  async function ask(words, mine, retried) {
    try {
      const answer = await sdk.api.get('/api/search', { q: words.join(' '), limit: 50 });
      if (mine !== number) return;
      say('done', byAgent(answer.hits), answer.partial);
    } catch (error) {
      if (mine !== number) return;
      if (error.status === 429 && !retried) {
        const wait = Math.min(error.retryAfter || 1, RETRY_MAX_S);
        timer = later(() => ask(words, mine, true), wait * 1000);
        return;
      }
      off = OFF.has(error.status);
      if (!off) console.warn('cannot search the conversations', error.message);
      say(off ? 'off' : '');
    }
  }

  return {
    query(words) {
      const key = words.join(' ');
      if (key === asked) return;
      asked = key;
      number += 1;
      cancel(timer);
      if (!key) return say('');
      if (off) return say('off');
      say('searching');
      const mine = number;
      timer = later(() => ask(words, mine, false), DELAY_MS);
    },
    destroy() {
      number += 1;
      cancel(timer);
    },
  };
}
