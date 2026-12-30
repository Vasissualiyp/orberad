// What the graph does to projects and groups: the name asked for before something is made, the
// writes a drop asks for, renaming and folding.

import { attempt as write, confirmMerge, nameSheet } from '../actions/group-sheets.js';
import {
  createGroupAndMove,
  freeColour,
  moveAgents,
  projectOp,
  releaseAgents,
  saveLayout,
} from '../actions/groups.js';
import { runAction } from '../actions/menu.js';
import { groupList, projectList } from '../kernel/cards.js';
import { groupActions } from './menus.js';
import { UNGROUPED } from './model.js';

/** The name (and colour) for something new. @returns {Promise<{name: string, colour?: any}|null>} */
async function askName(sdk, title, colour) {
  let got = null;
  await nameSheet(sdk, title, {
    colour,
    label: 'Create',
    submit: (name, chosen) => void (got = { name, colour: chosen }),
  });
  return got;
}

/** The circles shown, so that the first place written on a device keeps all of them put. */
export const shownPlaces = (model) =>
  [...model.circles.values()].filter((c) => !c.temp).map(({ id, x, y }) => ({ id, x, y }));

async function newGroup(sdk, view, ids, at) {
  const place = view.placeGhostCircle(at);
  const got = await askName(sdk, 'New group', freeColour(groupList(sdk.state.get())));
  view.placeGhostCircle(null);
  view.setDrag(null);
  if (!got) return null;
  saveLayout(sdk, {}, { freeze: shownPlaces(view.model()) });
  const layout = { x: place.x, y: place.y };
  return createGroupAndMove(sdk, ids, got.name, { colour: got.colour, layout });
}

/** Members that stand in another circle than `group` follow their project there. */
function follow(sdk, view, ids, group) {
  const { nodes, projects } = view.model();
  const masters = new Map([...projects.values()].map((p) => [p.master, p.gid]));
  const elsewhere = ids.filter((ref) => (nodes.get(ref)?.gid ?? masters.get(ref)) !== group);
  if (!elsewhere.length) return;
  if (group === UNGROUPED) releaseAgents(sdk, elsewhere);
  else moveAgents(sdk, elsewhere, group);
}

const membersOf = (sdk, pid) =>
  projectList(sdk.state.get()).find((p) => p.id === pid)?.members ?? [];

/** The writes of a drop, by the outcome `dropOutcome` named. */
export const WRITES = {
  set: (view, { ids, group }) => moveAgents(view.sdk, ids, group),
  auto: (view, { ids }) => releaseAgents(view.sdk, ids),
  merge: (view, { from_group, into }) => {
    const { circles } = view.model();
    const named = (id) => ({ id, name: circles.get(id).name });
    return confirmMerge(view.sdk, named(from_group), named(into));
  },
  'new-group': (view, { ids }, at) => newGroup(view.sdk, view, ids, at),
  'new-project': async (view, { members, group, move }) => {
    const got = await askName(view.sdk, 'New project');
    if (!got) return;
    const args = { name: got.name, group, members };
    if (await write(view.sdk, 'New project', () => projectOp(view.sdk, 'new', args))) {
      follow(view.sdk, view, move, group);
    }
  },
  'project-add': async (view, { project, members, group }) => {
    const args = { project, members };
    if (await write(view.sdk, 'Add', () => projectOp(view.sdk, 'add', args))) {
      follow(view.sdk, view, members, group);
    }
  },
  'project-remove': async (view, { project, members }) => {
    const { sdk } = view;
    const args = { project, members };
    if (!(await write(sdk, 'Remove', () => projectOp(sdk, 'remove', args)))) return;
    // the last member to leave takes the project with it: there is nothing to add them back to
    if (!membersOf(sdk, project).length) return sdk.ui.toast('Removed from the project');
    const back = () => write(sdk, 'Undo', () => projectOp(sdk, 'add', args));
    sdk.ui.toast('Removed from the project', { action: { label: 'Undo', run: back } });
  },
  'project-move': async (view, { project, group }) => {
    const ids = membersOf(view.sdk, project);
    const args = { project, group };
    if (await write(view.sdk, 'Move', () => projectOp(view.sdk, 'move', args))) {
      follow(view.sdk, view, ids, group);
    }
  },
  'project-new-group': async (view, { project }, at) => {
    const ids = membersOf(view.sdk, project);
    const group = await newGroup(view.sdk, view, ids, at);
    if (group) await write(view.sdk, 'Move', () => projectOp(view.sdk, 'move', { project, group }));
  },
};

export function toggleFold(view, pid) {
  const collapsed = !view.model().projects.get(pid)?.folded;
  const args = { project: pid, collapsed };
  return write(view.sdk, 'Fold', () => projectOp(view.sdk, 'collapse', args));
}

/** The registered rename of a project; nothing when no part of the page offers one. */
export function renameProject(view, pid, event) {
  const { target, ctx, items } = groupActions(view.sdk, 'project', pid, { event });
  const rename = items.find((item) => item.id === 'project-rename');
  if (rename) runAction(rename, target, view.sdk, ctx);
}
