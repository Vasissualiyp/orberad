// One action for several agents: those it applies to, one after another, said once, with one Undo.

import { cardOf } from '../kernel/cards.js';

// these take the whole selection at once, in a sheet of their own
const ONCE = new Set(['message', 'delete', 'move', 'ask', 'project-new']);

/** Run one action for every picked card it applies to, and say how that went. */
async function runBulk(sdk, item, cards, ctx) {
  const fitting = cards.filter((card) => item.applies(card, ctx));
  if (ONCE.has(item.id)) {
    await item.run(fitting[0], sdk, { ...ctx, cards: fitting });
    return null;
  }
  if (item.confirm) {
    const ask = { title: item.confirm, confirmLabel: item.label, danger: Boolean(item.danger) };
    if (!(await sdk.ui.confirm(ask))) return null;
  }
  const undos = [];
  let done = 0;
  for (const card of fitting) {
    try {
      const outcome = await item.run(cardOf(sdk.state.get(), card.ref) ?? card, sdk, ctx);
      if (outcome?.ok === false) continue;
      done += 1;
      if (outcome?.undo) undos.push(outcome.undo);
    } catch (error) {
      console.warn(`action ${item.id} failed`, error);
    }
  }
  return { done, skipped: cards.length - fitting.length, total: fitting.length, undos };
}

function report(sdk, item, { done, skipped, total, undos }) {
  const parts = [`${item.label}: done for ${done}`];
  if (skipped) parts.push(`skipped ${skipped}`);
  if (total > done) parts.push(`${total - done} failed`);
  const back = async () => {
    for (const undo of undos) await undo();
  };
  const stack = sdk.services.get('core.undo', '>=1,<2');
  const run = stack && undos.length ? stack.push({ label: item.label, run: back }) : back;
  const action = done && undos.length === done ? { label: 'Undo', run } : undefined;
  sdk.ui.toast(parts.join(', '), { action });
}

/** Run `item` for the cards it applies to, and say how that went. */
export async function runMany(sdk, item, cards, ctx) {
  const result = await runBulk(sdk, item, cards, { ...ctx, bulk: true });
  if (result) report(sdk, item, result);
}
