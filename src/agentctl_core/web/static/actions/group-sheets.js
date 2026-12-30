// The sheets and menus of what can be done to groups and projects.

import { cardList, cardOf, groupList, titleOf } from '../kernel/cards.js';
import { hexOf } from '../kernel/colour.js';
import { loadCss } from '../kernel/css.js';
import { h, icon } from '../kernel/dom.js';
import { field } from '../ui/form.js';
import { mark } from './agent.js';
import { explain } from './errors.js';
import {
  PALETTE,
  createGroupAndMove,
  freeColour,
  groupOp,
  moveAgents,
  releaseAgents,
} from './groups.js';
import { clearPicked } from './pick.js';

export const byOrder = (a, b) => a.order - b.order || a.name.localeCompare(b.name);
const tidy = (name) => name.trim().replace(/\s+/g, ' ');
export const plural = (n) => `${n} ${n === 1 ? 'agent' : 'agents'}`;

/** `ids` with `moved` put before or after `target`; a target that is not there means the end. */
export function reorderIds(ids, moved, target, after = false) {
  if (moved === target) return ids;
  const rest = ids.filter((id) => id !== moved);
  const at = rest.indexOf(target);
  rest.splice(at < 0 ? rest.length : at + (after ? 1 : 0), 0, moved);
  return rest;
}

/** The other group that already has this name, if one does. */
export const nameTaken = (groups, name, except) =>
  groups.find((g) => g.id !== except && g.name.toLowerCase() === tidy(name).toLowerCase());

export const registryOf = (sdk) => sdk.api.get('/api/groups');

/** Pages that hold their own copy of the registry read it again. */
const written = (sdk) => sdk.events?.emit('groups.written');

/** Run a write and say why it failed. @returns {Promise<boolean>} */
export async function attempt(sdk, what, run) {
  try {
    await run();
    return true;
  } catch (error) {
    const message = explain(error, what);
    if (message) sdk.ui.toast(message, { tone: 'error' });
    return false;
  } finally {
    written(sdk);
  }
}

export function swatch(hex) {
  const dot = h('span', { class: 'swatch', 'aria-hidden': 'true' });
  if (hex) dot.style.setProperty('--g', hex);
  return dot;
}

/** The colours of a group as radios; with `inherit`, also "the one of its group". */
function palette(chosen, inherit) {
  let value = chosen;
  const one = (colour, name) => {
    const input = /** @type {HTMLInputElement} */ (
      h('input', { type: 'radio', name: 'colour', 'aria-label': name })
    );
    input.checked = colour === value;
    input.addEventListener('change', () => (value = colour));
    const hex = colour === 'inherit' ? '' : hexOf(colour);
    return h('label', { class: 'swatch-pick', title: name }, input, swatch(hex));
  };
  const el = h(
    'fieldset',
    { class: 'swatches' },
    h('legend', {}, 'Colour'),
    inherit && one('inherit', 'The colour of the group'),
    PALETTE.map((colour, at) => one(colour, `Colour ${at + 1}`)),
  );
  return { el, value: () => value };
}

/**
 * A form in a sheet. `submit` answers false to keep it open.
 * @param {any} sdk @param {string} title @param {any} body
 * @param {{label: string, danger?: boolean,
 *   submit: () => any}} how @returns {Promise<void>} resolves when the sheet closes
 */
export function formSheet(sdk, title, body, { label, danger, submit }) {
  loadCss('css/groups.css');
  return new Promise((resolve) => {
    let sheet = null;
    const kind = danger ? 'btn danger' : 'btn primary';
    const go = /** @type {HTMLButtonElement} */ (
      h('button', { type: 'submit', class: kind }, label)
    );
    const cancel = h('button', { type: 'button', class: 'btn' }, 'Cancel');
    cancel.addEventListener('click', () => sheet.close());
    const actions = h('div', { class: 'sheet-actions' }, cancel, go);
    const form = h('form', {}, body, actions);
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      go.disabled = true;
      if ((await submit()) === false) go.disabled = false;
      else sheet.close();
    });
    sheet = sdk.ui.sheet(title, form, { onClose: () => resolve() });
  });
}

const textBox = (value, extra = {}) =>
  /** @type {HTMLInputElement} */ (
    h('input', { type: 'text', autocomplete: 'off', value, 'data-autofocus': true, ...extra })
  );

/**
 * A name, and for a group or a project a colour.
 * @param {any} sdk @param {string} title
 * @param {{name?: string, colour?: number|'inherit', inherit?: boolean, label?: string,
 *   check?: (name: string) => string, submit: (name: string, colour: any) => any}} how
 *   `check` returns what is wrong with the name
 */
export function nameSheet(sdk, title, how) {
  const { name = '', colour, inherit, label = 'Save', check, submit } = how;
  const box = textBox(name, { maxlength: '60', required: true });
  const wrong = h('p', { class: 'field-error', role: 'alert' });
  const colours = colour === undefined ? null : palette(colour, inherit);
  return formSheet(sdk, title, [field('Name', box), wrong, colours?.el], {
    label,
    submit: () => {
      const value = tidy(box.value);
      wrong.textContent = value ? (check?.(value) ?? '') : 'Give it a name';
      if (wrong.textContent) return false;
      return submit(value, colours?.value());
    },
  });
}

// -- moving agents

export function newGroupSheet(sdk, refs) {
  return nameSheet(sdk, 'New group', {
    colour: freeColour(groupList(sdk.state.get())),
    label: 'Create',
    submit: (name, colour) =>
      void createGroupAndMove(sdk, refs, name, { colour }).then(() => written(sdk)),
  });
}

/** Where to put agents: a group, a new one, or wherever the grouping rules say. */
export function openMoveSheet(sdk, refs, ctx = {}) {
  loadCss('css/groups.css');
  const state = sdk.state.get();
  const only = refs.length === 1 && cardOf(state, refs[0]);
  const members = cardList(state, { all: false });
  let sheet = null;
  let remember = null;
  const done = (run) => {
    sheet.close();
    if (ctx.cards) clearPicked(sdk);
    return run();
  };
  const row = (label, hex, meta, run) =>
    h(
      'button',
      { type: 'button', class: 'move-row', onclick: run },
      hex.startsWith('#') ? swatch(hex) : icon(hex),
      h('span', { class: 'move-name' }, label),
      meta !== null && h('span', { class: 'move-count' }, meta),
    );
  const moveTo = (id) => () =>
    done(() => moveAgents(sdk, refs, id, { remember: remember.checked }));
  const rows = groupList(state).map((group) => {
    const count = members.filter((card) => card.group_id === group.id).length;
    return row(group.name, group.colour_hex, count, moveTo(group.id));
  });

  const name = textBox('', { maxlength: '60', 'data-autofocus': false, required: true });
  const colours = palette(freeColour(groupList(state)), false);
  const maker = h(
    'form',
    { class: 'move-new', hidden: true },
    field('Name of the new group', name),
    colours.el,
    h('button', { type: 'submit', class: 'btn primary' }, 'Create and move'),
  );
  maker.addEventListener('submit', (event) => {
    event.preventDefault();
    const how = { colour: colours.value(), remember: remember.checked };
    if (name.value.trim()) done(() => createGroupAndMove(sdk, refs, name.value, how));
  });
  const create = row('New group…', 'plus', null, () => {
    maker.hidden = false;
    name.focus();
  });
  const automatic = row('Automatic (grouping rules decide)', 'rotate-ccw', null, () =>
    done(() => releaseAgents(sdk, refs)),
  );
  rows.push(create, automatic);

  const search = textBox('', { type: 'search', 'aria-label': 'Find a group' });
  search.setAttribute('placeholder', 'Find a group');
  remember = /** @type {HTMLInputElement} */ (h('input', { type: 'checkbox' }));
  const shown = () => rows.filter((one) => !one.hidden);
  search.addEventListener('input', () => {
    const wanted = search.value.trim().toLowerCase();
    for (const one of rows.slice(0, -2))
      one.hidden = !one.textContent.toLowerCase().includes(wanted);
  });
  const list = h('div', { class: 'move-rows' }, rows);
  const body = h(
    'div',
    { class: 'move' },
    search,
    list,
    maker,
    h('label', { class: 'check' }, remember, h('span', {}, 'Remember: future agents here follow')),
  );
  body.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && event.target === search) {
      event.preventDefault();
      shown()[0]?.click();
      return;
    }
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    const stops = [search, ...shown()];
    const at = stops.indexOf(/** @type {any} */ (document.activeElement));
    if (!step || at < 0) return;
    event.preventDefault();
    stops[(at + step + stops.length) % stops.length].focus();
  });
  sheet = sdk.ui.sheet(`Move ${only ? titleOf(only) : plural(refs.length)} to`, body);
}

// -- groups

export async function renameGroup(sdk, group) {
  const registry = await registryOf(sdk);
  return nameSheet(sdk, `Rename ${group.name}`, {
    name: group.name,
    colour: group.colour,
    check: (name) =>
      nameTaken(registry.groups, name, group.id) ? 'A group has this name already' : '',
    submit: (name, colour) =>
      attempt(sdk, 'Rename', () =>
        groupOp(
          sdk,
          'rename',
          { group: group.id, new_name: name, colour },
          { expectRev: registry.rev },
        ),
      ),
  });
}

export async function describeGroup(sdk, group) {
  const registry = await registryOf(sdk);
  const held = registry.groups.find((one) => one.id === group.id) ?? group;
  const about = /** @type {HTMLTextAreaElement} */ (
    h('textarea', { rows: '3', maxlength: '500', 'data-autofocus': true })
  );
  about.value = held.description ?? '';
  const words = textBox((held.keywords ?? []).join(', '), { 'data-autofocus': false });
  const body = [field('Description', about), field('Keywords', words, { hint: 'Comma separated' })];
  return formSheet(sdk, `Describe ${group.name}`, body, {
    label: 'Save',
    submit: () => {
      const keywords = words.value.split(',').map(tidy).filter(Boolean);
      const args = { group: group.id, description: about.value.trim(), keywords };
      return attempt(sdk, 'Describe', () =>
        groupOp(sdk, 'describe', args, { expectRev: registry.rev }),
      );
    },
  });
}

/** Ask, then move everything of `from` into `into`. */
export async function confirmMerge(sdk, from, into, rev) {
  const yes = await sdk.ui.confirm({
    title: `Merge ${from.name} into ${into.name}?`,
    body: `${from.name} disappears; its agents, rules and projects move.`,
    confirmLabel: 'Merge',
  });
  if (!yes) return false;
  const args = { from_group: from.id, into: into.id };
  return attempt(sdk, 'Merge', () => groupOp(sdk, 'merge', args, { expectRev: rev }));
}

export async function mergeGroup(sdk, group) {
  const registry = await registryOf(sdk);
  const others = registry.groups.filter((one) => one.id !== group.id).sort(byOrder);
  if (!others.length) return void sdk.ui.toast('There is no other group.');
  const select = /** @type {HTMLSelectElement} */ (
    h(
      'select',
      { 'data-autofocus': true },
      others.map((one) => h('option', { value: one.id }, one.name)),
    )
  );
  let into = null;
  await formSheet(sdk, `Merge ${group.name} into`, field('Group', select), {
    label: 'Merge…',
    submit: () => void (into = others.find((one) => one.id === select.value)),
  });
  if (into) await confirmMerge(sdk, group, into, registry.rev);
}

export async function archiveGroup(sdk, group, members) {
  const registry = await registryOf(sdk);
  const yes = await sdk.ui.confirm({
    title: `Archive ${group.name}?`,
    body: `${plural(members.length)} will be released, and its projects removed.`,
    confirmLabel: 'Archive',
    danger: true,
  });
  if (!yes) return;
  const args = { group: group.id, yes: true };
  await attempt(sdk, 'Archive', () => groupOp(sdk, 'rm', args, { expectRev: registry.rev }));
}

/** Mark every member that is still going on as done, with one Undo for all. */
export async function markAllDone(sdk, members) {
  const live = members.filter((card) => card.word !== 'dead' && card.word !== 'done');
  if (!live.length) return void sdk.ui.toast('Nothing to mark.');
  const outcomes = await Promise.all(
    live.map((card) => mark(sdk, card.ref, 'done', { undo: false })),
  );
  const undos = outcomes.filter((one) => one.ok).map((one) => one.undo);
  if (!undos.length) return;
  const label = `Marked ${plural(undos.length)} done`;
  const back = () => Promise.all(undos.map((undo) => undo()));
  const stack = sdk.services.get('core.undo', '>=1,<2');
  const run = stack ? stack.push({ label, run: back }) : back;
  sdk.ui.toast(label, { action: { label: 'Undo', run } });
}
