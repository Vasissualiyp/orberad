// What the graph shows, pure: circles (groups), nodes (agents), rhombi (projects) and the links
// between them, built from what the store holds. Nothing here knows where anything stands.

import { needsYou } from '../kernel/cards.js';
import { hexOf } from '../kernel/colour.js';

/** The key of the circle of agents without a group; its layout entry has the same key. */
export const UNGROUPED = '__none';

/**
 * @typedef {{id: string, name: string, colour: string|null, order: number, temp: boolean,
 *   ungrouped: boolean, empty: boolean, folded: boolean, count: number, warn: boolean,
 *   dim: boolean, nMain: number, nSub: number, nProjects: number,
 *   stored: {x: number, y: number, r?: number|null}|null}} Circle
 * @typedef {{id: string, ref: string, card: any, gid: string, sub: boolean,
 *   parent: string|null, dim: boolean}} GraphNode
 *   `parent` is what it is linked to: the owning agent, a rhombus, or nothing.
 * @typedef {{id: string, pid: string, name: string, gid: string, colour: string|null,
 *   rhombus: true, parent: null, master: string|null, card: any, members: string[],
 *   folded: boolean, hidden: number, warn: boolean, dim: boolean,
 *   at: {x: number, y: number}|null}} Rhombus
 *   `master` is the ref of the agent drawn as the rhombus (`card` its card). `at` is the stored
 *   place, an offset from the centre of the circle.
 * @typedef {{from: string, to: string, gid: string, kind: 'sub'|'project'}} Link
 * @typedef {{circles: Map<string, Circle>, nodes: Map<string, GraphNode>,
 *   projects: Map<string, Rhombus>, links: Link[],
 *   held?: Map<string, {kind: 'project'|'group', id: string}>}} GraphModel
 *   `held`: the agents not drawn, by the folded project or circle that holds them.
 */

const byId = (a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0);
const isSub = (card) => Boolean(card.sub) || card.main === false;

function circleOf(group, stored) {
  return {
    id: group.id,
    name: group.name,
    colour: group.colour_hex ?? (Number.isInteger(group.colour) ? hexOf(group.colour) : null),
    order: group.order ?? 0,
    temp: Boolean(group.pending),
    ungrouped: group.id === UNGROUPED,
    empty: true,
    folded: false,
    count: 0,
    warn: false,
    dim: false,
    nMain: 0,
    nSub: 0,
    nProjects: 0,
    stored: stored ?? null,
  };
}

/** Every project with the cards of its members that stand in its own group, and its master. */
function projectsIn(projects, cards, gidOf) {
  return [...projects].sort(byId).map((project) => {
    const members = project.members
      .filter((ref) => cards.has(ref) && gidOf(ref) === project.group)
      .sort();
    const card = members.includes(project.master) ? cards.get(project.master) : null;
    const master = card && !isSub(card) && card.word !== 'dead' ? project.master : null;
    return { project, members: members.filter((ref) => ref !== master), master };
  });
}

/**
 * @param {object} input
 * @param {any[]} input.cards with their optimistic overlays laid over; dismissed ones are left out
 * @param {any[]} input.groups live groups, temporary ones (`pending`) included
 * @param {any[]} [input.projects]
 * @param {Record<string, any>} [input.layout] stored places by group or project id
 * @param {boolean} [input.all] subagents and pane leftovers too
 * @param {((card: any) => boolean)|null} [input.match] the filter; what it refuses is dimmed
 * @param {Iterable<string>} [input.fold] ids of the circles folded on this surface
 * @returns {GraphModel}
 */
export function buildModel({
  cards,
  groups,
  projects = [],
  layout = {},
  all = false,
  match = null,
  fold = [],
}) {
  const folds = new Set(fold);
  const shown = new Map(
    cards
      .filter((card) => !card.dismissed && (all || !isSub(card)))
      .map((card) => [card.ref, card]),
  );
  const known = new Map(groups.map((group) => [group.id, group]));
  known.set(UNGROUPED, { id: UNGROUPED, name: 'Ungrouped', order: Number.MAX_SAFE_INTEGER });
  const own = (card) => (known.has(card.group_id) ? card.group_id : UNGROUPED);
  // A subagent stands with the agent it belongs to, whatever its own record says.
  const gidOf = (ref) => {
    const card = shown.get(ref);
    const parent = isSub(card) ? shown.get(card.parent) : null;
    return own(parent ?? card);
  };
  const dims = (card) => Boolean(match) && !match(card);

  const circles = new Map();
  const add = (gid) => {
    if (!circles.has(gid)) circles.set(gid, circleOf(known.get(gid), layout[gid]));
    return circles.get(gid);
  };
  const members = new Map();
  for (const ref of [...shown.keys()].sort()) {
    const circle = add(gidOf(ref));
    if (!members.has(circle.id)) members.set(circle.id, []);
    members.get(circle.id).push(shown.get(ref));
  }
  for (const group of [...known.values()].sort(byId)) {
    if (group.id !== UNGROUPED && (group.pending || layout[group.id])) add(group.id);
  }
  for (const circle of circles.values()) {
    const inside = members.get(circle.id) ?? [];
    circle.empty = inside.length === 0;
    circle.folded = folds.has(circle.id) && !circle.empty;
    circle.count = inside.filter((card) => !isSub(card)).length;
    circle.warn = inside.some(needsYou);
    circle.dim = Boolean(match) && inside.every(dims);
  }

  const rhombi = new Map();
  const hidden = new Set(); // refs that a folded project keeps out of sight
  const linked = new Map(); // ref -> the rhombus it is drawn towards
  const masters = new Map(); // ref of a master -> its rhombus
  const held = new Map(); // ref -> {kind, id} of the folded project or circle that holds it
  for (const entry of projectsIn(projects, shown, gidOf)) {
    const { project, master } = entry;
    const circle = circles.get(project.group);
    if (!circle || circle.folded || (!entry.members.length && !master)) continue;
    const folded = Boolean(project.collapsed);
    const inside = entry.members.map((ref) => shown.get(ref));
    const card = master ? shown.get(master) : null;
    if (master) masters.set(master, project.id);
    for (const ref of entry.members) {
      if (folded) {
        hidden.add(ref);
        held.set(ref, { kind: 'project', id: project.id });
      } else linked.set(ref, project.id);
    }
    const at = layout[project.id];
    rhombi.set(project.id, {
      id: project.id,
      pid: project.id,
      name: project.name,
      gid: circle.id,
      colour: Number.isInteger(project.colour) ? hexOf(project.colour) : circle.colour,
      rhombus: true,
      parent: null,
      master,
      card,
      members: folded ? [] : entry.members,
      folded,
      hidden: folded ? entry.members.length : 0,
      warn: folded && inside.some(needsYou),
      dim: card ? dims(card) : Boolean(match) && inside.every(dims),
      at: at ? { x: at.x, y: at.y } : null,
    });
    circle.nProjects += 1;
  }

  const nodes = new Map();
  const links = [];
  for (const ref of [...shown.keys()].sort()) {
    const card = shown.get(ref);
    const gid = gidOf(ref);
    const circle = circles.get(gid);
    const sub = isSub(card);
    const under = sub && hidden.has(card.parent);
    if (circle.folded) held.set(ref, { kind: 'group', id: gid });
    else if (under) held.set(ref, held.get(card.parent));
    if (circle.folded || masters.has(ref) || hidden.has(ref) || under) continue;
    let parent = null;
    /** @type {Link['kind']|null} */
    let kind = null;
    if (sub && masters.has(card.parent)) [parent, kind] = [masters.get(card.parent), 'sub'];
    else if (sub && shown.has(card.parent) && !hidden.has(card.parent)) {
      [parent, kind] = [card.parent, 'sub'];
    } else if (linked.has(ref)) [parent, kind] = [linked.get(ref), 'project'];
    nodes.set(ref, { id: ref, ref, card, gid, sub, parent, dim: dims(card) });
    if (parent) links.push({ from: ref, to: parent, gid, kind });
    if (sub) circle.nSub += 1;
    else circle.nMain += 1;
  }
  // Circles in the groups' own order, which is also the order they are drawn and placed in.
  const sorted = [...circles.values()].sort((a, b) => a.order - b.order || byId(a, b));
  return { circles: new Map(sorted.map((c) => [c.id, c])), nodes, projects: rhombi, links, held };
}

// What decides where things stand. Anything else about them changes only how they look.
const shapeOfCircle = (c) =>
  [c.order, c.empty, c.folded, c.nMain, c.nSub, c.nProjects, c.stored?.x, c.stored?.y, c.stored?.r]
    .map(String)
    .join();
const shapeOfNode = (n) => `${n.gid} ${n.sub} ${n.parent}`;
const shapeOfRhombus = (p) => `${p.gid} ${p.folded} ${p.master} ${p.at?.x} ${p.at?.y}`;

/**
 * What differs between two models, as far as layout goes. `added` and `removed` are ids of
 * circles, nodes and rhombi; `changedCircles` the ids of those still there whose nodes need a
 * new layout.
 * @param {GraphModel|null} prev @param {GraphModel} next
 */
export function diffModel(prev, next) {
  const added = [];
  const removed = [];
  const changed = new Set();
  let same = Boolean(prev);
  const compare = (kind, shape, home) => {
    const before = prev?.[kind] ?? new Map();
    for (const [id, item] of next[kind]) {
      const old = before.get(id);
      if (!old) added.push(id);
      if (old && shape(old) === shape(item)) continue;
      same = false;
      if (!home) continue;
      changed.add(home(item));
      if (old) changed.add(home(old));
    }
    for (const [id, item] of before) {
      if (next[kind].has(id)) continue;
      removed.push(id);
      same = false;
      if (home) changed.add(home(item));
    }
  };
  compare('circles', shapeOfCircle, null);
  compare('nodes', shapeOfNode, (n) => n.gid);
  compare('projects', shapeOfRhombus, (p) => p.gid);
  // A circle of another size has other room for its nodes.
  for (const [id, circle] of next.circles) {
    const old = prev?.circles.get(id);
    if (old && (old.empty !== circle.empty || old.folded !== circle.folded)) changed.add(id);
  }
  return {
    stateOnly: same,
    changedCircles: [...changed].filter((gid) => next.circles.has(gid)).sort(),
    added,
    removed,
  };
}
