// Dragging in the graph: what is dragged stays where it is, a ghost follows the pointer, and
// where it is let go decides what is written.

import { saveLayout } from '../actions/groups.js';
import { projectList } from '../kernel/cards.js';
import { startDrag } from '../ui/drag.js';
import { screenToWorld } from './camera.js';
import { hitNode, hitRhombus } from './hit.js';
import { NODE_R, RHOMB } from './layout.js';
import { UNGROUPED } from './model.js';
import { svg } from './node.js';
import { shownPlaces, WRITES } from './projects.js';
import { createZones } from './zones.js';

const KINDS = ['agent', 'agents', 'group', 'project'];
// a ghost smaller than a fingertip would be lost under it
const GHOST_MIN = 44;

const outcome = (op, args = {}) => ({ op, args });

/**
 * What a drop means, pure.
 * @param {object} drop
 * @param {string} drop.kind a drag kind: agent, agents, group, project
 * @param {{ids?: string[], gid: string, pid?: string|null, outside?: boolean}} drop.source
 *   `gid`: the circle it is in, or is; `pid`: its project; `outside`: let go away from it
 * @param {any} drop.target what the pointer is on, {kind, id, gid?, pid?}; null: nothing
 * @param {boolean} [drop.sameCircle] the target is the circle everything dragged is in already
 * @returns {{op: string, args: any}|null} null: nothing to do
 */
export function dropOutcome({ kind, source, target, sameCircle = false }) {
  const { ids, gid, pid } = source;
  if (kind === 'group') {
    const merge = target && target.id !== gid && gid !== UNGROUPED && target.id !== UNGROUPED;
    return merge ? outcome('merge', { from_group: gid, into: target.id }) : outcome('layout');
  }
  if (kind === 'project') {
    if (!target) return outcome('project-new-group', { project: pid });
    if (target.id === gid) return outcome('project-layout', { project: pid });
    return outcome('project-move', { project: pid, group: target.id });
  }
  if (!target) return outcome('new-group', { ids });
  if (target.kind === 'group') {
    if (sameCircle && pid && source.outside) {
      return outcome('project-remove', { project: pid, members: ids });
    }
    if (sameCircle) return outcome('keep', { ids });
    if (target.id === UNGROUPED) return outcome('auto', { ids });
    return outcome('set', { ids, group: target.id });
  }
  const project = target.kind === 'project' ? target.id : target.pid;
  if (project) {
    if (kind === 'agent' && pid === project) return null;
    return outcome('project-add', { project, members: ids, group: target.gid });
  }
  // several agents let go on one of a circle mean the circle
  if (kind === 'agents') {
    const circle = { kind: 'group', id: target.gid };
    return dropOutcome({ kind, source, target: circle, sameCircle: gid === target.gid });
  }
  const move = gid === target.gid ? [] : ids;
  return outcome('new-project', { members: [target.id, ...ids], group: target.gid, move });
}

/** Where the pointer is, in the world of the graph. */
export function worldAt(view, x, y) {
  const box = view.svg.getBoundingClientRect();
  return screenToWorld(view.camera(), x - box.left, y - box.top);
}

const projectOf = (sdk, ref) =>
  projectList(sdk.state.get()).find((p) => p.members.includes(ref))?.id ?? null;

/** Whether the point lies further from a project than its other members do. */
function outsideProject(view, pid, ref, at) {
  const rhombus = view.model().projects.get(pid);
  if (!rhombus) return false;
  const far = (p) => Math.hypot(p.x - rhombus.x, p.y - rhombus.y);
  const others = rhombus.members.filter((other) => other !== ref);
  const reach = others.map((other) => far(view.model().nodes.get(other)));
  return far(at) > Math.max(RHOMB * 3, ...reach) + NODE_R * 2;
}

/** What the point of the world is on, as far as the dragged thing can be dropped there. */
function targetAt(view, drag, at) {
  const { nodes, projects, circles } = view.model();
  if (drag.source.ids) {
    const others = [...nodes.values()].filter((n) => !drag.source.ids.includes(n.ref) && !n.sub);
    const ref = hitNode(at, others);
    if (ref) {
      return { kind: 'agent', id: ref, gid: nodes.get(ref).gid, pid: projectOf(view.sdk, ref) };
    }
    const pid = hitRhombus(at, projects);
    if (pid) return { kind: 'project', id: pid, gid: projects.get(pid).gid };
  }
  const exclude = drag.kind === 'group' ? drag.source.gid : undefined;
  const opts = exclude === undefined ? { purpose: 'drop' } : { purpose: 'drop', exclude };
  // where a group is depends on how it is drawn, so the layers say
  const group = (found) =>
    found.kind === 'empty' || (found.kind === 'group' && found.id !== exclude);
  const found = view.hit(at.x, at.y, opts, group);
  if (found?.kind !== 'group' || circles.get(found.id).temp) return null;
  return { kind: 'group', id: found.id };
}

function resolve(view, drag, x, y) {
  const at = worldAt(view, x, y);
  const target = targetAt(view, drag, at);
  const { source, kind } = drag;
  const { nodes } = view.model();
  const sameCircle =
    target?.kind === 'group' && (source.ids ?? []).every((r) => nodes.get(r)?.gid === target.id);
  if (kind === 'agent' && source.pid) {
    source.outside = outsideProject(view, source.pid, source.ids[0], at);
  }
  return { at, target, result: dropOutcome({ kind, source, target, sameCircle }) };
}

/** Places are the only writes that need no look at the outcome's arguments. */
function place(view, drag, op, at) {
  const { circles, projects, nodes } = view.model();
  const by = { x: at.x - drag.from.x, y: at.y - drag.from.y };
  if (op === 'keep') {
    // held where it was left until the page is loaded again; nothing is written
    for (const ref of drag.source.ids) {
      const node = nodes.get(ref);
      const centre = circles.get(node.gid);
      node.at = { x: node.x + by.x - centre.x, y: node.y + by.y - centre.y };
    }
    return view.relayout([...new Set(drag.source.ids.map((ref) => nodes.get(ref).gid))]);
  }
  const freeze = shownPlaces(view.model());
  if (op === 'layout') {
    const circle = circles.get(drag.source.gid);
    const r = circle.stored?.r;
    const next = { x: circle.x + by.x, y: circle.y + by.y, ...(r && { r }) };
    return saveLayout(view.sdk, { [circle.id]: next }, { freeze });
  }
  const rhombus = projects.get(drag.source.pid);
  const centre = circles.get(rhombus.gid);
  const next = { x: rhombus.x + by.x - centre.x, y: rhombus.y + by.y - centre.y };
  saveLayout(view.sdk, { [rhombus.id]: next }, { freeze });
}

/** A copy of the dragged elements as one picture, its middle where they were taken. A layer that
 * draws the groups adds its own picture of a dragged one, under the rest. */
function ghostOf(view, drag, x, y) {
  const elements = elementsOf(view, drag);
  const { k } = view.camera();
  const at = worldAt(view, x, y);
  const drawn = drag.kind === 'group' ? view.picture(drag.source.gid) : [];
  const box = drawn.length ? view.groupBox(drag.source.gid) : null;
  let half = box
    ? { w: (Math.abs(box.x - at.x) + box.w / 2) * k, h: (Math.abs(box.y - at.y) + box.h / 2) * k }
    : { w: 0, h: 0 };
  for (const el of elements) {
    const box = el.getBoundingClientRect();
    if (!box.width && !box.height) continue; // not drawn, as a claimed group's disc
    half = {
      w: Math.max(half.w, x - box.left, box.right - x),
      h: Math.max(half.h, y - box.top, box.bottom - y),
    };
  }
  const size = { w: Math.ceil(half.w) * 2, h: Math.ceil(half.h) * 2 };
  const grow = Math.max(1, GHOST_MIN / size.w);
  const picture = svg(
    'svg',
    {
      class: 'graph-svg-ghost',
      width: size.w * grow,
      height: size.h * grow,
      viewBox: `${at.x - size.w / 2 / k} ${at.y - size.h / 2 / k} ${size.w / k} ${size.h / k}`,
    },
    ...[...drawn, ...elements].map((el) => el.cloneNode(true)),
  );
  picture.style.setProperty('--name', view.svg.style.getPropertyValue('--name'));
  return picture;
}

const esc = (value) => CSS.escape(value);

/** The elements that make up what is dragged. */
function elementsOf(view, drag) {
  const find = (selector) => [...view.svg.querySelectorAll(selector)];
  if (drag.kind === 'project') return find(`.pj[data-pid="${esc(drag.source.pid)}"]`);
  if (drag.source.ids) return drag.source.ids.flatMap((r) => find(`[data-ref="${esc(r)}"]`));
  const { nodes, projects } = view.model();
  const inside = [...projects.values(), ...nodes.values()].filter((n) => n.gid === drag.source.gid);
  return [
    ...find(`.gc[data-gid="${esc(drag.source.gid)}"]`),
    ...inside.flatMap((n) => find(`[data-ref="${esc(n.id)}"], .pj[data-pid="${esc(n.id)}"]`)),
    ...find(`[data-label="${esc(drag.source.gid)}"]`),
  ];
}

/** What a press on a node, a circle or a rhombus would drag; null: nothing. */
function subject(view, thing) {
  const { nodes, projects, circles } = view.model();
  if (thing.kind === 'node') {
    const node = nodes.get(thing.ref);
    if (!node || node.sub) return null;
    const selection = view.selection();
    const ids = selection.has(node.ref)
      ? [...selection].filter((ref) => nodes.has(ref) && !nodes.get(ref).sub)
      : [node.ref];
    const pid = ids.length === 1 ? projectOf(view.sdk, node.ref) : null;
    const payload = ids.length === 1 ? { ref: node.ref, sid: node.card.sid } : { refs: ids };
    const kind = ids.length === 1 ? 'agent' : 'agents';
    return { kind, payload, source: { ids, gid: node.gid, pid }, quick: { refs: ids } };
  }
  if (thing.kind === 'project') {
    const { gid, name } = projects.get(thing.id);
    const payload = { id: thing.id, name };
    const source = { gid, pid: thing.id };
    return { kind: 'project', payload, source, quick: { kind: 'project', id: thing.id } };
  }
  const circle = circles.get(thing.id);
  if (!circle || circle.temp) return null;
  const payload = circle.ungrouped ? { id: circle.id } : { id: circle.id, name: circle.name };
  const quick = { kind: 'group', id: circle.id };
  return { kind: 'group', payload, source: { gid: circle.id }, quick };
}

/** Whether this page may change anything by dragging. */
export function mayDrag(sdk) {
  const { session, conn } = sdk.state.get();
  return session.role !== 'viewer' && !session.read_only && conn.sse !== 'down';
}

/** @param {any} view of createView */
export function createDrags(view) {
  const { sdk } = view;
  const zones = createZones(view);
  let marked = null;

  const mark = (el) => {
    if (el === marked) return;
    marked?.removeAttribute('data-drop');
    marked = el;
    el?.setAttribute('data-drop', '');
  };
  // the graph lies under the chat drawer and the overlays: only what is seen takes a drop
  // a toast that happens to lie over the graph does not swallow the drop
  const inGraph = (x, y) =>
    view.svg.contains(
      document.elementsFromPoint(x, y).find((el) => !el.closest('.toasts')) ?? null,
    );

  /** The drag as the layers are told of it. */
  const tell = (drag, at, target, result) =>
    view.setDrag({
      kind: drag.kind,
      ids: drag.source.ids ?? [],
      gid: drag.source.gid ?? null,
      at,
      target,
      op: result?.op ?? null,
    });

  /** Show what letting go here would do. */
  function preview(drag, x, y, over) {
    if (over || !inGraph(x, y)) {
      mark(null);
      view.placeGhostCircle(null);
      tell(drag, worldAt(view, x, y), null, null);
      return;
    }
    const { at, target, result } = resolve(view, drag, x, y);
    view.placeGhostCircle(/^(new-group|project-new-group)$/.test(result?.op) ? at : null);
    tell(drag, at, target, result);
    const moves = result && !/^(keep|layout|project-layout)$/.test(result.op);
    const selector = {
      group: () => `.gc[data-gid="${esc(target.id)}"]`,
      agent: () => `[data-ref="${esc(target.id)}"]`,
      project: () => `.pj[data-pid="${esc(target.id)}"]`,
    };
    mark(moves && target ? view.svg.querySelector(selector[target.kind]()) : null);
  }

  function drop(drag, x, y) {
    if (!inGraph(x, y)) return;
    const { at, result } = resolve(view, drag, x, y);
    if (!result) return;
    if (/^(keep|layout|project-layout)$/.test(result.op)) return place(view, drag, result.op, at);
    if (!sdk.state.get().session.features?.groups) return view.placeGhostCircle(null);
    WRITES[result.op](view, result.args, at);
  }

  return {
    /**
     * Follow a pointer that went down on a node, a circle or a rhombus.
     * @param {PointerEvent} event @param {{kind: string, id: string, ref?: string|null}} thing
     * @returns {boolean} whether it can be dragged
     */
    start(event, thing) {
      const drag = mayDrag(sdk) && subject(view, thing);
      if (!drag) return false;
      const { clientX: x, clientY: y } = event;
      drag.from = worldAt(view, x, y);
      const graph = {
        id: 'graph',
        zone: '.graph-svg',
        accepts: (kind) => KINDS.includes(kind),
        drop: (_payload, ctx) => ctx.el === view.svg && drop(drag, ctx.x, ctx.y),
      };
      const quick = {
        id: 'quick-zone',
        zone: '.qzone',
        accepts: (kind) => KINDS.includes(kind),
        drop: (_payload, ctx) => zones.run(ctx.el, ctx.event),
      };
      startDrag(event, {
        kind: drag.kind,
        payload: drag.payload,
        sdk,
        targets: [...sdk.points.items('core.drop_targets'), quick, graph],
        ghost: () => ghostOf(view, drag, x, y),
        onStart: () => zones.show(drag.quick, x, y, event),
        onMove(move) {
          zones.move(move.x, move.y);
          preview(drag, move.x, move.y, move.target && move.target !== graph);
        },
        onEnd({ dropped, target }) {
          zones.hide();
          mark(null);
          // a drop on empty space keeps its circle while the name is asked for
          if (!dropped || target !== graph) view.placeGhostCircle(null);
          // a ghost that is left is a new group being named: newGroup ends the drag then
          if (!view.ghost()) view.setDrag(null);
        },
      });
      return true;
    },
    destroy() {
      zones.hide();
      mark(null);
    },
  };
}
