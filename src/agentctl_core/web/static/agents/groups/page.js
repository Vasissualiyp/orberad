// The page of the groups: their order, names, colours, rules and projects.

import {
  attempt,
  nameTaken,
  newGroupSheet,
  registryOf,
  renameGroup,
  reorderIds,
  swatch,
} from '../../actions/group-sheets.js';
import { groupMenu, membersOf } from '../../actions/group-offer.js';
import {
  foldProject,
  masterSheet,
  removeProject,
  renameProject,
} from '../../actions/project-sheets.js';
import { groupOp } from '../../actions/groups.js';
import { cardOf, titleOf } from '../../kernel/cards.js';
import { hexOf } from '../../kernel/colour.js';
import { loadCss } from '../../kernel/css.js';
import { h, icon } from '../../kernel/dom.js';
import * as sdk from '../../sdk/index.js';
import { ruleChips, ruleForm } from './rules.js';
import { createGroupSections } from './sections.js';

const byOrder = (a, b) => a.order - b.order || a.name.localeCompare(b.name);

const button = (label, symbol, run, extra = {}) => {
  const el = h(
    'button',
    { type: 'button', class: 'btn icon-btn', 'aria-label': label, title: label, ...extra },
    icon(symbol),
  );
  el.addEventListener('click', run);
  return el;
};

/** @type {import('../../sdk/types.js').ViewFactory} */
export function createGroupsPage(el) {
  loadCss('css/groups.css');
  let registry = null;
  let asked = 0;
  let gone = false;
  const sections = createGroupSections(sdk);
  const rows = h('ol', { class: 'grp-rows', 'aria-label': 'Groups' });
  const add = h('button', { type: 'button', class: 'btn' }, icon('plus'), 'New group');
  add.addEventListener('click', () => newGroupSheet(sdk, []));
  // the shell draws the page's title
  el.append(h('div', { class: 'scroll' }, h('div', { class: 'grp-top' }, add), rows));
  const canWrite = () => sdk.state.get().session.role !== 'viewer';

  async function load() {
    const n = (asked += 1);
    let next;
    try {
      next = await registryOf(sdk);
    } catch (error) {
      rows.replaceChildren(h('li', { class: 'empty' }, `Could not load: ${error.message}.`));
      return;
    }
    if (n !== asked || gone) return;
    registry = next;
    draw();
  }

  /** Every write names the revision that the page was drawn from. */
  const write = (label, op, args) =>
    attempt(sdk, label, () => groupOp(sdk, op, args, { expectRev: registry.rev }));

  const sorted = () => [...registry.groups].sort(byOrder);

  function move(id, by) {
    const ids = sorted().map((group) => group.id);
    const target = ids[ids.indexOf(id) + by];
    if (target) write('Reorder', 'reorder', { ids: reorderIds(ids, id, target, by > 0) });
  }

  function renaming(group, name) {
    const box = /** @type {HTMLInputElement} */ (
      h('input', { type: 'text', value: group.name, maxlength: '60', 'aria-label': 'Name' })
    );
    let done = false;
    const stop = (save) => {
      if (done) return;
      done = true;
      const value = box.value.trim();
      box.replaceWith(name);
      name.focus();
      if (!save || !value || value === group.name) return;
      if (nameTaken(registry.groups, value, group.id)) {
        return sdk.ui.toast('A group has this name already', { tone: 'error' });
      }
      write('Rename', 'rename', { group: group.id, new_name: value });
    };
    box.addEventListener('keydown', (event) => {
      if (event.key !== 'Enter' && event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      stop(event.key === 'Enter');
    });
    box.addEventListener('blur', () => stop(false));
    name.replaceWith(box);
    box.select();
    box.focus();
  }

  function projectRow(project, group) {
    const state = sdk.state.get();
    const master = project.master && cardOf(state, project.master);
    const facts = [
      `${project.members.length} agents`,
      master && `master ${titleOf(master)}`,
      project.collapsed && 'folded',
    ];
    const members = () => membersOf(sdk.state.get(), 'project', project);
    return h(
      'li',
      { class: 'grp-project', 'data-project': project.id },
      h('span', { class: 'grp-project-name' }, project.name),
      h('span', { class: 'muted' }, facts.filter(Boolean).join(', ')),
      canWrite() && [
        button(`Rename project ${project.name}`, 'pencil', () => renameProject(sdk, project)),
        button(`Fold ${project.name}`, 'chevron-down', () => foldProject(sdk, project)),
        button(`Master of ${project.name}`, 'diamond', () => masterSheet(sdk, project, members())),
        button(`Remove project ${project.name}`, 'trash', () => removeProject(sdk, project)),
      ],
      sections.at(group, project),
    );
  }

  function row(group, at, count) {
    const all = membersOf(sdk.state.get(), 'group', group);
    const members = all.filter((card) => card.main !== false && card.word !== 'dead');
    const grip = h('span', { class: 'sec-grip', 'aria-hidden': 'true' });
    const name = h('button', { type: 'button', class: 'grp-name' }, group.name);
    name.addEventListener('click', () => canWrite() && renaming(group, name));
    const colour = button(`Colour of ${group.name}`, 'dot', () => renameGroup(sdk, group));
    colour.replaceChildren(swatch(hexOf(group.colour)));
    const adder = h('button', { type: 'button', class: 'btn quiet' }, '+ Rule');
    const form = ruleForm((rule) =>
      write('Rules', 'rule', { group: group.id, action: 'add', rule }),
    );
    form.hidden = true;
    adder.addEventListener('click', () => {
      form.hidden = !form.hidden;
      if (!form.hidden) /** @type {HTMLElement} */ (form.querySelector('input'))?.focus();
    });
    const more = button(`Actions of ${group.name}`, 'more', (event) =>
      groupMenu(more, 'group', group, sdk, { surface: 'groups-page', event }),
    );
    const tools = canWrite() && [
      button(`Move ${group.name} up`, 'chevron-up', () => move(group.id, -1), {
        disabled: at === 0,
      }),
      button(`Move ${group.name} down`, 'chevron-down', () => move(group.id, 1), {
        disabled: at === count - 1,
      }),
      more,
    ];
    const head = h(
      'div',
      { class: 'grp-head' },
      canWrite() && grip,
      colour,
      name,
      h('span', { class: 'muted grp-count' }, `${members.length} agents`),
      tools,
    );
    grip.addEventListener('pointerdown', (event) => {
      if (event.pointerType === 'touch') return;
      const payload = { id: group.id, name: group.name };
      sdk.dnd.start('group', payload, event, { ghost: () => head });
    });
    const projects = registry.projects.filter((project) => project.group === group.id);
    return h(
      'li',
      { class: 'grp-row', 'data-gid': group.id, 'data-group': group.id },
      head,
      group.description && h('p', { class: 'muted grp-about' }, group.description),
      h(
        'div',
        { class: 'grp-rules' },
        ruleChips(group.rules, (rule) =>
          write('Rules', 'rule', { group: group.id, action: 'rm', rule }),
        ),
        canWrite() && adder,
      ),
      form,
      projects.length > 0 &&
        h(
          'ul',
          { class: 'grp-projects' },
          projects.map((project) => projectRow(project, group)),
        ),
      sections.at(group),
    );
  }

  function draw() {
    add.hidden = !canWrite();
    const groups = sorted();
    rows.replaceChildren(...groups.map((group, at) => row(group, at, groups.length)));
    sections.sweep();
    if (!groups.length) rows.append(h('li', { class: 'empty' }, 'No groups yet.'));
  }

  const stop = sdk.events.on('groups.written', load);
  load();
  return {
    update: () => load(),
    focus: () => add.focus(),
    destroy() {
      gone = true;
      stop();
      sections.destroy();
      el.replaceChildren();
    },
  };
}
