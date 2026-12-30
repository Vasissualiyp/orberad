// The pointer on the workspaces page: what starts a drag here (pane headers, palette tiles, the
// rail's buttons), the preview that follows every drag, what a drop on the workspace does, and
// Shift or middle clicks that open beside.

import { focusInto } from './chrome.js';

const KINDS = new Set(['agent', 'group', 'ws-pane', 'ws-type']);
// what a tile's finger must travel downwards before it is a drag and not a swipe of the strip
const TAKE_PX = 6;

export const accepts = (kind) => KINDS.has(kind);

let current = null; // the page that is mounted

/** The drop of core.drop_targets. @param {any} payload @param {any} ctx */
export function drop(payload, ctx) {
  if (current?.shown()) current.drop(ctx.kind, payload, ctx.x, ctx.y);
}

/** The preview follows any accepted drag: the controller says whether it is over the area. */
function watch(page) {
  const { area } = page;
  let kind = null;
  let last = null;
  let frame = null;

  function paint() {
    frame = null;
    const view = page.view();
    if (!kind || !view) return;
    const over = area.matches('.drop-over') || area.querySelector(':scope > .ws-veil.drop-over');
    const hit = over ? view.hitAt(last.clientX, last.clientY) : null;
    const plan = hit ? page.plan(kind, hit) : null;
    view.showPreview(plan, hit);
  }

  function moved(event) {
    last = event;
    frame ??= requestAnimationFrame(paint);
  }

  function stop() {
    if (!kind) return;
    kind = null;
    window.removeEventListener('pointermove', moved, true);
    if (frame !== null) cancelAnimationFrame(frame);
    frame = null;
    delete area.dataset.dragging;
    page.view()?.showPreview(null);
    page.view()?.setVeil(false);
    page.dragEnded();
  }

  function check() {
    const now = document.body.dataset.dragging;
    if (!now || !accepts(now) || !page.shown() || !page.canArrange()) return stop();
    if (kind) return;
    kind = now;
    area.dataset.dragging = kind;
    // over a graph or a message box too: always for panes and types, in edit mode for all
    page.view()?.setVeil(kind.startsWith('ws-') || page.editing());
    window.addEventListener('pointermove', moved, true);
  }

  const observer = new MutationObserver(check);
  observer.observe(document.body, { attributes: true, attributeFilter: ['data-dragging'] });
  return () => {
    observer.disconnect();
    stop();
  };
}

/** A finger on a tile starts a drag only when it goes down; sideways it scrolls the strip. */
function takeDownwards(event, start) {
  const done = () => {
    window.removeEventListener('pointermove', move, true);
    window.removeEventListener('pointerup', done, true);
    window.removeEventListener('pointercancel', done, true);
  };
  function move(next) {
    if (next.pointerId !== event.pointerId) return;
    const dx = Math.abs(next.clientX - event.clientX);
    const dy = next.clientY - event.clientY;
    if (Math.max(dx, Math.abs(dy)) < TAKE_PX) return;
    done();
    if (dy > dx) start();
  }
  window.addEventListener('pointermove', move, true);
  window.addEventListener('pointerup', done, true);
  window.addEventListener('pointercancel', done, true);
}

/**
 * @param {{area: HTMLElement, palette: HTMLElement, sdk: any, view: () => any,
 *   shown: () => boolean, canArrange: () => boolean, editing: () => boolean,
 *   plan: (kind: string, hit: any) => any, dragEnded: () => void,
 *   drop: (kind: string, payload: any, x: number, y: number) => void,
 *   dragged: (item: any) => void, openBeside: (ref: string) => void, paneDrag: (id: string) => any,
 *   typeDrag: (type: string) => any}} page `shown` is true while its route is
 * @returns {() => void} detaches
 */
export function attach(page) {
  current = page;
  const { area, palette, sdk } = page;
  const unwatch = watch(page);

  function start(kind, payload, event, ghost) {
    page.dragged({ kind, payload });
    sdk.dnd.start(kind, payload, event, { ghost: ghost && (() => ghost) });
  }

  function paneDown(event) {
    const header = event.target.closest('.wsp-h');
    if (!header || event.button !== 0 || !page.canArrange()) return;
    const control = event.target.closest('button, input, select, textarea, a');
    if (control && !control.matches('.wsp-grip')) return;
    const id = header.closest('.wsp').dataset.pid;
    start('ws-pane', page.paneDrag(id), event, header);
  }

  function tileDown(event) {
    const tile = event.target.closest('.ws-tile');
    if (!tile || tile.getAttribute('aria-disabled') === 'true' || event.button !== 0) return;
    const go = () => start('ws-type', page.typeDrag(tile.dataset.type), event);
    if (event.pointerType === 'touch') takeDownwards(event, go);
    else go();
  }

  // the rail stays a plain tap target for a finger
  function railDown(event) {
    const link = event.target.closest?.('.rail .nav-item[data-page]');
    if (!link || event.button !== 0 || event.pointerType === 'touch') return;
    const payload = page.shown() && page.canArrange() && page.typeDrag(link.dataset.page);
    if (payload) start('ws-type', payload, event);
  }

  /** Shift or the middle button on an agent in a panel opens it beside. */
  function beside(event) {
    const asked = event.type === 'click' ? event.shiftKey : event.button === 1;
    const held = event.target.closest?.('.wsp:not([data-type="chat"]) .wsp-b [data-ref]');
    if (!asked || !held || held.closest('.graph-svg') || !page.canArrange()) return;
    if (event.target.closest('button, input, select, textarea, label')) return;
    if (sdk.state.get().ui.picked.length) return; // there Shift picks a range
    event.preventDefault();
    event.stopPropagation();
    if (event.type !== 'mousedown') page.openBeside(held.dataset.ref);
  }

  /** A click on a header hands the keys to what the pane shows. */
  function headed(event) {
    const header = event.target.closest('.wsp-h');
    if (header && !event.target.closest('button, input')) focusInto(header.closest('.wsp'));
  }

  const besides = ['click', 'auxclick', 'mousedown'];
  for (const name of besides) area.addEventListener(name, beside, true);
  area.addEventListener('pointerdown', paneDown);
  area.addEventListener('click', headed);
  palette.addEventListener('pointerdown', tileDown);
  document.addEventListener('pointerdown', railDown);
  return () => {
    unwatch();
    for (const name of besides) area.removeEventListener(name, beside, true);
    area.removeEventListener('pointerdown', paneDown);
    area.removeEventListener('click', headed);
    palette.removeEventListener('pointerdown', tileDown);
    document.removeEventListener('pointerdown', railDown);
    if (current === page) current = null;
  };
}
