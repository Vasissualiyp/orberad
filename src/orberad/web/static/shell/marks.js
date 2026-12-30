// Three moments of a page load, for whoever measures it: the cards are here, the event stream
// lives, and the first card (or the empty list) is painted.

import { events } from '../kernel/events.js';
import { store } from '../kernel/store.js';

/** @param {Element} root */
export function markPerformance(root) {
  const marked = new Set();
  const mark = (name) => {
    if (marked.has(name)) return;
    marked.add(name);
    performance.mark(name);
  };
  const stopLive = events.on('hello', () => {
    mark('live-data');
    stopLive();
  });

  function useful() {
    if (!root.querySelector('[data-card], .empty')) return false;
    requestAnimationFrame(() => mark('first-useful'));
    return true;
  }
  function loaded() {
    mark('cards-data');
    if (useful()) return;
    const seen = new MutationObserver(() => useful() && seen.disconnect());
    seen.observe(root, { childList: true, subtree: true });
  }

  if (store.get().fleet.loaded) return loaded();
  const stop = store.subscribe(
    (s) => s.fleet.loaded,
    (yes) => {
      if (!yes) return;
      stop();
      loaded();
    },
  );
}
