// One store for the whole page, in slices. A module writes only its own slice.

export function shallowEqual(a, b) {
  if (Object.is(a, b)) return true;
  if (typeof a !== 'object' || typeof b !== 'object' || a === null || b === null) return false;
  const keys = Object.keys(a);
  return (
    keys.length === Object.keys(b).length &&
    keys.every((key) => Object.hasOwn(b, key) && Object.is(a[key], b[key]))
  );
}

export function createStore(initial) {
  let state = { ...initial };
  const subscribers = new Set();

  function publish(next) {
    state = next;
    for (const entry of [...subscribers]) {
      if (!subscribers.has(entry)) continue;
      const value = entry.selector(state);
      if (shallowEqual(value, entry.value)) continue;
      const before = entry.value;
      entry.value = value;
      try {
        entry.fn(value, before);
      } catch (error) {
        console.error(error);
      }
    }
  }

  /** `name` is a key of the state, or "x.<plugin>" for a plugin's own. */
  function slice(name) {
    const plugin = name.startsWith('x.') ? name.slice(2) : null;
    const read = () => (plugin === null ? state[name] : state.x?.[plugin]);
    const write = (value) => {
      if (Object.is(value, read())) return;
      publish(
        plugin === null
          ? { ...state, [name]: value }
          : { ...state, x: { ...state.x, [plugin]: value } },
      );
    };
    return {
      get: read,
      set: write,
      /** @param {object|((value: any) => any)} patch */
      update(patch) {
        write(typeof patch === 'function' ? patch(read()) : { ...read(), ...patch });
      },
    };
  }

  return {
    get: () => state,
    select: (selector) => selector(state),
    /** @returns {() => void} */
    subscribe(selector, fn) {
      const entry = { selector, fn, value: selector(state) };
      subscribers.add(entry);
      return () => subscribers.delete(entry);
    },
    slice,
  };
}

export function emptyFleet() {
  return {
    rev: 0,
    epoch: '',
    all: false,
    loaded: false,
    cards: {},
    order: [],
    groups: [],
    hosts: [],
    projects: [],
    projects_rev: 0,
    layout: {},
    layout_rev: 0,
    hidden_count: 0,
    dismissed_count: 0,
  };
}

export const store = createStore({
  session: {},
  conn: { sse: 'connecting', epoch: '', lastId: '', retryAt: 0, watch: [], tab: '' },
  fleet: emptyFleet(),
  transcripts: {},
  ui: {
    route: '',
    selection: [],
    theme: 'system',
    look: 'base', // the design shown, set once at start
    phone: false,
    picked: [], // bulk selection (actions/pick.js)
    all: false, // subagents and pane leftovers included
    view: 'list', // 'list' | 'graph'
    pane: null, // scope of the pane with key focus
  },
  pending: {}, // ref -> optimistic overlay (actions/optimistic.js)
  pendingGroups: {}, // id -> group row on its way to the server (actions/groups.js)
  chat: { pending: {}, chips: {} }, // messages and files on their way
  x: {},
});
