// Settings, generated from the schemas the server lists. Those of the server are saved with a
// button for each part; those of this device are saved as they change.

import { loadCss } from '../kernel/css.js';
import { h, set } from '../kernel/dom.js';
import { buildFields } from './form.js';
import { blamed, changedValues, failure, fieldsOf, scopeLabel } from './logic.js';

/** @type {import('../sdk/types.js').ViewFactory} */
export function createSettingsPage(el, initial, api) {
  const { sdk } = api;
  loadCss('css/settings.css');
  const body = h('div', { class: 'settings' }, h('p', { class: 'placeholder' }, 'Loading…'));
  el.append(body);
  const device = sdk.services.get('core.device_settings', '>=1,<2');
  let turn = 0;
  let destroyed = false;
  // "/app/settings#<id>" opens at that part, once
  let wanted = globalThis.location?.hash.slice(1) ?? '';

  const owner = () => {
    const session = sdk.state.get().session;
    return session.role !== 'viewer' && !session.read_only;
  };

  function head(schema) {
    return [
      h('h2', {}, schema.schema.title || schema.owner),
      h(
        'p',
        { class: 'muted' },
        [schema.schema.title && schema.owner, scopeLabel(schema.scope)].filter(Boolean).join(' · '),
      ),
    ];
  }

  function deviceSection(schema) {
    const fields = fieldsOf(schema.schema);
    const open = fields.filter((f) => f.kind !== 'secret');
    const held = () => device?.get(schema.owner) ?? {};
    const form = buildFields(open, held(), {
      onChange: () => {
        form.reset();
        const { values, errors } = changedValues(open, form.raw(), held());
        for (const [name, message] of Object.entries(errors)) form.fail(name, message);
        if (Object.keys(values).length) device?.set(schema.owner, values);
      },
    });
    const secrets = fields
      .filter((f) => f.kind === 'secret')
      .map((f) => h('p', { class: 'muted' }, `${f.label}: set on the server`));
    return h(
      'section',
      { class: 'setting-part', 'data-owner': schema.owner },
      head(schema),
      form.nodes,
      secrets,
    );
  }

  function serverSection(schema, answer) {
    const fields = fieldsOf(schema.schema);
    const held = answer.values[schema.owner] ?? {};
    // a viewer, or a part whose every setting only the config file changes, has nothing to save
    const locked = !owner() || fields.every((f) => f.fileOnly);
    const form = buildFields(fields, held, { locked, viewer: !owner() });
    const error = h('p', { class: 'field-error', role: 'alert', hidden: true });
    const save = h('button', { type: 'submit', class: 'btn primary' }, 'Save');
    const section = h(
      'form',
      { class: 'setting-part', 'data-owner': schema.owner, novalidate: true },
      head(schema),
      form.nodes,
      error,
      !locked && h('div', { class: 'setting-actions' }, save),
    );
    section.addEventListener('submit', async (event) => {
      event.preventDefault();
      if (locked) return;
      form.reset();
      error.hidden = true;
      const { values, errors } = changedValues(fields, form.raw(), held, form.cleared);
      for (const [name, message] of Object.entries(errors)) form.fail(name, message);
      if (Object.keys(errors).length) return;
      if (!Object.keys(values).length) return sdk.ui.toast('Nothing to save.');
      set(save, 'disabled', true);
      try {
        await sdk.api.post('/api/settings', {
          owner: schema.owner,
          values,
          expect_rev: answer.rev,
        });
        sdk.ui.toast('Saved');
        await read();
      } catch (problem) {
        if (problem.code === 'conflict') {
          sdk.ui.toast('Changed elsewhere: reloaded.', { tone: 'warn' });
          await read();
          return;
        }
        const message = problem.message ?? '';
        const name = blamed(message, Object.keys(values));
        if (problem.code === 'bad_request' && name && form.fail(name, message)) return;
        error.textContent = failure(problem, 'Save');
        error.hidden = !error.textContent;
      } finally {
        set(save, 'disabled', false);
      }
    });
    return section;
  }

  async function read() {
    const mine = (turn += 1);
    try {
      const [{ schemas }, answer] = await Promise.all([
        sdk.api.get('/api/settings/schema'),
        sdk.api.get('/api/settings'),
      ]);
      if (destroyed || mine !== turn) return;
      // a save builds the parts anew; the page stays where it was
      const scroll = el.scrollTop;
      const link =
        sdk.state.get().session.features?.plugins &&
        h(
          'a',
          {
            class: 'btn settings-plugins',
            href: '/app/plugins',
            onclick: (event) => {
              event.preventDefault();
              sdk.nav.go('/app/plugins');
            },
          },
          'Plugins',
        );
      body.replaceChildren(
        ...[link].filter(Boolean),
        ...schemas.map((s) => (s.scope === 'device' ? deviceSection(s) : serverSection(s, answer))),
      );
      el.scrollTop = scroll;
      if (wanted) {
        const part = [...body.querySelectorAll('[data-owner]')].find(
          (node) => node.getAttribute('data-owner') === wanted,
        );
        part?.scrollIntoView();
        wanted = '';
      }
      if (!schemas.length) body.append(h('p', { class: 'placeholder' }, 'Nothing to set.'));
    } catch (problem) {
      if (destroyed || mine !== turn) return;
      const text = failure(problem, 'Loading the settings');
      body.replaceChildren(h('p', { class: 'placeholder' }, text));
    }
  }
  read();

  return {
    update() {},
    focus: () =>
      /** @type {HTMLElement} */ (body.querySelector('input, select, textarea'))?.focus(),
    destroy() {
      destroyed = true;
      el.replaceChildren();
    },
  };
}
