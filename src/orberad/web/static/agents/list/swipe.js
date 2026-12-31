// What fingers do on the list: swipe a card, hold it for its menu, pull from the top.

import { mark } from '../../actions/agent.js';
import { runAction } from '../../actions/menu.js';
import { h, icon, on } from '../../kernel/dom.js';
import { createAxisLock, createLongPress, pullOutcome, swipeOutcome } from '../../ui/gesture.js';

const TRAY_PX = 216;
const SWALLOW_MS = 700;
const PULL_MAX_PX = 56;

/**
 * What a swipe and the tray do to a card, through the registered actions.
 * @param {any} sdk @param {(ref: string) => any} card @param {(event: Event|null) => any} context
 */
export function cardActions(sdk, card, context) {
  const action = (id) => sdk.points.get('core.agent_actions', id);
  const applies = (id, ref) => {
    const found = action(id);
    return Boolean(found && card(ref) && found.applies(card(ref), context(null)));
  };
  const run = (id, ref, event) =>
    runAction(action(id), card(ref), sdk, { ...context(event), surface: 'tray' });
  const entry = (label, symbol, id, ref) => ({
    label,
    icon: symbol,
    disabled: !applies(id, ref),
    run: (event) => run(id, ref, event),
  });
  return {
    // a swipe also files away a card that says it is done and has not been looked at
    canDone: (ref) => {
      const found = card(ref);
      return Boolean(found) && found.word !== 'dead' && found.mark !== 'done';
    },
    done: (ref) => mark(sdk, ref, 'done'),
    tray: (ref) => [
      entry('Move', 'folder', 'move', ref),
      entry('Idle', 'eye-off', 'mark-idle', ref),
      entry('Open', 'external', 'open', ref),
    ],
  };
}

/**
 * @param {HTMLElement} scroller
 * @param {{enabled: () => boolean, canDone: (ref: string) => boolean,
 *   done: (ref: string) => void, menu: (ref: string, at: {x: number, y: number}) => void,
 *   tray: (ref: string) => {label: string, icon: string, disabled?: boolean,
 *     run: (event: Event) => void}[], refresh: () => Promise<void>,
 *   open: (ref: string) => void}} acts
 * @returns {{touching: () => boolean, destroy: () => void}}
 */
export function attachTouch(scroller, acts) {
  const lock = createAxisLock();
  const long = createLongPress();
  const spinner = h('div', { class: 'ptr', role: 'status', hidden: true });
  scroller.prepend(spinner);
  let drag = null; // the finger now down
  let tray = null; // the one card held open
  let swallowUntil = 0;
  let lastPull = 0;
  let lastTouch = 0;
  let spent = false; // the hold of this finger opened a menu, and no other has come down yet

  const slide = (link, dx) => {
    if (dx) link.style.setProperty('transform', `translateX(${dx}px)`);
    else link.style.removeProperty('transform');
  };

  function closeTray() {
    if (!tray) return;
    slide(tray.link, 0);
    tray.row.classList.remove('tray-open');
    tray.el.remove();
    tray = null;
  }

  function openTray(row, link, ref) {
    const buttons = acts.tray(ref).map((item) =>
      h(
        'button',
        {
          type: 'button',
          class: 'tray-btn',
          disabled: item.disabled,
          onclick: (event) => {
            closeTray();
            item.run(event);
          },
        },
        icon(item.icon),
        h('span', {}, item.label),
      ),
    );
    const el = h('div', { class: 'tray' }, buttons);
    row.append(el);
    row.classList.add('tray-open');
    slide(link, -TRAY_PX);
    tray = { row, link, el };
  }

  function start(event) {
    const target = /** @type {HTMLElement} */ (event.target);
    lastTouch = Date.now();
    swallowUntil = 0; // only the click of an earlier touch is dropped
    if (tray && !tray.el.contains(target)) {
      closeTray();
      swallowUntil = Date.now() + SWALLOW_MS;
      return;
    }
    if (!acts.enabled() || event.touches.length !== 1 || target.closest('.tray')) return;
    const { clientX: x, clientY: y } = event.touches[0];
    const link = /** @type {HTMLElement|null} */ (target.closest('a.card'));
    const ref = link?.getAttribute('data-ref');
    drag = { x, y, dx: 0, dy: 0, link, ref, axis: null, top: scroller.scrollTop <= 0 };
    lock.start(x, y);
    if (!link) return;
    const hold = () => {
      navigator.vibrate?.(12);
      swallowUntil = Date.now() + SWALLOW_MS;
      spent = true;
      acts.menu(ref, { x, y });
    };
    long.start(x, y, hold, event.timeStamp);
  }

  function move(event) {
    if (!drag) return;
    const { clientX: x, clientY: y } = event.touches[0];
    long.move(x, y);
    drag.axis = lock.move(x, y);
    drag.dx = x - drag.x;
    drag.dy = y - drag.y;
    if (drag.axis === 'x' && drag.link) {
      if (event.cancelable) event.preventDefault(); // not once the page scrolls
      const dx = drag.dx > 0 && !acts.canDone(drag.ref) ? 0 : Math.max(-TRAY_PX, drag.dx);
      drag.link.parentElement.classList.toggle('swiping', dx > 0);
      slide(drag.link, dx);
    } else if (drag.axis === 'y' && drag.top && drag.dy > 0) {
      spinner.hidden = false;
      spinner.style.setProperty('height', `${Math.min(PULL_MAX_PX, drag.dy / 2)}px`);
      spinner.textContent = drag.dy > 80 ? 'Release to refresh' : 'Pull to refresh';
    }
  }

  function end(event) {
    const held = drag;
    drag = null;
    lastTouch = Date.now();
    const done = event.type === 'touchend';
    const fired = long.end(done ? event.timeStamp : undefined); // true until the next hold starts
    if (!held) return;
    // no click after a hold
    if (fired && held.link) return event.cancelable && event.preventDefault();
    spinner.hidden = true;
    if (held.axis === 'x' && held.link) {
      swallowUntil = Date.now() + SWALLOW_MS;
      const row = held.link.parentElement;
      row.classList.remove('swiping');
      slide(held.link, 0);
      const outcome = done && swipeOutcome(held.dx, row.getBoundingClientRect().width);
      if (outcome === 'done' && acts.canDone(held.ref)) acts.done(held.ref);
      else if (outcome === 'tray') openTray(row, held.link, held.ref);
    } else if (done && held.axis === 'y' && held.top) {
      if (pullOutcome(held.dy, lastPull, Date.now())) refresh();
    }
  }

  async function refresh() {
    lastPull = Date.now();
    spinner.hidden = false;
    spinner.style.setProperty('height', `${PULL_MAX_PX}px`);
    spinner.textContent = 'Refreshing…';
    await acts.refresh();
    spinner.hidden = true;
  }

  const click = (event) => {
    if (Date.now() >= swallowUntil || event.target.closest('.tray')) return;
    swallowUntil = 0;
    event.preventDefault();
    event.stopPropagation();
  };

  // The menu may lie under the finger that opened it. Where the browser still makes a click of that
  // finger (its end could not be cancelled), the click is no choice from the menu.
  const ownClick = (event) => {
    if (!spent || !event.detail) return; // a key's click has no `detail`
    spent = false;
    event.preventDefault();
    event.stopPropagation();
  };

  const anyDown = (event) => {
    spent = false;
    if (!event.isPrimary) long.cancel(); // two fingers hold nothing, wherever the second one is
  };

  const stops = [
    on(window, 'pointerdown', anyDown, true),
    on(window, 'click', ownClick, true),
    on(scroller, 'touchstart', start, { passive: true }),
    on(scroller, 'touchmove', move, { passive: false }),
    on(scroller, 'touchend', end),
    on(scroller, 'touchcancel', end),
    on(scroller, 'click', click, true),
  ];

  return {
    /** Whether a finger is, or just was, on the list: the browser's own menu stays away then. */
    touching: () => Boolean(drag) || Date.now() - lastTouch < 1000,
    destroy() {
      long.cancel();
      closeTray();
      spinner.remove();
      for (const stop of stops) stop();
    },
  };
}
