// What plugins show in a group of the groups' page, and in each of its projects
// (`core.group_sections`). The page is drawn anew after every write; a section stays mounted.

import { h } from '../../kernel/dom.js';
import { mountTitled, titledItems } from '../../ui/titled.js';

/** @param {any} sdk */
export function createGroupSections(sdk) {
  const mounted = new Map(); // key -> {el, view}
  let drawn = new Set();

  const end = (key) => {
    mounted.get(key).view.destroy();
    mounted.delete(key);
  };

  return {
    /**
     * The element with the sections of a group, or of a project in it; false without any.
     * @param {any} group @param {any} [project]
     */
    at(group, project) {
      const items = titledItems(sdk, 'core.group_sections');
      if (!items.length) return false;
      const key = project ? `p ${project.id}` : `g ${group.id}`;
      const ctx = { group, ...(project && { project }), sdk, phone: sdk.state.get().ui.phone };
      drawn.add(key);
      let one = mounted.get(key);
      if (one) one.view.update(ctx);
      else {
        const el = h('div', { class: 'grp-sections' });
        const view = mountTitled(el, items, ctx, { heading: 'h3', first: ctx });
        mounted.set(key, (one = { el, view }));
      }
      return one.el;
    },
    /** End what the last drawing no longer asked for. */
    sweep() {
      for (const key of [...mounted.keys()]) if (!drawn.has(key)) end(key);
      drawn = new Set();
    },
    destroy() {
      for (const key of [...mounted.keys()]) end(key);
    },
  };
}
