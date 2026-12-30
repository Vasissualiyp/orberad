// The graph view of the fleet: an SVG with one camera, drawn by the layers of
// core.graph_layers, with the keys of its pane and, on a wide screen, a legend and controls.

import { loadCss } from '../kernel/css.js';
import { set } from '../kernel/dom.js';
import { bindPane } from '../kernel/panes.js';
import * as sdk from '../sdk/index.js';
import { createHandle } from './handle.js';
import { installInteract } from './interact.js';
import { svg } from './node.js';
import { createOverlays, moreSection } from './overlays.js';
import { createView } from './view.js';

const KEEP_MS = 400; // after the last move of the view

/** The More sheet of a phone has no seam of its own: the graph adds its part as it opens. */
function onMore(view) {
  const add = (event) => {
    if (!event.target.closest?.('.ribbon [data-slot="more"]') || !view.el.offsetParent) return;
    if (getComputedStyle(view.el).visibility === 'hidden') return;
    const sheet = document.querySelector('dialog[open] .more');
    if (sheet && !sheet.querySelector('.more-graph')) {
      sheet.querySelector('.more-view').after(moreSection(view, sdk));
    }
  };
  document.addEventListener('click', add);
  return () => document.removeEventListener('click', add);
}

/** A circle whose name found no room shows it while the pointer is on the circle. */
function onHover(root) {
  let shown = null;
  root.addEventListener('pointerover', (event) => {
    const gid = /** @type {Element} */ (event.target).closest('.gc')?.getAttribute('data-gid');
    const next = gid ? root.querySelector(`[data-label="${CSS.escape(gid)}"]`) : null;
    if (next === shown) return;
    shown?.classList.remove('hover');
    next?.classList.add('hover');
    shown = next;
  });
}

/**
 * A pane keeps its own zoom and place in its state; a view that fits keeps none.
 * @param {any} api of the pane @param {any} view as its state holds it
 */
function paneView(api, view) {
  let held = view ?? null;
  let timer = null;
  return {
    view: held,
    keep(next) {
      clearTimeout(timer);
      if (!next && !held) return;
      timer = setTimeout(() => api.setState({ view: (held = next) }), KEEP_MS);
    },
    stop: () => clearTimeout(timer),
  };
}

/** @type {import('../sdk/types.js').ViewFactory} */
export function createGraph(el, initial, api) {
  loadCss('css/graph.css');
  loadCss('css/graph-page.css');
  el.classList.add('graph');
  const items = /** @type {any[]} */ ([...sdk.points.items('core.graph_layers')]);
  items.sort((a, b) => a.z - b.z);
  const layers = items.map((item) => ({
    item,
    g: /** @type {SVGGElement} */ (svg('g', { 'data-layer': item.id })),
  }));
  const world = /** @type {SVGGElement} */ (
    svg('g', { class: 'graph-camera' }, ...layers.map((layer) => layer.g))
  );
  const root = /** @type {SVGSVGElement} */ (
    /** @type {unknown} */ (
      svg(
        'svg',
        {
          class: 'graph-svg',
          role: 'application',
          'aria-roledescription': 'graph',
          'aria-label': 'Agents by group',
          tabindex: 0,
        },
        world,
      )
    )
  );
  el.append(root);
  // as the list says it: nothing yet, and where to start one
  const empty = document.createElement('div');
  empty.className = 'placeholder graph-empty';
  const start = document.createElement('button');
  start.type = 'button';
  start.className = 'btn';
  start.textContent = 'New agent';
  start.addEventListener('click', () => sdk.nav.go('/app/new'));
  const said = document.createElement('p');
  said.textContent = 'No agents yet.';
  empty.append(said, start);
  el.append(empty);

  function open(ref) {
    if (api?.open) return api.open(ref);
    sdk.nav.go(sdk.nav.agent(ref), { replace: Boolean(sdk.nav.current().rest) });
  }

  // only a holder of several panes can show an agent beside what it shows
  const kept = api?.beside && paneView(api, initial.view);
  const view = createView({ el, svg: root, world, layers, sdk, open, split: api?.beside, kept });
  const unbind = bindPane(el, 'graph', createHandle(view, sdk));
  let overlays = null;
  const paintOver = () => {
    set(empty, 'hidden', !sdk.state.get().fleet.loaded || view.model().circles.size > 0);
    overlays?.paint();
  };
  function frame(phone) {
    overlays?.destroy();
    overlays = phone ? null : createOverlays(view, sdk);
    view.setInsets(() => overlays?.insets() ?? {});
    paintOver();
  }
  frame(sdk.state.get().ui.phone);
  let waiting = null;
  const later = () => {
    waiting ??= requestAnimationFrame(() => {
      waiting = null;
      paintOver();
    });
  };
  // a layer that asks for a frame may have changed what a control says
  let asked = null;
  view.onAsked(() => {
    asked ??= requestAnimationFrame(() => {
      asked = null;
      overlays?.paintControls();
    });
  });
  const stops = [
    sdk.state.subscribe((s) => s.ui.phone, frame),
    ...['fleet', 'pending', 'ui', 'session'].map((name) =>
      sdk.state.subscribe((s) => s[name], later),
    ),
    onMore(view),
    installInteract(view),
    unbind,
  ];
  onHover(root);
  // a node reached with Tab is the selection, so that Enter opens it (a click selects by itself);
  // focus that comes back to the node that had it, as when a sheet closes, changes nothing
  let had = null;
  root.addEventListener('focusin', (event) => {
    const el = /** @type {Element} */ (event.target).closest?.('.nd, .pj');
    const id = el?.getAttribute('data-pid') ?? el?.getAttribute('data-ref') ?? null;
    const back = id === had;
    had = id;
    if (back || !id || !el.matches(':focus-visible') || id === view.selected()) return;
    view.select(id);
  });
  later();
  view.update(initial);

  return {
    update: view.update,
    focus: () => /** @type {any} */ (root.querySelector('[tabindex="0"]') ?? root).focus(),
    destroy() {
      cancelAnimationFrame(waiting);
      cancelAnimationFrame(asked);
      for (const stop of stops) stop();
      overlays?.destroy();
      view.destroy();
      kept?.stop();
      el.replaceChildren();
    },
  };
}
