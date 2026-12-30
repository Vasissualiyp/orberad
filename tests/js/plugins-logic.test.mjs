/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { register } from '../../src/agentctl_core/web/static/builtins/pages.js';
import { createJobs } from '../../src/agentctl_core/web/static/plugins/jobs.js';
import * as logic from '../../src/agentctl_core/web/static/plugins/logic.js';
import { address, openAdd, openNotice } from '../../src/agentctl_core/web/static/plugins/sheets.js';
import { section } from '../../src/agentctl_core/web/static/plugins/view.js';
import { installDom } from './fakedom.mjs';

installDom();

const NONE = { plugins: [], commands: [], services: [], python: [] };
const row = (id, more = {}) => ({
  id,
  name: id,
  version: '0.1.0',
  state: 'ok',
  reason: '',
  enabled: true,
  source: { kind: 'git', url: `https://example.com/${id}.git` },
  requires: [],
  missing: NONE,
  dependants: [],
  previous: [],
  has_settings: false,
  ...more,
});
const needs = (id, more = {}) => ({ id, range: '>=1', have: null, ok: false, ...more });
const blocked = (need, missing = NONE) =>
  row('lamps', { state: 'blocked', requires: [need], missing });
const step = (of, others = []) => logic.problem(of, [of, ...others]);
const ops = (list) => list.map((item) => item.op);

test('every state has a word and a tone; an unknown one shows itself', () => {
  const states = 'ok disabled pending needs-sync safe blocked failed skipped conflict'.split(' ');
  for (const state of states) assert.notEqual(logic.chip(state).label, state);
  assert.deepEqual(logic.chip('new'), { label: 'new', tone: 'off' });
  assert.equal(logic.chip('failed').tone, 'bad');
});

test('only an https address is a link', () => {
  assert.ok(logic.isHttps('https://example.com/a.git'));
  for (const url of [
    'http://example.com',
    'javascript:alert(1)',
    ' https://x',
    'ssh://a/b',
    null,
  ]) {
    assert.ok(!logic.isHttps(url), String(url));
  }
  assert.equal(address('javascript:alert(1)').tagName, 'SPAN');
  const link = address('https://example.com/a.git');
  assert.equal(link.getAttribute('href'), 'https://example.com/a.git');
  assert.equal(link.getAttribute('rel'), 'noopener noreferrer');
});

test('a missing plugin is added from the index, or asked for by its address', () => {
  const need = needs('hub');
  const known = { ...NONE, plugins: [{ id: 'hub', url: 'https://example.com/hub.git' }] };
  assert.deepEqual(step(blocked(need, known)).act, { op: 'add', id: 'hub', label: 'Add hub' });
  const unknown = step(blocked(need, { ...NONE, plugins: [{ id: 'hub' }] }));
  assert.match(unknown.hint, /use Add plugin/);
  assert.doesNotMatch(unknown.text, /Add plugin/);
  assert.equal(unknown.act.op, 'add-form');
  assert.match(unknown.text, /hub, which is not installed/);
});

test('a requirement that is off is turned on, an old one is checked for updates', () => {
  const off = row('hub', { enabled: false, state: 'disabled' });
  assert.deepEqual(step(blocked(needs('hub', { have: '1.0.0' })), [off]).act.op, 'enable');
  const old = blocked(needs('hub', { range: '>=2', have: '1.0.0' }));
  const check = step(old, [row('hub')]);
  assert.deepEqual([check.act.op, check.act.id], ['check', 'hub']);
  assert.match(check.text, />=2; version 1\.0\.0/);
  const linked = row('hub', { source: { kind: 'linked', path: '/src/hub' } });
  assert.equal(step(old, [linked]).act, undefined);
  assert.equal(step(old, [row('hub', { state: 'pending' })]).act, undefined);
  const broken = step(old, [row('hub', { state: 'failed' })]);
  assert.match(broken.text, /Fix hub first/);
  assert.equal(broken.act, undefined);
});

test('the base itself can be what does not fit', () => {
  const found = step(blocked(needs('core', { range: '>=9', have: '1.0' })));
  assert.match(found.text, /another version of actl \(>=9\)/);
  assert.equal(found.act, undefined);
});

test('missing Python packages get a button that installs them', () => {
  assert.equal(step(row('a', { state: 'needs-sync' })).act.op, 'sync');
  const missing = { ...NONE, python: ['lamps-api'] };
  assert.equal(step(row('a', { state: 'blocked', missing })).act.op, 'sync');
});

test('a failed plugin is checked for updates, or turned off when it cannot be', () => {
  const failed = { state: 'failed', reason: 'ImportError: no module' };
  assert.equal(step(row('a', failed)).act.op, 'check');
  assert.match(step(row('a', failed)).text, /ImportError: no module\./);
  const config = { ...failed, source: { kind: 'config', path: '/x' } };
  assert.equal(step(row('a', config)).act.op, 'disable');
});

test('a missing program or setting is said once, a plugin that is fine says nothing', () => {
  assert.equal(step(row('a')), null);
  const command = { name: 'rclone', reason: 'copies', optional: false };
  const lacking = step(row('a', { missing: { ...NONE, commands: [command] } }));
  assert.match(lacking.text, /program rclone \(copies\)/);
  const optional = { ...command, optional: true };
  assert.equal(step(row('a', { missing: { ...NONE, commands: [optional] } })), null);
  const service = { name: 'mail', setting: 'host', optional: false };
  const unset = { missing: { ...NONE, services: [service] } };
  assert.match(step(row('a', unset)).text, /Set it in config\.toml, under \[plugins\.a\]/);
  assert.equal(step(row('a', { ...unset, has_settings: true })).act.op, 'settings');
  const filed = { missing: { ...NONE, services: [{ ...service, in_file: true }] } };
  const said = step(row('a', { ...filed, has_settings: true }));
  assert.equal(said.text, 'Set host in config.toml, under [plugins.a], then restart.');
  assert.equal(said.act, undefined);
});

test('a section names a missing program once; settings in config.toml only where there are some', () => {
  const page = { rows: [], owner: false };
  const text = (of) => section({ ...page, rows: [of] }, of).textContent;
  const commands = [
    { name: 'rclone', reason: '', optional: false },
    { name: 'rsync', reason: '', optional: false },
    { name: 'jq', reason: '', optional: true },
  ];
  const said = text(row('a', { missing: { ...NONE, commands } }));
  assert.equal(said.split('rclone').length - 1, 1, said);
  assert.equal(said.split('rsync').length - 1, 1, said);
  assert.match(said, /Needs the programs rclone, rsync\./);
  assert.match(said, /Programs not found: jq \(optional\)\./);
  // another problem comes first: the program is still named, once
  const failed = row('a', {
    state: 'failed',
    missing: { ...NONE, commands: commands.slice(0, 1) },
  });
  assert.match(text(failed), /Programs not found: rclone\./);
  const owner = { ...page, owner: true, press: (label) => label, handle() {}, sdk: {} };
  const quiet = section({ ...owner, rows: [row('a')] }, row('a')).textContent;
  assert.doesNotMatch(quiet, /config\.toml/);
  const noted = row('a', { settings_note: 'Set in config.toml' });
  assert.match(section({ ...owner, rows: [noted] }, noted).textContent, /\[plugins\.a\]/);
});

test('missing packages and a requirement that failed are told once, with the next step', () => {
  const missing = { ...NONE, python: ['lamps-api>=1'] };
  const said = section({ rows: [], owner: false }, row('a', { state: 'needs-sync', missing }));
  assert.equal(said.textContent.split('lamps-api').length - 1, 1, said.textContent);
  const skipped = row('a', { state: 'skipped', reason: 'requires b, which failed' });
  assert.equal(step(skipped).text, 'It needs b, which could not start. Fix b first.');
});

test('the buttons follow the state and the source', () => {
  const of = (more) => logic.actions(row('a', more), []);
  const git = of({ previous: [{ version: '0.0.9' }] });
  assert.deepEqual(ops(git.buttons), ['disable', 'check']);
  assert.deepEqual(ops(git.menu), ['rollback', 'remove']);
  assert.deepEqual(ops(of({ enabled: false, state: 'disabled' }).buttons), ['enable', 'check']);
  const config = of({ source: { kind: 'config' }, previous: [{ version: '1' }] });
  assert.deepEqual([ops(config.buttons), ops(config.menu)], [['disable'], []]);
  assert.deepEqual(ops(of({ state: 'conflict' }).buttons), ['check']);
  assert.deepEqual(of({ source: {} }), { buttons: [], menu: [] });
  const path = logic.actions(row('/not/a/plugin', { state: 'failed' }), []);
  assert.deepEqual(path, { buttons: [], menu: [] });
});

test('the next step is not offered twice', () => {
  const failed = logic.actions(row('a', { state: 'failed' }), []);
  assert.deepEqual(ops(failed.buttons), ['disable']);
  const off = row('a', { state: 'failed', source: { kind: 'linked', path: '/x' } });
  assert.deepEqual(ops(logic.actions(off, []).buttons), []);
});

test('what the config file turns off has no button to turn it on', () => {
  const off = row('a', { state: 'disabled', reason: 'disabled in config' });
  assert.match(step(off).text, /config\.toml/);
  assert.deepEqual(ops(logic.actions(off, []).buttons), ['check']);
  const own = row('a', { state: 'disabled', reason: 'disabled', enabled: false });
  assert.equal(step(own).text, 'Turned off.');
});

test('turning on takes what is off and required, turning off what needs it', () => {
  const rows = [
    row('top', { enabled: false, requires: [needs('mid'), needs('core')] }),
    row('mid', { enabled: false, requires: [needs('low')] }),
    row('low', { enabled: false, dependants: [] }),
  ];
  assert.deepEqual(logic.alsoChanged(rows[0], rows, 'enable'), ['mid', 'low']);
  assert.deepEqual(logic.alsoChanged(row('a', { dependants: ['b'] }), rows, 'disable'), ['b']);
  const top = row('top', { enabled: false, requires: [needs('on')] });
  assert.deepEqual(logic.alsoChanged(top, [top, row('on')], 'enable'), []);
});

const NOTICE = {
  kind: 'add',
  id: 'a',
  name: '<b>a</b>',
  notice_id: 'n-1',
  lines: [
    'Plugin a "<img src=x onerror=1>" 0.1.0',
    'Source:   https://example.com/a.git (ref default branch)',
    '          2026-01-01 00:00 UTC  "first"',
    'Manifest: ! python: none -> requests',
    'Manifest: name: a -> b',
    'Warning:  Missing command: rclone',
    'A plugin is code that runs as you,',
    'run programs.',
  ],
};

test('the notice keeps every line as it is, and marks what to look at', () => {
  const found = logic.noticeLines(NOTICE);
  assert.deepEqual(
    found.map((line) => line.text),
    [...NOTICE.lines.slice(0, -2), 'A plugin is code that runs as you, run programs.'],
  );
  assert.deepEqual(
    found.map((line) => line.warn),
    [false, false, false, true, false, true, true],
  );
});

function sheetSdk() {
  const shown = [];
  const sheet = (title, content) => {
    shown.push({ title, content });
    return { close() {} };
  };
  return { shown, sdk: { ui: { sheet } } };
}

test('the sheet of a notice shows each line as its own block of text', () => {
  const { shown, sdk } = sheetSdk();
  openNotice(sdk, NOTICE, async () => {});
  const { title, content } = shown[0];
  assert.equal(title, 'Add <b>a</b>?');
  const blocks = content.all((node) => node.className === 'notice-line');
  assert.deepEqual(
    blocks.map((node) => node.textContent),
    logic.noticeLines(NOTICE).map((line) => line.text),
  );
  assert.equal(blocks.length, NOTICE.lines.length - 1); // the warning is one block
  assert.deepEqual(
    content.all((node) => node.tagName === 'IMG'),
    [],
  );
});

test('what an index says goes in as text, its address a link only when https', () => {
  const { shown, sdk } = sheetSdk();
  const indexes = [
    { id: 'a', name: '<i>A</i>', description: 'd', url: 'ssh://git@example.com/a.git' },
    { id: 'b', name: 'B', description: 'd', url: 'https://example.com/b.git' },
  ];
  openAdd(sdk, {
    indexes,
    configured: true,
    via: 'click',
    fetch: async () => {},
    refresh: async () => null,
  });
  const { content } = shown[0];
  assert.deepEqual(
    content.all((node) => node.tagName === 'I'),
    [],
  );
  assert.match(content.textContent, /<i>A<\/i>/);
  const links = content.all((node) => node.tagName === 'A');
  assert.deepEqual(
    links.map((node) => node.getAttribute('href')),
    ['https://example.com/b.git'],
  );
});

test('the list is fetched on opening only when an index is configured and it is empty', () => {
  const asked = [];
  const how = {
    via: 'key',
    fetch: async () => {},
    refresh: async (via) => (asked.push(via), null),
  };
  const entry = { id: 'a', name: 'a', description: '', url: 'https://example.com/a.git' };
  openAdd(sheetSdk().sdk, { ...how, indexes: [], configured: false });
  openAdd(sheetSdk().sdk, { ...how, indexes: [entry], configured: true });
  assert.deepEqual(asked, []);
  openAdd(sheetSdk().sdk, { ...how, indexes: [], configured: true });
  assert.deepEqual(asked, ['key']);
});

test('the progress line names the task and its step', () => {
  const job = (kind, at) => logic.jobText({ kind, step: at });
  assert.equal(job('install', 'trial start'), 'Installing: trying it out…');
  assert.equal(job('hosts', 'fetching'), 'Asking the other machines…');
  assert.equal(job('sync', 'installing Python packages'), 'Installing Python packages…');
});

test('refusals are said plainly, a cancelled sign-in not at all', () => {
  assert.equal(logic.errorText({ code: 'step_up', message: 'x' }), '');
  assert.match(logic.errorText({ code: 'busy' }), /Try again/);
  assert.equal(logic.errorText({ code: 'python_deps', text: 'no uv' }), 'no uv.');
  // the server says what was not done: nothing changed, or no restart
  const refused = 'demo will not load: boom; the server was not restarted';
  assert.equal(logic.errorText({ code: 'trial_failed', text: refused }), `${refused}.`);
});

test('other machines: what each has of the plugins installed here', () => {
  const rows = [row('a'), row('b'), row('/path', { state: 'failed' })];
  const hosts = [
    { host: 'box2', plugins: [{ id: 'a', version: '0.0.9', state: 'ok' }] },
    { host: 'box3', plugins: [], error: 'box3 cannot be reached' },
  ];
  const [two, three] = logic.machines(hosts, rows);
  assert.deepEqual(two.rows, [
    { id: 'a', text: '0.0.9 (here 0.1.0), On' },
    { id: 'b', text: 'not there', command: 'actl plugin push b box2' },
  ]);
  assert.deepEqual([three.rows, three.error], [[], 'box3 cannot be reached']);
});

test('the person is marked in the header, never in the body', async () => {
  const sent = [];
  const raw = async (...args) => (sent.push(args), { json: async () => ({ ok: 1 }) });
  const jobs = createJobs({ api: { raw } }, () => {});
  assert.deepEqual(await jobs.send('/api/plugins/sync', { a: 1 }, 'key'), { ok: 1 });
  const [method, path, body, opts] = sent[0];
  assert.deepEqual([method, path, JSON.parse(body)], ['POST', '/api/plugins/sync', { a: 1 }]);
  assert.equal(opts.via, 'key');
});

test('a job is asked about until it ends; a server that forgot it ends the wait', async () => {
  const seen = [];
  const gone = Object.assign(new Error('gone'), { status: 404 });
  const done = { id: 'j-1', state: 'done' };
  // after the 404 an answer again: asking on would find it and the wait would not end with null
  const answers = [done, gone, done];
  const get = async () => {
    const next = answers.shift();
    if (next instanceof Error) throw next;
    return next;
  };
  const jobs = createJobs({ api: { get } }, (job) => seen.push(job?.state ?? null));
  assert.equal((await jobs.follow({ id: 'j-1', state: 'running' })).state, 'done');
  assert.deepEqual(seen, ['running', null]);
  assert.equal(await jobs.follow({ id: 'j-2', state: 'running' }), null);
});

test('after a restart the page is loaded again when another server answers', async () => {
  let reloads = 0;
  globalThis.location = /** @type {any} */ ({ reload: () => (reloads += 1) });
  const epochs = ['old', 'new'];
  const get = async (path) => {
    if (path === '/api/session') return { epoch: epochs.shift() };
    throw Object.assign(new Error('gone'), { status: 404 });
  };
  const jobs = createJobs({ api: { get } }, () => {});
  assert.equal(await jobs.restarted({ id: 'j-1', state: 'running' }, 'old'), null);
  assert.equal(reloads, 1);
  assert.deepEqual(epochs, []);
});

test('a restart that was refused is told, and the page stays', async () => {
  const get = async (path) =>
    path === '/api/session'
      ? { epoch: 'old' }
      : { state: 'failed', error: { code: 'trial_failed', text: 'no' } };
  const jobs = createJobs({ api: { get } }, () => {});
  const error = await jobs.restarted({ id: 'j-1', state: 'running' }, 'old');
  assert.equal(error.code, 'trial_failed');
});

test('the page is there for a server with plugins', () => {
  const pages = [];
  register({ contribute: (point, item) => point === 'core.pages' && pages.push(item) });
  const page = pages.find((item) => item.id === 'plugins');
  assert.equal(page.route, '/app/plugins');
  assert.ok(page.gate({ features: { plugins: true } }));
  assert.ok(!page.gate({ features: {} }));
});

test('a plugin not loaded or installed twice is said in one clear sentence', () => {
  const other = row('a', { state: 'skipped', reason: 'requires b, which is odd' });
  assert.equal(step(other).text, 'Not loaded: requires b, which is odd.');
  const reason = 'a is installed twice: https://example.com/a.git and /srv/a; remove one';
  const twice = row('a', { state: 'conflict', reason });
  assert.equal(
    step(twice).text,
    'Two plugins are called a, so neither is loaded. Remove one, or take it out of config.toml.' +
      ' They are https://example.com/a.git and /srv/a.',
  );
});

test('a command to copy a plugin is offered only for what can be pushed', () => {
  const rows = [
    row('a', { source: { kind: 'linked', path: '/srv/a' } }),
    row('b', { source: { kind: 'config', path: '/srv/b' } }),
    row('c', { state: 'conflict' }),
  ];
  const [found] = logic.machines([{ host: 'box2', plugins: [] }], rows);
  assert.deepEqual(
    found.rows.map((r) => r.command),
    ['actl plugin push a box2', undefined, undefined],
  );
});

test('a reason of the server begins its sentence with a capital', () => {
  assert.equal(
    step(row('a', { state: 'failed', reason: 'no lamps', source: { kind: 'config' } })).text,
    'It could not start. No lamps.',
  );
});

test('only the warning at the end of a notice is prose', () => {
  assert.deepEqual(
    logic.noticeLines(NOTICE).map((line) => line.prose),
    [false, false, false, false, false, false, true],
  );
});
