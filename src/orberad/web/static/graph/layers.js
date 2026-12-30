// The six layers of the base: circles, links, projects, nodes, names and the selection.
// Each keeps its elements by id, so that a change of state only changes their classes.

import { titleOf } from '../kernel/cards.js';
import { hitGroup, hitNode, hitRhombus, hitRing } from './hit.js';
import { placeLabels, tuckNames } from './labels.js';
import { attr, createNode, createRhombus, rank, say, svg } from './node.js';

const LEAVE_MS = 220;
const RING_PX = 12;
const held = new WeakMap(); // a layer's <g> -> Map id -> item

/**
 * Makes, changes and removes the elements of `things` under `ctx.g`. An item that is gone fades
 * out unless motion is reduced.
 */
function keyed(ctx, things, make, paint) {
  if (!held.has(ctx.g)) held.set(ctx.g, new Map());
  const items = held.get(ctx.g);
  const wanted = new Set();
  for (const [id, thing] of things) {
    wanted.add(id);
    let item = items.get(id);
    // a project that gained or lost a master is another shape
    const shape = thing.master ?? '';
    if (item && item.shape !== shape) item.el.remove();
    if (!item || item.shape !== shape) {
      item = { ...make(thing), shape };
      items.set(id, item);
      ctx.g.append(item.el);
    }
    paint(item, thing);
  }
  for (const [id, item] of items) {
    if (wanted.has(id)) continue;
    items.delete(id);
    if (ctx.reduced) item.el.remove();
    else {
      item.el.classList.add('leave');
      setTimeout(() => item.el.remove(), LEAVE_MS);
    }
  }
}

const nameOf = (circle) => {
  if (circle.empty) return `${circle.name} · empty`;
  return circle.folded ? `${circle.name} · ${circle.count}` : circle.name;
};

function createCircle(circle, ctx) {
  const disc = svg('circle', { class: 'disc' });
  const badge = svg(
    'g',
    { class: 'count' },
    svg('circle', { r: 11 }),
    svg('text', { dy: '0.35em' }),
  );
  badge.addEventListener('click', (event) => {
    event.stopPropagation();
    ctx.sdk.events.emit('graph.fold', { gid: circle.id, folded: false });
  });
  const marks = { 'data-gid': circle.id, 'data-group': circle.ungrouped ? null : circle.id };
  const el = svg('g', marks, svg('g', { class: 'in' }, disc, badge));
  return { el, disc, badge };
}

const circles = {
  frame(ctx) {
    keyed(
      ctx,
      ctx.model.circles,
      (circle) => createCircle(circle, ctx),
      (item, circle) => {
        const classes = ['gc', circle.ungrouped && 'ungrouped', circle.empty && 'empty'];
        classes.push(circle.folded && 'folded', circle.dim && 'dim', circle.temp && 'temp');
        attr(item.el, 'class', classes.filter(Boolean).join(' '));
        attr(item.el, 'transform', `translate(${circle.x} ${circle.y})`);
        item.el.style.setProperty('--g', circle.colour ?? 'var(--muted)');
        attr(item.disc, 'r', circle.r);
        attr(item.disc, 'display', ctx.view.claimed?.() ? 'none' : null);
        attr(item.badge, 'display', circle.folded ? null : 'none');
        attr(item.badge, 'class', circle.warn ? 'count warn' : 'count');
        say(item.badge.childNodes[1], String(circle.count));
      },
    );
  },
  // a press takes hold of a group by its ring; a drop and a menu take the whole disc
  hit(
    ctx,
    x,
    y,
    /** @type {{purpose: string, exclude?: string}} */ { purpose, exclude } = { purpose: 'press' },
  ) {
    const { circles: all } = ctx.model;
    const ring = () => hitRing({ x, y }, all, RING_PX / ctx.camera.k);
    const disc = () => hitGroup({ x, y }, all, { exclude });
    const id = purpose === 'press' ? ring() : (disc() ?? (purpose === 'menu' ? ring() : null));
    return id === null ? null : { kind: 'group', id };
  },
};

const links = {
  frame(ctx) {
    const { model } = ctx;
    const at = (id) => model.nodes.get(id) ?? model.projects.get(id);
    keyed(
      ctx,
      model.links.map((link) => [`${link.from} ${link.to}`, link]),
      () => ({ el: svg('line') }),
      (item, link) => {
        const from = at(link.from);
        const to = at(link.to);
        attr(item.el, 'class', `link ${link.kind}${from.dim ? ' dim' : ''}`);
        for (const [name, value] of Object.entries({
          x1: from.x,
          y1: from.y,
          x2: to.x,
          y2: to.y,
        })) {
          attr(item.el, name, value);
        }
      },
    );
  },
};

const frames = new WeakMap(); // view -> the names put away in its latest frame

/** The names that find no room, once per frame for both layers that draw names. */
function tuckedOf(ctx) {
  const key = ctx.view ?? ctx.g;
  const seen = frames.get(key);
  if (seen && seen.now === ctx.now && seen.model === ctx.model) return seen.tucked;
  const named = [...ctx.model.nodes.values()].sort((a, b) => rank(a) - rank(b));
  // projects' names come first; a master's takes two lines, its own and its project's
  const projects = [...ctx.model.projects.values()].map((p) => ({
    ...p,
    lines: p.master ? 2 : 1,
    text: p.master && titleOf(p.card).length > p.name.length ? titleOf(p.card) : p.name,
  }));
  const titled = named.map((n) => ({ ...n, text: titleOf(n.card) }));
  const places = placeLabels(circleNames(ctx), ctx.camera.k);
  const groups = [...places.values()].map((place) => place.box).filter(Boolean);
  const sizes = { ...ctx.view?.sizes?.(), groups };
  const tucked = tuckNames([...projects, ...titled], ctx.camera.k, sizes);
  frames.set(key, { now: ctx.now, model: ctx.model, tucked });
  return tucked;
}

/** The circles that the labels layer names, with what it says of each. */
function circleNames(ctx) {
  const shown = ctx.view?.claimed?.() ? [] : [...ctx.model.circles.values()];
  return shown.map((c) => ({ ...c, text: nameOf(c) }));
}

const groupName = (ctx, gid) => ctx.model.circles.get(gid)?.name ?? gid;

const projects = {
  frame(ctx) {
    keyed(ctx, ctx.model.projects, createRhombus, (item, project) => {
      item.paint(project, {
        colour: project.card && ctx.view.host(project.card.host),
        selected: ctx.view.selected() === project.id,
        tucked: tuckedOf(ctx).has(project.id),
        group: groupName(ctx, project.gid),
        nameMax: ctx.view.sizes?.().nameMax,
      });
    });
  },
  hit(ctx, x, y, opts) {
    // drags.js finds the rhombus and the node under a drop itself
    if (opts?.purpose === 'drop') return null;
    const id = hitRhombus({ x, y }, ctx.model.projects);
    if (id === null) return null;
    const { master } = ctx.model.projects.get(id);
    return master ? { kind: 'agent', id: master } : { kind: 'project', id };
  },
};

const nodes = {
  frame(ctx) {
    const picked = new Set(ctx.sdk.state.get().ui.picked);
    const tucked = tuckedOf(ctx);
    keyed(ctx, ctx.model.nodes, createNode, (item, node) => {
      item.paint(node, {
        colour: ctx.view.host(node.card.host),
        selected: ctx.view.selected() === node.ref,
        picked: picked.has(node.ref),
        tucked: tucked.has(node.ref),
        group: groupName(ctx, node.gid),
        nameMax: ctx.view.sizes?.().nameMax,
      });
    });
  },
  hit(ctx, x, y, opts) {
    if (opts?.purpose === 'drop') return null;
    const id = hitNode({ x, y }, ctx.model.nodes);
    return id === null ? null : { kind: 'agent', id };
  },
};

/** Whether a name that is drawn and seen holds the point. */
function onName(el, x, y) {
  const { classList } = el;
  if (classList.contains('tucked') && !classList.contains('hover')) return false;
  const box = el.getBBox?.();
  return (
    Boolean(box) && x >= box.x && x <= box.x + box.width && y >= box.y && y <= box.y + box.height
  );
}

const labels = {
  hit(ctx, x, y, { purpose } = { purpose: 'press' }) {
    if (purpose === 'drop') return null;
    // what stands under a name has the first right to the point
    if (hitNode({ x, y }, ctx.model.nodes) !== null) return null;
    if (hitRhombus({ x, y }, ctx.model.projects) !== null) return null;
    const found = [...(held.get(ctx.g) ?? [])].reverse().find(([, item]) => onName(item.el, x, y));
    return found ? { kind: 'group', id: found[0] } : null;
  },
  frame(ctx) {
    const list = circleNames(ctx);
    const places = placeLabels(list, ctx.camera.k);
    keyed(
      ctx,
      list.map((circle) => [circle.id, circle]),
      (circle) => {
        const group = circle.ungrouped ? null : circle.id;
        const marks = { 'data-label': circle.id, 'data-group': group };
        return { el: svg('text', { class: 'circle-name', ...marks }) };
      },
      (item, circle) => {
        const at = places.get(circle.id);
        say(item.el, circle.text);
        attr(item.el, 'x', at.x);
        attr(item.el, 'y', at.y);
        attr(item.el, 'font-size', at.size);
        item.el.classList.toggle('tucked', at.tucked);
        item.el.classList.toggle('dim', circle.dim);
      },
    );
  },
};

const selection = {
  frame(ctx) {
    const ghost = ctx.view.claimed?.() ? null : ctx.view.ghost();
    keyed(
      ctx,
      ghost ? [['ghost', ghost]] : [],
      () => ({ el: svg('circle', { class: 'new-circle' }) }),
      (item, at) => {
        for (const [name, value] of Object.entries({ cx: at.x, cy: at.y, r: at.r })) {
          attr(item.el, name, value);
        }
      },
    );
  },
};

/** @type {Record<string, {mount?: (ctx: any) => void, frame: (ctx: any) => void,
 *   hit?: (ctx: any, x: number, y: number,
 *     opts?: {purpose: string, exclude?: string}) => {kind: string, id: string}|null}>} */
export const LAYERS = { circles, links, projects, nodes, labels, selection };
