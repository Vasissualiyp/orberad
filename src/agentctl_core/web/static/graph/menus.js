// The menus of the graph, from the registries: an agent's actions, a group's, a project's.

import { groupItems, groupMenu } from '../actions/group-offer.js';
import { openActionMenu } from '../actions/menu.js';
import { cardOf, groupList, projectList } from '../kernel/cards.js';
import { UNGROUPED } from './model.js';

/** The group or project a circle or a rhombus stands for; none for the ungrouped. */
const targetOf = (state, kind, id) =>
  id === UNGROUPED
    ? null
    : ((kind === 'group' ? groupList(state) : projectList(state)).find((one) => one.id === id) ??
      null);

/**
 * The group actions that apply to a group or a project of the graph.
 * @param {any} sdk @param {'group'|'project'} kind @param {string} id
 * @returns {{target: any, ctx: any, items: any[]}}
 */
export function groupActions(sdk, kind, id, { event = null } = {}) {
  const target = targetOf(sdk.state.get(), kind, id);
  return { target, ...groupItems(sdk, kind, target, { surface: 'graph', event }) };
}

/**
 * The menu of what was pressed: a node or a master rhombus, a project, a group.
 * @param {any} view @param {{x: number, y: number}} at
 * @param {{kind: string, id: string, ref?: string|null}} thing @param {Event} event
 */
export function openGraphMenu(view, at, thing, event) {
  const { sdk } = view;
  const kind = { circle: 'group', project: 'project' }[thing.kind];
  const target = kind && targetOf(sdk.state.get(), kind, thing.id);
  if (target) return groupMenu(at, kind, target, sdk, { surface: 'graph', event });
  const card = thing.kind === 'node' && cardOf(sdk.state.get(), thing.ref);
  if (!card) return;
  const { role, features = {} } = sdk.state.get().session;
  openActionMenu(at, card, sdk, {
    surface: 'menu',
    role,
    features,
    via: 'click',
    open: view.open,
  });
}
