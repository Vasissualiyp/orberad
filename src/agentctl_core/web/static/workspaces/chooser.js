// The two sheets that fill a pane: what kind of panel to add, and which agent to show.

import { cardList, titleOf } from '../kernel/cards.js';
import { h, icon } from '../kernel/dom.js';
import { FULL_LABEL, isFollow } from './plan.js';
import { panels } from './tree.js';

const AGENT_VIEW = { type: 'agentview', title: 'Agent view', icon: 'chat' };

/** The kinds of panel in their order, with the follow chat after the chat. */
export function panelTypes(sdk) {
  const items = [...sdk.points.items('core.panels')].sort(
    (a, b) => (a.order ?? 100) - (b.order ?? 100) || a.title.localeCompare(b.title),
  );
  const at = items.findIndex((item) => item.type === 'chat');
  items.splice(at + 1, 0, AGENT_VIEW);
  return items;
}

/** What choosing a type makes: the panel's state, or the open one to go to. */
export function choiceOf(sdk, type, ws) {
  if (type === AGENT_VIEW.type) return { type: 'chat', state: { ref: null }, follow: true };
  const item = sdk.points.get('core.panels', type);
  if (!item) return null;
  const open = !item.multiple && panels(ws.root).find((p) => p.panel === type);
  if (open) return { type, focus: open.id };
  return { type, state: structuredClone(item.defaultState ?? {}) };
}

/** Whether a type that may be open only once is open. */
export function isOpen(sdk, type, ws) {
  const item = sdk.points.get('core.panels', type);
  return Boolean(item && !item.multiple && panels(ws.root).some((p) => p.panel === type));
}

/**
 * @param {{sdk: any, ws: any, full: boolean, title?: string,
 *   onPick: (choice: any) => void}} opts
 */
export function openChooser({ sdk, ws, full, title = 'Add panel', onPick }) {
  let sheet = null;
  const following = panels(ws.root).some(isFollow);
  const rows = panelTypes(sdk).map((item) => {
    const open = isOpen(sdk, item.type, ws);
    let note = open ? 'Open: focus it' : '';
    if (item === AGENT_VIEW) note = following ? 'Takes over following' : 'Follows your clicks';
    return h(
      'button',
      {
        type: 'button',
        class: 'ws-choice',
        'data-type': item.type,
        disabled: full && !open,
        onclick: () => {
          sheet.close();
          onPick(choiceOf(sdk, item.type, ws));
        },
      },
      icon(item.icon),
      h('span', { class: 'ws-choice-l' }, item.title),
      note && h('small', {}, note),
    );
  });
  const body = h(
    'div',
    { class: 'ws-choices' },
    full && h('p', { class: 'ws-full' }, FULL_LABEL),
    ...rows,
  );
  sheet = sdk.ui.sheet(title, body);
}

/** @param {{sdk: any, onPick: (ref: string) => void}} opts */
export function openAgentPicker({ sdk, onPick }) {
  let sheet = null;
  const list = h('div', { class: 'ws-agents' });
  const input = /** @type {HTMLInputElement} */ (
    h('input', {
      type: 'search',
      placeholder: 'Filter agents',
      'aria-label': 'Filter agents',
      autocomplete: 'off',
    })
  );

  function paint() {
    const wanted = input.value.trim().toLowerCase();
    const found = cardList(sdk.state.get()).filter((card) =>
      `${titleOf(card)} ${card.sid} ${card.host}`.toLowerCase().includes(wanted),
    );
    const row = (card) =>
      h(
        'button',
        {
          type: 'button',
          class: 'ws-choice',
          'data-ref': card.ref,
          onclick: () => {
            sheet.close();
            onPick(card.ref);
          },
        },
        h('span', { class: 'ws-choice-l' }, titleOf(card)),
        h('small', {}, `${card.sid} · ${card.word.replaceAll('_', ' ')}`),
      );
    const none = h('p', { class: 'placeholder' }, 'No agents match.');
    list.replaceChildren(...(found.length ? found.map(row) : [none]));
  }

  input.addEventListener('input', paint);
  paint();
  sheet = sdk.ui.sheet('Choose an agent', h('div', { class: 'ws-picker' }, input, list));
}
