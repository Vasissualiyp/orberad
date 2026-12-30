// The local event `list.reveal {ref}`: open what folds away the row of an agent, and scroll to
// it. Also what else decides which rows a list has beside the reader's folding.

import { hasField } from '../../filter/query.js';
import { load, save } from '../../kernel/storage.js';
import { buildRows } from './model.js';

export const KIDS_KEPT = 200;

/** Which agents a list shows that it leaves out otherwise, by its filter's words. */
export function alsoShown(filter) {
  return {
    ended: Boolean(
      load('list.ended', false) ||
      hasField(filter, 'is', 'ended') ||
      hasField(filter, 'state', 'ended') ||
      hasField(filter, 'state', 'dead'),
    ),
    dismissed: hasField(filter, 'is', 'dismissed'),
  };
}

/**
 * What folds away the row of `ref`: its section, the parents and the projects above it.
 * Null when no unfolding would list it (unknown, or left out by the filter or the view).
 * @param {string} ref @param {any[]} cards @param {import('./model.js').RowOptions} opts
 */
export function unfoldFor(ref, cards, opts) {
  const open = buildRows(cards, {
    ...opts,
    fold: { m: 'expanded', o: {} },
    kids: new Set(cards.map((card) => card.ref)),
    projects: (opts.projects ?? []).map((project) => ({ ...project, collapsed: false })),
  });
  let at = open.findIndex((row) => row.ref === ref);
  if (at < 0) return null;
  const byRef = new Map(cards.map((card) => [card.ref, card]));
  const found = { section: open[at].section, kids: [], projects: [] };
  let row = open[at];
  while (row.depth > 0 && --at >= 0) {
    const above = open[at];
    if (above.type !== 'card' || above.depth >= row.depth) continue;
    const card = byRef.get(row.ref);
    if (card.main === false && card.parent === above.ref) found.kids.push(above.ref);
    else if (above.project) found.projects.push(above.project.id);
    row = above;
  }
  return found;
}

/**
 * A collapsed project that is revealed is opened on this list only: its folding is kept on the
 * server, for every device, and a plugin's event writes nothing there.
 * @param {{sdk: any, options: () => import('./model.js').RowOptions, cards: () => any[],
 *   rows: () => import('./model.js').Row[], restOpen: Set<string>, paint: () => void,
 *   element: (ref: string) => Element|undefined, scroller: HTMLElement}} list
 */
export function createReveal(list) {
  const opened = new Set(); // collapsed projects this list shows all the same
  const listed = (ref) => list.rows().some((row) => row.ref === ref);

  function reveal(ref) {
    if (typeof ref !== 'string') return;
    const options = list.options();
    const found = unfoldFor(ref, list.cards(), options);
    if (!found) return;
    for (const id of found.projects) opened.add(id);
    const section = list.rows().find((row) => row.key === `section:${found.section}`);
    if (section && !section.open) {
      const { m, o } = options.fold;
      save('list.fold', { m, o: { ...o, [found.section]: true } });
    }
    if (found.kids.length) {
      save('list.kids', [...new Set([...options.kids, ...found.kids])].slice(-KIDS_KEPT));
    }
    list.paint();
    if (!listed(ref) && found.section) {
      list.restOpen.add(found.section); // among the quiet ones
      list.paint();
    }
    const row = list.element(ref);
    if (!row) return;
    // the list alone is scrolled: scrollIntoView would move the frame around it too
    const box = list.scroller.getBoundingClientRect();
    const at = row.getBoundingClientRect();
    if (box.height) list.scroller.scrollTop += at.top - box.top - (box.height - at.height) / 2;
  }

  const stop = list.sdk.events.on('list.reveal', (data) => reveal(data?.ref));
  return {
    /** The projects as this list shows them. */
    projects: (projects) =>
      projects.map((project) => {
        if (!project.collapsed) opened.delete(project.id);
        return opened.has(project.id) ? { ...project, collapsed: false } : project;
      }),
    /** Fold again what only this list had open; false: there was nothing of its own. */
    close: (id) => opened.delete(id),
    destroy: stop,
  };
}
