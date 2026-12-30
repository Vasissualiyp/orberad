// A sheet: a centred dialog on a wide screen, a sheet from the bottom on a phone. The browser
// traps the focus. Only one is open at a time.

import { h, icon } from '../kernel/dom.js';
import { focusKeeper, holdOverlay, isPhone } from './overlay.js';

const DRAG_CLOSE_PX = 80;
const FLICK_PX_PER_MS = 0.6;
const FIRST = '[data-autofocus], input, select, textarea';

let current = null;
let counter = 0;

/** A swipe down on the handle or the head closes the sheet. */
function draggable(el, grip, close) {
  let from = null;
  grip.addEventListener('pointerdown', (event) => {
    if (!isPhone() || event.target.closest('button')) return;
    from = { y: event.clientY, at: event.timeStamp };
    grip.setPointerCapture(event.pointerId);
  });
  grip.addEventListener('pointermove', (event) => {
    if (from)
      el.style.setProperty('transform', `translateY(${Math.max(0, event.clientY - from.y)}px)`);
  });
  const end = (event) => {
    if (!from) return;
    const dy = event.clientY - from.y;
    const speed = dy / Math.max(1, event.timeStamp - from.at);
    from = null;
    el.style.removeProperty('transform');
    if (event.type !== 'pointerup') return;
    if (dy > DRAG_CLOSE_PX || (dy > 20 && speed > FLICK_PX_PER_MS)) close();
  };
  grip.addEventListener('pointerup', end);
  grip.addEventListener('pointercancel', end);
}

/**
 * @param {string} title @param {Node} content
 * @param {{wide?: boolean, onClose?: () => void, className?: string, label?: string}} [opts]
 *   `label` names a sheet without a title
 * @returns {{el: any, body: HTMLElement, close: () => void}}
 */
export function openSheet(title, content, { wide = false, onClose, className = '', label } = {}) {
  current?.close();
  counter += 1;
  const id = `sheet-title-${counter}`;
  const restore = focusKeeper();
  const shut = h(
    'button',
    { type: 'button', class: 'btn icon-btn sheet-close', 'aria-label': 'Close' },
    icon('close'),
  );
  const head = h(
    'header',
    { class: 'sheet-head' },
    h('span', { class: 'sheet-handle', 'aria-hidden': 'true' }),
    title && h('h2', { id, class: 'sheet-title' }, title),
    shut,
  );
  const body = h('div', { class: 'sheet-body' }, content);
  const el = /** @type {any} */ (
    h(
      'dialog',
      {
        class: ['sheet', wide && 'wide', className].filter(Boolean).join(' '),
        'aria-labelledby': title ? id : false,
        'aria-label': title ? false : label || 'Sheet',
      },
      head,
      body,
    )
  );
  let open = true;
  let release = null;

  function close(popped = false) {
    if (!open) return;
    open = false;
    if (current === sheet) current = null;
    el.close();
    el.remove();
    release(popped);
    restore();
    onClose?.();
  }

  const sheet = { el, body, close: () => close() };
  shut.addEventListener('click', sheet.close);
  el.addEventListener('cancel', (event) => {
    event.preventDefault();
    close();
  });
  el.addEventListener('close', () => close()); // closed by something else
  // a tap on the scrim of a phone; on a wide screen a half-filled form must not be lost
  el.addEventListener('pointerdown', (event) => {
    if (event.target !== el || !isPhone()) return;
    if (event.clientY < el.getBoundingClientRect().top) close();
  });
  draggable(el, head, sheet.close);
  document.body.append(el);
  release = holdOverlay(close, { back: true });
  el.showModal();
  /** @type {HTMLElement} */ (body.querySelector(FIRST) ?? shut).focus();
  current = sheet;
  return sheet;
}
