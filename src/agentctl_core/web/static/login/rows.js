// The small pieces the Devices page is made of.

import { h, icon, text } from '../kernel/dom.js';
import { services } from '../kernel/services.js';
import { absolute, age } from '../kernel/time.js';

const METHODS = { pair: 'pairing', passkey: 'a passkey', password: 'a password' };

/** "pairing", "a passkey", else the provider's own name. */
export function methodWord(method, providers) {
  return METHODS[method] ?? providers.find((p) => p.id === method)?.label ?? method;
}

// Sign-in times come from the clock of the sign-in stores, which in the made-up fleet of
// `--fixture` is not the fleet's clock: the devices page measures from the time it was given.
let reference = { server: 0, local: 0 };

/** @param {string} iso the server's time now, as the devices answer gives it */
export function measureFrom(iso) {
  const server = Date.parse(iso || '');
  reference = Number.isFinite(server) ? { server, local: Date.now() } : { server: 0, local: 0 };
}

export function ago(iso) {
  const at = reference.server ? reference.server + Date.now() - reference.local : undefined;
  const short = age(iso, at);
  if (!short) return 'at an unknown time';
  if (short === 'now') return 'just now';
  const count = Number(short.slice(0, -1));
  const unit = short.at(-1);
  if (unit === 'm') return `${count} min ago`;
  if (unit === 'h') return `${count} h ago`;
  return count === 1 ? '1 day ago' : `${count} days ago`;
}

/** A relative time with the exact one behind it. */
export const when = (iso) => h('time', { datetime: iso, title: absolute(iso) }, ago(iso));

export function day(iso) {
  const then = Date.parse(iso || '');
  if (!Number.isFinite(then)) return 'at an unknown time';
  return new Date(then).toLocaleDateString(undefined, { dateStyle: 'medium' });
}

/** "a · b · c", each part a string or an element. */
export function facts(...parts) {
  const shown = parts.filter(Boolean);
  return h(
    'div',
    { class: 'row-facts' },
    shown.flatMap((part, i) => [i > 0 && ' · ', part]),
  );
}

export function row({ title, badges = [], lines = [], actions = [] }) {
  return h(
    'li',
    { class: 'row' },
    h(
      'div',
      { class: 'row-main' },
      h('div', { class: 'row-title' }, h('strong', {}, title), badges),
      lines,
    ),
    actions.length > 0 && h('div', { class: 'row-buttons' }, actions),
  );
}

export const badge = (label, tone = '') => h('span', { class: `badge ${tone}` }, label);

export function button(label, onclick, kind = '') {
  return h('button', { type: 'button', class: `btn ${kind}`, onclick }, label);
}

export const card = (title, ...content) =>
  h('section', { class: 'devices-card' }, title && h('h3', {}, title), content);

export const list = (rows) => h('ul', { class: 'rows' }, rows);

export function notice(tone, content, actions = []) {
  return h(
    'div',
    { class: `notice tone-${tone}`, role: 'status' },
    icon(tone === 'warn' ? 'warn' : 'info'),
    h('p', {}, content),
    actions,
  );
}

/** "1 device that signed in with it will be signed out.", or nothing for none. */
export function signedOutLine(count, what = 'it') {
  if (count < 1) return '';
  const devices = count === 1 ? '1 device' : `${count} devices`;
  return `${devices} that signed in with ${what} will be signed out.`;
}

/**
 * A dialog of these pages with a button out of it, since a phone has no Esc. The button acts
 * like Esc: a "cancel" listener (unsaved recovery codes) may still keep the dialog open.
 * `leave(label)` renames the button; `leave(null)` hides it while the content has its own way out.
 * @param {string} title @param {Node} content
 * @param {{onClose?: () => void, label?: string}} [opts]
 */
export function sheet(title, content, { onClose, label = 'Cancel' } = {}) {
  const out = h('button', { type: 'button', class: 'btn dialog-leave' }, label);
  const actions = h('div', { class: 'dialog-actions' }, out);
  const shown = services.require('core.ui').dialog(title, h('div', {}, content, actions), {
    onClose,
  });
  out.addEventListener('click', () => {
    if (shown.el.dispatchEvent(new Event('cancel', { cancelable: true }))) shown.close();
  });
  const leave = (name) => {
    actions.hidden = name === null;
    if (name) text(out, name);
  };
  return { ...shown, leave };
}
