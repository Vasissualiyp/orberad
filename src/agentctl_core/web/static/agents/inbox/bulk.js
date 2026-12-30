// The bulk bar of the inbox, and the sheet that sends one text to every picked agent: it shows
// the plan first, then runs it one agent after another.

import { h, icon, text } from '../../kernel/dom.js';
import { agentPath } from '../../kernel/api.js';
import { cardOf, titleOf } from '../../kernel/cards.js';
import { sendOnEnter } from '../../kernel/enter.js';
import { explain, viaOf } from '../../actions/errors.js';
import { mountAnswer } from '../../actions/answer/index.js';
import { bulkPlan } from './model.js';

const WAIT_MAX_S = 60;
const TRIES = 5;

const WILL = {
  send: () => 'will send as a message',
  answer: (row) => `will answer: ${row.body.parts[0].text}`,
  skip: (row) => `skipped: ${row.reason}`,
};

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

/**
 * One row of the plan. @returns {Promise<string>} '' when it went through, else why not
 * @param {any} sdk @param {any} row @param {'click'|'key'|null} via
 * @param {(note: string) => void} say
 */
async function deliver(sdk, row, via, say) {
  const answer = row.action === 'answer';
  const path = agentPath(row.ref, answer ? '/answer' : '/send');
  const body = answer ? { ...row.body, confirm: true } : row.body;
  for (let tried = 1; ; tried += 1) {
    try {
      await sdk.api.post(path, body, { via });
      return '';
    } catch (error) {
      if (error.status === 429 && tried < TRIES) {
        for (let left = Math.min(error.retryAfter || 1, WAIT_MAX_S); left > 0; left -= 1) {
          say(`waiting ${left} s…`);
          await sleep(1000);
        }
        continue;
      }
      if (error.code === 'stale') return 'moved on';
      return explain(error, 'Send') || error.message;
    }
  }
}

/** Ask for one permission prompt on its own, in a sheet that takes this one's place. */
function onItsOwn(sdk, ref) {
  const card = () => cardOf(sdk.state.get(), ref);
  const holder = h('div', {});
  const panel = mountAnswer(holder, { ref, sdk, card, surface: 'inbox' });
  panel.update(card());
  sdk.ui.sheet(titleOf(card()), holder, { onClose: () => panel.destroy() });
}

/** @param {any} sdk @param {string[]} refs */
export function openBulk(sdk, refs) {
  const cards = refs.map((ref) => cardOf(sdk.state.get(), ref)).filter(Boolean);
  if (!cards.length) return;
  const box = /** @type {HTMLTextAreaElement} */ (
    h('textarea', { rows: 3, 'aria-label': 'Answer or message', 'data-autofocus': true })
  );
  const list = h('ul', { class: 'bulk-plan' });
  const go = /** @type {HTMLButtonElement} */ (
    h('button', { type: 'button', class: 'btn primary lg' }, 'Send')
  );
  let running = false;
  let ran = false;
  let lines = new Map();

  function plan() {
    if (running || ran) return;
    const made = bulkPlan(cards, box.value.trim());
    lines = new Map();
    list.replaceChildren(
      ...made.map((row) => {
        const card = cards.find((c) => c.ref === row.ref);
        const state = h('span', { class: 'bulk-state' }, WILL[row.action](row));
        lines.set(row.ref, state);
        return h(
          'li',
          { 'data-ref': row.ref, 'data-action': row.action },
          h('b', {}, titleOf(card)),
          state,
          row.reason === 'permission prompt' &&
            card.permission &&
            h(
              'button',
              { type: 'button', class: 'btn', onclick: () => onItsOwn(sdk, row.ref) },
              'Answer on its own…',
            ),
        );
      }),
    );
    const count = made.filter((row) => row.action !== 'skip').length;
    text(go, `Send to ${count}`);
    go.disabled = !count || !box.value.trim();
  }

  async function run(event) {
    const via = viaOf(event);
    const made = bulkPlan(cards, box.value.trim());
    running = true;
    go.disabled = box.disabled = true;
    for (const button of list.querySelectorAll('button')) button.disabled = true;
    let sent = 0;
    let failed = 0;
    for (const row of made) {
      if (row.action === 'skip') continue;
      const state = lines.get(row.ref);
      const why = await deliver(sdk, row, via, (note) => text(state, note));
      if (why) failed += 1;
      else sent += 1;
      if (why) text(state, why);
      else state.replaceChildren(icon('check'), h('span', {}, 'sent'));
      state.dataset.done = why ? 'failed' : 'ok';
    }
    running = false;
    ran = true;
    sdk.ui.toast(
      failed ? `Sent to ${sent}, ${failed} failed or moved on` : `Sent to ${sent}`,
      failed ? { tone: 'warn' } : undefined,
    );
  }

  box.addEventListener('input', plan);
  sendOnEnter(box, (event) => !go.disabled && run(event));
  go.addEventListener('click', run);
  plan();
  sdk.ui.sheet(
    'Answer or message',
    h('div', { class: 'bulk-sheet' }, box, list, h('div', { class: 'sheet-actions' }, go)),
  );
}

/**
 * @param {{onAll: () => void, onSend: () => void, onDone: () => void, onCancel: () => void}} on
 */
export function createBulkBar(on) {
  const count = h('span', { class: 'bulk-count', role: 'status' });
  const button = (label, run, kind = '') =>
    h('button', { type: 'button', class: `btn ${kind}`, onclick: run }, label);
  const act = [button('Answer or message…', on.onSend, 'primary'), button('Mark done', on.onDone)];
  const el = h(
    'div',
    { class: 'inbox-bulk', role: 'toolbar', 'aria-label': 'Selected agents' },
    count,
    button('Select all shown', on.onAll, 'quiet'),
    act,
    button('Cancel', on.onCancel, 'quiet'),
  );
  return {
    el,
    update(picking, n) {
      el.hidden = !picking;
      text(count, `${n} selected`);
      for (const b of act) /** @type {any} */ (b).disabled = !n;
    },
  };
}
