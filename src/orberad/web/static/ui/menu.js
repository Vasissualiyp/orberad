// A menu of actions: a popover at the button or pointer, a sheet of large rows on a phone.

import { h, icon } from '../kernel/dom.js';
import { focusKeeper, holdOverlay, hostFor, isPhone } from './overlay.js';
import { place } from './popover.js';
import { openSheet } from './sheet.js';

/**
 * @typedef {{label: string, icon?: string, hint?: string, danger?: boolean, disabled?: boolean,
 *   run: (event: Event) => void}} MenuItem
 */

let current = null;

function rows(items, choose) {
  return items.map((item) =>
    item === '-'
      ? h('div', { class: 'menu-sep', role: 'separator' })
      : h(
          'button',
          {
            type: 'button',
            role: 'menuitem',
            class: item.danger ? 'menu-row danger' : 'menu-row',
            'aria-disabled': item.disabled ? 'true' : false,
            tabindex: '-1',
            onclick: (event) => !item.disabled && choose(item, event),
          },
          item.icon ? icon(item.icon) : h('span', { class: 'menu-gap' }),
          h('span', { class: 'menu-label' }, item.label),
          item.hint && h('span', { class: 'menu-hint' }, item.hint),
        ),
  );
}

/** Arrows, Home, End and the first letter move through the rows. */
function walk(list, event) {
  const all = /** @type {HTMLElement[]} */ ([...list.querySelectorAll('[role=menuitem]')]);
  const at = all.indexOf(/** @type {HTMLElement} */ (document.activeElement));
  const count = all.length;
  let next = null;
  if (event.key === 'ArrowDown') next = (at + 1) % count;
  else if (event.key === 'ArrowUp') next = (at <= 0 ? count : at) - 1;
  else if (event.key === 'Home') next = 0;
  else if (event.key === 'End') next = count - 1;
  else if (event.key.length === 1 && event.key.trim()) {
    const letter = event.key.toLowerCase();
    const order = [...all.slice(at + 1), ...all.slice(0, at + 1)];
    const found = order.find((row) => row.textContent.trim().toLowerCase().startsWith(letter));
    if (found) next = all.indexOf(found);
  }
  if (next === null) return;
  event.preventDefault();
  event.stopPropagation();
  all[next]?.focus();
}

/**
 * @param {Element|{x: number, y: number}} at what it belongs to
 * @param {(MenuItem|'-')[]} items
 * @param {{title?: string}} [opts]
 * @returns {{close: () => void}}
 */
export function openMenu(at, items, { title } = {}) {
  current?.close();
  let shut;
  const choose = (item, event) => {
    shut();
    item.run(event);
  };
  const list = h('div', { class: 'menu-rows', role: 'menu' }, rows(items, choose));
  list.addEventListener('keydown', (event) => walk(list, event));

  if (isPhone()) {
    const sheet = openSheet(title || '', list, { className: 'menu-sheet', label: 'Actions' });
    shut = sheet.close;
  } else shut = floating(at, list);
  list.querySelector('button')?.focus();
  const menu = { close: () => shut() };
  current = menu;
  return menu;
}

/** The popover form. @returns {() => void} closes it */
function floating(at, list) {
  const anchor = at instanceof Element ? at : null;
  const el = h('div', { class: 'menu-pop' }, list);
  const restore = focusKeeper();
  let release = null;
  const outside = (event) => {
    if (!el.contains(event.target)) close();
  };
  const keys = (event) => {
    if (event.key !== 'Escape' && event.key !== 'Tab') return;
    event.preventDefault();
    event.stopPropagation();
    close();
  };
  function close() {
    if (!el.isConnected) return;
    document.removeEventListener('pointerdown', outside, true);
    window.removeEventListener('resize', close);
    el.remove();
    release();
    restore();
  }
  hostFor(anchor).append(el);
  release = holdOverlay(close);
  place(el, at);
  el.addEventListener('keydown', keys);
  document.addEventListener('pointerdown', outside, true);
  window.addEventListener('resize', close);
  return close;
}
