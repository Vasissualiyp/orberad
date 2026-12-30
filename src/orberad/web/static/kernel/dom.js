// Elements from data. Text becomes text nodes; there is no way to pass markup through here.

const SVG = 'http://www.w3.org/2000/svg';

/**
 * @param {string} tag
 * @param {{[name: string]: any}} [attrs] `on<event>` with a function adds a listener; false,
 *   null and undefined leave the attribute out
 * @param {...any} children nodes, strings, numbers or arrays of them
 * @returns {HTMLElement}
 */
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs || {})) set(el, name, value);
  append(el, children);
  return el;
}

/** Set or remove one attribute the way h does. */
export function set(el, name, value) {
  if (name.startsWith('on') && typeof value === 'function') {
    el.addEventListener(name.slice(2), value);
  } else if (value === false || value === null || value === undefined) {
    el.removeAttribute(name);
  } else if (name === 'style') {
    // the content security policy refuses it: use el.style.setProperty
    throw new Error('no style attributes');
  } else if (name === 'class') {
    el.className = value;
  } else {
    el.setAttribute(name, value === true ? '' : String(value));
  }
}

export function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false || child === '') continue;
    el.append(typeof child === 'object' ? child : String(child));
  }
}

/** Set the text of an element only when it differs, so that screen readers stay calm. */
export function text(el, value) {
  const wanted = value === null || value === undefined ? '' : String(value);
  if (el.textContent !== wanted) el.textContent = wanted;
}

/** @returns {() => void} removes the listener */
export function on(el, event, fn, options) {
  el.addEventListener(event, fn, options);
  return () => el.removeEventListener(event, fn, options);
}

/**
 * The address of a picture among the plugins' or core's files on this server, else ''. Only plain
 * characters pass: an escape (`%2e%2e` is `..` to the browser), a quote, a parenthesis or a
 * backslash could lead the CSS `url()` elsewhere.
 */
export function ownFile(url) {
  if (typeof url !== 'string') return '';
  const origin = globalThis.location?.origin;
  const path = origin && url.startsWith(`${origin}/`) ? url.slice(origin.length) : url;
  if (!/^\/static\/[\w.~@+-]+(?:\/[\w.~@+-]+)*$/.test(path)) return '';
  return path.split('/').some((part) => part === '.' || part === '..') ? '' : path;
}

/** A short text, or a picture file drawn in the text's colour. */
function ownIcon(spec, size) {
  const url = ownFile(spec?.url);
  if (typeof spec !== 'string' && !url) return icon('plug', { size });
  const made = document.createElement('span');
  made.setAttribute('class', url ? 'icon icon-mask' : 'icon icon-text');
  made.setAttribute('aria-hidden', 'true');
  if (url) made.style.setProperty('--icon', `url("${url}")`);
  else made.textContent = spec;
  if (size) {
    made.style.setProperty('width', `${size}px`);
    made.style.setProperty('height', `${size}px`);
  }
  return made;
}

/**
 * A symbol of the icon sprite; a text of at most 2 characters; or `{url}` of a picture file.
 * @param {any} name @param {{size?: number}} [opts]
 */
export function icon(name, { size } = {}) {
  if (typeof name !== 'string' || [...name].length <= 2) return ownIcon(name, size);
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('class', 'icon');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  if (size) {
    svg.setAttribute('width', String(size));
    svg.setAttribute('height', String(size));
    svg.style.setProperty('width', `${size}px`);
    svg.style.setProperty('height', `${size}px`);
  }
  const use = document.createElementNS(SVG, 'use');
  use.setAttribute('href', `/static/icons.svg#${name}`);
  svg.append(use);
  return svg;
}

export async function copyText(value) {
  try {
    await navigator.clipboard.writeText(value);
    return true;
  } catch {
    return false;
  }
}
