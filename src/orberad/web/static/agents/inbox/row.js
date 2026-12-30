// One row of the inbox: the card's lines, the whole prompt, and the controls that answer it here.

import { h, set, text } from '../../kernel/dom.js';
import { continueKind } from '../../actions/agent.js';
import { mountAnswer } from '../../actions/answer/index.js';
import { createCard } from '../list/card.js';
import { createReply } from './reply.js';

const SENT_MS = 1500;
const NOTE = "Answer in the agent's terminal.";

/** What the agent says or asks, in full. */
export function saidOf(card) {
  if (card.permission) return card.permission.text;
  if (card.question) {
    const { parts, title } = card.question;
    return parts.length === 1 ? parts[0].text : (title ?? '');
  }
  if (card.word === 'limited') return card.limit?.text || card.attention || '';
  return card.attention || '';
}

/** Which controls the row has: a change of kind replaces them. */
export function kindOf(card, session) {
  if (session.role === 'viewer') return card.permission || card.question ? 'answer' : 'none';
  if (card.permission || card.question) return 'answer';
  if (card.word === 'needs_permission' || card.word === 'waiting_input') return 'terminal';
  return card.word === 'limited' ? 'limited' : 'reply';
}

const resets = (limit) =>
  limit?.reset_at
    ? `Resets ${new Date(limit.reset_at * 1000).toLocaleTimeString([], {
        hour: '2-digit',
        minute: '2-digit',
      })}`
    : 'Limited';

/**
 * @param {string} ref
 * @param {{sdk: any, card: (ref: string) => any, href: (ref: string) => string,
 *   open: (ref: string, event: Event) => void, onPick: (ref: string, range: boolean) => void}} env
 */
export function createRow(ref, env) {
  const { sdk } = env;
  const head = createCard(ref, { href: env.href, open: env.open });
  const pick = /** @type {HTMLInputElement} */ (
    h('input', {
      type: 'checkbox',
      'aria-label': 'Select this agent',
      onclick: (event) => env.onPick(ref, event.shiftKey),
    })
  );
  const pickBox = h('label', { class: 'check row-pick' }, pick);
  const words = h('p', { class: 'row-text' });
  const all = h('button', { type: 'button', class: 'btn quiet row-all' }, 'Read all');
  const controls = h('div', { class: 'row-controls' });
  const sent = h('p', { class: 'row-sent', role: 'status', hidden: true }, 'Sent');
  const el = h(
    'li',
    { class: 'row', 'data-ref': ref },
    pickBox,
    h('div', { class: 'row-main' }, head.link, words, all, controls, sent),
  );
  all.addEventListener('click', () => {
    const shown = words.classList.toggle('open');
    text(all, shown ? 'Show less' : 'Read all');
  });

  let kind = '';
  let answer = null;
  let reply = null;
  let resetText = null;
  let timer = null;

  /** Say "Sent" for a moment and let the row go: the focus no longer holds it. */
  function onSent() {
    sent.hidden = false;
    /** @type {HTMLElement} */ (document.activeElement)?.blur?.();
    clearTimeout(timer);
    timer = setTimeout(() => (sent.hidden = true), SENT_MS);
  }

  function limited(card) {
    resetText = h('span', { class: 'row-resets' });
    const go = h(
      'button',
      {
        type: 'button',
        class: 'btn',
        onclick: async () => (await continueKind(sdk, card.kind)).ok && onSent(),
      },
      `Continue ${card.kind}`,
    );
    return h('div', { class: 'row-limited' }, resetText, go);
  }

  function rebuild(next, card) {
    kind = next;
    answer?.destroy();
    answer = reply = resetText = null;
    controls.replaceChildren();
    if (next === 'answer') {
      const ctx = { ref, sdk, card: () => env.card(ref), surface: /** @type {const} */ ('inbox') };
      answer = mountAnswer(controls, { ...ctx, compact: true });
    } else if (next === 'reply') {
      reply = createReply(sdk, ref, { onSent });
      controls.append(reply.el);
    } else if (next === 'limited') controls.append(limited(card));
    else if (next === 'terminal') controls.append(h('p', { class: 'answer-note' }, NOTE));
  }

  return {
    el,
    link: head.link,
    pick,
    controls,
    reply: () => reply?.box ?? null,
    /** @param {any} card @param {any} ctx what the card takes, and `picking` */
    update(card, ctx) {
      const { picking, picked, cursor } = ctx;
      head.update(card, { ...ctx, picking: false, picked: false });
      pickBox.hidden = !picking;
      pick.checked = picked;
      set(el, 'data-picked', picking && picked);
      set(el, 'data-cursor', cursor);
      set(el, 'data-word', card.word);
      const said = saidOf(card);
      text(words, said);
      words.hidden = !said;
      // six lines of a narrow column; the button stays while the text is open
      all.hidden = said.length < 240 && said.split('\n').length <= 6;
      const next = kindOf(card, sdk.state.get().session);
      if (next !== kind) rebuild(next, card);
      answer?.update(card);
      if (resetText) text(resetText, resets(card.limit));
    },
    /** Whether the person is busy in the row: then it neither moves nor leaves. */
    held: () => controls.contains(document.activeElement) && sent.hidden,
    destroy() {
      clearTimeout(timer);
      answer?.destroy();
    },
  };
}
