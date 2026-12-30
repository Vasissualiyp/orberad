// The chat's panel, its banners and tabs, what its menu offers and its keys. The code behind
// them loads with the chat.

import { registerKeys } from './chat-keys.js';

/** A chat slot whose code is loaded when it is first mounted. */
export function later(load, name) {
  return (el, ctx) => {
    let view = null;
    let card = null;
    let alive = true;
    load()
      .then((module) => {
        if (!alive) return;
        view = module[name](el, ctx);
        if (card) view.update(card);
      })
      .catch((error) => {
        console.warn(`chat slot ${name} failed`, error);
        el.textContent = `A part of this page failed: ${name}`;
      });
    return {
      update(next) {
        card = next;
        view?.update(next);
      },
      destroy() {
        alive = false;
        view?.destroy();
      },
    };
  };
}

const banners = () => import('../chat/banners.js');

const SLOTS = [
  ['answer', 'banner', 10, 'answer'],
  ['limited', 'banner', 20, 'limited'],
  ['error', 'banner', 30, 'error'],
  ['host-offline', 'banner', 40, 'hostOffline'],
  ['ended', 'banner', 50, 'ended'],
  ['handoff', 'banner', 60, 'handoff'],
  ['background', 'banner', 70, 'background'],
  ['model', 'header', 10, 'model'],
];

async function copyRef(card, sdk) {
  const done = await sdk.ui.copy(card.ref);
  sdk.ui.toast(done ? `Copied ${card.ref}` : card.ref);
}

function showScreen(card, sdk) {
  const page = sdk.nav.current().page === 'inbox' ? '/app/inbox' : '/app/agents';
  const path = card.ref.split('/').map(encodeURIComponent).join('/');
  sdk.nav.go(`${page}/${path}/screen`);
}

export function register(points) {
  points.contribute('core.panels', {
    type: 'chat',
    title: 'Chat',
    icon: 'chat',
    multiple: true,
    defaultState: { ref: null },
    load: () => import('../chat/view.js').then((module) => module.createChat),
  });
  for (const [id, place, order, name] of SLOTS) {
    points.contribute('core.chat_slots', { id, place, order, mount: later(banners, name) });
  }
  points.contribute('core.chat_slots', {
    id: 'screen',
    place: 'tab',
    label: 'Screen',
    order: 10,
    mount: later(() => import('../chat/screen.js'), 'mountScreen'),
  });
  points.contribute('core.agent_actions', {
    id: 'copy-ref',
    label: 'Copy reference',
    icon: 'copy',
    group: 'open',
    order: 20,
    surfaces: ['menu', 'chat'],
    applies: () => true,
    run: copyRef,
  });
  points.contribute('core.agent_actions', {
    id: 'screen',
    label: 'Show screen',
    icon: 'terminal',
    group: 'open',
    order: 20,
    surfaces: ['menu'],
    applies: (card) => card.word !== 'dead',
    run: showScreen,
  });
  points.contribute('core.agent_actions', {
    id: 'switch-model',
    label: 'Switch model…',
    icon: 'cpu',
    group: 'manage',
    order: 44,
    surfaces: ['chat'],
    applies: (card, ctx) =>
      Boolean(ctx.features?.model_switch && card.model) && card.word !== 'dead',
    run: async (card, sdk) => (await import('../chat/model.js')).openModelSheet(card, sdk),
  });
  registerKeys(points);
}
