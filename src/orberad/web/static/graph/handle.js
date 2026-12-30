// What the keys do in the graph.

import { cardOf } from '../kernel/cards.js';
import { neighbour } from './layout.js';

/**
 * @param {any} view of createView @param {any} sdk
 */
export function createHandle(view, sdk) {
  const things = () => {
    const model = view.model();
    return new Map([...model.nodes, ...model.projects]);
  };
  const element = (id) =>
    view.svg.querySelector(`[data-ref="${CSS.escape(id)}"], .pj[data-pid="${CSS.escape(id)}"]`);
  const refOf = (id) => {
    if (!id) return null;
    const model = view.model();
    return model.nodes.has(id) ? id : (model.projects.get(id)?.master ?? null);
  };

  function go(id) {
    view.select(id);
    view.reveal(id);
    // the focused element's label is what a screen reader says
    requestAnimationFrame(() => element(id)?.focus());
  }

  return {
    selected: view.selected,
    /** The card the actions of the keys are about. */
    target: () => {
      const ref = refOf(view.selected());
      return ref ? cardOf(sdk.state.get(), ref) : null;
    },
    /** @param {'left'|'right'|'up'|'down'} dir */
    move(dir) {
      const all = things();
      const from = view.selected();
      if (all.has(from)) {
        const next = neighbour(from, all, dir);
        if (next) go(next);
        return;
      }
      // nothing selected: the one nearest the middle of the view
      const at = view.centre();
      const far = (p) => Math.hypot(p.x - at.x, p.y - at.y);
      const near = [...all.values()].sort((a, b) => far(a) - far(b))[0];
      if (near) go(near.id);
    },
    /** The timeline of the selected agent; a subagent has its parent's lane. */
    timeline() {
      const card = this.target();
      if (card && sdk.state.get().session.features?.timeline) {
        sdk.nav.go(`/app/timeline/${(card.sub && card.parent) || card.ref}`);
      }
    },
    open() {
      const ref = refOf(view.selected());
      if (ref) view.open(ref);
    },
    /** Close the chat beside the graph, else let go of the selection. */
    clear() {
      if (sdk.nav.current().rest) sdk.nav.back('/app/agents');
      else view.select(null);
    },
    zoom: view.zoom,
    fit: view.fit,
    /** The menu of the selection: the same event a right click raises. */
    menu() {
      const el = view.selected() && element(view.selected());
      if (!el) return;
      const box = el.getBoundingClientRect();
      el.dispatchEvent(
        new MouseEvent('contextmenu', {
          bubbles: true,
          cancelable: true,
          clientX: box.x + box.width / 2,
          clientY: box.y + box.height / 2,
        }),
      );
    },
    focusFilter() {
      view.el.closest('.pane')?.querySelector('.filter input')?.focus();
    },
  };
}
