// The header of a chat: who it is, how it is doing, and the menu of what can be done.

import { actionsFor, openActionMenu } from '../actions/menu.js';
import { viaOf } from '../actions/errors.js';
import { titleHint, titleOf } from '../kernel/cards.js';
import { h, icon, set, text } from '../kernel/dom.js';
import { age } from '../kernel/time.js';
import { shapeOf, wordOf } from '../kernel/words.js';
import { mountSlots } from './slots.js';

/** @param {{sdk: any, ctx: any, card: () => any}} deps `ctx`: the chat slot context */
export function createHeader({ sdk, ctx, card }) {
  const title = h('h2', { class: 'chat-title' });
  const pill = h('span', { class: 'pill' });
  const place = h('span', { class: 'fact-place' });
  const kind = h('span', { class: 'fact-more' });
  const sid = h('button', { type: 'button', class: 'fact-sid fact-more', title: 'Copy the id' });
  const since = h('span', { class: 'fact-more' });
  const facts = h('span', { class: 'chat-facts' }, place, kind, sid, since);
  const slots = h('div', { class: 'head-slots' });
  const more = h(
    'button',
    {
      type: 'button',
      class: 'btn icon-btn head-menu',
      'aria-label': 'Agent actions',
      'aria-haspopup': 'menu',
    },
    icon('more'),
  );
  const back = h(
    'button',
    {
      type: 'button',
      class: 'btn icon-btn back',
      'aria-label': 'Back',
      onclick: () => sdk.nav.back(),
    },
    icon('back'),
  );
  const el = h(
    'header',
    { class: 'pane-head chat-head' },
    back,
    h('div', { class: 'chat-names' }, title, h('div', { class: 'chat-meta' }, pill, facts)),
    slots,
    more,
  );
  const mounted = mountSlots(slots, 'header', ctx);

  const context = (event) => ({
    surface: /** @type {const} */ ('chat'),
    role: sdk.state.get().session.role,
    features: sdk.state.get().session.features ?? {},
    via: viaOf(event) ?? 'click',
    event,
    sdk,
  });

  function menu(event) {
    const current = card();
    if (current && !more.hidden) openActionMenu(more, current, sdk, context(event));
  }

  more.addEventListener('click', menu);
  sid.addEventListener('click', async () => {
    const value = card()?.sid;
    if (value) sdk.ui.toast((await sdk.ui.copy(value)) ? `Copied ${value}` : value);
  });

  return {
    el,
    slots,
    menu,
    /** @param {any} current @param {string} ref */
    update(current, ref) {
      const name = titleOf(current) || ref;
      text(title, name);
      set(title, 'title', titleHint(current) || false);
      pill.hidden = !current;
      facts.hidden = !current;
      more.hidden = !current || !actionsFor(current, context(null)).length;
      mounted.update(current);
      if (!current) return;
      set(pill, 'data-word', current.word);
      pill.replaceChildren(
        h('span', { class: 'dot', 'data-shape': shapeOf(current), 'aria-hidden': 'true' }),
        wordOf(current.word).label,
      );
      const group = sdk.state.get().fleet.groups.find((g) => g.id === current.group_id);
      const passed = age(current.state_since);
      text(place, current.place || '');
      text(kind, ` · ${current.kind} · `);
      text(sid, current.sid);
      text(
        since,
        // a group named like the place would only say it twice
        [passed && `for ${passed}`, group?.name !== current.place && group?.name]
          .filter(Boolean)
          .map((part) => ` · ${part}`)
          .join(''),
      );
    },
    destroy() {
      mounted.destroy();
    },
  };
}
