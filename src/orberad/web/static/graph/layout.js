// Where circles and nodes stand, pure: the same input gives the same output whatever its order.
// No DOM, no randomness, no time.

export const NODE_R = 14,
  SUB_R = 8,
  PAD = 6,
  GAP = 32,
  AIR = 56,
  RMIN = 56,
  RMAX = 520,
  RHOMB = 22;
/** How often the two layouts ran, for tests and for the bench. */
export const stats = { layouts: 0, packs: 0 };

const GOLDEN = 2.399963229728653;
export const TALL = 1.3; // a view this much taller than wide stacks its circles
const SLOTS = 509;
// Room a newcomer leaves around it where the circle has it, for the labels under the nodes; more
// around a rhombus, whose label is longer.
const LOOSE = 22;
const BY_RHOMB = 34;
const clamp = (value, lo, hi) => Math.min(hi, Math.max(lo, value));
const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
const byId = (a, b) => cmp(a.id, b.id);
const finite = (at) => Number.isFinite(at?.x) && Number.isFinite(at?.y);

/** FNV-1a. @param {string} str @returns {number} uint32 */
export function hash32(str) {
  let h = 0x811c9dc5;
  for (let i = 0; i < str.length; i += 1) h = Math.imul(h ^ str.charCodeAt(i), 0x01000193);
  return h >>> 0;
}

/**
 * The radius at which the members fill about 55 % of the circle. `pref` can only grow it. Past
 * RMAX (some 130 nodes) nodes may overlap but stay inside.
 */
export function circleRadius(nMain, nSub, nProjects, pref = null) {
  const area =
    nMain * (2 * NODE_R + 10) ** 2 +
    nSub * (2 * SUB_R + 8) ** 2 +
    nProjects * (2 * RHOMB + 10) ** 2;
  const needed = Math.sqrt(area / (0.55 * Math.PI)) + NODE_R + PAD;
  return clamp(Math.max(needed, pref ?? 0), RMIN, RMAX);
}

/** How far from the centre a node of this radius may stand. */
const limitFor = (r, radius) => Math.max(0, r - radius - PAD);

export function clampToCircle(dx, dy, limit) {
  const h = Math.hypot(dx, dy);
  if (!(h > limit)) return { dx, dy };
  const s = (limit / h) * (1 - 1e-12);
  return { dx: dx * s, dy: dy * s };
}

/** A sunflower slot that depends on the id alone. */
export function seedOffset(id, limit) {
  const slot = hash32(String(id)) % SLOTS;
  const d = limit * Math.sqrt((slot + 0.5) / SLOTS);
  return { dx: d * Math.cos(slot * GOLDEN), dy: d * Math.sin(slot * GOLDEN) };
}

/** A direction for two things on the same spot, the same every time. */
function apart(a, b) {
  const angle = (hash32(a + b) % 360) * (Math.PI / 180);
  return { x: Math.cos(angle), y: Math.sin(angle) };
}

const isFree = (x, y, r, list, gap) =>
  list.every((c) => Math.hypot(c.x - x, c.y - y) >= c.r + r + gap - 1e-9);

function nearestFree(p, list, r, gap) {
  if (isFree(p.x, p.y, r, list, gap)) return { x: p.x, y: p.y };
  let best = null;
  let near = Infinity;
  for (const c of list) {
    const ring = c.r + r + gap + 0.01;
    for (let i = 0; i < 48; i += 1) {
      const x = c.x + ring * Math.cos((i * Math.PI) / 24);
      const y = c.y + ring * Math.sin((i * Math.PI) / 24);
      const d = Math.hypot(x - p.x, y - p.y);
      if (d < near && isFree(x, y, r, list, gap)) {
        near = d;
        best = { x, y };
      }
    }
  }
  if (best) return best;
  // Every spot beside a circle is taken: a widening spiral, which ends where nothing is.
  for (let t = 1; ; t += 1) {
    const x = p.x + 20 * t * Math.cos(t * GOLDEN);
    const y = p.y + 20 * t * Math.sin(t * GOLDEN);
    if (isFree(x, y, r, list, gap)) return { x, y };
  }
}

/**
 * `p` itself when a circle of radius `r` fits there, else the nearest free spot.
 * @param {{x: number, y: number}} p
 * @param {Map<string, any>|any[]} circles @param {number} r
 */
export const placeNewCircle = (p, circles, r) =>
  nearestFree(p, [...(circles instanceof Map ? circles.values() : circles)], r, GAP);

/** Move one circle outward from the middle of the placed ones until it is free. */
function reseat(c, placed, gap) {
  const mx = placed.reduce((sum, p) => sum + p.x, 0) / placed.length;
  const my = placed.reduce((sum, p) => sum + p.y, 0) / placed.length;
  const d = Math.hypot(c.x - mx, c.y - my);
  const ux = d < 1e-9 ? 1 : (c.x - mx) / d;
  const uy = d < 1e-9 ? 0 : (c.y - my) / d;
  const { x, y } = c;
  for (let t = 4; !isFree(c.x, c.y, c.r, placed, gap); t += 4) {
    c.x = x + ux * t;
    c.y = y + uy * t;
  }
}

/**
 * Push circles apart until no two are closer than their radii and `gap`. Two circles that both
 * have a stored place keep a smaller gap: they move only when they truly overlap. Weights: a
 * pinned circle 0, a stored one (`fixed`) .15, an automatic one 1; two pinned circles that overlap
 * give way like stored ones. Changes and returns `circles`.
 * @template {{x: number, y: number, r: number, fixed?: boolean}} T
 * @param {Map<string, T>} circles
 * @returns {Map<string, T>}
 * @param {{gap?: number, pinned?: string|Iterable<string>|null}} [opts]
 */
export function resolveOverlaps(circles, { gap = GAP, pinned = null } = {}) {
  const pins = new Set(typeof pinned === 'string' ? [pinned] : (pinned ?? []));
  const items = [...circles.keys()].sort(cmp).map((id) => {
    const c = circles.get(id);
    const held = pins.has(id) || Boolean(c.fixed);
    return { id, c, held, w: pins.has(id) ? 0 : c.fixed ? 0.15 : 1 };
  });
  const room = (a, b) => (a.held && b.held ? 0 : gap);
  for (let pass = 0; pass < 400; pass += 1) {
    let moved = false;
    for (let i = 0; i < items.length; i += 1) {
      for (let j = i + 1; j < items.length; j += 1) {
        const a = items[i];
        const b = items[j];
        let dx = b.c.x - a.c.x;
        let dy = b.c.y - a.c.y;
        let d = Math.hypot(dx, dy);
        const reach = a.c.r + b.c.r;
        if (d >= reach + room(a, b) - 1e-9) continue;
        // A pinned pair only gets here when it truly overlaps.
        const wa = a.w + b.w === 0 ? 0.15 : a.w;
        const wb = a.w + b.w === 0 ? 0.15 : b.w;
        if (d < 1e-9) ({ x: dx, y: dy } = apart(a.id, b.id));
        d = d < 1e-9 ? 1 : d;
        const push = (reach + gap - Math.hypot(b.c.x - a.c.x, b.c.y - a.c.y)) * 1.001;
        const share = wa / (wa + wb);
        a.c.x -= (dx / d) * push * share;
        a.c.y -= (dy / d) * push * share;
        b.c.x += (dx / d) * push * (1 - share);
        b.c.y += (dy / d) * push * (1 - share);
        moved = true;
      }
    }
    if (!moved) return circles;
  }
  // Still crowded: seat them one after another, the heaviest first.
  const placed = [];
  for (const item of [...items].sort((p, q) => p.w - q.w || byId(p, q))) {
    const taken = placed.some(
      (other) =>
        Math.hypot(other.c.x - item.c.x, other.c.y - item.c.y) <
        other.c.r + item.c.r + room(item, other) - 1e-9,
    );
    if (taken) {
      reseat(
        item.c,
        placed.map((p) => p.c),
        gap,
      );
    }
    placed.push(item);
  }
  return circles;
}

/**
 * Places every circle: stored ones where they were left, the others on a golden-angle spiral
 * around them, in `order`, with room between. A folded or empty circle is drawn at RMIN.
 * @param {{id: string, nMain: number, nSub: number, nProjects?: number, order?: number,
 *   folded?: boolean, empty?: boolean}[]} groups
 * @param {Record<string, {x: number, y: number, r?: number|null}>} [stored]
 * @param {{gap?: number, pinned?: string|Iterable<string>|null, aspect?: number}} [opts]
 *   `aspect`: the view's height over its width
 * @returns {Map<string, {x: number, y: number, r: number, fixed: boolean}>}
 */
export function packGroups(groups, stored = {}, opts = {}) {
  stats.packs += 1;
  const sorted = [...groups].sort((a, b) => (a.order ?? 0) - (b.order ?? 0) || byId(a, b));
  const radius = (g) =>
    g.folded || g.empty
      ? RMIN
      : circleRadius(g.nMain || 0, g.nSub || 0, g.nProjects || 0, stored?.[g.id]?.r ?? null);
  const out = new Map();
  for (const g of sorted) {
    const at = stored?.[g.id];
    if (finite(at)) out.set(g.id, { x: at.x, y: at.y, r: radius(g), fixed: true });
  }
  // nothing stored and a tall view (a phone held upright): a column, in order, written nowhere;
  // many circles take as many beside each other as fill the view
  if (!out.size && opts.aspect >= TALL) {
    const across = Math.max(1, Math.floor(Math.sqrt(sorted.length / opts.aspect)));
    let y = 0;
    for (let i = 0; i < sorted.length; i += across) {
      const row = sorted.slice(i, i + across).map((g) => ({ id: g.id, r: radius(g) }));
      const high = Math.max(...row.map((c) => c.r));
      if (i) y += high;
      let x = (AIR - row.reduce((sum, c) => sum + 2 * c.r + AIR, 0)) / 2;
      for (const { id, r } of row) {
        out.set(id, { x: x + r, y, r, fixed: false });
        x += 2 * r + AIR;
      }
      y += high + AIR;
    }
    return out;
  }
  const placed = [...out.values()];
  const cx = placed.reduce((sum, c) => sum + c.x, 0) / (placed.length || 1);
  const cy = placed.reduce((sum, c) => sum + c.y, 0) / (placed.length || 1);
  const mean = sorted.reduce((sum, g) => sum + radius(g), 0) / (sorted.length || 1);
  const step = 0.8 * (2 * mean + AIR);
  sorted
    .filter((g) => !out.has(g.id))
    .forEach((g, i) => {
      const r = radius(g);
      const d = step * Math.sqrt(i + (placed.length && !i ? 0.5 : 0));
      const want = { x: cx + d * Math.cos(i * GOLDEN), y: cy + d * Math.sin(i * GOLDEN) };
      const c = { ...nearestFree(want, placed, r, AIR), r, fixed: false };
      out.set(g.id, c);
      placed.push(c);
    });
  return resolveOverlaps(out, opts);
}

const radiusOf = (v) => (v.rhombus ? RHOMB : v.sub ? SUB_R : NODE_R);

/** One relaxation step over `bodies`. `settle`: the last passes, which only undo overlaps. */
function relax(bodies, settle) {
  for (const b of bodies) b.mx = b.my = 0;
  let touched = false;
  for (let i = 0; i < bodies.length; i += 1) {
    const a = bodies[i];
    for (let j = i + 1; j < bodies.length; j += 1) {
      const b = bodies[j];
      let room = 0;
      if (!settle && (a.w === 1 || b.w === 1)) room = a.rhombus || b.rhombus ? BY_RHOMB : LOOSE;
      else if (!settle) room = 10;
      const range = a.rad + b.rad + room;
      let dx = b.x - a.x;
      let dy = b.y - a.y;
      if (Math.abs(dx) >= range || Math.abs(dy) >= range) continue;
      let d = Math.hypot(dx, dy);
      if (d >= range || a.w + b.w === 0) continue;
      if (d < 1e-9) {
        ({ x: dx, y: dy } = apart(a.id, b.id));
        d = 1;
      }
      if (range - d > 1) touched = true;
      const f = ((range - d) * (settle ? 1.1 : 0.8)) / d / (a.w + b.w);
      a.mx -= dx * f * a.w;
      a.my -= dy * f * a.w;
      b.mx += dx * f * b.w;
      b.my += dy * f * b.w;
    }
  }
  if (!settle) {
    // Only newcomers feel the pulls, so a relaxed layout stays as it is.
    for (const b of bodies) {
      if (b.w < 1) continue;
      const h = Math.hypot(b.x, b.y);
      if (h > 1e-9) {
        const s = Math.min(0.003 * h, 0.1) / h;
        b.mx -= b.x * s;
        b.my -= b.y * s;
      }
      const to = b.to;
      if (!to) continue;
      const dx = to.x - b.x;
      const dy = to.y - b.y;
      const d = Math.hypot(dx, dy) || 1;
      const rest = b.rad + to.rad + (to.rhombus ? BY_RHOMB : 10);
      const k = (0.08 * (d - rest)) / d;
      b.mx += dx * k;
      b.my += dy * k;
    }
  }
  for (const b of bodies) {
    const at = clampToCircle(b.x + b.mx, b.y + b.my, b.limit);
    b.x = at.dx;
    b.y = at.dy;
  }
  return touched;
}

/**
 * Places the nodes and rhombi of one circle, as offsets from its centre.
 * @param {{r: number}} circle
 * @param {{id: string, sub?: boolean, rhombus?: boolean, parent?: string|null,
 *   at?: {x: number, y: number}|null}[]} nodes `parent`: what it is linked to and drawn towards.
 *   `at`: an offset it is held at (a stored rhombus, a node left somewhere by hand).
 * @param {Map<string, {dx: number, dy: number}>} [prev] where they stood; those move least
 * @returns {Map<string, {dx: number, dy: number}>}
 */
export function layoutNodes(circle, nodes, prev = new Map()) {
  stats.layouts += 1;
  let fresh = false;
  const bodies = [...nodes].sort(byId).map((v) => {
    const rad = radiusOf(v);
    const limit = limitFor(circle.r, rad);
    const held = finite(v.at);
    const was = prev.get(v.id);
    if (!was && !held) fresh = true;
    let from = was ?? seedOffset(v.id, limit);
    if (held) from = { dx: v.at.x, dy: v.at.y };
    const at = clampToCircle(from.dx, from.dy, limit);
    const w = held ? 0 : was ? 0.02 : 1;
    return {
      id: v.id,
      parent: v.parent,
      rhombus: v.rhombus,
      rad,
      limit,
      w,
      x: at.dx,
      y: at.dy,
      to: null,
      mx: 0,
      my: 0,
    };
  });
  const index = new Map(bodies.map((b) => [b.id, b]));
  for (const b of bodies) b.to = index.get(b.parent) ?? null;
  const rounds = fresh ? 70 : 40;
  for (let i = 0; i < rounds; i += 1) relax(bodies, false);
  // Undo what is left of overlaps; a packed circle takes more passes than a loose one.
  for (let i = 0; i < 60; i += 1) if (!relax(bodies, true)) break;
  return new Map(bodies.map((b) => [b.id, { dx: b.x, dy: b.y }]));
}

/**
 * The view that shows every circle inside `w` x `h`, leaving `leave` px free on each side for
 * what lies over the graph.
 * @param {Map<string, any>|any[]} circles @param {number} w @param {number} h
 */
export function fitView(circles, w, h, { margin = 32, maxK = 1.8, leave = {} } = {}) {
  const { left = 0, right = 0, top = 0, bottom = 0 } = /** @type {any} */ (leave);
  const width = w - left - right;
  const height = h - top - bottom;
  const middle = { x: left + width / 2, y: top + height / 2 };
  const all = [...(circles instanceof Map ? circles.values() : circles)];
  if (!all.length) return { ...middle, k: 1 };
  // a circle has a radius; a group that a layer draws otherwise has a box
  const wide = (c) => (c.w === undefined ? c.r : c.w / 2);
  const high = (c) => (c.h === undefined ? c.r : c.h / 2);
  const x0 = Math.min(...all.map((c) => c.x - wide(c)));
  const x1 = Math.max(...all.map((c) => c.x + wide(c)));
  const y0 = Math.min(...all.map((c) => c.y - high(c)));
  const y1 = Math.max(...all.map((c) => c.y + high(c)));
  const fit = Math.min((width - 2 * margin) / (x1 - x0), (height - 2 * margin) / (y1 - y0));
  const k = Math.min(maxK, Math.max(1e-3, fit));
  return { x: middle.x - ((x0 + x1) / 2) * k, y: middle.y - ((y0 + y1) / 2) * k, k };
}

const AXES = { left: [-1, 0], right: [1, 0], up: [0, -1], down: [0, 1] };

/**
 * The nearest point that way, what lies off the axis counted twice; null when there is none.
 * @param {string} fromId @param {Map<string, {x: number, y: number}>} points
 * @param {'left'|'right'|'up'|'down'} dir @returns {string|null}
 */
export function neighbour(fromId, points, dir) {
  const from = points.get(fromId);
  if (!from || !AXES[dir]) return null;
  const [ax, ay] = AXES[dir];
  let best = null;
  let score = Infinity;
  for (const [id, p] of points) {
    const dx = p.x - from.x;
    const dy = p.y - from.y;
    const along = dx * ax + dy * ay;
    if (id === fromId || along <= 0) continue;
    const s = along + 2 * Math.abs(dx * ay - dy * ax);
    if (s < score || (s === score && id < best)) {
      score = s;
      best = id;
    }
  }
  return best;
}
