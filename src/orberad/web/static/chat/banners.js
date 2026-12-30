// The chat's own banners and its model chip, each a `core.chat_slots` item (builtins/chat.js).

import { continueKind } from '../actions/agent.js';
import { mountAnswer } from '../actions/answer/index.js';
import { h, set } from '../kernel/dom.js';
import { age } from '../kernel/time.js';
import { unlessDismissed } from '../ui/overlay.js';

const owner = (sdk) => sdk.state.get().session.role !== 'viewer';
const feature = (sdk, name) => sdk.state.get().session.features?.[name] === true;

/** A slot that draws from the card, and again only when what it shows changes. */
function banner(el, key, draw) {
  let shown = '';
  return {
    update(card) {
      const wanted = card ? key(card) : null;
      const next = wanted === null ? '' : JSON.stringify(wanted);
      if (next === shown) return;
      shown = next;
      el.replaceChildren(...(next ? [draw(card)] : []));
    },
    destroy: () => el.replaceChildren(),
  };
}

const note = (word, ...children) => h('div', { class: 'banner', 'data-word': word }, ...children);

const action = (label, run) => h('button', { type: 'button', class: 'btn', onclick: run }, label);

export function answer(el, ctx) {
  let box = null;
  let panel = null;
  const close = () => {
    panel?.destroy();
    box?.remove();
    panel = box = null;
  };
  return {
    update(card) {
      const blocked = card?.word === 'needs_permission' || card?.word === 'waiting_input';
      const prompt = card?.permission || card?.question;
      if (!blocked && !prompt) return close();
      if (!box) {
        box = note(card.word);
        el.append(box);
      }
      set(box, 'data-word', card.word);
      if (!prompt) {
        panel?.destroy();
        panel = null;
        box.textContent = `${card.attention || 'Waiting'}: answer in the agent's terminal.`;
        return;
      }
      if (!panel) {
        box.textContent = '';
        const { ref, sdk } = ctx;
        panel = mountAnswer(box, { ref, sdk, card: ctx.card, surface: 'chat' });
      }
      panel.update(card);
    },
    destroy: close,
  };
}

function clock(seconds) {
  const at = new Date(seconds * 1000);
  return at.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', hour12: false });
}

export function limited(el, { sdk }) {
  return banner(
    el,
    (card) => (card.word === 'limited' ? [card.limit?.reset_at, card.kind] : null),
    (card) => {
      const reset = card.limit?.reset_at;
      return note(
        'limited',
        h('span', {}, reset ? `Limited · resets ${clock(reset)}` : 'Limited'),
        owner(sdk) && action(`Continue ${card.kind}`, () => continueKind(sdk, card.kind)),
      );
    },
  );
}

export function error(el, ctx) {
  return banner(
    el,
    (card) => (card.word === 'error' ? [card.attention] : null),
    (card) =>
      note(
        'error',
        h('span', {}, card.attention || 'The agent reports an error.'),
        action('Open Screen', () => ctx.chat.openTab('screen')),
      ),
  );
}

export function hostOffline(el) {
  return banner(
    el,
    (card) => (card.host_stale ? card.host : null),
    (card) =>
      note(
        'limited',
        h('span', {}, `${card.host} does not answer: messages cannot be delivered now.`),
      ),
  );
}

export function ended(el, { sdk }) {
  const sheet = async (name, card, event) => {
    const sheets = await unlessDismissed(import('../actions/sheets.js'));
    await sheets?.[name](card, sdk, event);
  };
  return banner(
    el,
    (card) => (card.word === 'dead' ? [card.state_since, card.resumable] : null),
    (card) => {
      const since = age(card.state_since);
      return note(
        'dead',
        h('span', {}, since && since !== 'now' ? `Ended ${since} ago.` : 'Ended just now.'),
        owner(sdk) &&
          card.resumable &&
          feature(sdk, 'revive') &&
          action('Revive', (event) => sheet('reviveSheet', card, event)),
        owner(sdk) &&
          feature(sdk, 'delete') &&
          action('Delete', (event) => sheet('deleteSheet', card, event)),
      );
    },
  );
}

export function handoff(el, { sdk }) {
  const link = (entry, label) => {
    const route = sdk.nav.agent(entry.ref);
    const go = (event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey) return;
      event.preventDefault();
      sdk.nav.go(route);
    };
    return h('a', { href: route, onclick: go }, label);
  };
  return banner(
    el,
    (card) =>
      card.handoff_to?.length || card.handoff_from ? [card.handoff_to, card.handoff_from] : null,
    (card) =>
      note(
        '',
        (card.handoff_to ?? []).map((to) => link(to, `Handed off to ${to.sid} →`)),
        card.handoff_from && link(card.handoff_from, `Continues ${card.handoff_from.sid}`),
      ),
  );
}

export function background(el) {
  return banner(
    el,
    (card) => (card.word === 'background' || card.background ? [card.background, card.word] : null),
    (card) => {
      const what = card.background || card.attention || 'still running';
      return note(
        'background',
        h('span', { class: 'dot banner-pulse', 'data-shape': 'dot', 'aria-hidden': 'true' }),
        h('span', {}, `Background work: ${what}`),
      );
    },
  );
}

/** The model of the agent, in the header; a press opens the sheet. */
export function model(el, ctx) {
  const { sdk } = ctx;
  return banner(
    el,
    (card) =>
      feature(sdk, 'model_switch') && card.model && owner(sdk) && card.word !== 'dead'
        ? card.model
        : null,
    (card) =>
      h(
        'button',
        {
          type: 'button',
          class: 'btn model-chip',
          'aria-label': `Model: ${card.model}`,
          onclick: async () => {
            const { openModelSheet } = await import('./model.js');
            const now = ctx.card();
            if (now) openModelSheet(now, sdk);
          },
        },
        `${card.model} ▾`,
      ),
  );
}
