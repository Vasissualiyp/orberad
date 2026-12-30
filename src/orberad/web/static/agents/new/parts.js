// The controls of the New agent form: how they are laid out, filled and read.

import { groupList, projectList } from '../../kernel/cards.js';
import { h } from '../../kernel/dom.js';
import { field, segmented } from '../../ui/form.js';
import * as logic from './logic.js';

/** A text box, unless the attributes say otherwise. */
const input = (attrs) => /** @type {HTMLInputElement} */ (h('input', { type: 'text', ...attrs }));

/** Whether what a control is made of differs from the last time; it is left alone when not. */
function changed(el, made) {
  const next = JSON.stringify(made);
  if (el.dataset.made === next) return false;
  el.dataset.made = next;
  return true;
}

function options(select, rows, value) {
  if (changed(select, rows)) {
    select.replaceChildren(...rows.map(([v, label]) => h('option', { value: v }, label)));
  }
  select.value = rows.some(([v]) => v === value) ? value : (rows[0]?.[0] ?? '');
}

/** The controls of the form, laid out. */
export function formParts(features, prompt, path, sessions, sources, on) {
  const machines = h('div', { class: 'new-chips', role: 'radiogroup', 'aria-label': 'Machine' });
  const agents = h('div', {});
  const tmux = /** @type {HTMLSelectElement} */ (h('select', {}));
  const group = /** @type {HTMLSelectElement} */ (h('select', { onchange: on.onGroup }));
  const project = /** @type {HTMLSelectElement} */ (h('select', {}));
  const model = input({ placeholder: 'Default' });
  const name = input({ autocapitalize: 'off', spellcheck: 'false' });
  const worktree = input({ autocapitalize: 'off', spellcheck: 'false' });
  const error = h('p', { class: 'field-error', role: 'alert', hidden: true });
  const start = h('button', { type: 'submit', class: 'btn primary new-start' }, 'Start agent');
  const choose = h('button', { type: 'button', class: 'btn', onclick: on.onChoose }, 'Choose…');
  const keys = 'Tab completes, Alt+Backspace takes off the last folder';
  const dirField = h('div', {}, field('Directory', path.box, { hint: keys }), path.note);
  const modelField = field('Model', model);
  const modelRow = h('div', { class: 'new-model' });
  model.before(modelRow);
  modelRow.append(model, choose);
  const machinesField = h(
    'div',
    { class: 'field' },
    h('span', { class: 'field-name' }, 'Machine'),
    machines,
  );
  const modes = features.sessions
    ? h(
        'div',
        { class: 'field' },
        h('span', { class: 'field-name' }, 'Session'),
        segmented(
          [
            { value: 'new', label: 'New' },
            { value: 'resume', label: 'Resume' },
          ],
          'new',
          on.onMode,
          { label: 'Session' },
        ),
      )
    : null;
  const promptRow = h('div', {}, field('Prompt', prompt.box), prompt.actions, prompt.refs.pills);
  const worktreeField = field('Worktree', worktree);
  const groupField = field('Group', group);
  const projectField = field('Project', project);
  const form = /** @type {HTMLFormElement} */ (
    h(
      'form',
      { class: 'new-form', novalidate: true, autocomplete: 'off' },
      sources.el,
      machinesField,
      h('div', { class: 'field' }, h('span', { class: 'field-name' }, 'Agent'), agents),
      modes,
      sessions.el,
      dirField,
      field('tmux session', tmux),
      promptRow,
      modelField,
      field('Name', name, { hint: 'A letter, then letters, digits or dashes' }),
      worktreeField,
      groupField,
      projectField,
      error,
      h('div', { class: 'new-actions' }, start),
    )
  );

  const fail = (text) => {
    error.textContent = text;
    error.hidden = !text;
  };
  return {
    ...{ form, fail, machines, machinesField, modes, agents, tmux, group, groupField },
    ...{ project, projectField, model, name, worktree, worktreeField, dirField, promptRow, start },
  };
}

/** One machine to choose; `why` says what stops an agent from starting on it. */
function chip({ name, why }, chosen, onPick) {
  const radio = input({ type: 'radio', name: 'host', value: name, disabled: !!why });
  radio.checked = name === chosen;
  radio.addEventListener('change', onPick);
  const text = h('span', {}, name, why && h('small', {}, why));
  return h('label', { class: 'new-chip', title: why }, radio, text);
}

/** The machines to choose from, the likeliest first; one that cannot start says why. */
export function showMachines(parts, ranked, rows, chosen, onPick) {
  parts.machinesField.hidden = ranked.length < 2;
  const made = ranked.map(({ name }) => ({ name, why: logic.hostRefusal(rows.get(name)) }));
  if (!changed(parts.machines, [chosen, made])) return;
  parts.machines.replaceChildren(...made.map((one) => chip(one, chosen, () => onPick(one.name))));
}

export function showKinds(parts, kinds, chosen, onPick) {
  const rows = kinds.map((k) => ({
    value: k.id,
    label: k.default ? `${k.label} (default)` : k.label,
  }));
  parts.agents.replaceChildren(segmented(rows, chosen, onPick, { label: 'Agent' }));
}

export function showGroups(sdk, parts, features, wanted) {
  const rows = features.groups ? groupList(sdk.state.get()).filter((g) => !g.pending) : [];
  parts.groupField.hidden = !features.groups;
  const value = wanted.group ?? parts.group.value;
  options(parts.group, [['', 'Automatic'], ...rows.map((g) => [g.id, g.name])], value);
}

/** The projects of the chosen group. */
export function showProjects(sdk, parts, features, wanted) {
  const rows = projectList(sdk.state.get()).filter((p) => p.group === parts.group.value);
  parts.projectField.hidden = !features.groups || !rows.length;
  const value = wanted.project ?? parts.project.value;
  options(parts.project, [['', 'None'], ...rows.map((p) => [p.id, p.name])], value);
}

export function showTmux(parts, answer) {
  const fresh = ['', `New session (${answer.next_session || 'automatic'})`];
  const rows = [fresh, ...answer.tmux_sessions.map((s) => [s, s])];
  options(parts.tmux, rows, parts.tmux.value);
}

/** What the form asks to start, or what is missing from it. */
export function readForm(parts, { mode, host, kind, chosen, prompt, path }) {
  const resume = mode === 'resume' ? chosen : null;
  const words = resume ? '' : prompt.expanded();
  const cwd = resume ? resume.cwd : path.value;
  if (mode === 'resume' && !resume) return { problem: 'Choose the session to resume.' };
  if (!cwd) return { problem: 'Give the directory to start in.' };
  if (logic.byteLength(words) > logic.PROMPT_MAX) return { problem: 'The prompt is too long.' };
  const body = logic.startBody({
    kind,
    cwd,
    host,
    prompt: words,
    model: parts.model.value,
    name: parts.name.value,
    tmux_session: parts.tmux.value,
    resume: resume?.session_id,
    worktree: parts.worktree.value,
    join_project: parts.project.value,
    group: parts.group.value,
  });
  return { body, used: { host, kind, cwd } };
}
