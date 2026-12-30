// What the Plugins page says about a plugin and what it offers to do. Pure.

/** @typedef {{op: string, label: string, id?: string}} Act */

const STATES = {
  ok: ['On', 'ok'],
  disabled: ['Off', 'off'],
  pending: ['Restart needed', 'wait'],
  'needs-sync': ['Needs packages', 'wait'],
  safe: ['Safe mode', 'wait'],
  blocked: ['Missing something', 'bad'],
  failed: ['Failed', 'bad'],
  skipped: ['Not loaded', 'bad'],
  conflict: ['Installed twice', 'bad'],
};

export const chip = (state) => {
  const [label, tone] = STATES[state] ?? [state, 'off'];
  return { label, tone };
};

/** An id of a plugin; other rows are paths of the config file that could not be read. */
const validId = (id) => /^[a-z][a-z0-9-]{0,39}$/.test(id);

/** Ids in a sentence. */
export const names = (ids) => ids.join(', ');

export const short = (commit) => String(commit ?? '').slice(0, 7);

/** A link is only ever made of an https address. */
export function isHttps(url) {
  return typeof url === 'string' && /^https:\/\//i.test(url);
}

const fromGit = (row) => row.source?.kind === 'git';

/** `[plugins] disabled` of the config file, which no button here can undo. */
const offInConfig = (row) => row.reason === 'disabled in config';

const sentence = (text) => (/[.!?]$/.test(text) ? text : `${text}.`);

/** A reason of the server, put where a sentence begins. */
export const capital = (text) => text.charAt(0).toUpperCase() + text.slice(1);

/** The first thing a blocked or skipped plugin lacks. */
function lacking(row, rows) {
  const unmet = (row.requires ?? []).find((r) => !r.ok);
  if (!unmet) return null;
  const { id, range, have } = unmet;
  if (id === 'core') {
    return { text: `Needs another version of orberad (${range}); this one is ${have}.` };
  }
  if (row.missing.plugins.some((p) => p.id === id)) {
    const known = row.missing.plugins.find((p) => p.id === id).url;
    const text = `Needs the plugin ${id}, which is not installed.`;
    if (known) return { text, act: { op: 'add', id, label: `Add ${id}` } };
    return {
      text,
      // only someone who may add a plugin is told how
      hint: 'Ask its author for its git address, then use Add plugin.',
      act: { op: 'add-form', label: 'Add plugin' },
    };
  }
  const other = rows.find((r) => r.id === id);
  if (other && !other.enabled) {
    const text = `Needs the plugin ${id}, which is turned off.`;
    return { text, act: { op: 'enable', id, label: `Turn on ${id}` } };
  }
  if (other?.state === 'ok' || other?.state === 'pending') {
    if (other.state === 'pending') return { text: `Restart to apply the change to ${id}.` };
    const text = `Needs ${id} ${range}; version ${have} is installed.`;
    if (!fromGit(other)) return { text: `${text} Install a fitting version of ${id}.` };
    return { text, act: { op: 'check', id, label: `Check ${id} for updates` } };
  }
  return { text: `Needs the plugin ${id}, which is not working. Fix ${id} first.` };
}

/** What is in the way of an otherwise working plugin: a program or a setting. */
function unmetNeeds(row) {
  const commands = row.missing.commands.filter((c) => !c.optional);
  const programs = commands.map((c) => c.name);
  if (commands.length > 1) {
    return {
      text: `Needs the programs ${programs.join(', ')}. Install them on this machine.`,
      programs,
    };
  }
  if (commands.length) {
    const why = commands[0].reason ? ` (${commands[0].reason})` : '';
    return {
      text: `Needs the program ${programs[0]}${why}. Install it on this machine.`,
      programs,
    };
  }
  const service = row.missing.services.find((s) => !s.optional);
  if (!service) return null;
  if (service.in_file) {
    const text = `Set ${service.setting} in config.toml, under [plugins.${row.id}], then restart.`;
    return { text, inFile: true };
  }
  const text = `${service.name} needs the setting ${service.setting}.`;
  if (!row.has_settings) {
    return { text: `${text} Set it in config.toml, under [plugins.${row.id}].`, inFile: true };
  }
  return { text, act: { op: 'settings', id: row.id, label: 'Open its settings' } };
}

/**
 * What is wrong and the one next step; null when nothing is. `programs`: the missing ones it
 * names; `packages`: it names the missing Python packages; `inFile`: it says where in config.toml
 * the plugin's settings go.
 * @param {any} row @param {any[]} rows all of them
 * @returns {{text: string, hint?: string, act?: Act, programs?: string[], packages?: boolean,
 *   inFile?: boolean}|null}
 */
export function problem(row, rows) {
  const reason = row.reason ?? '';
  const why = reason ? ` ${capital(sentence(reason))}` : '';
  if (row.state === 'pending') {
    const removed = reason.startsWith('removed');
    return { text: removed ? 'Removed. Restart to finish.' : 'Restart to apply.' };
  }
  if (row.state === 'disabled') {
    const where = ' in config.toml ([plugins] disabled): take it out there to use it';
    return { text: `Turned off${offInConfig(row) ? where : ''}.` };
  }
  if (row.state === 'safe') return { text: 'Not loaded while safe mode is on.' };
  if (row.state === 'conflict') {
    const where = /installed twice: (.*); remove one$/.exec(reason)?.[1];
    const text = `Two plugins are called ${row.id}, so neither is loaded.`;
    const both = where ? ` They are ${where}.` : '';
    return { text: `${text} Remove one, or take it out of config.toml.${both}` };
  }
  if (row.state === 'needs-sync' || row.missing.python.length) {
    const named = row.missing.python.length ? `: ${row.missing.python.join(', ')}` : '';
    return {
      text: `Its Python packages are not installed${named}.`,
      act: { op: 'sync', label: 'Install its Python packages' },
      packages: true,
    };
  }
  if (row.state === 'blocked' || row.state === 'skipped') {
    const known = lacking(row, rows);
    const failed = /^requires (\S+), which failed$/.exec(reason)?.[1];
    if (!known && failed)
      return { text: `It needs ${failed}, which could not start. Fix ${failed} first.` };
    return known ?? { text: reason ? `Not loaded: ${sentence(reason)}` : 'Not loaded.' };
  }
  if (row.state === 'failed') {
    const text = `It could not start.${why}`;
    if (fromGit(row)) return { text, act: { op: 'check', id: row.id, label: 'Check for updates' } };
    if (row.enabled && validId(row.id)) {
      return { text, act: { op: 'disable', id: row.id, label: 'Turn off' } };
    }
    return { text };
  }
  return unmetNeeds(row);
}

/**
 * The buttons of a row beside the next step, and the rare ones for its menu.
 * @returns {{buttons: Act[], menu: (Act & {danger?: boolean})[]}}
 */
export function actions(row, rows) {
  const kind = row.source?.kind;
  if (!kind || !validId(row.id)) return { buttons: [], menu: [] };
  const step = problem(row, rows)?.act;
  const offered = (op) => step?.op === op && step.id === row.id;
  const buttons = [];
  const menu = [];
  if (row.state !== 'conflict' && !offInConfig(row)) {
    const toggle = row.enabled
      ? { op: 'disable', label: 'Turn off', id: row.id }
      : { op: 'enable', label: 'Turn on', id: row.id };
    if (!offered(toggle.op)) buttons.push(toggle);
  }
  if (kind === 'git' && !offered('check')) {
    buttons.push({ op: 'check', label: 'Check for updates', id: row.id });
  }
  const before = row.previous?.[0];
  if (kind === 'git' && before) {
    menu.push({ op: 'rollback', label: `Go back to ${before.version}`, id: row.id });
  }
  if (kind !== 'config') menu.push({ op: 'remove', label: 'Remove', id: row.id, danger: true });
  return { buttons, menu };
}

/** The enabled plugins that would go off with this one, and the disabled ones it would need on. */
export function alsoChanged(row, rows, op) {
  if (op !== 'enable') return row.dependants ?? [];
  const found = [];
  const queue = [row];
  for (const at of queue) {
    for (const { id } of at.requires ?? []) {
      const other = rows.find((r) => r.id === id);
      if (other && !other.enabled && !found.includes(id) && id !== row.id) {
        found.push(id);
        queue.push(other);
      }
    }
  }
  return found;
}

/**
 * The notice's own lines, unchanged, and which of them to mark. The last two are one sentence,
 * the warning that a plugin runs as you: they are one block.
 */
export function noticeLines(notice) {
  const lines = notice.lines ?? [];
  const fields = lines.slice(0, -2).map((text) => {
    const warn = /^Warning:/.test(text) || /^Manifest:\s+! /.test(text);
    return { text, prose: false, warn };
  });
  const warning = lines.slice(-2).join(' ');
  return warning ? [...fields, { text: warning, prose: true, warn: true }] : fields;
}

const JOBS = {
  fetch: 'Looking at the plugin',
  install: 'Installing',
  check_update: 'Looking for updates',
  update: 'Updating',
  rollback: 'Going back to the earlier version',
  restart: 'Restarting',
  sync: 'Installing Python packages',
  indexes: 'Loading the list of plugins',
  hosts: 'Asking the other machines',
};
const STEPS = {
  'trial start': 'trying it out',
  'installing Python packages': 'installing Python packages',
  writing: 'saving',
};

/** The progress line of a running job. */
export function jobText(job) {
  const what = JOBS[job.kind] ?? job.kind;
  const step = job.kind === 'sync' ? '' : STEPS[job.step];
  return step ? `${what}: ${step}…` : `${what}…`;
}

/** What a refused request or a failed job means; '' when the person cancelled the sign-in. */
export function errorText(error) {
  const text = error.text ?? error.message ?? '';
  const said = {
    step_up: '',
    busy: 'Another plugin task is running. Try again when it has finished.',
    notice_changed: 'What was shown is out of date. Look at it again.',
    unsafe_source: `That address cannot be used. Give an https or ssh git address. ${text}`,
    network: 'The server could not be reached.',
    viewer: 'This device can only look, not act.',
    internal: 'Something went wrong on the server. Its log says more.',
  }[error.code];
  return said ?? sentence(text);
}

/**
 * For each machine, what it says of each plugin installed here.
 * @param {{host: string, plugins: any[], error?: string}[]} hosts @param {any[]} rows
 */
export function machines(hosts, rows) {
  const here = rows.filter((r) => r.source?.kind && validId(r.id));
  return hosts.map(({ host, plugins, error }) => ({
    host,
    error: error ?? '',
    rows: error
      ? []
      : here.map((row) => {
          const there = plugins.find((p) => p.id === row.id);
          if (!there) {
            // only what came from git or a linked directory can be pushed
            const pushed = ['git', 'linked'].includes(row.source.kind) && row.state !== 'conflict';
            const command = pushed ? `orberad plugin push ${row.id} ${host}` : undefined;
            return { id: row.id, text: 'not there', command };
          }
          const same = there.version === row.version;
          const note = same ? '' : ` (here ${row.version})`;
          return { id: row.id, text: `${there.version}${note}, ${chip(there.state).label}` };
        }),
  }));
}
