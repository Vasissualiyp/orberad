// Plugins: what is installed, what is wrong with each and the next step, and adding one. A viewer
// only looks. The server does the work and checks every change again.

import { explain, viaOf } from '../actions/errors.js';
import { loadCss } from '../kernel/css.js';
import { h } from '../kernel/dom.js';
import { createJobs } from './jobs.js';
import { alsoChanged, errorText, jobText, names, short } from './logic.js';
import { ask, openAdd, openNotice } from './sheets.js';
import { banner, elsewhere, section } from './view.js';

/** @type {import('../sdk/types.js').ViewFactory} */
export function createPluginsPage(el, initial, api) {
  const { sdk } = api;
  loadCss('css/settings.css');
  loadCss('css/plugins.css');
  const progress = h('p', { class: 'plugins-progress', role: 'status' });
  const failure = h('p', { class: 'field-error', role: 'alert' });
  const body = h('div', { class: 'plugins-body' }, h('p', { class: 'placeholder' }, 'Loading…'));
  el.append(
    h('div', { class: 'plugins' }, h('div', { class: 'plugins-top' }, progress, failure), body),
  );

  let data = null;
  let hosts = null; // what the other machines answered
  let sheet = null;
  let last = ''; // the control the person used last, to give it the focus back
  let turn = 0;
  let destroyed = false;
  const jobs = createJobs(sdk, (job) => {
    progress.textContent = job ? jobText(job) : '';
  });

  const rows = () => data.plugins;
  const owner = () => data.add_allowed && !sdk.state.get().session.read_only;

  function fail(error) {
    if (!destroyed) failure.textContent = errorText(error);
  }

  const start = (path, sent, via) => jobs.send(path, sent, via);

  /** A job from its start to what it brought; refusals and failures are shown. */
  async function act(path, sent, via) {
    failure.textContent = '';
    try {
      await finish(await start(path, sent, via));
    } catch (error) {
      fail(error);
    }
  }

  const epochNow = async () => (await sdk.api.get('/api/session')).epoch;

  async function awaitRestart(job, epoch) {
    const error = await jobs.restarted(job, epoch);
    if (error) fail(error);
    await read();
  }

  async function restartServer(via) {
    failure.textContent = '';
    try {
      // asked before: the new server may be there before the answer is read
      const epoch = await epochNow();
      await awaitRestart(await start('/api/plugins/restart', {}, via), epoch);
    } catch (error) {
      fail(error);
    }
  }

  async function finish(job) {
    if (job.kind === 'restart') return awaitRestart(job, await epochNow());
    const ended = await jobs.follow(job);
    if (destroyed) return;
    if (ended?.state === 'failed') fail(ended.error);
    else if (ended) use(ended);
    await read();
  }

  function use({ kind, result }) {
    if (kind === 'fetch' || kind === 'check_update') {
      if (!result.notice) return sdk.ui.toast('It is up to date.');
      const { notice } = result;
      const path =
        notice.kind === 'update' ? `/api/plugins/${notice.id}/update` : '/api/plugins/install';
      const agree = async (via) => {
        const job = await start(path, { notice_id: notice.notice_id }, via);
        finish(job).catch(fail);
      };
      // the button it was opened from was drawn anew meanwhile: give the new one the focus
      sheet = openNotice(sdk, notice, agree, () => !destroyed && draw());
    } else if (kind === 'hosts') {
      hosts = result.hosts;
    } else if (kind !== 'indexes') {
      sdk.ui.toast(result.restart ? 'Done. Restart to apply it.' : 'Done.');
    }
  }

  /** enable, disable and remove answer at once. */
  async function change(op, id, sent, via) {
    failure.textContent = '';
    try {
      const done = await jobs.send(`/api/plugins/${id}/${op}`, sent, via);
      if (done.config) sdk.ui.toast(done.config, { tone: 'warn' });
      else sdk.ui.toast(done.restart ? 'Done. Restart to apply it.' : 'Done.');
    } catch (error) {
      fail(error);
    }
    await read();
  }

  async function toggle(op, row, via) {
    const also = alsoChanged(row, rows(), op);
    if (!also.length) return change(op, row.id, {}, via);
    const on = op === 'enable';
    const answer = await ask(sdk, {
      title: `Turn ${on ? 'on' : 'off'} ${row.name}?`,
      text: on
        ? `It needs ${names(also)}, which ${also.length > 1 ? 'are' : 'is'} turned off too.`
        : `${names(also)} need${also.length > 1 ? '' : 's'} it and will be turned off too.`,
      label: on ? 'Turn them all on' : 'Turn them all off',
    });
    if (answer) await change(op, row.id, { cascade: true }, answer.via);
  }

  async function rollback(row) {
    const before = row.previous[0];
    const answer = await ask(sdk, {
      title: `Go back to ${row.name} ${before.version}?`,
      text: `The installed ${row.version} is replaced by ${before.version} (${short(before.commit)}).`,
      label: 'Go back',
    });
    if (answer) {
      await act(`/api/plugins/${row.id}/rollback`, { commit: before.commit }, answer.via);
    }
  }

  async function remove(row) {
    const also = row.dependants;
    const needed = also.length ? ` ${names(also)} will be turned off.` : '';
    const answer = await ask(sdk, {
      title: `Remove ${row.name}?`,
      text: `The plugin is removed.${needed} Its data and settings are kept.`,
      check: 'Also delete its data',
      label: 'Remove',
      danger: true,
    });
    if (!answer) return;
    const sent = { purge: answer.checked, cascade: also.length > 0 };
    await change('remove', row.id, sent, answer.via);
  }

  function add(via) {
    sheet = openAdd(sdk, {
      indexes: data.indexes ?? [],
      configured: data.index_configured,
      via,
      // the list just fetched may name a missing plugin, and the focus needs a new home
      onClose: () => !destroyed && read(),
      async fetch(sent, how) {
        const job = await start('/api/plugins/fetch', sent, how);
        failure.textContent = '';
        finish(job).catch(fail);
      },
      async refresh(how) {
        const job = await jobs.follow(await start('/api/plugins/indexes', {}, how));
        if (job?.state === 'failed') throw job.error;
        if (job) data.indexes = job.result.indexes;
        return job?.result ?? null;
      },
    });
  }

  function handle(item, row, event) {
    const via = viaOf(event);
    const target = rows().find((r) => r.id === item.id) ?? row;
    const { op } = item;
    if (op === 'add') return act('/api/plugins/fetch', { index_id: item.id }, via);
    if (op === 'add-form') return add(via);
    if (op === 'settings') return sdk.nav.go(`/app/settings#${target.id}`);
    if (op === 'sync') return act('/api/plugins/sync', {}, via);
    if (op === 'check') return act(`/api/plugins/${target.id}/check-update`, {}, via);
    if (op === 'rollback') return rollback(target);
    if (op === 'remove') return remove(target);
    return toggle(op, target, via);
  }

  /** A button that keeps the focus across a redraw: `key` is "<row>:<what>". */
  function press(label, key, run, more = {}) {
    return h(
      'button',
      {
        type: 'button',
        class: 'btn',
        'data-focus': key,
        onclick: (event) => {
          last = key;
          run(event);
        },
        ...more,
      },
      label,
    );
  }

  /** Whether there is another machine to ask, and someone who may. */
  function hasOthers() {
    const { fleet, session } = sdk.state.get();
    return owner() && session.features?.hosts && fleet.hosts.some((host) => !host.local);
  }

  function focusAt(key) {
    const all = /** @type {HTMLElement[]} */ ([...body.querySelectorAll('[data-focus]')]);
    const row = `${key.split(':')[0]}:`;
    const found =
      all.find((node) => node.dataset.focus === key) ??
      all.find((node) => node.dataset.focus.startsWith(row)) ??
      all[0];
    found?.focus({ preventScroll: true });
  }

  function draw() {
    // the control with the focus is replaced; it, or its row, gets the focus again
    const active = /** @type {HTMLElement} */ (document.activeElement);
    const lost = !active || active === document.body;
    const key = body.contains(active) ? active.dataset.focus : lost ? last : '';
    const scroll = el.scrollTop;
    const list = rows();
    const page = {
      sdk,
      rows: list,
      owner: owner(),
      press,
      handle,
      restart: restartServer,
      askHosts: (via) => act('/api/plugins/hosts', {}, via),
    };
    const adding = page.owner && press('Add plugin', 'page:add', (event) => add(viaOf(event)));
    body.replaceChildren(
      ...[
        banner(page, data),
        adding && h('div', { class: 'plugin-actions' }, adding),
        list.length
          ? list.map((row) => section(page, row))
          : h('p', { class: 'placeholder' }, 'No plugins installed yet.'),
        hasOthers() && elsewhere(page, hosts),
      ]
        .flat()
        .filter(Boolean),
    );
    el.scrollTop = scroll;
    if (key) focusAt(key);
  }

  async function read() {
    const mine = (turn += 1);
    try {
      const answer = await sdk.api.get('/api/plugins');
      if (destroyed || mine !== turn) return;
      data = answer;
      draw();
      // a job goes on after the page was left or loaded again
      const running = answer.jobs.find((job) => !jobs.follows(job));
      if (running) finish(running).catch(fail);
    } catch (error) {
      if (destroyed || mine !== turn) return;
      const text = explain(error, 'Loading the plugins');
      body.replaceChildren(h('p', { class: 'placeholder' }, text));
    }
  }
  read();

  return {
    update: read,
    focus: () => /** @type {HTMLElement} */ (body.querySelector('button, a'))?.focus(),
    destroy() {
      destroyed = true;
      jobs.stop();
      sheet?.close();
      el.replaceChildren();
    },
  };
}
