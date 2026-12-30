// Where the actions of groups are offered: their menu, and what is dropped on a header.

import { cardList } from '../kernel/cards.js';
import { viaOf } from './errors.js';
import { attempt, byOrder, newGroupSheet, registryOf, reorderIds } from './group-sheets.js';
import { groupOp, moveAgents } from './groups.js';

/** The cards of a group or of a project. */
export function membersOf(state, kind, target) {
  const cards = cardList(state, { all: true, ended: true, dismissed: false });
  if (kind === 'group') return cards.filter((card) => card.group_id === target.id);
  return cards.filter((card) => target.members.includes(card.ref));
}

/**
 * What core.group_actions offers for a group or a project, and the ctx it runs with.
 * @returns {{ctx: any, items: any[]}}
 */
export function groupItems(sdk, kind, target, { surface, event = null }) {
  const state = sdk.state.get();
  const { role, features = {} } = state.session;
  const members = target ? membersOf(state, kind, target) : [];
  const ctx = { surface, role, features, via: viaOf(event) ?? 'click', event, members };
  if (role === 'viewer' || !target) return { ctx, items: [] };
  const items = sdk.points
    .items('core.group_actions')
    .filter((item) => item.kind === kind && item.applies(target, ctx))
    .sort((a, b) => (a.order ?? 100) - (b.order ?? 100));
  return { ctx, items };
}

/** The menu of a group or a project. */
export function groupMenu(at, kind, target, sdk, { surface, event = null }) {
  const { ctx, items } = groupItems(sdk, kind, target, { surface, event });
  const rows = items.map((item) => ({
    label: item.label,
    icon: item.icon,
    danger: item.danger,
    run: (chosen) =>
      attempt(sdk, item.label, () =>
        item.run(target, sdk, { ...ctx, event: chosen, via: viaOf(chosen) ?? ctx.via }),
      ),
  }));
  if (rows.length) sdk.ui.menu(at, rows, { title: target.name });
}

/** Put the dragged group before or after `target`, from the order the server holds now. */
export async function reorderGroup(sdk, moved, target, after) {
  const registry = await registryOf(sdk);
  const ids = [...registry.groups].sort(byOrder).map((group) => group.id);
  const next = reorderIds(ids, moved, target, after);
  if (next.join() === ids.join()) return;
  await attempt(sdk, 'Reorder', () =>
    groupOp(sdk, 'reorder', { ids: next }, { expectRev: registry.rev }),
  );
}

/** What a header, a row of the Groups page or the "New group" row does with a drop. */
export async function dropOnSection(payload, { el, y, kind, sdk }) {
  const gid = el.getAttribute('data-gid');
  if (kind === 'group') {
    const box = el.getBoundingClientRect();
    return reorderGroup(sdk, payload.id, gid, y > box.top + box.height / 2);
  }
  const refs = payload.refs ?? [payload.ref];
  if (!gid) return newGroupSheet(sdk, refs);
  return moveAgents(sdk, refs, gid);
}
