// What of a card plain words are looked for in. The built-in fields themselves are registry items
// of builtins/filter.js, like a plugin's.

const known = new WeakMap(); // card -> its haystack; a changed card is a new object

/** @param {any} card @returns {string} lower case; a newline never matches a term */
export function factsOf(card) {
  let facts = known.get(card);
  if (facts === undefined) {
    const { title, name, label, sid, key, place, attention, kind, host } = card;
    facts = [title, name, label, sid, key, place, attention, kind, host]
      .filter(Boolean)
      .join('\n')
      .toLowerCase();
    known.set(card, facts);
  }
  return facts;
}
