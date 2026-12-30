// The card badge of the sample extension, for cards that carry its field.

export function register(sdk) {
  sdk.points.contribute('core.badges', {
    id: 'sample-b',
    place: 'card',
    render: (card) => (card.x?.['sample-b'] ? { glyph: '✱', text: 'B', tone: 'info' } : null),
  });
}
