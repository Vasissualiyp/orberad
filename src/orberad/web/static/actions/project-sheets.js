// The sheets of what can be done to projects.

import { projectList, titleOf } from '../kernel/cards.js';
import { h } from '../kernel/dom.js';
import { attempt, formSheet, nameSheet, plural } from './group-sheets.js';
import { moveAgents, projectOp } from './groups.js';
import { clearPicked } from './pick.js';

export function renameProject(sdk, project) {
  return nameSheet(sdk, `Rename ${project.name}`, {
    name: project.name,
    colour: project.colour ?? 'inherit',
    inherit: true,
    submit: (name, colour) =>
      attempt(sdk, 'Rename', () => projectOp(sdk, 'rename', { project: project.id, name, colour })),
  });
}

export const foldProject = (sdk, project) =>
  attempt(sdk, 'Fold', () =>
    projectOp(sdk, 'collapse', { project: project.id, collapsed: !project.collapsed }),
  );

export async function removeProject(sdk, project) {
  const yes = await sdk.ui.confirm({
    title: `Remove project ${project.name}?`,
    body: 'Its agents stay where they are.',
    confirmLabel: 'Remove',
    danger: true,
  });
  if (yes) await attempt(sdk, 'Remove', () => projectOp(sdk, 'rm', { project: project.id }));
}

export const setMaster = (sdk, project, master) =>
  attempt(sdk, 'Master', () => projectOp(sdk, 'master', { project, master }));

export function masterSheet(sdk, project, members) {
  const choices = [{ ref: null, title: 'No master' }, ...members.filter((card) => !card.sub)];
  let chosen = project.master ?? null;
  const rows = choices.map((card) => {
    const input = /** @type {HTMLInputElement} */ (h('input', { type: 'radio', name: 'master' }));
    input.checked = card.ref === chosen;
    input.addEventListener('change', () => (chosen = card.ref));
    return h('label', { class: 'check' }, input, h('span', {}, titleOf(card)));
  });
  return formSheet(sdk, `Master of ${project.name}`, h('div', { class: 'master-rows' }, rows), {
    label: 'Save',
    submit: () => setMaster(sdk, project.id, chosen),
  });
}

/** A project of the picked agents, in the group of the first; the others join that group. */
export function projectFromSheet(sdk, cards) {
  const members = cards.filter((card) => !card.sub);
  const group = members[0]?.group_id ?? '__none';
  return nameSheet(sdk, `New project with ${plural(members.length)}`, {
    label: 'Create',
    submit: async (name) => {
      const args = { name, group, members: members.map((card) => card.ref) };
      if (!(await attempt(sdk, 'New project', () => projectOp(sdk, 'new', args)))) return false;
      const strays = members.filter((card) => card.group_id !== members[0].group_id);
      if (group !== '__none')
        await moveAgents(
          sdk,
          strays.map((card) => card.ref),
          group,
        );
      clearPicked(sdk);
      return true;
    },
  });
}

export const projectOfCard = (state, card) =>
  projectList(state).find((one) => one.id === card.project_id);
