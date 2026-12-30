// The grouping rules of one group: which agents join it by themselves.

import { groupOp } from '../../actions/groups.js';
import { attempt, registryOf } from '../../actions/group-sheets.js';
import { loadCss } from '../../kernel/css.js';
import { h, icon } from '../../kernel/dom.js';
import { field } from '../../ui/form.js';

const TYPES = [
  ['cwd_prefix', 'Directory'],
  ['git_common', 'Repository'],
  ['project', 'Project name'],
];

/** @returns {{rule?: {type: string, value: string, host: string}, error?: string}} */
export function ruleOf(type, value, host = '') {
  const said = value.trim();
  if (!said) return { error: 'A value is needed' };
  if (type === 'cwd_prefix' && !/^[~/]/.test(said)) {
    return { error: 'A directory starts with / or ~' };
  }
  return { rule: { type, value: said, host: host.trim() || '*' } };
}

export function ruleChips(rules, remove) {
  return h(
    'ul',
    { class: 'rules', 'aria-label': 'Rules' },
    (rules ?? []).map((rule) => {
      const words = `${rule.type}: ${rule.value} @${rule.host}`;
      const cross = h(
        'button',
        { type: 'button', class: 'btn icon-btn', 'aria-label': `Remove rule ${words}` },
        icon('close'),
      );
      cross.addEventListener('click', () => remove(rule));
      return h('li', { class: 'pill rule' }, h('span', {}, words), cross);
    }),
  );
}

export function ruleForm(add) {
  const type = /** @type {HTMLSelectElement} */ (
    h(
      'select',
      {},
      TYPES.map(([value, name]) => h('option', { value }, name)),
    )
  );
  const value = /** @type {HTMLInputElement} */ (
    h('input', { type: 'text', autocomplete: 'off', 'data-autofocus': true })
  );
  const host = /** @type {HTMLInputElement} */ (
    h('input', { type: 'text', autocomplete: 'off', value: '*' })
  );
  const wrong = h('p', { class: 'field-error', role: 'alert' });
  const form = h(
    'form',
    { class: 'rule-form' },
    field('Type', type),
    field('Value', value),
    field('Host', host),
    h('button', { type: 'submit', class: 'btn' }, 'Add rule'),
    wrong,
  );
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const { rule, error } = ruleOf(type.value, value.value, host.value);
    wrong.textContent = error ?? '';
    if (rule) add(rule);
  });
  return form;
}

/** The rules of a group in a sheet. @returns {Promise<void>} resolves when it closes */
export async function rulesSheet(sdk, group) {
  loadCss('css/groups.css');
  let registry = await registryOf(sdk);
  const list = h('div');
  const rules = () => registry.groups.find((one) => one.id === group.id)?.rules ?? [];
  const change = async (action, rule) => {
    const args = { group: group.id, action, rule };
    const ok = await attempt(sdk, 'Rules', async () => {
      registry = await groupOp(sdk, 'rule', args, { expectRev: registry.rev });
    });
    if (!ok) registry = await registryOf(sdk);
    draw();
  };
  function draw() {
    list.replaceChildren(ruleChips(rules(), (rule) => change('rm', rule)));
  }
  draw();
  const body = h(
    'div',
    {},
    list,
    ruleForm((rule) => change('add', rule)),
  );
  return new Promise((resolve) => {
    sdk.ui.sheet(`Rules of ${group.name}`, body, { onClose: () => resolve() });
  });
}
