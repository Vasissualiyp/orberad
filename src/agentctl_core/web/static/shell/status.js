// The status place of plugins (`core.shell_slots`): at the foot of the rail on a wide screen, in a
// thin bar above the ribbon on a phone, on every page. Loaded only when something is contributed.

import { loadCss } from '../kernel/css.js';
import { h } from '../kernel/dom.js';
import { mountSlot } from '../ui/slot.js';

const orderOf = (item) => (Number.isFinite(item.order) ? item.order : 100);

/**
 * @param {HTMLElement} app the frame @param {HTMLElement} outlet the pages @param {any} sdk
 * @returns {{destroy: () => void}}
 */
export function createStatus(app, outlet, sdk) {
  const items = /** @type {any[]} */ ([...sdk.points.items('core.shell_slots')])
    .filter((item) => item.place === 'status' && typeof item.mount === 'function')
    .sort((a, b) => orderOf(a) - orderOf(b));
  if (!items.length) return { destroy() {} };
  loadCss('css/status.css');
  app.classList.add('has-status');
  const host = h('div', { class: 'shell-status', role: 'group', 'aria-label': 'Status' });
  let slots = [];
  let phone = null;

  function end() {
    for (const slot of slots) slot.destroy();
    slots = [];
  }

  function show() {
    const now = Boolean(sdk.state.get().ui.phone);
    if (now !== phone) {
      // another size of screen is another place, so each item is mounted afresh for it
      end();
      phone = now;
      app.insertBefore(host, phone ? app.querySelector(':scope > .ribbon') : outlet);
      slots = items.map((item) => {
        const slot = mountSlot(item, { sdk, phone });
        host.append(slot.el);
        return slot;
      });
    }
    for (const slot of slots) slot.update(undefined);
  }

  const stops = [(s) => s.fleet, (s) => s.session, (s) => s.ui.phone, (s) => s.ui.route].map(
    (pick) => sdk.state.subscribe(pick, show),
  );
  show();
  return {
    destroy() {
      for (const stop of stops) stop();
      end();
      host.remove();
      app.classList.remove('has-status');
    },
  };
}
