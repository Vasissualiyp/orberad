// Chats whose agent is no more. An agent that handed its work on is followed to its successor;
// one that cannot be found says so over its pane. Neither is saved with the flag.

import { agentPath } from '../kernel/api.js';
import { cardOf, titleOf } from '../kernel/cards.js';
import { isChat } from './plan.js';
import { panels } from './tree.js';

/** The live agent that a card handed its work to, or null. */
function successor(card, cards) {
  const ref = card?.handoff_to?.at(-1)?.ref;
  const next = ref && cards[ref];
  return next && next.word !== 'dead' ? ref : null;
}

/** The tree as it is drawn, with the gone ones marked. */
function marked(node, gone) {
  if (!node) return node;
  if (node.type === 'split') {
    const a = marked(node.a, gone);
    const b = marked(node.b, gone);
    return a === node.a && b === node.b ? node : { ...node, a, b };
  }
  return gone.has(node.id) ? { ...node, x: { ...node.x, gone: true } } : node;
}

/**
 * @param {{sdk: any, ws: () => any, follow: (id: string, ref: string) => void,
 *   redraw: () => void}} page
 */
export function createGone(page) {
  const { sdk } = page;
  const seen = new Map(); // pane id -> {ref, card, asked}
  const gone = new Set();

  function follow(id, ref) {
    const name = titleOf(cardOf(sdk.state.get(), ref)) || ref;
    seen.delete(id);
    page.follow(id, ref);
    sdk.ui.toast(`Followed handoff to ${name}`);
  }

  function ask(id, ref, memo) {
    memo.asked = true;
    const still = () => seen.get(id) === memo;
    sdk.api.get(agentPath(ref)).then(
      (answer) => {
        const next = successor(answer.card, sdk.state.get().fleet.cards);
        if (still() && next && answer.card.word === 'dead') follow(id, next);
      },
      (error) => {
        // a machine that does not answer says nothing about its agents
        if (!still() || (error.status !== 404 && error.status !== 400)) return;
        gone.add(id);
        page.redraw();
      },
    );
  }

  function check() {
    const state = sdk.state.get();
    const ws = page.ws();
    if (!state.fleet.loaded || !ws) return;
    let cleared = false;
    for (const node of panels(ws.root).filter(isChat)) {
      const { id } = node;
      const ref = node.state.ref;
      let memo = seen.get(id);
      if (memo?.ref !== ref) {
        cleared = gone.delete(id) || cleared;
        memo = { ref, card: null, asked: false };
        seen.set(id, memo);
      }
      if (!ref) continue;
      const card = cardOf(state, ref);
      const before = memo.card;
      const next = successor(card ?? before, state.fleet.cards);
      // one handed off while it was watched is followed; an old one opened on purpose stays
      const handed = before && !before.handoff_to?.length;
      if (next && (!card || card.word === 'dead' || handed)) {
        follow(id, next);
      } else if (card) {
        cleared = gone.delete(id) || cleared;
        memo.card = card;
        memo.asked = false;
      } else if (!memo.asked) ask(id, ref, memo);
    }
    if (cleared) page.redraw();
  }

  return {
    check,
    decorate(ws) {
      for (const node of panels(ws.root)) {
        if (gone.has(node.id) && seen.get(node.id)?.ref !== node.state.ref) gone.delete(node.id);
      }
      return gone.size ? { ...ws, root: marked(ws.root, gone) } : ws;
    },
  };
}
