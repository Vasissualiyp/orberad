// One graph on the page: what the store holds becomes a model, the model gets places, and the
// layers draw them through one camera. Changes of place are tweened.

import { cardList, groupList, projectList } from '../kernel/cards.js';
import { hexOf } from '../kernel/colour.js';
import { drafts } from '../kernel/drafts.js';
import { load, save } from '../kernel/storage.js';
import { createGrep } from '../filter/grep.js';
import { compile, grepWords } from '../filter/query.js';
import { screenToWorld, worldToScreen, zoomAt } from './camera.js';
import { createLayerApi } from './layerapi.js';
import { fitView, placeNewCircle, RMIN, TALL } from './layout.js';
import { buildModel } from './model.js';
import { createPlacer } from './place.js';
import { createTweens } from './sim.js';
import { lookSizes } from './sizes.js';

const BUSY_MS = 150;
const FILTER_KEY = 'orberad.filter.agents';

const same = (a, b) => a && Object.keys(b).every((key) => a[key] === b[key]);

/**
 * @param {object} parts
 * @param {HTMLElement} parts.el the graph's root
 * @param {SVGSVGElement} parts.svg
 * @param {SVGGElement} parts.world the group the camera transforms
 * @param {{item: any, g: SVGGElement, ctx?: any}[]} parts.layers by z
 * @param {any} parts.sdk
 * @param {(ref: string) => void} parts.open shows an agent's chat
 * @param {(ref: string) => void} [parts.split] shows it beside, where there are panes
 * @param {{view: any, keep(camera: any): void}} [parts.kept] a pane's own place of the camera,
 *   instead of the page's
 */
export function createView({ el, svg, world, layers, sdk, open, split, kept }) {
  const media = globalThis.matchMedia?.('(prefers-reduced-motion: reduce)');
  const reduced = () => Boolean(media?.matches);
  const tweens = createTweens({ reduced });
  const sizes = lookSizes(sdk);
  const placer = createPlacer();
  const targets = new Map(); // tween key -> where it is going
  const shownAt = new Map(); // id -> {gid, x, y} of the latest frame
  let model = buildModel({ cards: [], groups: [], fold: [] });
  let filter = null; // words given by the holder, else what the page's filter says
  let grepHits = new Map();
  let selected = null;
  let given = null; // the holder's selection, as it last said it
  let cover = 0;
  let insets = () => ({});
  let onAsked = () => {};
  let raf = null;
  let queued = false;
  let busy = null;
  let ghost = null;
  const again = new Set();
  const stored = kept ? kept.view : load('graph.view');
  let camera = stored ? { x: stored.x, y: stored.y, k: stored.k } : { x: 0, y: 0, k: 1 };
  let fitted = stored ? Boolean(stored.fitted) : true;
  let needFit = fitted;
  let size = { w: 0, h: 0 };

  const words = () => {
    if (filter !== null) return filter;
    try {
      return globalThis.sessionStorage.getItem(FILTER_KEY) ?? '';
    } catch {
      return '';
    }
  };

  function read() {
    const state = sdk.state.get();
    const text = words().trim();
    const ctx = { state: sdk.state.get, drafts: (ref) => drafts(sdk).has(ref), grep: grepHits };
    const wanted = grepWords(text);
    grep.query(wanted);
    return buildModel({
      cards: cardList(state, { all: true, ended: Boolean(load('list.ended', false)) }),
      groups: groupList(state),
      projects: projectList(state),
      layout: state.fleet.layout ?? {},
      all: state.ui.all,
      match: text ? compile(text, sdk.points.items('core.filter_fields'), ctx) : null,
      fold: load('graph.fold', []),
    });
  }

  function aim(key, to, from) {
    if (same(targets.get(key), to)) return;
    const first = !targets.has(key);
    targets.set(key, to);
    tweens.set(key, from ?? (first ? to : null), to);
  }

  function rebuild() {
    queued = false;
    model = read();
    const force = [...again];
    again.clear();
    // the first layout may come before the view has a size: the window's shape stands in
    const w = svg.clientWidth || globalThis.innerWidth || 0;
    const h = svg.clientHeight || globalThis.innerHeight || 0;
    const aspect = w > 0 ? h / w : 0;
    const { reset } = placer.place(model, sdk.state.get().fleet.layout ?? {}, force, aspect);
    if (reset && fitted) needFit = true;
    const live = new Set();
    for (const [gid, place] of placer.places()) {
      live.add(`c:${gid}`);
      aim(`c:${gid}`, { x: place.x, y: place.y, r: place.r });
    }
    for (const item of [...model.nodes.values(), ...model.projects.values()]) {
      const offset = placer.offset(item.id);
      const centre = placer.places().get(item.gid);
      const old = shownAt.get(item.id);
      // one that changed circles sets out from where it was seen
      const from =
        old && old.gid !== item.gid ? { dx: old.x - centre.x, dy: old.y - centre.y } : undefined;
      if (from) targets.delete(`n:${item.id}`);
      live.add(`n:${item.id}`);
      aim(`n:${item.id}`, { dx: offset.dx, dy: offset.dy }, from);
    }
    for (const key of targets.keys()) {
      if (live.has(key)) continue;
      targets.delete(key);
      tweens.drop(key);
    }
    if (selected && !model.nodes.has(selected) && !model.projects.has(selected)) {
      const master = [...model.projects.values()].find((p) => p.master === selected);
      if (master) selected = master.id;
    }
    paint();
  }

  const schedule = () => {
    if (queued) return;
    queued = true;
    queueMicrotask(() => queued && rebuild());
  };

  const paint = () => {
    raf ??= requestAnimationFrame(frame);
  };

  /** Lay the tweened places onto the model, so that layers and hit tests see them. */
  function position() {
    for (const circle of model.circles.values()) {
      Object.assign(circle, tweens.get(`c:${circle.id}`));
    }
    shownAt.clear();
    const put = (item, rad) => {
      const centre = /** @type {any} */ (model.circles.get(item.gid));
      const offset = tweens.get(`n:${item.id}`);
      Object.assign(item, { x: centre.x + offset.dx, y: centre.y + offset.dy, rad });
      shownAt.set(item.id, { gid: item.gid, x: item.x, y: item.y });
    };
    for (const node of model.nodes.values()) put(node, node.sub ? sizes.subR : sizes.nodeR);
    for (const project of model.projects.values()) put(project, sizes.rhombR);
  }

  function context(layer, now) {
    return Object.assign(layer.ctx, {
      model,
      camera,
      phone: sdk.state.get().ui.phone,
      reduced: reduced(),
      now,
    });
  }

  function frame(now) {
    raf = null;
    tweens.step(now);
    position();
    if (needFit && model.circles.size && measure()) fit();
    const drag = api.drag();
    const armed = api.armed();
    for (const layer of layers) {
      try {
        layer.item.frame(Object.assign(context(layer, now), { drag, armed }));
      } catch (error) {
        console.warn(`graph layer ${layer.item.id} failed`, error);
      }
    }
    if (tweens.active()) paint();
  }

  function measure() {
    const box = svg.getBoundingClientRect();
    size = { w: box.width, h: box.height };
    return box.width > 0 && box.height > 0;
  }

  function apply() {
    world.setAttribute('transform', `translate(${camera.x} ${camera.y}) scale(${camera.k})`);
    // names keep their size on the screen
    svg.style.setProperty('--name', `${sizes.namePx / camera.k}px`);
    svg.classList.toggle('k-far', camera.k < sizes.namesFrom);
    svg.classList.toggle('k-big', camera.k >= sizes.initialsFrom);
  }

  function setCamera(next, { fit: isFit = false } = {}) {
    camera = { x: next.x, y: next.y, k: next.k };
    fitted = isFit;
    needFit = false;
    if (kept) kept.keep(fitted ? null : { ...camera, fitted });
    else save('graph.view', { ...camera, fitted });
    apply();
    // the rings stop turning while the view moves
    svg.classList.toggle('busy', true);
    clearTimeout(busy);
    busy = setTimeout(() => svg.classList.toggle('busy', false), BUSY_MS);
    paint();
  }

  const asked = (layer) => context(layer, 0);

  function fit() {
    if (!measure()) return;
    const boxes = api.boxes(asked);
    const how = { leave: api.leave(), maxK: sizes.fitMaxK };
    // a phone is narrow: less at the sides, and the room of a circle's name stays above
    if (sdk.state.get().ui.phone) {
      Object.assign(how, { margin: 12, leave: { ...how.leave, top: (how.leave.top ?? 0) + 20 } });
    }
    setCamera(fitView(boxes, size.w, size.h, how), { fit: true });
  }

  /** Pan until the thing is not under what covers the graph. */
  function reveal(id) {
    const item = /** @type {any} */ (model.nodes.get(id) ?? model.projects.get(id));
    if (!item || item.x === undefined || !measure()) return;
    const at = worldToScreen(camera, item.x, item.y);
    const free = api.leave();
    const into = (v, lo, hi) => Math.min(Math.max(v, lo + 48), Math.max(lo + 48, hi - 48));
    const dx = into(at.x, free.left, size.w - free.right) - at.x;
    const dy = into(at.y, free.top, size.h - free.bottom) - at.y;
    if (dx || dy) setCamera({ x: camera.x + dx, y: camera.y + dy, k: camera.k });
  }

  const picked = () => sdk.state.get().ui.picked;
  const pick = (refs) => sdk.state.slice('ui').update({ picked: refs });

  /** `add`: in or out of the selection that the list shares. */
  function select(ref, add = false) {
    if (add && ref) {
      const held = new Set(
        picked().length ? picked() : model.nodes.has(selected) ? [selected] : [],
      );
      if (!held.delete(ref)) held.add(ref);
      pick([...held]);
    } else if (picked().length) pick([]);
    selected = ref ?? null;
    paint();
  }

  const api = createLayerApi(layers, {
    el,
    svg,
    model: () => model,
    camera: () => camera,
    measure: () => (measure() ? size : null),
    setCamera: (next, how) => {
      const moved = next.x !== camera.x || next.y !== camera.y || next.k !== camera.k;
      // a layer may ask for the same place on every frame
      if (moved || fitted !== how.fit) setCamera(next, how);
    },
    fitAll: fit,
    maxK: () => sizes.fitMaxK,
    places: () => placer.places(),
    ghost: () => ghost,
    paint,
    asked: () => onAsked(),
    taken: () => [{ right: cover }, insets()],
  });

  const view = {
    el,
    svg,
    sdk,
    camera: () => ({ ...camera }),
    setCamera,
    model: () => model,
    select,
    selection: () => new Set(picked().length ? picked() : selected ? [selected] : []),
    open,
    split,
    ...api.forView(asked),
    /** @param {() => void} fn told when a layer asks for a frame */
    onAsked: (fn) => (onAsked = fn),
    relayout(gids) {
      for (const gid of gids) again.add(gid);
      schedule();
    },
    /** A dashed circle where a new group would go; answers that place. */
    placeGhostCircle(at) {
      ghost = at ? { ...placeNewCircle(at, placer.places(), RMIN), r: RMIN } : null;
      paint();
      return ghost;
    },
    fit,
    reveal,
    selected: () => selected,
    sizes: () => sizes,
    ghost: () => ghost,
    host(name) {
      const host = sdk.state.get().fleet.hosts?.find((one) => one.name === name);
      return Number.isInteger(host?.colour) ? hexOf(host.colour) : null;
    },
    zoom(factor) {
      if (!measure()) return;
      setCamera(zoomAt(camera, factor, (size.w - cover) / 2, size.h / 2));
    },
    centre: () => screenToWorld(camera, (size.w - cover) / 2, size.h / 2),
    refresh: schedule,
    /** @param {() => any} of the room that overlays take */
    setInsets: (of) => (insets = of),
    update(next) {
      if (next.filter !== undefined && next.filter !== filter) {
        filter = next.filter;
        schedule();
      }
      const moved = Boolean(next.selected) && next.selected !== given;
      if (next.selected !== undefined) given = next.selected;
      const covered = next.cover !== undefined && next.cover !== cover;
      if (next.cover !== undefined) cover = next.cover;
      el.style.setProperty('--cover', `${cover}px`);
      if (moved) {
        const master = [...model.projects.values()].find((p) => p.master === next.selected);
        selected = master?.id ?? next.selected;
        paint();
      }
      if (selected && (moved || covered)) requestAnimationFrame(() => reveal(selected));
    },
    destroy() {
      api.destroy(asked);
      if (raf !== null) cancelAnimationFrame(raf);
      raf = -1;
      queued = false;
      clearTimeout(busy);
      grep.destroy();
      for (const stop of stops) stop();
      observer?.disconnect();
    },
  };

  const grep = createGrep(sdk, {
    onResult: ({ hits }) => {
      const before = grepHits;
      grepHits = hits;
      if (hits.size || before.size) schedule();
    },
  });
  for (const layer of layers) {
    layer.ctx = { g: layer.g, sdk, select, open, view, drag: null, armed: null };
    Object.assign(layer.ctx, api.members(layer, asked));
  }
  api.mount(asked);
  const stops = [
    ...['fleet', 'pending', 'pendingGroups'].map((name) =>
      sdk.state.subscribe((s) => s[name], schedule),
    ),
    sdk.state.subscribe((s) => s.ui.all, schedule),
    sdk.state.subscribe((s) => s.ui.phone, schedule),
    sdk.state.subscribe((s) => s.ui.picked, paint),
    sdk.events.on('list.ended', schedule),
    sdk.events.on('graph.fit', fit),
    sdk.events.on('graph.fold', (data) => {
      const { gid, folded } = /** @type {any} */ (data ?? {});
      const held = new Set(load('graph.fold', []));
      if (gid && (folded ?? !held.has(gid))) held.add(gid);
      else held.delete(gid);
      save('graph.fold', [...held]);
      schedule();
    }),
    sdk.events.on('filter.set', ({ page, text }) => {
      if (page !== 'agents') return;
      filter = text;
      schedule();
    }),
  ];
  const observer =
    typeof ResizeObserver === 'function'
      ? new ResizeObserver(() => {
          const before = size;
          if (!measure() || (size.w === before.w && size.h === before.h)) return;
          // the shape of the view decides where a fresh fleet's circles go
          if (before.h / before.w >= TALL !== size.h / size.w >= TALL) schedule();
          if (fitted && model.circles.size) fit();
        })
      : null;
  observer?.observe(svg);
  apply();
  rebuild();
  return view;
}
