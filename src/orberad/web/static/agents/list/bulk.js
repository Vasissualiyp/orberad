// The bar under the list while cards are being selected: one action for all of them.

import { h, icon, text } from '../../kernel/dom.js';
import { viaOf } from '../../actions/errors.js';
import { runMany } from '../../actions/bulk.js';
import { picked, setPicked } from '../../actions/pick.js';
import { cardOf } from '../../kernel/cards.js';

const BUTTONS = ['mark-done', 'mark-idle', 'unmark', 'dismiss', 'move', 'message', 'delete'];
const LABELS = { delete: 'Delete ended…' };

/**
 * @param {any} sdk
 * @param {{shown: () => string[], leave: () => void, context: (event: Event) => any,
 *   left: (card: any) => boolean}} view `left`: the card is no longer listed
 */
export function createBulk(sdk, view) {
  const count = h('span', { class: 'bulk-count', role: 'status' });
  const acts = h('div', { class: 'bulk-actions' });
  const el = h(
    'div',
    { class: 'bulkbar', role: 'toolbar', 'aria-label': 'Selected agents', hidden: true },
    count,
    h(
      'button',
      {
        type: 'button',
        class: 'btn quiet',
        onclick: () => setPicked(sdk, [...sdk.state.get().ui.picked, ...view.shown()]),
      },
      'Select all',
    ),
    h('button', { type: 'button', class: 'btn quiet bulk-cancel', onclick: view.leave }, 'Cancel'),
    acts,
  );
  let drawn = '';

  const cards = () =>
    [...picked(sdk.state.get())].map((ref) => cardOf(sdk.state.get(), ref)).filter(Boolean);

  async function run(item, event) {
    const ctx = { ...view.context(event), surface: 'bulk', via: viaOf(event) ?? 'click' };
    await runMany(sdk, item, cards(), ctx);
    const gone = cards().filter(view.left);
    if (gone.length) {
      const refs = new Set(gone.map((card) => card.ref));
      setPicked(
        sdk,
        sdk.state.get().ui.picked.filter((ref) => !refs.has(ref)),
      );
    }
  }

  const button = (item) =>
    h(
      'button',
      { type: 'button', class: 'btn', 'data-action': item.id, onclick: (e) => run(item, e) },
      LABELS[item.id] ?? item.label,
    );

  return {
    el,
    update(picking) {
      el.hidden = !picking;
      if (!picking) return;
      const chosen = cards();
      text(count, `${chosen.length} selected`);
      const ctx = { ...view.context(null), surface: 'bulk' };
      const items = sdk.points
        .items('core.agent_actions')
        .filter((item) => item.many && item.surfaces?.includes('bulk'))
        .filter((item) => chosen.some((card) => item.applies(card, ctx)))
        .sort((a, b) => (a.order ?? 100) - (b.order ?? 100));
      const signature = items.map((item) => item.id).join(' ');
      if (signature === drawn) return;
      drawn = signature;
      const main = items.filter((item) => BUTTONS.includes(item.id));
      const rest = items.filter((item) => !BUTTONS.includes(item.id));
      const more =
        rest.length > 0 &&
        h(
          'button',
          {
            type: 'button',
            class: 'btn',
            'aria-haspopup': 'menu',
            onclick: (event) =>
              sdk.ui.menu(
                event.currentTarget,
                rest.map((item) => ({ label: item.label, run: (e) => run(item, e) })),
              ),
          },
          icon('more'),
          'More',
        );
      acts.replaceChildren(...main.map(button), ...(more ? [more] : []));
    },
  };
}
