// A swipe in from the left edge of a phone goes back, or closes what lies over the page.

import { router } from '../kernel/router.js';
import { edgeBack } from '../ui/gesture.js';
import { isPhone } from '../ui/overlay.js';

function scrollsSideways(el) {
  for (let node = el; node instanceof Element; node = node.parentElement) {
    if (node.scrollWidth <= node.clientWidth + 1) continue;
    if (/auto|scroll/.test(getComputedStyle(node).overflowX)) return true;
  }
  return false;
}

function goBack(sdk) {
  if (document.body.dataset.overlay) {
    if (history.state?.overlay) history.back();
    else /** @type {any} */ ([...document.querySelectorAll('dialog[open]')].at(-1))?.close();
    return;
  }
  const route = router().current();
  const column = sdk.points.get('core.pages', route.page)?.route;
  if (route.rest && column) router().back(column);
  else if (history.state?.depth > 0) history.back();
}

/** @param {HTMLElement} root @param {any} sdk @returns {() => void} */
export function installEdgeBack(root, sdk) {
  let from = null;
  const start = (event) => {
    from = null;
    if (!isPhone() || event.touches.length !== 1 || scrollsSideways(event.target)) return;
    const { clientX: x, clientY: y } = event.touches[0];
    from = { x, y };
  };
  const end = (event) => {
    if (!from) return;
    const { clientX, clientY } = event.changedTouches[0];
    const move = { x0: from.x, dx: clientX - from.x, dy: clientY - from.y };
    from = null;
    if (edgeBack(move)) goBack(sdk);
  };
  const cancel = () => {
    from = null;
  };
  // on the document: sheets lie outside the root
  const target = root.ownerDocument;
  target.addEventListener('touchstart', start, { passive: true });
  target.addEventListener('touchend', end, { passive: true });
  target.addEventListener('touchcancel', cancel, { passive: true });
  return () => {
    target.removeEventListener('touchstart', start);
    target.removeEventListener('touchend', end);
    target.removeEventListener('touchcancel', cancel);
  };
}
