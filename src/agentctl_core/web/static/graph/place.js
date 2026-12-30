// Where the things of a model stand, pure: no DOM, and no layout when only looks changed.

import { layoutNodes, packGroups, TALL } from './layout.js';
import { diffModel } from './model.js';

/**
 * Keeps where circles and nodes stand between models. A change of looks alone costs no layout;
 * only circles whose members or size changed are laid out again, and shown circles stay put
 * unless they would overlap.
 */
export function createPlacer() {
  let prev = null;
  let places = new Map(); // gid -> {x, y, r}
  const offsets = new Map(); // id -> {gid, dx, dy}
  let storedIds = [];
  let wasTall = false;
  const holds = new Map(); // ref -> {gid, at}: left somewhere by hand
  const items = (model, gid) =>
    [...model.nodes.values(), ...model.projects.values()].filter((item) => item.gid === gid);

  function arrange(model, gid) {
    const members = items(model, gid);
    const before = new Map();
    for (const { id } of members) {
      const old = offsets.get(id);
      if (old?.gid === gid) before.set(id, old);
    }
    for (const [id, at] of layoutNodes(places.get(gid), members, before)) {
      offsets.set(id, { gid, ...at });
    }
  }

  return {
    places: () => places,
    offset: (id) => offsets.get(id),
    /**
     * @param {any} model @param {Record<string, any>} layout the stored places
     * @param {Iterable<string>} [again] circles to lay out again in any case
     * @param {number} [aspect] the view's height over its width
     */
    place(model, layout, again = [], aspect = 0) {
      const forced = new Set(again);
      for (const node of model.nodes.values()) {
        if (forced.has(node.gid) && node.at) holds.set(node.id, { gid: node.gid, at: node.at });
        const held = holds.get(node.id);
        if (held?.gid === node.gid) node.at = held.at;
      }
      // a stored place that is gone was given up: everything goes back to the automatic layout
      const reset = storedIds.some((gid) => model.circles.has(gid) && !layout[gid]);
      storedIds = [...model.circles.keys()].filter((gid) => layout[gid]);
      // with nothing stored the view's shape decides; its first size may not have been the real one
      const turned = !storedIds.length && aspect >= TALL !== wasTall;
      wasTall = aspect >= TALL;
      if (turned) prev = null;
      if (reset || turned) places = new Map();
      const diff = diffModel(prev, model);
      prev = model;
      const changed = new Set([...diff.changedCircles, ...forced]);
      if (!diff.stateOnly) {
        const stored = /** @type {Record<string, any>} */ ({});
        for (const gid of model.circles.keys()) {
          const at = places.get(gid);
          if (layout[gid] || at) stored[gid] = layout[gid] ?? { x: at.x, y: at.y };
        }
        const next = packGroups([...model.circles.values()], stored, { aspect });
        for (const [gid, at] of next) if (places.get(gid)?.r !== at.r) changed.add(gid);
        places = next;
      }
      for (const gid of changed) if (places.has(gid)) arrange(model, gid);
      for (const id of offsets.keys()) {
        if (!model.nodes.has(id) && !model.projects.has(id)) offsets.delete(id);
      }
      return { ...diff, reset: reset || turned };
    },
  };
}
