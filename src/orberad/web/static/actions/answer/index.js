// Answering a permission prompt or a question, in a chat banner and in an inbox row.

import { titleOf } from '../../kernel/cards.js';
import { h } from '../../kernel/dom.js';
import { answer } from '../agent.js';
import { viaOf } from '../errors.js';
import { confirmPermission } from './confirm.js';
import { createForm } from './form.js';
import { bodyFor, shapeOf, sinceOf } from './logic.js';

const TERMINAL = "Answer in the agent's terminal.";
const DIGIT = 'answer.digit';

const promptOf = (card) => card?.permission ?? card?.question;
const saidOf = (card) => card.permission?.text ?? card.question.parts.map((p) => p.text).join(' ');

async function send(sdk, card, body, via) {
  const sent = { ...body, expect_since: sinceOf(card) };
  return (await answer(sdk, card.ref, sent, { via })).ok;
}

const choose = (sdk, card, option, via) =>
  send(sdk, card, bodyFor(card, { [card.question.parts[0].key]: { values: [option.label] } }), via);

/** The prompt, clamped, with a way to see all of it. */
function said(value) {
  const words = h('p', { class: 'answer-text' }, value);
  if (value.length < 400 && value.split('\n').length <= 8) return words;
  const more = h('button', { type: 'button', class: 'btn quiet answer-more' }, 'Read all');
  more.addEventListener('click', () => {
    const open = words.classList.toggle('open');
    more.textContent = open ? 'Show less' : 'Read all';
  });
  return h('div', {}, words, more);
}

function buttons(options, press) {
  return h(
    'div',
    { class: 'answer-options' },
    options.map((option) =>
      h(
        'button',
        { type: 'button', class: 'btn lg', onclick: (event) => press(option, viaOf(event)) },
        h('span', {}, `${option.n} · ${option.label}`),
        option.description && h('small', {}, option.description),
      ),
    ),
  );
}

/** The one-line "or type it" under the choices of a single question. */
function typedField(submit) {
  const box = /** @type {HTMLInputElement} */ (
    h('input', {
      type: 'text',
      class: 'answer-typed',
      'aria-label': 'Or type an answer',
      placeholder: 'Or type an answer',
      enterkeyhint: 'send',
      onkeydown: (event) => {
        if (event.key !== 'Enter' || event.isComposing || !box.value.trim()) return;
        event.preventDefault();
        event.stopPropagation();
        submit(box.value.trim(), viaOf(event));
      },
    })
  );
  return box;
}

/**
 * @param {any} card @param {{sdk: any, compact?: boolean,
 *   done: (ok: boolean) => void}} ctx
 * @returns {{nodes: any[], form: ReturnType<typeof createForm>|null}}
 */
function draw(card, { sdk, compact, done }) {
  const session = sdk.state.get().session;
  const shape = shapeOf(card);
  const parts = card.question?.parts;
  const text = compact ? null : said(saidOf(card));
  const note = h('p', { class: 'answer-note' }, TERMINAL);
  if (session.role === 'viewer') {
    const options = card.permission?.options ?? parts.flatMap((p) => p.options ?? []);
    const read = h(
      'ul',
      { class: 'answer-read' },
      options.map((o) => h('li', {}, `${o.n} · ${o.label}`)),
    );
    return { nodes: [text, read], form: null };
  }
  if (!session.features?.answer || !shape) return { nodes: [text, note], form: null };
  if (shape === 'permission') {
    const press = (option, via) => confirmPermission(card, option, sdk, { via }).then(done);
    return { nodes: [text, buttons(card.permission.options, press)], form: null };
  }
  if (shape === 'single') {
    const part = parts[0];
    const press = (option, via) => choose(sdk, card, option, via).then(done);
    const own = typedField((value, via) =>
      send(sdk, card, bodyFor(card, { [part.key]: { text: value } }), via).then(done),
    );
    return { nodes: [text, buttons(part.options, press), part.custom && own], form: null };
  }
  const form = createForm(card, {
    quiet: true,
    onSend: (body, via) => send(sdk, card, body, via).then(done),
  });
  return { nodes: [parts.length > 1 ? null : text, form.el], form };
}

/**
 * A digit over the panel: what the number on its button or box would do.
 * @returns {boolean}
 */
function digit(card, form, n, sdk, via) {
  const shape = shapeOf(card);
  if (shape === 'multi' || shape === 'parts') return Boolean(form?.choose(n));
  const options = card.permission?.options ?? card.question?.parts[0].options;
  const option = options?.find((o) => o.n === n);
  if (!option) return false;
  if (shape === 'permission') confirmPermission(card, option, sdk, { via });
  else if (shape === 'single') choose(sdk, card, option, via);
  else return false;
  return true;
}

/**
 * @param {HTMLElement} el
 * @param {{ref: string, sdk: any, card: () => any, surface: 'chat'|'inbox',
 *   compact?: boolean}} ctx `compact`: the prompt's text is shown beside the panel already
 * @returns {{update: (card: any) => void, destroy: () => void}}
 */
export function mountAnswer(el, ctx) {
  const root = h('div', { class: 'answer' });
  el.append(root);
  let shown = null;
  let form = null;
  const done = (ok) => {
    if (ok) root.replaceChildren(h('p', { class: 'answer-note', role: 'status' }, 'Answer sent'));
  };
  // keys reach the panel that shows this agent, without anyone holding it
  const stop = ctx.sdk.events?.on(DIGIT, (data) => {
    if (data.ref !== ctx.ref || data.handled || !form || !root.getClientRects().length) return;
    data.handled = form.choose(data.n);
  });
  return {
    update(card) {
      // only a new prompt redraws: what a person has started to choose stays
      const prompt = promptOf(card);
      const identity = prompt ? `${card.state_since} ${JSON.stringify(prompt)}` : '';
      if (identity === shown) return;
      shown = identity;
      const made = prompt ? draw(card, { sdk: ctx.sdk, compact: ctx.compact, done }) : null;
      form = made?.form ?? null;
      root.replaceChildren(...(made?.nodes.filter(Boolean) ?? []));
    },
    destroy() {
      stop?.();
      root.remove();
    },
  };
}

/**
 * A digit typed over an agent that waits. A form on the page takes it; without one it opens in
 * a sheet with that choice made.
 * @returns {boolean} whether it meant something
 */
export function answerKey(card, n, sdk, event) {
  const via = viaOf(event);
  const session = sdk.state.get().session;
  const shape = shapeOf(card);
  if (!via || !shape || session.role === 'viewer' || !session.features?.answer) {
    return false;
  }
  if (shape === 'permission' || shape === 'single') return digit(card, null, n, sdk, via);
  const data = { ref: card.ref, n, handled: false };
  sdk.events.emit(DIGIT, data);
  if (data.handled) return true;
  const form = createForm(card, {
    onSend: async (body, pressed) => {
      if (await send(sdk, card, body, pressed)) shut.close();
    },
  });
  if (!form.choose(n)) return false;
  const shut = sdk.ui.sheet(titleOf(card), form.el);
  return true;
}

/** Text as the typed answer of a one-part question. @returns {Promise<boolean>} */
export async function answerTyped(card, text, sdk, { via }) {
  const part = card?.question?.parts?.length === 1 ? card.question.parts[0] : null;
  if (!part?.custom) return false;
  return send(sdk, card, bodyFor(card, { [part.key]: { text } }), via);
}
