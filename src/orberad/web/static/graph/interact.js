// Pointer handling of one graph: tap, pan, pinch, box selection, long press, the double tap that
// lets a finger move a circle, and the start of drags.

import { setPicked, togglePick } from '../actions/pick.js';
import { loadCss } from '../kernel/css.js';
import { h } from '../kernel/dom.js';
import { createLongPress } from '../ui/gesture.js';
import { pinch, worldToScreen, zoomAt } from './camera.js';
import { createDoubleTap } from './doubletap.js';
import { createDrags, mayDrag, worldAt } from './drags.js';
import { BASE_KINDS } from './layerapi.js';
import { openGraphMenu } from './menus.js';
import { renameProject, toggleFold } from './projects.js';

const WHEEL = 0.0015;
const PINCH_WHEEL = 0.01; // a trackpad pinch comes as a wheel with small steps
const LINE_PX = 16;
const SLOP = { mouse: 6, other: 8 };
const DOUBLE = { ms: 350, px: 24 };
const ARM_MS = 2500;

const usable = (found, item) =>
  found.kind === 'empty' || BASE_KINDS.has(found.kind) || typeof item.tap === 'function';

/**
 * What is under the pointer: a node, a project (with its master's `ref`), a circle, something of
 * a layer's own, or nothing.
 */
function thingAt(view, x, y, purpose) {
  const at = worldAt(view, x, y);
  const { projects } = view.model();
  const mine = purpose === 'press' ? usable : (found) => usable(found, {});
  const found = view.hit(at.x, at.y, { purpose }, mine);
  if (found?.kind === 'agent') {
    const master = [...projects.values()].find((p) => p.master === found.id);
    if (master) return { kind: 'project', id: master.id, ref: found.id };
    return { kind: 'node', id: found.id, ref: found.id };
  }
  if (found?.kind === 'project') return { kind: 'project', id: found.id, ref: null };
  if (found?.kind === 'group') return { kind: 'circle', id: found.id };
  if (found && found.kind !== 'empty') {
    return { kind: 'own', id: String(found.id), found: found.found, layer: found.layer };
  }
  return { kind: 'empty', id: '' };
}

/** What a menu is about: what the event went to, or what lies under it. */
function menuThing(view, event) {
  const el = /** @type {Element} */ (event.target).closest('.nd, .pj, .gc, [data-label]');
  if (!el) return thingAt(view, event.clientX, event.clientY, 'menu');
  const gid = el.getAttribute('data-gid') ?? el.getAttribute('data-label');
  if (gid) return { kind: 'circle', id: gid };
  const pid = el.getAttribute('data-pid');
  const ref = el.getAttribute('data-ref');
  return pid ? { kind: 'project', id: pid, ref } : { kind: 'node', id: ref, ref };
}

/** Put a reference into the open message box, or on the clipboard when there is none. */
function refer(sdk, ref) {
  const card = sdk.state.get().fleet.cards[ref];
  if (!card) return;
  const data = { kind: 'agent', payload: { ref, sid: card.sid }, handled: false };
  sdk.events.emit('composer.insert', data);
  if (data.handled) {
    // a click with Shift goes on in the box, where it was put
    const boxes = [...document.querySelectorAll('.chat-composer textarea, textarea.new-prompt')];
    /** @type {HTMLElement|undefined} */ (boxes.find((box) => box.clientWidth))?.focus();
    return;
  }
  const token = `@agent:${card.sid}`;
  sdk.ui.copy(token);
  sdk.ui.toast(`Copied ${token}`);
}

/**
 * Tells a layer when a mouse or a pen without buttons comes over a thing of its own, moves to
 * another, or leaves; at most once a frame.
 */
function createHover(view) {
  let over = null; // the hit whose layer was told last
  let seen = null; // the latest move that waits for its frame
  let waiting = null;
  const mine = (found, item) =>
    found.kind === 'empty' || BASE_KINDS.has(found.kind) || typeof item.hover === 'function';

  function set(next, event) {
    const same = (a, b) => a.layer === b.layer && a.kind === b.kind && a.id === b.id;
    if (over === next || (over && next && same(over, next))) return;
    // one that keeps the pointer hears of the next thing at once, the one that loses it of nothing
    if (over && over.layer !== next?.layer) view.call(over.layer, 'hover', null, event);
    if (next) view.call(next.layer, 'hover', next.found, event);
    over = next;
  }

  function now() {
    waiting = null;
    const at = worldAt(view, seen.clientX, seen.clientY);
    const got = view.hit(at.x, at.y, { purpose: 'press' }, mine);
    const own = got && got.kind !== 'empty' && !BASE_KINDS.has(got.kind);
    set(own ? got : null, seen);
  }

  const stop = () => {
    cancelAnimationFrame(waiting);
    waiting = null;
  };

  return {
    move(event) {
      if (event.pointerType === 'touch' || event.buttons || !view.hovers()) return;
      seen = event;
      waiting ??= requestAnimationFrame(now);
    },
    leave(event) {
      if (event.pointerType === 'touch') return;
      stop();
      set(null, event);
    },
    stop,
  };
}

const buzz = () => globalThis.navigator?.vibrate?.(10);

/** @param {any} view what createGraph exposes @returns {() => void} removes it */
export function installInteract(view) {
  loadCss('css/graph-drag.css');
  const { svg, el, sdk } = view;
  const drags = createDrags(view);
  const press = createLongPress();
  const hover = createHover(view);
  const points = new Map(); // pointer id -> {x, y} of the pointers down on the graph
  let gesture = null; // what the first pointer is doing
  let last = null; // the tap before: {key, x, y, t}
  let later = null; // a tap that waits to see whether a second one follows
  let lapse = null;
  let kind = 'mouse';

  const element = (key) => {
    const [type, id] = key.split(' ');
    const attr = type === 'circle' ? 'data-gid' : 'data-pid';
    return svg.querySelector(`[${attr}="${CSS.escape(id)}"]`);
  };
  const arming = createDoubleTap({
    gap: DOUBLE.ms,
    dist: DOUBLE.px,
    armMs: ARM_MS,
    onChange(now, before) {
      if (before) element(before)?.removeAttribute('data-armed');
      if (now) element(now)?.setAttribute('data-armed', '');
      const [type, id] = now?.split(' ') ?? [];
      view.setArmed(now ? { kind: type === 'circle' ? 'group' : 'project', id } : null);
    },
  });

  const local = (x, y) => {
    const box = svg.getBoundingClientRect();
    return { x: x - box.left, y: y - box.top };
  };

  function twice(key, event) {
    const { timeStamp: t, clientX: x, clientY: y } = event;
    const second =
      last?.key === key &&
      t - last.t <= DOUBLE.ms &&
      Math.hypot(x - last.x, y - last.y) <= DOUBLE.px;
    last = second ? null : { key, x, y, t };
    return second;
  }

  function tap(thing, event) {
    // a layer's own thing: the layer hears of it, and the graph does nothing
    if (thing.kind === 'own') {
      last = null;
      return view.call(thing.layer, 'tap', thing.found, event);
    }
    const second = twice(`${thing.kind} ${thing.id}`, event);
    const touch = event.pointerType === 'touch';
    const { ref, id } = thing;
    if (thing.kind === 'empty' || thing.kind === 'circle') {
      view.select(null);
      if (second && thing.kind === 'empty') view.fit();
      return;
    }
    if (event.shiftKey) return ref && (view.split ? view.split(ref) : refer(sdk, ref));
    if (event.ctrlKey || event.metaKey) return ref && view.select(ref, true);
    if (touch && thing.kind === 'node' && sdk.state.get().ui.picked.length) {
      return togglePick(sdk, ref);
    }
    if (thing.kind === 'project' && second && !touch) return renameProject(view, id, event);
    view.select(id);
    if (!ref) return;
    // a finger's second tap arms a rhombus, so its chat waits for one
    if (touch && thing.kind === 'project') later = setTimeout(() => view.open(ref), DOUBLE.ms);
    else view.open(ref);
  }

  function drawBox(event) {
    const at = local(event.clientX, event.clientY);
    const from = gesture.from;
    const box = {
      left: Math.min(at.x, from.x),
      top: Math.min(at.y, from.y),
      width: Math.abs(at.x - from.x),
      height: Math.abs(at.y - from.y),
    };
    gesture.box ??= el.appendChild(h('div', { class: 'box-select', 'aria-hidden': 'true' }));
    for (const [name, value] of Object.entries(box)) {
      gesture.box.style.setProperty(name, `${value + (name === 'top' ? svg.offsetTop : 0)}px`);
    }
    gesture.area = box;
  }

  function boxed() {
    const { left, top, width, height } = gesture.area;
    const inside = [...view.model().nodes.values()].filter((node) => {
      const at = worldToScreen(view.camera(), node.x, node.y);
      return at.x >= left && at.x <= left + width && at.y >= top && at.y <= top + height;
    });
    const refs = inside.map((node) => node.ref);
    if (refs.length) setPicked(sdk, [...sdk.state.get().ui.picked, ...refs]);
  }

  function end() {
    press.cancel();
    gesture?.box?.remove();
    gesture = null;
  }

  function pinchStep(id, next) {
    const [a, b] = [...points.keys()];
    const before = [points.get(a), points.get(b)];
    points.set(id, next);
    view.setCamera(pinch(view.camera(), before[0], before[1], points.get(a), points.get(b)));
  }

  function move(event) {
    if (!points.has(event.pointerId)) return;
    const next = local(event.clientX, event.clientY);
    if (points.size > 1) return pinchStep(event.pointerId, next);
    points.set(event.pointerId, next);
    if (!gesture) return;
    press.move(next.x, next.y);
    const slop = SLOP[event.pointerType === 'mouse' ? 'mouse' : 'other'];
    const dx = next.x - gesture.from.x;
    const dy = next.y - gesture.from.y;
    if (!gesture.moved && Math.hypot(dx, dy) <= slop) return;
    gesture.moved = true;
    if (gesture.mode === 'box') drawBox(event);
    else if (gesture.mode === 'pan') {
      const { camera } = gesture;
      view.setCamera({ x: camera.x + dx, y: camera.y + dy, k: camera.k });
    }
  }

  function up(event) {
    if (!points.delete(event.pointerId) || !gesture || points.size) return;
    const { thing, moved, mode, armKey } = gesture;
    const cancelled = event.type === 'pointercancel';
    const held = press.end(cancelled ? undefined : event.timeStamp);
    if (event.pointerType === 'touch' && !cancelled) {
      const circle = thing.kind === 'circle';
      arming.up(armKey, event.clientX, event.clientY, event.timeStamp, moved, circle);
      clearTimeout(lapse);
      lapse = setTimeout(() => arming.tick(performance.now()), ARM_MS + 50);
    }
    if (mode === 'box' && moved) boxed();
    else if (!moved && !held && !cancelled) tap(thing, event);
    end();
  }

  function down(event) {
    kind = event.pointerType;
    if (event.button > 0) return;
    // the fold toggle and a folded circle's badge take their own clicks
    if (/** @type {Element} */ (event.target).closest('.pj-fold, .gc .count')) return;
    clearTimeout(later);
    points.set(event.pointerId, local(event.clientX, event.clientY));
    if (points.size > 1) {
      press.cancel();
      if (gesture) Object.assign(gesture, { moved: true, mode: 'pinch' });
      return;
    }
    const thing = thingAt(view, event.clientX, event.clientY, 'press');
    const from = points.get(event.pointerId);
    gesture = { thing, from, camera: view.camera(), moved: false, mode: 'pan', armKey: null };
    const ground = thing.kind === 'empty' || thing.kind === 'own';
    const free = ground || thing.kind === 'circle';
    if (free && (event.ctrlKey || event.metaKey)) gesture.mode = 'box';
    else if (thing.kind === 'node') {
      if (drags.start(event, thing)) gesture.mode = 'drag';
    } else if (!ground) {
      let armed = event.pointerType !== 'touch';
      if (!armed && mayDrag(sdk)) {
        gesture.armKey = `${thing.kind} ${thing.id}`;
        const said = arming.down(gesture.armKey, event.clientX, event.clientY, event.timeStamp);
        armed = said.drag;
        if (said.fresh) buzz();
      }
      if (armed && drags.start(event, thing)) gesture.mode = 'drag';
    }
    if (ground && event.pointerType === 'touch') arming.release();
    if (thing.kind === 'node' && event.pointerType === 'touch') {
      arming.release();
      const pick = () => {
        buzz();
        togglePick(sdk, thing.ref);
      };
      press.start(from.x, from.y, pick, event.timeStamp);
    }
  }

  function wheel(event) {
    event.preventDefault();
    const unit = event.deltaMode === 1 ? LINE_PX : 1;
    const factor = Math.exp(-event.deltaY * unit * (event.ctrlKey ? PINCH_WHEEL : WHEEL));
    const at = local(event.clientX, event.clientY);
    view.setCamera(zoomAt(view.camera(), factor, at.x, at.y));
  }

  function menu(event) {
    event.preventDefault();
    const thing = menuThing(view, event);
    // a long press on a node selects it, and on one that is armed it is about to move
    // one raised by the `.` key is not the browser's own
    const finger = event.isTrusted && kind === 'touch';
    if (finger && (thing.kind === 'node' || arming.armed())) return;
    openGraphMenu(view, { x: event.clientX, y: event.clientY }, thing, event);
  }

  function click(event) {
    const pid = /** @type {Element} */ (event.target).closest('.pj-fold')?.getAttribute('data-pid');
    if (pid && mayDrag(sdk)) toggleFold(view, pid);
  }

  const listeners = [
    [svg, 'pointerdown', down],
    [window, 'pointermove', move],
    [window, 'pointerup', up],
    [window, 'pointercancel', up],
    [svg, 'wheel', wheel, { passive: false }],
    [svg, 'contextmenu', menu],
    [svg, 'click', click],
    [svg, 'pointermove', hover.move],
    [svg, 'pointerleave', hover.leave],
  ];
  for (const [target, name, fn, how] of listeners) target.addEventListener(name, fn, how);

  return () => {
    for (const [target, name, fn, how] of listeners) target.removeEventListener(name, fn, how);
    clearTimeout(later);
    clearTimeout(lapse);
    hover.stop();
    end();
    arming.release();
    drags.destroy();
  };
}
