// The actions of an agent, from the registry: which apply where, and the menu of them.

import { cardOf, titleOf } from '../kernel/cards.js';
import { points } from '../kernel/points.js';
import { openMenu } from '../ui/menu.js';
import { explain, viaOf } from './errors.js';

const GROUPS = ['open', 'mark', 'manage', 'plugin', 'danger'];
const SURFACES = ['menu', 'chat'];

const rank = (item) => {
  const at = GROUPS.indexOf(item.group);
  return at < 0 ? GROUPS.indexOf('plugin') : at;
};
const orderOf = (item) => item.order ?? (rank(item) === GROUPS.indexOf('plugin') ? 60 : 100);

function applies(item, card, ctx) {
  try {
    return Boolean(item.applies(card, ctx));
  } catch (error) {
    console.warn(`action ${item.id} failed`, error);
    return false;
  }
}

/**
 * @param {any} card
 * @param {import('../sdk/types.js').ActionCtx & {points?: any}} ctx
 * @returns {any[]} by group, then order; none for a viewer
 */
export function actionsFor(card, ctx) {
  if (!card || ctx.role === 'viewer') return [];
  return [...(ctx.points ?? points).items('core.agent_actions')]
    .filter((item) => (item.surfaces ?? SURFACES).includes(ctx.surface))
    .filter((item) => applies(item, card, ctx))
    .sort((a, b) => rank(a) - rank(b) || orderOf(a) - orderOf(b));
}

/** Ask what the item wants asked, run it, and say what went wrong. */
export async function runAction(item, card, sdk, ctx) {
  try {
    if (item.confirm) {
      const yes = await sdk.ui.confirm({
        title: item.confirm,
        confirmLabel: item.label,
        danger: Boolean(item.danger),
      });
      if (!yes) return false;
    }
    await item.run(cardOf(sdk.state.get(), card.ref) ?? card, sdk, ctx);
    return true;
  } catch (error) {
    console.warn(`action ${item.id} failed`, error);
    const message = explain(error, item.label, { host: card.host });
    if (message) sdk.ui.toast(message, { tone: 'error' });
    return false;
  }
}

/**
 * @param {Element|{x: number, y: number}} at
 * @returns {{close: () => void}|null} null when the card has no action here
 */
export function openActionMenu(at, card, sdk, ctx) {
  const items = actionsFor(card, ctx);
  if (!items.length) return null;
  const rows = /** @type {any[]} */ ([]);
  let group = null;
  for (const item of items) {
    if (group !== null && rank(item) !== group) rows.push('-');
    group = rank(item);
    rows.push({
      label: item.label,
      icon: item.icon,
      danger: item.danger,
      run: (event) => runAction(item, card, sdk, { ...ctx, event, via: viaOf(event) ?? ctx.via }),
    });
  }
  return openMenu(at, rows, { title: titleOf(card) });
}
