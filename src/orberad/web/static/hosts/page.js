// The machines: a tile each with its state, and a press that shows its agents.

import { hexOf } from '../kernel/colour.js';
import { loadCss } from '../kernel/css.js';
import { h } from '../kernel/dom.js';
import { WORDS, wordOf } from '../kernel/words.js';
import { badgeNode, badgesOf } from '../ui/badges.js';
import { groupHosts, hostFilter, hostState, seenText } from './logic.js';

function counts(of) {
  const rows = Object.keys(WORDS).filter((word) => of?.[word]);
  if (!rows.length) return h('span', { class: 'host-counts muted' }, 'no agents');
  return h(
    'span',
    { class: 'host-counts' },
    rows.map((word) =>
      h(
        'span',
        { class: 'host-count', title: wordOf(word).label },
        h('span', { class: 'dot', 'data-word': word, 'data-shape': wordOf(word).shape }),
        h('span', { class: 'visually-hidden' }, `${wordOf(word).label}: `),
        String(of[word]),
      ),
    ),
  );
}

function tile(host, show, badged) {
  const state = hostState(host);
  const swatch = h('span', { class: 'host-swatch', 'aria-hidden': 'true' });
  if (host.colour !== null && host.colour !== undefined) {
    swatch.style.setProperty('--g', hexOf(host.colour));
  }
  const about = [host.kind, host.mode === 'agentless' && 'agentless', host.version];
  const marks = badgesOf(host, badged, 'host').map(badgeNode);
  return h(
    'button',
    {
      type: 'button',
      class: 'host-tile',
      'data-host': host.name,
      'data-state': state.key,
      onclick: () => show(host.name),
    },
    h('span', { class: 'host-name' }, swatch, host.name),
    h(
      'span',
      { class: 'host-state' },
      h('span', { class: 'dot', 'data-word': state.word, 'data-shape': state.shape }),
      state.label,
      state.key !== 'up' && h('span', { class: 'muted' }, seenText(host.age_s)),
    ),
    h('span', { class: 'host-about muted' }, about.filter(Boolean).join(' · ')),
    counts(host.counts),
    marks.length > 0 && h('span', { class: 'badges host-badges' }, marks),
  );
}

/** @type {import('../sdk/types.js').ViewFactory} */
export function createHostsPage(el, initial, api) {
  const { sdk } = api;
  loadCss('css/hosts.css');
  const board = h('div', { class: 'hosts' });
  el.append(board);
  let fresh = null; // the rows of the request on opening, until the stream says something newer

  function show(name) {
    const text = hostFilter(name);
    try {
      sessionStorage.setItem('orberad.filter.agents', text); // for a list not yet built
    } catch {
      // the event below reaches one that is
    }
    sdk.nav.go('/app/agents');
    sdk.events.emit('filter.set', { page: 'agents', text });
  }

  function draw() {
    const hosts = fresh ?? sdk.state.get().fleet.hosts;
    if (hosts.length === 1 && hosts[0].local) {
      board.replaceChildren(h('p', { class: 'placeholder' }, 'Only this machine.'));
      return;
    }
    board.replaceChildren(
      ...groupHosts(hosts).map(([name, rows]) =>
        h(
          'section',
          { 'aria-label': name || 'Other machines' },
          name && h('h2', {}, name),
          h(
            'div',
            { class: 'host-tiles' },
            rows.map((host) => tile(host, show, sdk.points.items('core.badges'))),
          ),
        ),
      ),
    );
  }

  const stop = sdk.state.subscribe(
    (s) => s.fleet.hosts,
    () => {
      fresh = null;
      draw();
    },
  );
  const unbadge = sdk.events.on('badges.refresh', () => {
    const held = document.activeElement?.closest?.('.host-tile')?.getAttribute('data-host');
    draw();
    if (!held) return;
    const tile = board.querySelector(`[data-host="${CSS.escape(held)}"]`);
    /** @type {HTMLElement|null} */ (tile)?.focus();
  });
  draw();

  function refresh() {
    sdk.api.get('/api/hosts').then(
      (answer) => {
        fresh = answer.hosts;
        draw();
      },
      (error) => console.warn('cannot read the machines', error.message),
    );
  }
  refresh();

  return {
    update: refresh,
    focus: () => board.querySelector('button')?.focus(),
    destroy() {
      stop();
      unbadge();
      el.replaceChildren();
    },
  };
}
