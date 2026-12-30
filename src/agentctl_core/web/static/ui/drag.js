// The one drag inside the page, for mouse, pen and finger alike. What is dragged stays where it
// is: a ghost follows the pointer, and the drop target under the pointer decides what happens.

import { loadCss } from '../kernel/css.js';

const THRESHOLD = { mouse: 6, other: 8 };
const RETURN_MS = 120;

let current = null; // a page has one pointer drag at a time

/**
 * @typedef {{id?: string, accepts: (kind: string) => boolean, zone: string,
 *   drop: (payload: any, ctx: import('../sdk/types.js').DropCtx) => any}} DropTarget
 * @typedef {{kind: string, payload: any, ghost?: () => Element, threshold?: number,
 *   targets?: DropTarget[], sdk?: any, onStart?: (at: {x: number, y: number}) => void,
 *   onMove?: (at: {x: number, y: number, target: DropTarget|null, el: Element|null,
 *     event: any}) => void,
 *   onEnd?: (result: {dropped: boolean, target?: DropTarget, el?: Element, x: number,
 *     y: number, cancelled: boolean}) => void}} DragOptions
 */

/** A target that throws, or whose zone is no selector, takes nothing. */
/** Targets whose failure was told already: a pointer move asks them many times a second. */
const told = new WeakSet();

/** What `ask` answers; false where it throws. */
function safely(target, ask) {
  try {
    return Boolean(ask());
  } catch (error) {
    if (!told.has(target)) console.error(`the drop target ${target.id} failed`, error);
    told.add(target);
    return false;
  }
}

function takes(target, el, kind) {
  return safely(target, () => target.accepts(kind) && el.matches(target.zone));
}

/**
 * Of the targets that take `kind`, the one for `el`. One that `yields` the kind stands back for
 * another on the same element, and one that takes whatever is dragged for one that names it.
 */
export function targetOn(targets, el, kind) {
  const on = targets.filter((one) => takes(one, el, kind));
  const stays = on.filter((one) => !safely(one, () => one.yields?.(kind)));
  // no kind is '', so a target that takes it takes everything
  return stays.find((one) => !safely(one, () => one.accepts(''))) ?? stays[0] ?? on[0] ?? null;
}

/** The documented marks of the place a drop landed in: `{ref?, group?, project?}`. */
export function placeOf(el) {
  const place = {};
  for (const name of ['ref', 'group', 'project']) {
    const value = el.closest?.(`[data-${name}]`)?.getAttribute(`data-${name}`);
    if (value) place[name] = value;
  }
  return place;
}

/** The elements at a point, topmost first; after a shape of an SVG, the groups it is in. */
function* elementsAt(x, y) {
  for (const el of document.elementsFromPoint(x, y)) {
    yield el;
    if (!('ownerSVGElement' in el) || !el.ownerSVGElement) continue;
    for (let up = el.parentElement; up && up !== el.ownerSVGElement; up = up.parentElement) {
      yield up;
    }
  }
}

/** What is under the point and takes this kind: the topmost element wins. */
function targetAt(drag, x, y) {
  for (const el of elementsAt(x, y)) {
    if (drag.layer.contains(el)) continue;
    const target = targetOn(drag.targets, el, drag.kind);
    if (target) return { target, el };
  }
  return null;
}

/** The ghost in its layer, standing where its source stands, or at the pointer. */
function buildGhost(drag) {
  const layer = document.createElement('div');
  layer.className = 'drag-layer';
  layer.setAttribute('aria-hidden', 'true');
  const holder = document.createElement('div');
  holder.className = 'drag-ghost';
  const fixed = { position: 'fixed', 'pointer-events': 'none' };
  for (const [name, value] of Object.entries({ ...fixed, inset: '0', 'z-index': '1000' })) {
    layer.style.setProperty(name, value);
  }
  const source = drag.ghost();
  const box = source.isConnected ? source.getBoundingClientRect() : null;
  const clone = /** @type {Element} */ (source.cloneNode(true));
  clone.removeAttribute('id');
  clone.removeAttribute('href');
  holder.append(clone);
  const at = box
    ? { left: `${box.left}px`, top: `${box.top}px`, width: `${box.width}px` }
    : { left: `${drag.origin.x}px`, top: `${drag.origin.y}px` };
  for (const [name, value] of Object.entries({ ...fixed, ...at, opacity: '0.55' })) {
    holder.style.setProperty(name, value);
  }
  layer.append(holder);
  document.body.append(layer);
  drag.layer = layer;
  drag.holder = holder;
  drag.centred = !box;
}

function moveGhost(drag, x, y) {
  const shift = `translate(${x - drag.origin.x}px, ${y - drag.origin.y}px)`;
  drag.holder.style.setProperty(
    'transform',
    drag.centred ? `${shift} translate(-50%, -50%)` : shift,
  );
}

function hover(drag, found) {
  if (found?.el === drag.over) return;
  drag.over?.classList.toggle('drop-over', false);
  drag.over = found?.el ?? null;
  drag.over?.classList.toggle('drop-over', true);
}

function frame(drag) {
  drag.frame = null;
  const { x, y } = drag.last;
  moveGhost(drag, x, y);
  const found = targetAt(drag, x, y);
  hover(drag, found);
  drag.onMove?.({ x, y, target: found?.target ?? null, el: found?.el ?? null, event: drag.event });
}

function begin(drag) {
  drag.active = true;
  loadCss('css/drag.css');
  document.body.dataset.dragging = drag.kind;
  globalThis.getSelection?.()?.removeAllRanges();
  buildGhost(drag);
  try {
    document.documentElement.setPointerCapture(drag.pointerId);
  } catch {
    // the pointer is gone already; its release still reaches the window
  }
  drag.onStart?.({ ...drag.origin });
}

/** The click that a browser sends after a drag belongs to the drag. */
function swallowClick(released) {
  const swallow = (event) => {
    event.preventDefault();
    event.stopPropagation();
  };
  const off = () => window.removeEventListener('click', swallow, true);
  const later = () => setTimeout(off);
  window.addEventListener('click', swallow, true);
  if (released) later();
  else {
    window.addEventListener('pointerup', later, { capture: true, once: true });
    window.addEventListener('pointerdown', off, { capture: true, once: true });
  }
}

/** A ghost that found no place goes back and fades. */
function sendBack(drag) {
  const still = globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  if (still) return drag.layer.remove();
  const { holder, layer } = drag;
  holder.style.setProperty(
    'transition',
    `transform ${RETURN_MS}ms ease-out, opacity ${RETURN_MS}ms`,
  );
  moveGhost(drag, drag.origin.x, drag.origin.y);
  holder.style.setProperty('opacity', '0');
  setTimeout(() => layer.remove(), RETURN_MS);
}

/** @param {any} drag @param {{found?: any, event?: any, cancelled?: boolean}} [how] */
function finish(drag, { found = null, event = null, cancelled = false } = {}) {
  if (current === drag) current = null;
  for (const [name, fn, options] of drag.listeners) window.removeEventListener(name, fn, options);
  if (!drag.active) return; // below the threshold it was a click or a tap, and is left alone
  if (drag.frame !== null) cancelAnimationFrame(drag.frame);
  hover(drag, null);
  delete document.body.dataset.dragging;
  try {
    document.documentElement.releasePointerCapture(drag.pointerId);
  } catch {
    // released with the pointer
  }
  swallowClick(event?.type === 'pointerup');
  const { x, y } = drag.last;
  if (found) {
    drag.layer.remove();
    const { target, el } = found;
    const ctx = { el, x, y, sdk: drag.sdk, event, kind: drag.kind, ...placeOf(el) };
    const failed = (error) => console.error(error);
    try {
      Promise.resolve(target.drop(drag.payload, ctx)).catch(failed);
    } catch (error) {
      failed(error);
    }
  } else sendBack(drag);
  drag.onEnd?.({
    dropped: Boolean(found),
    target: found?.target,
    el: found?.el,
    x,
    y,
    cancelled,
  });
}

function listenersOf(drag, native) {
  const mine = (event) => drag.pointerId === undefined || event.pointerId === drag.pointerId;
  const cancel = () => finish(drag, { cancelled: true });
  const move = (event) => {
    if (!mine(event)) return;
    if (drag.pointerId === undefined) drag.pointerId = event.pointerId;
    if (event.buttons === 0) return cancel(); // the release was missed
    const x = event.clientX;
    const y = event.clientY;
    if (!drag.active) {
      if (Math.hypot(x - drag.origin.x, y - drag.origin.y) <= drag.threshold) return;
      begin(drag);
    }
    drag.last = { x, y };
    drag.event = event;
    drag.frame ??= requestAnimationFrame(() => frame(drag));
  };
  const up = (event) => {
    if (!mine(event)) return;
    if (!drag.active) return finish(drag);
    drag.last = { x: event.clientX, y: event.clientY };
    const found = targetAt(drag, event.clientX, event.clientY);
    finish(drag, { found, event });
  };
  const other = (event) => {
    if (drag.pointerId === undefined || event.pointerId !== drag.pointerId) cancel();
  };
  const escape = (event) => {
    if (event.key !== 'Escape') return;
    if (drag.active) {
      event.preventDefault();
      event.stopPropagation();
    }
    cancel();
  };
  const refuse = (event) => event.preventDefault();
  const held = (event) => drag.active && event.preventDefault();
  const list = [
    ['pointermove', move, true],
    ['pointerup', up, true],
    ['pointercancel', (event) => mine(event) && cancel(), true],
    ['pointerdown', other, true],
    ['keydown', escape, true],
    ['blur', cancel, false],
    ['selectstart', refuse, true],
    ['touchmove', held, { capture: true, passive: false }],
  ];
  // a link or an image would otherwise start the browser's own drag and take the pointer
  if (!native) {
    const stop = (event) => {
      event.preventDefault();
      event.stopPropagation();
    };
    list.push(['dragstart', stop, true]);
  }
  return list;
}

/**
 * Follow a pointer that went down (or a `dragstart` that the browser raised) and, once it has
 * moved past the threshold, drag a ghost of what it took.
 * @param {any} ev a pointerdown or a dragstart event @param {DragOptions} options
 * @returns {void}
 */
export function startDrag(ev, options) {
  if (ev.button > 0) return;
  const native = ev.type === 'dragstart';
  if (native) {
    ev.preventDefault();
    // a finger does not drag what only declares itself draggable: it swipes
    if (ev.sourceCapabilities?.firesTouchEvents) return;
  }
  if (current) finish(current, { cancelled: true });
  const source = ev.target.closest?.('[data-ref], [data-gid], a, button') ?? ev.target;
  const origin = { x: ev.clientX, y: ev.clientY };
  // the browser has applied its own threshold before it raises dragstart
  const usual = native ? 0 : THRESHOLD[ev.pointerType === 'mouse' ? 'mouse' : 'other'];
  const drag = {
    ...options,
    ghost: options.ghost ?? (() => source),
    threshold: options.threshold ?? usual,
    targets: options.targets ?? [],
    pointerId: ev.pointerId,
    origin,
    last: origin,
    event: ev,
    active: false,
    frame: null,
    over: null,
    listeners: [],
  };
  drag.listeners = listenersOf(drag, native);
  for (const [name, fn, how] of drag.listeners) window.addEventListener(name, fn, how);
  current = drag;
}
