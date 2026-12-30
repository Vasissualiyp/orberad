// What the Plugins page draws: a section for each plugin, the banner and the other machines.
// It only draws; `page` says who is looking and does what a button asks for.
//
// A `page` is {sdk, rows, owner, press(label, key, run, more), handle(item, row, event),
// restart(via), askHosts(via)}.

import { viaOf } from '../actions/errors.js';
import { h, icon } from '../kernel/dom.js';
import { actions, capital, chip, machines, names, problem, short } from './logic.js';
import { address } from './sheets.js';

function actionButton(page, item, row, more) {
  const what = item.op === 'enable' || item.op === 'disable' ? 'toggle' : item.op;
  const run = (event) => page.handle(item, row, event);
  return page.press(item.label, `${row.id}:${what}`, run, more);
}

const FROM = { git: 'From ', linked: 'Linked directory: ', config: 'Named in config.toml: ' };

function source(row) {
  const { kind, url, path, from } = row.source;
  if (kind === 'pushed') return h('p', { class: 'muted plugin-source' }, `Copied from ${from}`);
  if (!url && !path) return null;
  return h(
    'p',
    { class: 'muted plugin-source' },
    FROM[kind] ?? `${kind}: `,
    url ? address(url) : h('span', { class: 'plugin-url' }, path),
    row.commit && h('span', { title: row.commit }, ` at ${short(row.commit)}`),
  );
}

/** What else is worth knowing; a program the next step names already is not named again. */
function notes(row, step) {
  const missing = row.missing.commands
    .filter((c) => !step?.programs?.includes(c.name))
    .map((c) => (c.optional ? `${c.name} (optional)` : c.name));
  return [
    row.dependants.length && `Needed by ${names(row.dependants)}.`,
    missing.length && `Programs not found: ${names(missing)}.`,
    row.missing.python.length &&
      !step?.packages &&
      `Python packages: ${names(row.missing.python)}.`,
  ]
    .filter(Boolean)
    .map((text) => h('p', { class: 'muted' }, text));
}

/** The everyday buttons; the rare ones are behind "More". */
function footer(page, row, step) {
  const { sdk } = page;
  const { buttons, menu } = actions(row, page.rows);
  const openMenu = (event) => {
    const items = menu.map((item) => ({
      label: item.label,
      danger: item.danger,
      run: (chosen) => page.handle(item, row, chosen),
    }));
    sdk.ui.menu(event.currentTarget, items, { title: row.name });
  };
  const more =
    menu.length > 0 &&
    page.press(icon('more'), `${row.id}:more`, openMenu, {
      class: 'btn icon-btn',
      'aria-label': `More for ${row.name}`,
      'aria-haspopup': 'menu',
    });
  const settings =
    row.has_settings &&
    h(
      'a',
      {
        class: 'btn quiet',
        href: `/app/settings#${row.id}`,
        'data-focus': `${row.id}:settings`,
        onclick: (event) => {
          event.preventDefault();
          sdk.nav.go(`/app/settings#${row.id}`);
        },
      },
      'Settings',
    );
  return [
    !row.has_settings &&
      row.settings_note &&
      !step?.inFile &&
      h('p', { class: 'muted' }, `Its settings are in config.toml, under [plugins.${row.id}].`),
    h(
      'div',
      { class: 'plugin-actions' },
      buttons.map((item) => actionButton(page, item, row)),
      more,
      settings,
    ),
  ];
}

export function section(page, row) {
  const state = chip(row.state);
  const step = problem(row, page.rows);
  return h(
    'section',
    { class: 'setting-part plugin', 'data-plugin': row.id, 'data-state': row.state },
    h(
      'div',
      { class: 'plugin-head' },
      h('h2', { tabindex: '-1', 'data-focus': `${row.id}:head` }, row.name),
      h('span', { class: 'muted' }, row.version),
      h('span', { class: 'pill plugin-chip', 'data-tone': state.tone }, state.label),
    ),
    row.description && h('p', {}, row.description),
    step &&
      h(
        'div',
        { class: 'plugin-step', 'data-tone': state.tone },
        h('p', {}, page.owner && step.hint ? `${step.text} ${step.hint}` : step.text),
        page.owner && step.act && actionButton(page, step.act, row, { class: 'btn primary' }),
      ),
    notes(row, step),
    page.owner && source(row),
    page.owner && footer(page, row, step),
  );
}

export function banner(page, data) {
  const { safe, safe_reason: why } = data;
  if (!safe && !data.restart) return null;
  let text = page.owner
    ? 'Restart to apply your changes.'
    : 'A restart is needed to apply changes.';
  if (safe) {
    const because = why ? `${capital(why.replace(/[.\s]+$/, ''))}. ` : '';
    text = `Safe mode: no plugin is loaded. ${because}Turn off the one at fault, then restart.`;
  }
  const again = (event) => page.restart(viaOf(event));
  return h(
    'div',
    { class: 'plugins-banner', role: safe ? 'alert' : 'status', 'data-safe': safe },
    h('p', {}, text),
    page.owner && page.press('Restart', 'page:restart', again, { class: 'btn primary' }),
  );
}

function copyHint(row) {
  return row.command ? [' · to copy it: ', h('code', {}, row.command)] : null;
}

/** @param {any} page @param {any[]|null} hosts what the machines answered, null: not asked */
export function elsewhere(page, hosts) {
  const blocks = machines(hosts ?? [], page.rows).map((machine) =>
    h(
      'div',
      {},
      h('h3', {}, machine.host),
      machine.error && h('p', { class: 'muted' }, machine.error),
      h(
        'ul',
        {},
        machine.rows.map((row) => h('li', {}, `${row.id}: ${row.text}`, copyHint(row))),
      ),
    ),
  );
  const ask = (event) => page.askHosts(viaOf(event));
  return h(
    'section',
    { class: 'setting-part plugin-machines' },
    h('h2', {}, 'Other machines'),
    blocks,
    hosts && !hosts.length && h('p', { class: 'muted' }, 'No other machine answered.'),
    h('div', { class: 'plugin-actions' }, page.press('Ask other machines', 'page:hosts', ask)),
  );
}
