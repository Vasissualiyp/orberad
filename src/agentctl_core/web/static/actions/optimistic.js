// What the page shows before the server has said it: patches laid over cards. A patch never
// reorders the list; it goes when the fleet shows the same, when the answer is in, when the
// action failed, or after a time.

import { merged } from '../kernel/cards.js';
import { state as pageState } from '../sdk/index.js';

export { merged };

const TTL_MS = 10000;
let counter = 0;
const watched = new WeakSet(); // stores whose fleet frames are looked at

const same = (a, b) => {
  const plain = (v) => (v === undefined || v === null || v === false || v === '' ? null : v);
  return plain(a) === plain(b);
};

/** Whether the card already shows every patched field. */
export const confirmedBy = (card, patch) =>
  Object.entries(patch).every(([name, value]) => same(card[name], value));

/** Change the entry of `ref`; an entry left without fields goes. */
function change(store, ref, fn) {
  const slice = store.slice('pending');
  const all = slice.get();
  const next = fn(all[ref]);
  if (next === all[ref]) return;
  const rest = { ...all };
  if (next && Object.keys(next.patch).length) rest[ref] = next;
  else delete rest[ref];
  slice.set(rest);
}

/** The entry without the fields that `token` set last. */
function without(entry, token) {
  if (!entry) return entry;
  const gone = Object.keys(entry.patch).filter((name) => entry.owners[name] === token.seq);
  if (!gone.length) return entry;
  const patch = { ...entry.patch };
  for (const name of gone) delete patch[name];
  return { ...entry, patch };
}

function watch(store) {
  if (watched.has(store)) return;
  watched.add(store);
  store.subscribe(
    (s) => s.fleet.cards,
    (cards) => {
      for (const [ref, entry] of Object.entries(store.get().pending)) {
        if (cards[ref] && confirmedBy(cards[ref], entry.patch)) {
          change(store, ref, () => null);
        }
      }
    },
  );
}

/**
 * @param {any} sdk @param {string} ref @param {{[field: string]: any}} patch
 * @param {{label?: string, ttl?: number}} [opts]
 * @returns {{store: any, ref: string, seq: number}} the token of this patch
 */
export function apply(sdk, ref, patch, { label = '', ttl = TTL_MS } = {}) {
  counter += 1;
  const seq = counter;
  const at = Date.now();
  watch(sdk.state);
  change(sdk.state, ref, (entry) => ({
    patch: { ...entry?.patch, ...patch },
    owners: {
      ...entry?.owners,
      ...Object.fromEntries(Object.keys(patch).map((name) => [name, seq])),
    },
    seq,
    at,
    until: at + ttl,
    label,
  }));
  return { store: sdk.state, ref, seq };
}

/** The server accepted it and its card is in the fleet: the patch is no longer needed. */
export function confirm(token) {
  change(token.store, token.ref, (entry) => without(entry, token));
}

/** The action failed: show what the server last said. */
export const rollback = confirm;

/**
 * A value that was a stand-in has its real one now: rewrite it in every patch, which keeps its
 * owner, so that the one who made it can still take it back.
 * @param {any} sdk @param {string} field @param {any} from @param {any} to
 */
export function rewrite(sdk, field, from, to) {
  const slice = sdk.state.slice('pending');
  const entries = Object.entries(slice.get());
  if (!entries.some(([, entry]) => entry.patch[field] === from)) return;
  const next = entries.map(([ref, entry]) =>
    entry.patch[field] === from
      ? [ref, { ...entry, patch: { ...entry.patch, [field]: to } }]
      : [ref, entry],
  );
  slice.set(Object.fromEntries(next));
}

/** Drop patches whose time is up. @returns {string[]} the refs that lapsed */
export function sweep(now = Date.now(), sdk = { state: pageState }) {
  const lapsed = Object.entries(sdk.state.get().pending)
    .filter(([, entry]) => now >= entry.until)
    .map(([ref]) => ref);
  for (const ref of lapsed) change(sdk.state, ref, () => null);
  return lapsed;
}
