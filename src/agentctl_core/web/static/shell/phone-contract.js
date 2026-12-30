// What the phone layout promises, as data, and the ribbon worked out from it. Pure.

export const PHONE_CONTRACT = Object.freeze({
  slots: Object.freeze(['fleet', 'inbox', 'new', 'filter', 'view', 'fit', 'more']),
  icons: Object.freeze({
    fleet: 'grid',
    inbox: 'inbox',
    new: 'plus',
    filter: 'filter',
    view: 'graph',
    fit: 'maximize',
    more: 'more',
  }),
  /** when the ribbon makes room for the soft keyboard */
  stepAside: Object.freeze({ shrink: 120, pointer: 'coarse', views: Object.freeze(['chat']) }),
});

/** A count as a badge shows it: nothing at 0, "99+" above 99. @param {number} count */
export const badgeText = (count) => (count > 99 ? '99+' : count > 0 ? String(count) : '');

/**
 * @typedef {{view: 'fleet'|'inbox'|'chat'|'graph'|'page', page: string, viewMode: 'list'|'graph',
 *   filterSet: boolean, needsYou: number, inboxCount: number, unread: number, canNew: boolean,
 *   graph: boolean, viewer: boolean, newActive: boolean, filterOpen?: boolean,
 *   moreOpen?: boolean, nextView?: string}} RibbonCtx  `graph`: there is a view beside the list
 * @typedef {{id: string, label: string, icon: string, enabled: boolean, active: boolean,
 *   badge: string, dot: boolean}} Slot
 */

const SLOTS = {
  fleet: (c) => ({ label: 'Fleet', active: c.page === 'agents', badge: badgeText(c.needsYou) }),
  inbox: (c) => ({ label: 'Inbox', active: c.page === 'inbox', badge: badgeText(c.inboxCount) }),
  new: (c) => ({ label: 'New', enabled: c.canNew && !c.viewer, active: c.newActive }),
  filter: (c) => {
    const enabled = ['fleet', 'inbox', 'graph'].includes(c.view);
    return { label: 'Filter', enabled, active: Boolean(c.filterOpen), dot: enabled && c.filterSet };
  },
  view: (c) => ({
    label: c.nextView ?? (c.viewMode === 'graph' ? 'List' : 'Graph'),
    enabled: c.graph && (c.view === 'fleet' || c.view === 'graph'),
  }),
  fit: (c) => ({ label: 'Fit', enabled: c.view === 'graph' }),
  more: (c) => ({ label: 'More', active: Boolean(c.moreOpen), dot: c.unread > 0 }),
};

/** @param {RibbonCtx} ctx @returns {Slot[]} always all the slots, in their order */
export function ribbonSlots(ctx) {
  return PHONE_CONTRACT.slots.map((id) => ({
    id,
    icon: PHONE_CONTRACT.icons[id],
    enabled: true,
    active: false,
    badge: '',
    dot: false,
    ...SLOTS[id](ctx),
  }));
}
