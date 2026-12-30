// The public API of the browser code. Plugins import this and nothing else.

import { api } from '../kernel/api.js';
import { copyText, icon, text } from '../kernel/dom.js';
import { events } from '../kernel/events.js';
import { setHtml } from '../kernel/html.js';
import { points } from '../kernel/points.js';
import { agentRoute, pageRoute, router } from '../kernel/router.js';
import { services } from '../kernel/services.js';
import { store } from '../kernel/store.js';
import { wordOf } from '../kernel/words.js';
import { start } from './start.js';

export { api, events, points, services, setHtml };
export const version = '1.10.0';

export const state = {
  get: () => store.get(),
  select: (selector) => store.select(selector),
  subscribe: (selector, fn) => store.subscribe(selector, fn),
  slice: (name) => store.slice(name),
};

// Toasts and dialogs are drawn by the shell, which offers them as a service.
const shellUi = () => services.require('core.ui', '>=1,<2');

export const ui = {
  /**
   * @param {string} message
   * @param {{tone?: 'info'|'warn'|'error', timeout?: number,
   *   action?: {label: string, run: (event: Event) => void}}} [opts]
   */
  toast: (message, opts) => shellUi().toast(message, opts),
  /** @param {string} title @param {Node} body @param {{wide?: boolean, onClose?: () => void}} [opts] */
  sheet: (title, body, opts) => shellUi().sheet(title, body, opts),
  /** @param {Element|{x: number, y: number}} at @param {any[]} items @param {{title?: string}} [opts] */
  menu: (at, items, opts) => shellUi().menu(at, items, opts),
  /** @returns {Promise<boolean>} */
  confirm: (opts) => shellUi().confirm(opts),
  text,
  icon,
  copy: copyText,
};

/**
 * For a request that core refuses with `step_up`: ask the person to "Confirm it is you", then make
 * the call once more. The caller sees no proof, code or password, only the repeated call. One
 * dialog at a time: calls refused while it is open wait for the same proof. Since sdk 1.10.0.
 *
 * @template T
 * @param {() => Promise<T>} fn makes the request; called once, or twice after a proof
 * @returns {Promise<T>} rejects with the first error (`code` "step_up") when the person cancels, or
 *   on a surface without `core.ui`; any other error of `fn` passes through
 */
export async function stepUp(fn) {
  try {
    return await fn();
  } catch (error) {
    if (error?.code !== 'step_up' || !services.get('core.ui', '>=1,<2')) throw error;
    // loaded at the first refusal, so that no page loads the dialog before it needs it
    const { proveAndRepeat } = await import('../login/stepup.js');
    return proveAndRepeat(fn, error);
  }
}

let repaint = null; // the refs that the coming frame will tell of; true: all of them

export const badges = {
  /**
   * Draw the badges of `core.badges` again, on cards and machines: for a badge whose data is the
   * page's own and not the card's. At most one repaint in a frame.
   * @param {string[]} [refs] the agents whose badges changed; all when absent
   */
  refresh(refs) {
    const scheduled = repaint !== null;
    if (!Array.isArray(refs) || repaint === true) repaint = true;
    else repaint = [...new Set([...(repaint ?? []), ...refs])];
    if (scheduled) return;
    requestAnimationFrame(() => {
      const told = repaint === true ? {} : { refs: repaint };
      repaint = null;
      events.emit('badges.refresh', told);
    });
  },
};

// the page behind, while a phone shows a dock as a page of its own
const current = () => pageRoute(router().behind(), points.items('core.pages'));

export const nav = {
  go: (route, opts) => router().go(route, opts),
  back: (fallback) => router().back(fallback),
  /** @returns {{path: string, page: string, rest: string, turn: string,
   *   query: Record<string, string>}} as in `state.route` of a page's view */
  current,
  onChange: (fn) => router().onChange(() => fn(current())),
  agent: agentRoute,
};

export const words = {
  /** @param {string} id a card's `word` @returns {string} as the page says it, such as "Working" */
  state: (id) => wordOf(id).label,
};

export const dnd = {
  /**
   * Start the page's one drag: a ghost follows the pointer and the drop targets of
   * core.drop_targets take it. `event` is a pointerdown, or a dragstart (which is refused in
   * its favour). Without a shell there is nothing to drag with.
   * @param {string} kind an id of core.drag_kinds @param {any} payload @param {any} event
   * @param {{ghost?: () => Element}} [opts] what to show; default: a copy of the source
   */
  start(kind, payload, event, { ghost } = {}) {
    if (!points.get('core.drag_kinds', kind)) return;
    services.get('core.drag', '>=1,<2')?.start(event, {
      kind,
      payload,
      ghost,
      targets: points.items('core.drop_targets'),
      sdk: sdkFor('core'),
    });
  },
};

/**
 * Start a page of a surface other than the shell (web.pages.document): read its boot block, fill
 * the session, fleet and conn slices, call `before(sdk)` (where the page defines its points),
 * import the plugins and call their `register`, freeze the points, start the event stream. Once
 * per page. `ui.toast`, `ui.sheet` and `ui.confirm` throw unless the page provides `core.ui`.
 * @param {{sse?: boolean, plugins?: boolean, before?: (sdk: any) => any, onLost?: () => void}} [options]
 *   `onLost` runs once when the session is gone; by default the page goes to the sign-in
 * @returns {Promise<{session: object, fleet: object, failed: string[],
 *   sse: {retry(): void, stop(): void}}>}
 */
export const startPage = (options) => start(sdkFor, options);

/** What a plugin's register() receives: this API, defining points only under its own name. */
export function sdkFor(plugin) {
  return {
    version,
    api,
    events,
    services,
    state,
    ui,
    nav,
    dnd,
    badges,
    stepUp,
    points: {
      define: (name, opts) => points.define(name, opts, plugin),
      contribute: points.contribute,
      items: points.items,
      get: points.get,
    },
  };
}
