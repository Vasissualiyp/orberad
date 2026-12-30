// Everything of one chat that belongs to one agent. It is built when the chat turns to that
// agent and torn down when it turns away, so nothing of one is left for the next.

import { seen as markSeen } from '../actions/agent.js';
import { agentPath } from '../kernel/api.js';
import { cardOf, hostDown, titleOf } from '../kernel/cards.js';
import { h, text } from '../kernel/dom.js';
import { hasOlder } from '../kernel/fleet.js';
import { panes } from '../kernel/panes.js';
import { dockCovers } from '../kernel/router.js';
import { grabFile } from './agent-file.js';
import { createHooks, noText } from './before-send.js';
import { createComposer } from './composer.js';
import { createFind } from './find.js';
import { createHandle } from './handle.js';
import { createHeader } from './header.js';
import { createLoader } from './loader.js';
import { createSeen } from './seen.js';
import { mountSlots } from './slots.js';
import { CONVERSATION, createTabs } from './tabs.js';
import { createTurns } from './turns.js';

const AGE_MS = 30000;

/**
 * @param {{sdk: any, el: HTMLElement, ref: string, holder: string, tab: string,
 *   around?: string, composer: boolean, embedded: boolean, missing: () => void,
 *   openSubagent?: (subagent: {ref: string, title?: string}) => void,
 *   tabbed?: (tab: string) => void}} options
 *   `el`: the chat's own element, to know whether it is on screen
 */
export function openSession(options) {
  const { sdk, el, ref, holder, embedded } = options;
  const { api, state } = sdk;
  let alive = true;
  let extra = null; // a card that the fleet does not carry (a subagent)
  let composer = null;
  const hooks = createHooks(); // of chat.beforeSend; a slot may add one before the box is there
  let scrolled = 0;
  let landing = options.around ?? ''; // the turn to open at, until it is shown

  const card = () => cardOf(state.get(), ref) ?? extra;
  const viewer = () => state.get().session.role === 'viewer';
  const onScreen = () =>
    !el.closest?.('[hidden]') &&
    // a pane that a phone keeps unseen is hidden by CSS visibility only
    el.checkVisibility?.({ checkVisibilityCSS: true, visibilityProperty: true }) !== false &&
    document.visibilityState !== 'hidden';

  const loader = createLoader({
    sdk,
    ref,
    around: options.around,
    changed: () => paint(),
    settled() {
      api.watch([ref], holder);
    },
    missing: () => gone(),
  });

  const turns = createTurns({
    older: () => loader.older(),
    retry(id) {
      turns.toEnd();
      composer?.retry(id);
    },
    edit: (id) => composer?.edit(id),
    openSubagent: options.openSubagent,
    grabFile: (event, path, el) => grabFile(sdk, event, ref, path, el),
    nameOf: (ref) => titleOf(cardOf(sdk.state.get(), ref)),
    async loadFull(toolRef, pre, button) {
      button.setAttribute('disabled', '');
      try {
        const full = await api.get(agentPath(ref, '/tool'), { ref: toolRef });
        text(pre, full.truncated ? `${full.text}\n…` : full.text);
        button.remove();
      } catch (error) {
        button.removeAttribute('disabled');
        sdk.ui.toast(`Could not load the output: ${error.message}`, { tone: 'error' });
      }
    },
  });
  const find = createFind({
    log: turns.log,
    older: () => hasOlder(state.get().transcripts[ref]),
    closed: () => turns.focus(),
  });

  const ctx = {
    ref,
    sdk,
    card,
    phone: state.get().ui.phone,
    chat: {
      focusComposer: () => handle.focusComposer(),
      insert: (value, opts) => composer?.insert(value, opts),
      text: () => composer?.chat.text() ?? noText(),
      submit: (via) => composer?.chat.submit(via),
      beforeSend: (fn) => hooks.add(fn),
      attach: (files) => composer?.chat.attach(files),
      openTab: (id) => openTab(id),
      scrollToTurn(id) {
        openTab(CONVERSATION);
        if (!turns.scrollTo(id)) console.warn(`turn ${id} is not loaded`);
      },
    },
    /** Whether this is the chat that the person is at, when several are shown. */
    shown: () =>
      panes().every((pane) => pane.scope !== 'chat' || pane.handle.touched <= handle.touched),
  };

  const conversation = h('div', { class: 'chat-conv' }, find.el, turns.el);
  const header = embedded ? null : createHeader({ sdk, ctx, card });
  const tabs = createTabs({
    ctx,
    card,
    conversation,
    pick: (id) => openTab(id),
    changed(id) {
      if (id === CONVERSATION) turns.log.scrollTop = scrolled;
      else find.close();
    },
  });
  const banners = h('div', { class: 'chat-banner' });
  const slots = embedded ? null : mountSlots(banners, 'banner', ctx);
  const composerHost = h('div', { class: 'chat-composer' });
  // the tabs sit in the header, beside what plugins put there
  header?.el.insertBefore(tabs.bar, header.slots);
  const root = h(
    'div',
    { class: 'chat-body' },
    header?.el,
    conversation,
    tabs.panels,
    banners,
    composerHost,
  );

  function openTab(id) {
    if (tabs.current() === CONVERSATION) scrolled = turns.log.scrollTop;
    tabs.show(id);
    route(tabs.current());
    options.tabbed?.(tabs.current());
  }

  /** On the Agents and Inbox pages the tab is part of the address. */
  function route(tab) {
    if (embedded || dockCovers()) return;
    const { page, rest } = sdk.nav.current();
    const shown = rest?.replace(/\/screen$/, '');
    if (shown !== ref || (page !== 'agents' && page !== 'inbox')) return;
    const path = ref.split('/').map(encodeURIComponent).join('/');
    sdk.nav.go(`/app/${page}/${path}${tab === 'screen' ? '/screen' : ''}`, { replace: true });
  }

  const handle = createHandle({
    sdk,
    ref: () => ref,
    card,
    turns,
    find,
    tab: () => tabs.current(),
    tabs: () => tabs.ids(),
    openTab,
    composer: () => composer,
    menu: () => header?.menu(null),
    screenText: () => tabs.text(),
  });
  handle.touched = performance.now();

  const seen = createSeen({
    card: () => (embedded || viewer() ? null : card()),
    shown: onScreen,
    post: (which) => markSeen(sdk, which),
  });

  function paint() {
    if (!alive) return;
    const current = card();
    header?.update(current, ref);
    slots?.update(current);
    tabs.update(current);
    composer?.update(current);
    const entry = state.get().transcripts[ref];
    turns.update({
      turns: entry?.turns || [],
      pending: state.get().chat.pending[ref] || [],
      working: current?.word === 'working',
      prompt: Boolean(current?.permission || current?.question),
      hasOlder: hasOlder(entry),
      empty: emptyText(entry),
    });
    if (landing && turns.scrollTo(landing, true)) landing = '';
    find.refresh();
  }

  function emptyText(entry) {
    if (!entry && hostDown(state.get(), ref)) {
      return `${card()?.host ?? 'Its machine'} is offline: the conversation shows once it is back.`;
    }
    return loader.failure() || (entry && !entry.loading ? 'No messages yet.' : 'Loading…');
  }

  function gone() {
    api.watch([], holder);
    options.missing();
  }

  async function findCard() {
    if (state.get().fleet.cards[ref]) return;
    try {
      const view = await api.get(agentPath(ref));
      if (!alive) return;
      extra = view.card;
    } catch (error) {
      if (alive && error.status === 404) gone();
      return;
    }
    paint();
    seen.check();
  }

  const stops = [
    state.subscribe(
      (s) => cardOf(s, ref),
      (now, before) => {
        // it left the list: it is a subagent now, or gone
        if (before && !now) findCard();
        if (now && before && now.state_since !== before.state_since) loader.state(now);
        else if (now && before && now.state !== before.state) loader.state(now);
        paint();
        seen.check();
      },
    ),
    state.subscribe(
      (s) => s.transcripts[ref],
      (now, before) => {
        // a reset of the stream empties the store: ask again
        if (!now && before) loader.dropped();
        paint();
      },
    ),
    state.subscribe(
      (s) => s.chat.pending[ref],
      (now, before) => {
        if (now?.length > (before?.length ?? 0)) turns.toEnd();
        paint();
      },
    ),
    state.subscribe((s) => s.session, paint),
    state.subscribe(
      (s) => hostDown(s, ref),
      (now, before) => {
        if (before && !now) loader.reconnect(); // asked nothing while it was away
        paint();
      },
    ),
    state.subscribe(
      (s) => s.conn.sse,
      (now) => now === 'open' && loader.reconnect(),
    ),
    sdk.events.on('turns', (data) => data.agent === ref && loader.frame(data)),
  ];
  const ages = setInterval(() => header?.update(card(), ref), AGE_MS);

  /** The chat came back on screen: the tab, the page or the panel. */
  function visible() {
    if (!onScreen()) return;
    loader.visible();
    seen.check();
    tabs.update(card());
  }

  return {
    root,
    handle,
    tab: () => tabs.current(),
    show: (id) => tabs.show(id),
    /** Go to a turn that is loaded and mark it. @returns {boolean} whether it is loaded */
    jump(id) {
      openTab(CONVERSATION);
      return turns.scrollTo(id, true);
    },
    focus: () => composer?.focus(),
    visible,
    /** Call once `root` is in the page. */
    start() {
      tabs.show(options.tab);
      if (options.composer) {
        const own = () => cardOf(state.get(), ref) ?? extra;
        const given = { ref, sdk, card: own, phone: ctx.phone, hooks };
        composer = createComposer(composerHost, given);
      }
      paint();
      turns.toEnd();
      findCard();
      loader.open();
      seen.check();
    },
    destroy() {
      alive = false;
      loader.destroy();
      seen.destroy();
      clearInterval(ages);
      for (const stop of stops) stop();
      find.close();
      composer?.destroy();
      hooks.clear();
      header?.destroy();
      tabs.destroy();
      slots?.destroy();
      turns.destroy();
      root.remove();
    },
  };
}
