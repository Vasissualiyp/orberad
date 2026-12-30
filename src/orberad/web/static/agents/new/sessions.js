// The past conversations to resume, as a list of radios.

import { h } from '../../kernel/dom.js';
import { age } from '../../kernel/time.js';
import { explain } from '../../actions/errors.js';

/**
 * @param {{sdk: any, onPick: () => void}} opts
 */
export function createSessions({ sdk, onPick }) {
  const el = h('div', {
    class: 'new-sessions',
    role: 'radiogroup',
    'aria-label': 'Session to resume',
  });
  let chosen = null;
  let turn = 0;
  let shown = ''; // the query and answer the rows show: asked again, they stay as they are

  const say = (text) => el.replaceChildren(h('p', { class: 'muted' }, text));

  function row(session) {
    const radio = /** @type {HTMLInputElement} */ (
      h('input', { type: 'radio', name: 'resume', value: session.session_id })
    );
    radio.checked = chosen?.session_id === session.session_id;
    radio.addEventListener('change', () => {
      chosen = session;
      onPick();
    });
    return h(
      'label',
      { class: 'new-session' },
      radio,
      h(
        'span',
        { class: 'new-session-text' },
        h('span', { class: 'new-session-title' }, session.title || session.session_id),
        h('span', { class: 'muted new-session-cwd' }, session.cwd),
      ),
      session.ref && h('span', { class: 'pill' }, 'open'),
      h('span', { class: 'muted' }, age(session.ts)),
    );
  }

  return {
    el,
    /** @returns {any} the session chosen, or null */
    get chosen() {
      return chosen;
    },
    /**
     * @param {{host: string, kind: string, cwd?: string}} query
     * @param {string} [wanted] a session id to choose, from the address of the page
     */
    async load(query, wanted) {
      const mine = (turn += 1);
      if (chosen && (chosen.host !== query.host || chosen.kind !== query.kind)) chosen = null;
      const asked = JSON.stringify(query);
      if (!shown.startsWith(asked)) {
        shown = '';
        say('Loading…');
      }
      try {
        const answer = await sdk.api.get('/api/sessions', query);
        if (mine !== turn) return;
        const found = answer.sessions;
        chosen = found.find((s) => s.session_id === (wanted ?? chosen?.session_id)) ?? null;
        const now = asked + JSON.stringify(answer);
        if (now !== shown) {
          shown = now;
          if (!found.length) say('No past sessions here.');
          else el.replaceChildren(...found.map(row));
          if (answer.partial)
            el.append(h('p', { class: 'muted' }, 'Some machines did not answer.'));
        }
        for (const radio of el.querySelectorAll('input')) {
          radio.checked = radio.value === chosen?.session_id;
        }
        onPick();
      } catch (error) {
        if (mine !== turn) return;
        shown = '';
        say(explain(error, 'Loading the sessions', { host: query.host }));
      }
    },
  };
}
