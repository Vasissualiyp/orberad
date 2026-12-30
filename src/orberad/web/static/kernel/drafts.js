// Unsent text per agent, kept in this browser. What is typed is held at once and written a
// moment later.

const KEY = 'orberad.drafts';
const DAY = 24 * 60 * 60 * 1000;
const MAX_AGE = 14 * DAY;
const MAX_DRAFTS = 60;
const MAX_CHARS = 20000;

/**
 * @param {{storage?: Pick<Storage, 'getItem'|'setItem'>|null, delay?: number,
 *   now?: () => number, onChange?: (ref: string, has: boolean) => void,
 *   timers?: {set: (fn: () => void, ms: number) => any, clear: (id: any) => void}}} [opts]
 */
export function createDrafts({
  storage = globalThis.localStorage,
  delay = 400,
  now = Date.now,
  onChange,
  timers = { set: (fn, ms) => setTimeout(fn, ms), clear: (id) => clearTimeout(id) },
} = {}) {
  let held = read();
  const dirty = new Set();
  let timer = null;

  /** @returns {Map<string, {t: string, at: number}>} what is stored and still worth keeping */
  function read() {
    let found = {};
    try {
      found = JSON.parse(storage?.getItem(KEY) || '{}') || {};
    } catch {
      // unreadable drafts are forgotten
    }
    const kept = Object.entries(found).filter(
      ([, d]) => typeof d?.t === 'string' && d.t && now() - d.at < MAX_AGE,
    );
    return new Map(kept);
  }

  function newest(map) {
    return [...map].sort((a, b) => b[1].at - a[1].at).slice(0, MAX_DRAFTS);
  }

  function flush() {
    timers.clear(timer);
    timer = null;
    if (!dirty.size) return;
    // only what changed here: another tab may have written drafts of other agents
    const stored = read();
    for (const ref of dirty) {
      if (held.has(ref)) stored.set(ref, held.get(ref));
      else stored.delete(ref);
    }
    held = new Map(newest(stored));
    try {
      storage?.setItem(KEY, JSON.stringify(Object.fromEntries(held)));
      dirty.clear();
    } catch {
      // a full storage keeps them in memory
    }
  }

  function set(ref, text) {
    const had = held.has(ref);
    const kept = String(text ?? '').slice(0, MAX_CHARS);
    if (!kept.trim()) {
      if (!had) return;
      held.delete(ref);
    } else if (held.get(ref)?.t === kept) return;
    else held.set(ref, { t: kept, at: now() });
    dirty.add(ref);
    timer ??= timers.set(flush, delay);
    if (had !== held.has(ref)) onChange?.(ref, held.has(ref));
  }

  return {
    get: (ref) => held.get(ref)?.t ?? '',
    has: (ref) => held.has(ref),
    set,
    clear: (ref) => set(ref, ''),
    flush,
    ids: () => newest(held).map(([ref]) => ref),
    /** Read the storage again; what is not yet written stays. */
    reload() {
      const stored = read();
      for (const ref of dirty) {
        if (held.has(ref)) stored.set(ref, held.get(ref));
        else stored.delete(ref);
      }
      held = stored;
    },
  };
}

let shared = null;

/** The page's drafts, made on first use; a change of "has a draft" emits `draft.changed`. */
export function drafts(sdk) {
  shared ??= createDrafts({
    onChange: (ref, has) => sdk.events.emit('draft.changed', { ref, has }),
  });
  return shared;
}
