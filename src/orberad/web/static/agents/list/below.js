// What plugins put at the foot of the list on a wide screen (`core.rail_sections`).

import { h } from '../../kernel/dom.js';

/**
 * @param {HTMLElement} el the list @param {any} sdk
 * @returns {{destroy: () => void}}
 */
export function createBelow(el, sdk) {
  if (!sdk.points.items('core.rail_sections').length) return { destroy() {} };
  const host = h('div', { class: 'list-sections' });
  el.append(host);
  let view = null;
  let gone = false;
  let titled = null;
  const phone = () => sdk.state.get().ui.phone;

  function show() {
    if (gone || !titled) return;
    if (phone()) {
      view?.destroy();
      view = null;
    } else if (view) view.update();
    else {
      const items = titled.titledItems(sdk, 'core.rail_sections');
      view = titled.mountTitled(host, items, { sdk, phone: false });
    }
  }

  const stops = [(s) => s.fleet, (s) => s.session, (s) => s.ui.phone].map((pick) =>
    sdk.state.subscribe(pick, show),
  );
  import('../../ui/titled.js')
    .then((module) => {
      titled = module;
      show();
    })
    .catch((error) => console.warn('the sections of the list failed', error));
  return {
    destroy() {
      gone = true;
      for (const stop of stops) stop();
      view?.destroy();
      host.remove();
    },
  };
}
