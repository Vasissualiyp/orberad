// The dividers between the panes: one per split, placed like the panes and keyed by the split's path.
// A drag moves only the two slots beside it; the tree is changed by the caller.

import { h } from '../kernel/dom.js';
import * as tree from './tree.js';

const STEP = 0.02;
const BIG_STEP = 0.08;
const KEYS = { ArrowLeft: -1, ArrowUp: -1, ArrowRight: 1, ArrowDown: 1 };

/** Every split with its rectangle in percent of the area: [path, node, rect]. */
function splits(node, path, { x, y, w, h: height }, out = []) {
  if (node?.type !== 'split') return out;
  out.push([path, node, { x, y, w, h: height }]);
  const across = node.dir === 'h';
  const first = (across ? w : height) * node.ratio;
  const a = across ? { x, y, w: first, h: height } : { x, y, w, h: first };
  const b = across
    ? { x: x + first, y, w: w - first, h: height }
    : { x, y: y + first, w, h: height - first };
  splits(node.a, [...path, 'a'], a, out);
  return splits(node.b, [...path, 'b'], b, out);
}

/** The share of the run that the slot before this divider has. */
function before(root, path) {
  const run = tree.runOf(root, path);
  const inside = (slot) => [...path, 'a'].every((part, i) => slot.path[i] === part);
  return run.slots.findLast(inside).size;
}

/**
 * @param {HTMLElement} area
 * @param {{onDivider: (path: string[], delta: number, done: boolean) => void,
 *   onEqualize: (path: string[]) => void, canWrite: () => boolean,
 *   live: (root: any) => void}} cb `live` re-places the panes while a divider moves
 */
export function createDividers(area, cb) {
  const els = new Map(); // path as a string -> element
  let root = null;
  let drag = null;

  function end() {
    const done = drag;
    drag = null;
    delete area.dataset.divider;
    delete done.div.dataset.drag;
    try {
      done.div.releasePointerCapture(done.pid);
    } catch {
      // gone with the pointer
    }
    return done;
  }

  function cancel() {
    if (!drag) return;
    const done = end();
    if (done.moved) cb.live(done.root);
    cb.onDivider(done.path, 0, true);
  }

  function finish(div) {
    if (drag?.div !== div) return;
    const done = end();
    if (done.moved) cb.onDivider(done.path, done.delta, true);
  }

  /** The pixels of the run that this divider belongs to: what a share of it is measured in. */
  function runPixels(path) {
    const { top, dir } = tree.runOf(root, path);
    const [, , rect] = splits(root, [], { x: 0, y: 0, w: 100, h: 100 }).find(
      ([p]) => p.join('') === top.join(''),
    );
    const style = getComputedStyle(area);
    const box = area.getBoundingClientRect();
    const pad = (a, b) => (parseFloat(style[a]) || 0) + (parseFloat(style[b]) || 0);
    const size =
      dir === 'h'
        ? box.width - pad('paddingLeft', 'paddingRight')
        : box.height - pad('paddingTop', 'paddingBottom');
    return (size * (dir === 'h' ? rect.w : rect.h)) / 100 || 1;
  }

  function start(div, path, event) {
    if (!cb.canWrite() || (event.button !== 0 && event.pointerType === 'mouse')) return;
    event.preventDefault();
    div.focus({ preventScroll: true });
    try {
      div.setPointerCapture(event.pointerId);
    } catch {
      // a synthetic pointer
    }
    const across = div.dataset.dir === 'h';
    drag = { div, path, across, pid: event.pointerId, root, total: runPixels(path), delta: 0 };
    Object.assign(drag, { at: across ? event.clientX : event.clientY, moved: false });
    area.dataset.divider = '';
    div.dataset.drag = '';
  }

  function move(div, event) {
    if (drag?.div !== div) return;
    const px = (drag.across ? event.clientX : event.clientY) - drag.at;
    if (!px && !drag.moved) return;
    drag.delta = px / drag.total;
    drag.moved = true;
    drag.copy = tree.moveDivider(drag.root, drag.path, drag.delta);
    cb.live(drag.copy);
    cb.onDivider(drag.path, drag.delta, false);
  }

  function key(path, event) {
    if (!cb.canWrite()) return;
    const step = event.shiftKey ? BIG_STEP : STEP;
    let delta = null;
    if (Object.hasOwn(KEYS, event.key)) delta = KEYS[event.key] * step;
    else if (event.key === 'Home') delta = -1;
    else if (event.key === 'End') delta = 1;
    if (delta === null) return;
    event.preventDefault();
    event.stopPropagation();
    const copy = tree.moveDivider(root, path, delta);
    if (copy === root) return;
    cb.live(copy);
    cb.onDivider(path, delta, true);
  }

  function make(path, dir) {
    const div = h('div', {
      class: 'wsd',
      role: 'separator',
      'aria-orientation': dir === 'h' ? 'vertical' : 'horizontal',
      'aria-label': dir === 'h' ? 'Resize the columns' : 'Resize the rows',
      'aria-valuemin': '0',
      'aria-valuemax': '100',
    });
    div.dataset.path = path.join('');
    div.addEventListener('pointerdown', (e) => start(div, path, e));
    div.addEventListener('pointermove', (e) => move(div, e));
    for (const name of ['pointerup', 'lostpointercapture']) {
      div.addEventListener(name, () => finish(div));
    }
    // a drag the browser takes away is put back, as Escape does
    div.addEventListener('pointercancel', () => drag?.div === div && cancel());
    div.addEventListener('dblclick', (e) => {
      if (!cb.canWrite()) return;
      e.preventDefault();
      cb.onEqualize(path);
    });
    div.addEventListener('keydown', (e) => key(path, e));
    return div;
  }

  function render(next) {
    root = next;
    const write = cb.canWrite();
    const found = splits(root, [], { x: 0, y: 0, w: 100, h: 100 });
    const wanted = new Set(found.map(([path]) => path.join('')));
    for (const [name, div] of els) {
      if (wanted.has(name)) continue;
      div.remove();
      els.delete(name);
    }
    for (const [path, node, rect] of found) {
      const name = path.join('');
      let div = els.get(name);
      if (!div) {
        div = make(path, node.dir);
        els.set(name, div);
        area.append(div);
      }
      div.dataset.dir = node.dir;
      div.setAttribute('aria-orientation', node.dir === 'h' ? 'vertical' : 'horizontal');
      const across = node.dir === 'h';
      const place = {
        x: across ? rect.x + rect.w * node.ratio : rect.x,
        y: across ? rect.y : rect.y + rect.h * node.ratio,
        w: across ? 0 : rect.w,
        h: across ? rect.h : 0,
      };
      for (const [side, value] of Object.entries(place)) div.style.setProperty(`--${side}`, value);
      div.setAttribute('aria-valuenow', String(Math.round(before(root, path) * 100)));
      div.tabIndex = write ? 0 : -1;
      div.classList.toggle('inert', !write);
    }
  }

  const escape = (event) => {
    if (event.key !== 'Escape' || !drag) return;
    event.preventDefault();
    event.stopPropagation();
    cancel();
  };
  document.addEventListener('keydown', escape, true);

  return {
    render,
    /** The tree to draw: the dragged one while a divider is held, unless the tree changed shape. */
    hold(next) {
      if (!drag) return next;
      if (tree.sameShape(next, drag.root)) return drag.copy ?? next;
      cancel();
      return next;
    },
    destroy() {
      if (drag) end();
      document.removeEventListener('keydown', escape, true);
      for (const div of els.values()) div.remove();
      els.clear();
    },
  };
}
