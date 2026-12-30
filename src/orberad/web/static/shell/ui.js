// Toasts, dialogs, sheets and menus, offered to every view as the service core.ui.

import { h, icon } from '../kernel/dom.js';
import { services } from '../kernel/services.js';
import { openMenu } from '../ui/menu.js';
import { holdOverlay } from '../ui/overlay.js';
import { openSheet } from '../ui/sheet.js';

const TOAST_MS = 4000;
const ACTION_MS = 6000;
const MAX_TOASTS = 3;
let region = null;

export function toastRegion() {
  region ??= h('div', { class: 'toasts' });
  return region;
}

/** A countdown that stops while the pointer or the focus is on the element. */
function expire(el, ms) {
  let left = ms;
  let since = 0;
  let timer = null;
  const holds = new Set();
  const run = () => {
    since = Date.now();
    timer = setTimeout(() => el.remove(), left);
  };
  const hold = (why, on) => {
    const held = holds.size > 0;
    if (on) holds.add(why);
    else holds.delete(why);
    if (!held && holds.size) {
      clearTimeout(timer);
      left = Math.max(1000, left - (Date.now() - since));
    } else if (held && !holds.size) run();
  };
  el.addEventListener('pointerenter', () => hold('pointer', true));
  el.addEventListener('pointerleave', () => hold('pointer', false));
  el.addEventListener('focusin', () => hold('focus', true));
  el.addEventListener('focusout', () => hold('focus', false));
  run();
}

/**
 * On a phone toasts stand above the ribbon, but in a chat under its header: the newest message and
 * the message box are at the bottom, and a box can grow.
 */
function lift(list) {
  const seen = (el) => el.getBoundingClientRect().height > 0;
  const head = [...document.querySelectorAll('.chat-head')].find(seen);
  const inChat = head && [...document.querySelectorAll('.composer')].some(seen);
  // a plugin's page or dock says that it has a box at the bottom
  const box = [...document.querySelectorAll('[data-bottom-box]')].some(seen);
  if (inChat) list.style.setProperty('--above', `${head.getBoundingClientRect().bottom}px`);
  else list.style.removeProperty('--above');
  list.toggleAttribute('data-top', Boolean(inChat) || box);
  // the status bar of a phone stands on the ribbon: the first of the two that is seen
  const bar = [...document.querySelectorAll('.shell-status, .ribbon')].find(seen);
  const top = bar ? bar.getBoundingClientRect().top : window.innerHeight;
  list.style.setProperty('--below', `${Math.max(0, window.innerHeight - top)}px`);
}

/**
 * The newest is on top; errors stay until dismissed.
 * @param {string} message
 * @param {{tone?: string, timeout?: number,
 *   action?: {label: string, run: (event: Event) => void}}} [opts]
 * @returns {{close: () => void}}
 */
export function toast(message, { tone = 'info', timeout, action } = {}) {
  const lasting = tone === 'error';
  const note = h(
    'div',
    { class: `toast tone-${tone}`, role: lasting ? 'alert' : 'status' },
    h('span', {}, message),
  );
  const close = () => note.remove();
  const button = (text, run) =>
    h('button', { type: 'button', class: 'btn quiet', onclick: run }, text);
  if (action) {
    note.append(
      button(action.label, (event) => {
        close();
        action.run(event);
      }),
    );
  }
  if (lasting) note.append(button('Dismiss', close));
  const list = toastRegion();
  lift(list);
  list.prepend(note);
  while (list.children.length > MAX_TOASTS) list.lastElementChild.remove();
  if (!lasting) expire(note, timeout ?? (action ? ACTION_MS : TOAST_MS));
  return { close };
}

/**
 * A modal dialog; the browser traps the focus and Esc closes it.
 * @param {string} title @param {Node} content
 * @param {{onClose?: () => void, className?: string}} [opts]
 * @returns {{el: any, close: () => void}}
 */
export function dialog(title, content, { onClose, className = '' } = {}) {
  const id = `dialog-${Math.random().toString(36).slice(2, 8)}`;
  const el = /** @type {any} */ (
    h(
      'dialog',
      { class: `dialog ${className}`, 'aria-labelledby': id },
      h('h2', { id, class: 'dialog-title' }, title),
      content,
    )
  );
  let release = () => {};
  el.addEventListener('close', () => {
    el.remove();
    release();
    onClose?.();
  });
  document.body.append(el);
  release = holdOverlay(() => el.close());
  el.showModal();
  return { el, close: () => el.close() };
}

/** @returns {Promise<boolean>} */
export function confirm({ title, body = '', confirmLabel = 'Confirm', danger = false }) {
  return new Promise((resolve) => {
    let answer = false;
    const no = h('button', { type: 'button', class: 'btn' }, 'Cancel');
    const yes = h(
      'button',
      { type: 'button', class: danger ? 'btn danger' : 'btn primary' },
      confirmLabel,
    );
    const shown = dialog(
      title,
      h(
        'div',
        {},
        body && h('p', { class: 'dialog-body' }, body),
        h('div', { class: 'dialog-actions' }, no, yes),
      ),
      { onClose: () => resolve(answer) },
    );
    no.addEventListener('click', shown.close);
    yes.addEventListener('click', () => {
      answer = true;
      shown.close();
    });
    no.focus();
  });
}

const offered = { toast, confirm, dialog, icon, sheet: openSheet, menu: openMenu };
services.provide('core.ui', offered, '1.1.0');
