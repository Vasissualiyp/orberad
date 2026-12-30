// What a graph's layers are asked (where a point is, what shape a group takes) and what they are
// given (the camera, room for an overlay, the keys, a claim on the groups, the drag). Every call
// into a layer is in a try, and what a layer answers is checked before the base believes it.

import { grabKeys } from '../kernel/keygrab.js';
import { zoomAt } from './camera.js';
import { fitView } from './layout.js';

/** The kinds a hit answers that are the base's own; any other kind belongs to the layer. */
export const BASE_KINDS = new Set(['agent', 'project', 'group']);
const SIDES = ['left', 'right', 'top', 'bottom'];
const logged = new Set();

function failed(layer, what, error) {
  const key = `${layer.item.id} ${what}`;
  if (logged.has(key)) return;
  logged.add(key);
  console.warn(`graph layer ${layer.item.id} failed in ${what}`, error);
}

/** A layer's function, if it has one; undefined when it throws. */
function ask(layer, name, ...args) {
  if (typeof layer.item[name] !== 'function') return undefined;
  try {
    const answer = layer.item[name](...args);
    // nothing here is awaited: a promise is no answer, and its rejection must not be loose
    answer?.then?.(null, (error) => failed(layer, name, error));
    return answer;
  } catch (error) {
    failed(layer, name, error);
    return undefined;
  }
}

const known = {
  agent: (model, id) => model.nodes.has(id) || [...model.projects.values()].some(byMaster(id)),
  project: (model, id) => model.projects.has(id),
  group: (model, id) => model.circles.has(id),
};

function byMaster(ref) {
  return (project) => project.master === ref;
}

/** A hit's answer as far as the base can use it; null: nothing, ask the next layer. */
function answerOf(found, model) {
  if (!found || typeof found !== 'object' || typeof found.kind !== 'string') return null;
  if (found.kind === 'empty') return found;
  if (BASE_KINDS.has(found.kind)) return known[found.kind](model, found.id) ? found : null;
  return found;
}

function boxOf(answer) {
  if (!answer || typeof answer !== 'object') return null;
  const { x, y, w, h } = answer;
  const fine = [x, y, w, h].every(Number.isFinite) && w > 0 && h > 0;
  return fine ? { x, y, w, h } : null;
}

/** Where agent `ref` is drawn: its node, its rhombus, or the folded circle that holds it. */
export function anchorOf(model, ref) {
  const at = (kind, item, rad) =>
    item && Number.isFinite(item.x) ? { id: item.id, kind, x: item.x, y: item.y, rad } : null;
  const node = model.nodes.get(ref);
  if (node) return at('agent', node, node.rad);
  const master = [...model.projects.values()].find(byMaster(ref));
  if (master) return at('project', master, master.rad);
  const held = model.held?.get(ref);
  if (held?.kind === 'project') {
    const project = model.projects.get(held.id);
    return at('project', project, project?.rad);
  }
  const circle = held && model.circles.get(held.id);
  return at('group', circle, circle?.r);
}

const freezeAt = (value) => (value ? Object.freeze({ ...value }) : null);

/**
 * @param {{item: any, g: SVGGElement, ctx?: any}[]} layers by z
 * @param {object} host the view's own: `el`, `svg`, `model()`, `camera()`, `measure()` (the size,
 *   or null while there is none), `setCamera(camera, how)`, `fitAll()`, `places()`, `ghost()`,
 *   `paint()`, `asked()`, `taken()` (the room the base's own overlays take)
 */
export function createLayerApi(layers, host) {
  const insets = new Map(); // "layer id" -> {layer, sides}
  let claims = []; // layers that claim the groups, the latest last
  let drag = null;
  let armed = null; // {kind, id}: the group or project that the next touch moves
  let grab = null; // {layer, off}
  let dead = false;

  const shapeFor = (gid, context) => {
    for (let i = layers.length - 1; i >= 0; i -= 1) {
      if (typeof layers[i].item.shape !== 'function') continue;
      const box = boxOf(ask(layers[i], 'shape', context(layers[i]), gid));
      if (box) return box;
    }
    return null;
  };

  function groupBox(gid, context) {
    const circle = host.model().circles.get(gid);
    if (dead || !circle) return null;
    const place = Number.isFinite(circle.x) ? circle : host.places().get(gid);
    const round = place && { x: place.x, y: place.y, w: 2 * place.r, h: 2 * place.r };
    return shapeFor(gid, context) ?? round ?? null;
  }

  /** The room that a fit and a reveal leave free: per side the largest of all. */
  function leave() {
    const out = { left: 0, right: 0, top: 0, bottom: 0 };
    for (const sides of [...host.taken(), ...[...insets.values()].map((one) => one.sides)]) {
      for (const side of SIDES) {
        const px = sides?.[side];
        if (Number.isFinite(px) && px > out[side]) out[side] = px;
      }
    }
    return out;
  }

  function claim(layer, on) {
    if (on && claims.at(-1) === layer) return;
    const before = claims.length > 0;
    claims = claims.filter((one) => one !== layer);
    if (on) {
      const other = claims.at(-1)?.item.id;
      if (other) {
        const mine = layer.item.id;
        console.warn(`graph groups are claimed by ${other} and by ${mine}; the latest is ${mine}`);
      }
      claims.push(layer);
    }
    if (before === claims.length > 0) return;
    if (claims.length) host.svg.setAttribute('data-groups', 'claimed');
    else host.svg.removeAttribute('data-groups');
    host.paint();
  }

  function setInset(layer, id, sides) {
    const key = `${layer.item.id}\u0000${id}`;
    if (!sides || typeof sides !== 'object') insets.delete(key);
    else insets.set(key, { layer, sides: { ...sides } });
  }

  function takeKeys(layer, fn) {
    if (typeof fn !== 'function') return () => {};
    const off = grabKeys(host.el, (event) => fn(event));
    grab = { layer, off };
    return off;
  }

  function drop(layer) {
    if (grab?.layer === layer) {
      grab.off({ tell: true });
      grab = null;
    }
    claim(layer, false);
    for (const [key, one] of insets) if (one.layer === layer) insets.delete(key);
  }

  const api = {
    leave,
    claimed: () => claims.length > 0,

    /** Every group's place as `{x, y, r}` or, where a layer draws it otherwise, `{x, y, w, h}`. */
    boxes(context) {
      const shaped = layers.some((layer) => typeof layer.item.shape === 'function');
      const places = host.places();
      if (!shaped) return [...places.values()];
      return [...places].map(([gid, place]) => shapeFor(gid, context) ?? place);
    },

    /** Fit every group, or only those named. */
    fit(gids, context) {
      if (gids === undefined) return host.fitAll();
      const size = Array.isArray(gids) && host.measure();
      if (!size) return;
      const boxes = gids
        .map((gid) => shapeFor(gid, context) ?? host.places().get(gid))
        .filter(Boolean);
      if (!boxes.length) return;
      const how = { leave: leave(), maxK: host.maxK?.() };
      host.setCamera(fitView(boxes, size.w, size.h, how), { fit: false });
    },

    /**
     * What lies at a point of the world; the topmost layer answers first. `accept` passes over
     * answers that the asker cannot use. A layer's own thing comes with the `layer`.
     * @returns {{found: any, layer: any}|null}
     */
    hit(x, y, opts, accept, context) {
      const model = host.model();
      for (let i = layers.length - 1; i >= 0; i -= 1) {
        const layer = layers[i];
        if (typeof layer.item.hit !== 'function') continue;
        const found = answerOf(ask(layer, 'hit', context(layer), x, y, { ...opts }), model);
        if (found && (!accept || accept(found, layer.item))) return { found, layer };
      }
      return null;
    },

    /** Call a layer's `tap` or `hover`. */
    call(layer, name, context, ...args) {
      if (!dead) ask(layer, name, context(layer), ...args);
    },

    /** @param {any} next the drag as drags.js sees it, or null when none goes on */
    setDrag(next) {
      drag = next;
      host.paint();
    },

    /** @param {{kind: 'group'|'project', id: string}|null} next what a double tap armed */
    setArmed(next) {
      armed = freezeAt(next);
      host.paint();
    },

    armed: () => armed,

    /** What the layer that claims the groups draws of a dragged group; [] when it says nothing. */
    picture(gid, context) {
      const layer = claims.at(-1);
      const drawn = layer && ask(layer, 'picture', context(layer), gid);
      return Array.isArray(drawn) ? drawn.filter((el) => typeof el?.cloneNode === 'function') : [];
    },

    /** A fresh read-only copy of the drag, for one frame. */
    drag() {
      if (!drag) return null;
      const ghost = host.ghost();
      return Object.freeze({
        kind: drag.kind,
        ids: Object.freeze([...drag.ids]),
        gid: drag.gid,
        at: freezeAt(drag.at),
        target: drag.target ? Object.freeze({ kind: drag.target.kind, id: drag.target.id }) : null,
        op: drag.op,
        ghost: freezeAt(ghost),
      });
    },

    /** The members of a layer's `ctx` that act; `context` gives another layer its own. */
    members(layer, context) {
      const live =
        (fn) =>
        (...args) =>
          dead ? undefined : fn(...args);
      return {
        el: host.el,
        size() {
          const size = !dead && host.measure();
          return size ? { w: size.w, h: size.h } : { w: 0, h: 0 };
        },
        paint: live(() => {
          host.paint();
          host.asked();
        }),
        setCamera: live((next) => {
          const { x, y, k } = next ?? {};
          if (![x, y, k].every(Number.isFinite) || k <= 0) return;
          const now = host.camera();
          // the limits of the base's own zoom
          const held = zoomAt(now, k / now.k, 0, 0).k;
          host.setCamera({ x, y, k: held }, { fit: false });
        }),
        fit: live((gids) => api.fit(gids, context)),
        inset: live((id, sides) => setInset(layer, String(id), sides)),
        grabKeys: (fn) => (dead ? () => {} : takeKeys(layer, fn)),
        /** The part of the drawing that no overlay and no inset covers, in its own pixels. */
        free() {
          const size = !dead && host.measure();
          if (!size) return { left: 0, top: 0, right: 0, bottom: 0 };
          const { left, right, top, bottom } = leave();
          return { left, top, right: size.w - right, bottom: size.h - bottom };
        },
        claimGroups: live((on) => claim(layer, Boolean(on))),
        groupBox: (gid) => groupBox(gid, context),
        anchor: (ref) => (dead ? null : anchorOf(host.model(), ref)),
      };
    },

    hovers: () => layers.some((layer) => typeof layer.item.hover === 'function'),

    /** What the view offers its pointer and drag code, with `context` of a layer filled in. */
    forView(context) {
      return {
        /**
         * What lies at a point of the world; the topmost layer answers first.
         * @param {number} x @param {number} y
         * @param {{purpose: 'press'|'drop'|'menu', exclude?: string}} [opts]
         * @param {(found: any, item: any) => boolean} [accept] passes over what cannot be used
         * @returns {any} the answer, with the `layer` that gave it and what it `found` itself
         */
        hit(x, y, opts = { purpose: 'press' }, accept) {
          const got = api.hit(x, y, opts, accept, context);
          return got && { ...got.found, layer: got.layer, found: got.found };
        },
        /** A layer's `tap` or `hover`. */
        call: (layer, name, ...args) => api.call(layer, name, context, ...args),
        hovers: api.hovers,
        claimed: api.claimed,
        setDrag: api.setDrag,
        setArmed: api.setArmed,
        /** @param {string} gid */
        picture: (gid) => api.picture(gid, context),
        /** @param {string} gid */
        groupBox: (gid) => groupBox(gid, context),
      };
    },

    mount(context) {
      for (const layer of layers) ask(layer, 'mount', context(layer));
    },

    /** The end of the graph: each layer lets go, then hears of it, once. */
    destroy(context) {
      if (dead) return;
      for (const layer of layers) drop(layer);
      for (const layer of layers) ask(layer, 'destroy', context(layer));
      dead = true;
    },
  };
  return api;
}
