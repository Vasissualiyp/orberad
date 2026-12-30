// Routes of the single page: /app/<page>[/rest][?name=value&turn=<turn id>].

export const HOME = '/app/agents';

const decoded = (text) => {
  try {
    return decodeURIComponent(text);
  } catch {
    return '';
  }
};

/**
 * @returns {{path: string, page: string, rest: string, turn: string,
 *   query: Record<string, string>}} `turn`: where to open; `query`: every other parameter, the
 *   last value of a name counts
 */
export function parse(path) {
  const found = /^\/app\/([^/?#]+)(?:\/([^?#]*))?/.exec(path);
  if (!found) return { path: HOME, page: 'agents', rest: '', turn: '', query: {} };
  const rest = decoded((found[2] || '').replace(/\/+$/, ''));
  const params = new URLSearchParams(/^[^?#]*\?([^#]*)/.exec(path)?.[1] ?? '');
  const turn = params.get('turn') ?? '';
  params.delete('turn');
  return { path: found[0], page: found[1], rest, turn, query: Object.fromEntries(params) };
}

/**
 * The route as a page's view and `nav.current()` see it: `rest` is what comes after the route of
 * the page it belongs to (the longest of `pages` that fits).
 */
export function pageRoute(route, pages) {
  const fits = (base) =>
    typeof base === 'string' && (route.path === base || route.path.startsWith(`${base}/`));
  const [base] = pages
    .map((page) => page.route)
    .filter(fits)
    .sort((a, b) => b.length - a.length);
  if (!base) return route;
  return { ...route, rest: decoded(route.path.slice(base.length).replace(/^\/+|\/+$/g, '')) };
}

export function agentRoute(ref) {
  return `${HOME}/${ref.split('/').map(encodeURIComponent).join('/')}`;
}

/** A dock of a phone is a page of its own, laid over the page it was opened on. */
const DOCK = '/app/dock/';

/** Whether a phone shows a dock now, so that the page `nav.current()` names is not on screen. */
export const dockCovers = () => String(globalThis.location?.pathname).startsWith(DOCK);

export function createRouter({ history, location, target }) {
  const listeners = new Set();
  const here = () => location.pathname + (location.search ?? '');
  let current = parse(here());
  const below = () => (here().startsWith(DOCK) ? (history.state?.behind ?? HOME) : here());
  let under = below(); // the address of the page behind a dock

  function changed() {
    current = parse(here());
    if (!here().startsWith(DOCK)) under = here();
    for (const fn of [...listeners]) fn(current);
  }

  return {
    current: () => current,
    /** The current route, and on a dock's page the one that it lies over. */
    behind: () => (here().startsWith(DOCK) ? parse(under) : current),
    behindPath: () => under,
    go(route, { replace = false } = {}) {
      if (route === here()) return;
      // the depth tells "back" whether the previous entry is ours
      // an open or just closed sheet has an entry of its own, which the new page takes over
      const over = history.state?.overlay;
      const depth = (history.state?.depth ?? 0) + (replace || over ? 0 : 1);
      const entry = route.startsWith(DOCK) ? { depth, behind: under } : { depth };
      history[replace || over ? 'replaceState' : 'pushState'](entry, '', route);
      changed();
    },
    /** Where the browser's back button would lead, else `fallback`. */
    back(fallback = HOME) {
      if (history.state?.depth > 0) history.back();
      else this.go(fallback, { replace: true });
    },
    onChange(fn) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    start() {
      target.addEventListener('popstate', changed);
      current = parse(here());
      under = below();
    },
  };
}

let shared = null;

/** The page's router, made on first use so that importing this module touches nothing. */
export function router() {
  shared ??= createRouter({ history, location, target: window });
  return shared;
}
