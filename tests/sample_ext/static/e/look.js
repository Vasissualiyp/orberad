// The browser half of the sample look: the sizes it draws the graph with.

export function register(sdk) {
  sdk.points.contribute('core.themes', {
    id: 'sample-e',
    label: 'Sample look',
    css: 'look.css',
    kind: 'look',
    graph: { nodeR: 22, namePx: 16, nameMax: 8, rhombR: 'big', fitMaxK: 99 },
  });
}
