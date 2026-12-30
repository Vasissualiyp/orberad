// One chat: which agent it shows, and its place among the panes. Several can be open at once, so
// nothing here belongs to the module.

import { h, text } from '../kernel/dom.js';
import { bindPane } from '../kernel/panes.js';
import * as sdk from '../sdk/index.js';
import { CONVERSATION } from './tabs.js';

/** "host/key/screen" is the agent and its Screen tab. */
function parseRef(value) {
  const found = /^(.*?)(\/screen)?$/.exec(value ?? '');
  return { ref: found?.[1] || null, tab: found?.[2] ? 'screen' : '' };
}

/** The conversation of a subagent, read only, in a sheet. */
function openSubagent(subagent) {
  const holder = h('div', { class: 'chat-embedded' });
  let view = null;
  sdk.ui.sheet(subagent.title || 'Subagent', holder, {
    wide: true,
    onClose: () => view?.destroy(),
  });
  view = createChat(holder, { ref: subagent.ref, composer: false, embedded: true });
}

/**
 * @param {HTMLElement} el
 * @param {{ref?: string|null, tab?: string, around?: string, composer?: boolean,
 *   embedded?: boolean}} initial
 */
export function createChat(el, initial, pane) {
  const holder = `chat-${Math.random().toString(36).slice(2, 10)}`; // several chats watch at once
  const { embedded = false } = initial;
  el.classList.add('chat');
  const nothing = h('p', { class: 'placeholder' }, 'Pick an agent');
  el.append(nothing);
  let ref = null;
  let around = '';
  let session = null;
  let unbind = null;
  let opening = 0; // the conversation's modules load when an agent is first chosen

  function close() {
    opening += 1;
    unbind?.();
    session?.destroy();
    session = unbind = null;
  }

  function missing() {
    close();
    text(nothing, 'This agent was not found.');
    nothing.hidden = false;
  }

  function choose(next) {
    const parsed = parseRef(next.ref);
    const wanted = parsed.tab || next.tab;
    const turn = next.around ?? '';
    const moved = parsed.ref === ref && turn && turn !== around;
    around = turn;
    // the same agent at another turn: there at once when it is loaded, else opened anew there
    if (moved && !session?.jump(turn)) ref = null;
    if (parsed.ref === ref) {
      if (!session) return;
      // the address without the suffix leaves the Screen tab, not a tab it cannot name
      if (wanted) session.show(wanted);
      else if (session.tab() === 'screen') session.show(CONVERSATION);
      return;
    }
    ref = parsed.ref;
    close();
    // the conversation's code may still be on its way
    text(nothing, ref ? 'Loading…' : 'Pick an agent');
    nothing.hidden = false;
    if (!ref) return void sdk.api.watch([], holder);
    if (!embedded) sdk.state.slice('ui').update({ selection: [ref] });
    void open(ref, next, wanted);
  }

  async function open(target, next, wanted) {
    const mine = opening;
    const { openSession } = await import('./session.js');
    if (mine !== opening || target !== ref) return;
    const opened = openSession({
      sdk,
      el,
      ref: target,
      holder,
      embedded,
      tab: wanted || CONVERSATION,
      around: next.around,
      composer: !embedded && initial.composer !== false,
      openSubagent: embedded ? undefined : openSubagent,
      // a pane opens on the tab it was left on
      tabbed: pane?.beside && ((tab) => pane.setState({ tab })),
      missing: () => session === opened && missing(),
    });
    session = opened;
    nothing.hidden = true;
    el.append(opened.root);
    unbind = bindPane(el, 'chat', opened.handle);
    opened.start();
  }

  const touched = () => {
    if (session) session.handle.touched = performance.now();
  };
  const visible = () => session?.visible();
  el.addEventListener('pointerdown', touched);
  el.addEventListener('focusin', touched);
  document.addEventListener('visibilitychange', visible);
  // a page or panel that was hidden and is shown again may have missed something
  let seen = true;
  const observer = globalThis.IntersectionObserver
    ? new IntersectionObserver((entries) => {
        const now = entries.at(-1).isIntersecting;
        if (now && !seen) visible();
        seen = now;
      })
    : null;
  observer?.observe(el);
  choose(initial);
  // left out of the first screen, fetched once it is idle so that the first agent opens at once
  const warm = globalThis.requestIdleCallback ?? ((fn) => setTimeout(fn, 1500));
  const unwarm = globalThis.cancelIdleCallback ?? clearTimeout;
  const warming = warm(() => import('./session.js').catch(() => {}));

  return {
    update(next) {
      if (next.ref !== undefined) choose(next);
    },
    focus: () => session?.focus(),
    destroy() {
      unwarm(warming);
      ref = null;
      close();
      observer?.disconnect();
      el.removeEventListener('pointerdown', touched);
      el.removeEventListener('focusin', touched);
      document.removeEventListener('visibilitychange', visible);
      sdk.api.watch([], holder);
      el.replaceChildren();
    },
  };
}
