// What a person has to type before an agent is ended.

const QUIET = new Set(['done', 'idle', 'dead']);

/** Ending an agent that may still be at work asks for its name. */
export const needsTyping = (card) => !QUIET.has(card.word);

/** The sid, key or ref of this very agent, however it is cased or padded. */
export function sidMatches(input, card) {
  const typed = String(input ?? '')
    .trim()
    .toLowerCase();
  return Boolean(typed) && [card.sid, card.key, card.ref].some((v) => v?.toLowerCase() === typed);
}
