// The form that starts an agent. It can be filled in from the query string of its address, which
// is how other views (and plugins) preselect things.

import { explain, viaOf } from '../../actions/errors.js';
import { openModelPicker } from '../../actions/models.js';
import { loadCss } from '../../kernel/css.js';
import { h, set } from '../../kernel/dom.js';
import { applyAnswer } from '../../kernel/fleet.js';
import { load, save } from '../../kernel/storage.js';
import * as logic from './logic.js';
import {
  formParts,
  readForm,
  showGroups,
  showKinds,
  showMachines,
  showProjects,
  showTmux,
} from './parts.js';
import { createPathField } from './path.js';
import { promptField } from './prompt.js';
import { createSessions } from './sessions.js';
import { createSources } from './sources.js';

const RECENT = 'new.recent';
const NOT_STARTED =
  'Not started: a part of this page did not finish. Your text is still in the box; start again ' +
  'to start without that part.';

/** Start it, remember where, and show it in the fleet before the next poll does. */
async function startAgent(sdk, body, used, via) {
  const { card } = await sdk.api.post('/api/new', body, { via });
  // the server's own spelling of the directory, so that "~" and the full path count as one
  const entry = { ...used, cwd: card.cwd || used.cwd };
  save(RECENT, logic.record(load(RECENT, []), entry, Date.now()));
  const fleet = sdk.state.slice('fleet');
  fleet.set(applyAnswer(fleet.get(), card));
  return card;
}

/**
 * Start what the form says, once at a time, and go to the new agent. The server takes a start
 * only with the mark of the person's own click or key press: it is read from that event, never
 * from `submit`, which a script can bring about.
 * @returns {(via: 'click'|'key'|null) => Promise<void>} starts with the mark of an event of
 *   another element
 */
function onSubmit(sdk, parts, { read, started }) {
  let starting = false;
  async function start(via) {
    const { hooks } = read().prompt;
    // what is still adding to the prompt finishes first; a resume sends no prompt
    if (read().mode !== 'resume' && hooks.size && !(await hooks.run())) {
      return parts.fail(NOT_STARTED);
    }
    if (parts.form.isConnected === false) return; // the page was left meanwhile
    const { problem, body, used } = readForm(parts, read());
    if (problem) return parts.fail(problem);
    parts.fail('');
    try {
      const card = await startAgent(sdk, body, used, via);
      for (const box of [parts.name, parts.worktree]) box.value = '';
      started();
      sdk.ui.toast('Agent started');
      sdk.nav.go(sdk.nav.agent(card.ref));
    } catch (error) {
      parts.fail(explain(error, 'Start', { host: used.host }) || 'Start failed.');
    }
  }
  async function submit(via) {
    if (starting) return;
    starting = true;
    set(parts.start, 'disabled', true);
    try {
      await start(via);
    } finally {
      starting = false;
      set(parts.start, 'disabled', false);
    }
  }
  // The click on Start, also the one a browser makes on it for Enter in a field, starts with its
  // own mark and does not submit the form as well: no mark is kept for anything that comes later.
  parts.start.addEventListener('click', (event) => {
    event.preventDefault();
    submit(viaOf(event));
  });
  // a submit that no click led to: a script, which has no mark
  parts.form.addEventListener('submit', (event) => {
    event.preventDefault();
    submit(null);
  });
  return submit;
}

/** @type {import('../../sdk/types.js').ViewFactory} */
export function createNewPage(el, initial, api) {
  const { sdk } = api;
  const session = () => sdk.state.get().session;
  if (session().role === 'viewer' || session().read_only) {
    el.append(h('p', { class: 'placeholder' }, 'This device can only look, not start agents.'));
    return { update() {}, focus() {}, destroy: () => el.replaceChildren() };
  }
  loadCss('css/new.css');
  let destroyed = false;
  let view = null;
  let applied = '';
  const stops = [];

  el.append(h('p', { class: 'placeholder' }, 'Loading…'));
  const ready = build().then((made) => {
    if (destroyed) return made?.destroy();
    view = made;
    apply();
  });
  ready.catch((error) => {
    console.warn('the form could not be built', error);
    el.replaceChildren(h('p', { class: 'placeholder' }, 'Could not load the form. Reload.'));
  });

  function apply() {
    const search = location.search;
    if (!view || search === applied) return;
    applied = search;
    if (search) view.fill(logic.prefill(search));
  }

  async function build() {
    const features = session().features ?? {};
    let submitAs = (_via) => {}; // set below, before the form is on the page
    const prompt = await promptField(sdk, (via) => submitAs(via));
    let choices = { hosts: [], kinds: [], projects: [], recent: [], tmux_sessions: [] };
    let [host, kind, mode] = ['', '', 'new'];
    let wanted = {}; // what the address asked for and the choices have yet to offer
    let [asked, askedSources] = [0, 0];
    let filledPrompt = ''; // what a chip put into the prompt; anything else is the person's

    const entries = () => logic.withRecent(load(RECENT, []), choices.recent);
    const path = createPathField({
      sdk,
      host: () => host,
      data: () => ({
        frequent: logic.frequentDirs(entries(), host, Date.now()),
        projects: choices.projects.filter((p) => p.host === host),
      }),
    });
    const sessions = createSessions({ sdk, onPick: () => {} });
    const sources = createSources((option) => fillFrom(option));
    const parts = formParts(features, prompt, path, sessions, sources, {
      onGroup: () => regrouped(),
      onMode: (value) => setMode(value),
      onChoose: () =>
        openModelPicker(sdk, {
          kind,
          host,
          current: parts.model.value,
          onPick: (id) => void (parts.model.value = id),
        }),
    });
    const { form, fail, name } = parts;
    const hostRows = () => new Map(sdk.state.get().fleet.hosts.map((row) => [row.name, row]));

    const chips = () => {
      const made = logic.rankHosts(choices.hosts, entries(), Date.now());
      showMachines(parts, made, hostRows(), host, (name) => setChoice(name, kind));
    };
    const kinds = () => showKinds(parts, choices.kinds, kind, (value) => setChoice(host, value));
    const projects = () => showProjects(sdk, parts, features, wanted);
    const groups = () => {
      showGroups(sdk, parts, features, wanted);
      projects();
    };

    function setMode(value) {
      mode = value;
      for (const radio of parts.modes?.querySelectorAll('input') ?? []) {
        radio.checked = radio.value === mode;
      }
      const resume = mode === 'resume';
      sessions.el.hidden = !resume;
      for (const row of [parts.dirField, parts.promptRow, parts.worktreeField]) row.hidden = resume;
      if (resume) sessions.load({ host, kind, cwd: wanted.cwd }, wanted.resume);
    }

    /** Another machine or harness: ask what it offers. */
    async function setChoice(nextHost, nextKind) {
      const turn = (asked += 1);
      const ours = (askedSources += 1); // a later answer for another group has the chips
      // what was chosen counts from now, also for a Start pressed before the answer
      [host, kind] = [nextHost, nextKind];
      try {
        const answer = await askChoices(nextHost, nextKind);
        if (turn !== asked) return;
        choices = answer;
        if (ours === askedSources) sources.show(answer.sources);
        const ranked = logic.rankHosts(choices.hosts, entries(), Date.now());
        const picked = { host: nextHost, kind: nextKind };
        ({ host, kind } = logic.pickChoice(answer, picked, wanted, ranked, hostRows()));
        chips();
        kinds();
        showTmux(parts, answer);
        path.reset();
        fail('');
        setMode(mode);
      } catch (problem) {
        if (turn === asked) fail(explain(problem, 'Loading the choices', { host: nextHost }));
      }
    }

    const askChoices = (forHost, forKind) => {
      const group = parts.group.value || wanted.group || '';
      return sdk.api.get('/api/new/choices', { host: forHost, kind: forKind, group });
    };

    /** A group chosen by hand counts over what was asked for, and may have other chips. */
    async function regrouped() {
      delete wanted.group;
      delete wanted.project;
      projects();
      const turn = (askedSources += 1);
      try {
        const answer = await askChoices(host, kind);
        if (turn === askedSources) sources.show(answer.sources);
      } catch (problem) {
        console.warn('cannot read what the form offers', problem.message);
      }
    }

    async function fill(values) {
      wanted = values;
      if (values.cwd) path.value = values.cwd;
      if (values.model) parts.model.value = values.model;
      if (values.name) name.value = values.name;
      if (values.worktree) parts.worktree.value = values.worktree;
      if (values.prompt) prompt.change(values.prompt);
      if (values.resume && features.sessions) mode = 'resume';
      groups();
      await setChoice(values.host ?? host, values.kind ?? kind);
    }

    /** A chip of a plugin: it fills what it names and keeps a prompt the person typed. */
    async function fillFrom(option) {
      const { join_project: project, tmux_session: tmux, prompt: words, ...rest } = option.fill;
      const typed = prompt.box.value.trim() && prompt.box.value !== filledPrompt;
      const values = { ...rest, ...(project && { project }) };
      if (words && !typed) values.prompt = filledPrompt = words;
      if (mode === 'resume') mode = 'new';
      await fill(values);
      if (tmux) parts.tmux.value = tmux;
      return words && typed ? `Filled in from ${option.label}. Your prompt was kept.` : '';
    }

    submitAs = onSubmit(sdk, parts, {
      read: () => ({ mode, host, kind, chosen: sessions.chosen, prompt, path }),
      started() {
        prompt.change('');
        wanted = {};
        applied = '';
        setMode('new');
      },
    });
    stops.push(
      sdk.state.subscribe((s) => s.fleet.hosts, chips),
      sdk.state.subscribe((s) => s.fleet.groups, groups),
      sdk.state.subscribe((s) => s.fleet.projects, projects),
    );
    el.replaceChildren(form);
    sessions.el.hidden = true;
    groups();
    await setChoice('', '');

    return {
      fill,
      focus: () => path.box.focus(),
      destroy() {
        asked += 1;
        path.destroy();
        prompt.destroy();
      },
    };
  }

  return {
    update: apply,
    focus: () => view?.focus(),
    destroy() {
      destroyed = true;
      for (const stop of stops) stop();
      view?.destroy();
      el.replaceChildren();
    },
  };
}
