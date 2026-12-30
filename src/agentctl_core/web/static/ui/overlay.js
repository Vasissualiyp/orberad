// What lies over the page: sheets, menus and popovers. While one is open the body says so (keys
// of the page are inert then), and on a phone the Back button closes the newest one.

/** @type {{id: string, close: (popped?: boolean) => void, history: boolean}[]} */
const stack = [];
let counter = 0;
let goingBack = 0; // our own history.back() calls that have not arrived yet
let listening = false;

export const isPhone = () => Boolean(globalThis.matchMedia?.('(max-width: 719px)').matches);

function mark() {
  if (stack.length) document.body.dataset.overlay = 'open';
  else delete document.body.dataset.overlay;
}

/** Put the entry of an overlay on top of the history, reusing one that is left over. */
function enter(id) {
  const depth = history.state?.depth ?? 0;
  if (history.state?.overlay) history.replaceState({ depth, overlay: id }, '');
  else history.pushState({ depth: depth + 1, overlay: id }, '');
}

function popped() {
  const top = [...stack].reverse().find((entry) => entry.history);
  if (goingBack) {
    goingBack -= 1;
    // one opened while our step back was under way lost its entry: give it a new one
    if (top && history.state?.overlay !== top.id) enter(top.id);
  } else if (top && history.state?.overlay !== top.id) top.close(true);
}

/**
 * @param {(popped?: boolean) => void} close closes the overlay; it must call the returned release
 * @param {{back?: boolean}} [opts] `back`: the Back button closes it (sheets and menus on phones)
 * @returns {(popped?: boolean) => void} to call once, when the overlay has closed
 */
export function holdOverlay(close, { back = false } = {}) {
  counter += 1;
  const entry = { id: `o${counter}`, close, history: back && isPhone() };
  stack.push(entry);
  mark();
  if (entry.history) {
    if (!listening) window.addEventListener('popstate', popped);
    listening = true;
    enter(entry.id);
  }
  return (wasPopped = false) => {
    const at = stack.indexOf(entry);
    if (at < 0) return;
    stack.splice(at, 1);
    mark();
    if (!entry.history || wasPopped) return;
    // after the caller's own work: it may open another overlay or go to another page, and
    // either takes the entry over
    queueMicrotask(() => {
      if (history.state?.overlay !== entry.id) return;
      goingBack += 1;
      history.back();
    });
  };
}

/** Where an overlay goes: inside the open dialog of its anchor, which alone takes input. */
export const hostFor = (anchor) => anchor?.closest?.('dialog[open]') ?? document.body;

/** Gives the focus back to what had it, when that is still there. */
export function focusKeeper() {
  const before = /** @type {HTMLElement|null} */ (document.activeElement);
  return () => {
    if (before?.isConnected) before.focus({ preventScroll: true });
  };
}

/**
 * What an overlay needs, loaded after the click that asked for it. An Escape pressed meanwhile
 * means the person no longer wants it: null then, and nothing opens.
 * @template T @param {Promise<T>} loading @returns {Promise<T|null>}
 */
export async function unlessDismissed(loading) {
  let dismissed = false;
  const keys = (/** @type {KeyboardEvent} */ event) => {
    if (event.key === 'Escape') dismissed = true;
  };
  document.addEventListener('keydown', keys, true);
  try {
    const value = await loading;
    return dismissed ? null : value;
  } finally {
    document.removeEventListener('keydown', keys, true);
  }
}

/**
 * `unlessDismissed`, then the export `name` of the loaded module called with `args`.
 * @param {Promise<any>} loading @param {string} name @param {...any} args
 */
export async function callLater(loading, name, ...args) {
  const module = await unlessDismissed(loading);
  return module?.[name](...args);
}
