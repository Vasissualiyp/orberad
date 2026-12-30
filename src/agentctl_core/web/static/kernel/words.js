// The display words of agents: label and dot shape. State is never shown by colour alone.

export const WORDS = {
  working: { label: 'Working', shape: 'dot' },
  needs_permission: { label: 'Needs permission', shape: 'square' },
  waiting_input: { label: 'Waiting for you', shape: 'diamond' },
  done: { label: 'Done', shape: 'dot' },
  idle: { label: 'Idle', shape: 'hollow' },
  error: { label: 'Error', shape: 'triangle' },
  limited: { label: 'Limited', shape: 'clock' },
  background: { label: 'Background work', shape: 'ring' },
  dead: { label: 'Ended', shape: 'cross' },
};

export function wordOf(word) {
  return WORDS[word] ?? { label: word || 'Unknown', shape: 'hollow' };
}

/** The dot of one card: a seen "done" is hollow. */
export function shapeOf(card) {
  if (card.word === 'done' && !card.unseen) return 'hollow';
  return wordOf(card.word).shape;
}
