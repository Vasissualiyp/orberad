// The views of the Agents page, for its switch and for the phone's ribbon.

const viewOrder = (panel) => (Number.isFinite(panel.fleetView.order) ? panel.fleetView.order : 100);

/**
 * The views of the Agents page, in the order that its switch and the ribbon go through them: the
 * list, the graph, then the panels of plugins that have a `fleetView`.
 * @param {readonly any[]} panels the items of core.panels
 * @returns {{value: string, label: string, icon?: string}[]}
 */
export function agentViews(panels) {
  const graph = panels.some((panel) => panel.type === 'graph');
  const own = panels
    .filter((panel) => !['list', 'graph', 'chat'].includes(panel.type))
    .filter((panel) => typeof panel.fleetView?.label === 'string' && panel.fleetView.label)
    .sort((a, b) => viewOrder(a) - viewOrder(b));
  return [
    { value: 'list', label: 'List' },
    ...(graph ? [{ value: 'graph', label: 'Graph' }] : []),
    ...own.map(({ type, icon, fleetView }) => ({ value: type, label: fleetView.label, icon })),
  ];
}

/** The view after `current`; after one that is not offered, the first beside the list. */
export function nextView(views, current) {
  const at = views.findIndex((view) => view.value === current);
  return views[(at + 1) % views.length];
}
