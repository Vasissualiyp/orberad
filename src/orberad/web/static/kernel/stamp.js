// The line in front of a message an agent sent: who sent it and how many hops it has made. A person
// can type the same line, so it is only shown, in words, and never trusted.

const STAMP = /^\[orberad-message from=(\S{1,140}) hop=([0-9])\/3\](?:\n|$)/;

/**
 * The stamp at the very start of `text`, and the text after it; null when it has none.
 * @param {string|undefined|null} text @returns {{from: string|null, hop: number, text: string}|null}
 */
export function unstamp(text) {
  const found = STAMP.exec(text ?? '');
  if (!found) return null;
  const from = found[1] === 'unknown' ? null : found[1];
  return { from, hop: Number(found[2]), text: text.slice(found[0].length) };
}

/** "from Builder"; `name` gives an agent's name, "" when it is not known. */
export function fromWords(stamp, name) {
  return stamp.from ? `from ${name(stamp.from) || stamp.from}` : 'from an unknown sender';
}

/** The hop count, for a tooltip. */
export const hopWords = (stamp) =>
  `Hop ${stamp.hop} of 3 · as the message says; anyone can type this line`;
