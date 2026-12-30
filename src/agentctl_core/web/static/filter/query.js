// The filter's language. Terms are ANDed; `OR` or `|` makes its two neighbours alternatives;
// `-` excludes; `"two words"` is a phrase; `field:value` asks one field.

import { factsOf } from './fields.js';

/**
 * @typedef {{neg: boolean, field: string|null, value: string, exact: boolean, raw: string}} Term
 *   `raw` is the term without its `-`: what it means when `field` is no field of ours
 * @typedef {{groups: Term[][]}} Query every group must hold, by any one of its terms
 * @typedef {{start: number, end: number, text: string}} Token
 */

const TOKEN = /-?(?:[a-z][a-z0-9_-]*:)?"[^"]*(?:"|$)\S*|\S+/gi;
const FIELD = /^([a-z][a-z0-9_-]*):(.*)$/is;
const SEARCH_WORDS = 4;
const SEARCH_MIN = 3;

/** The terms as written, with where they stand. @returns {Token[]} */
export function tokens(text) {
  return [...String(text ?? '').matchAll(TOKEN)].map((m) => ({
    start: m.index,
    end: m.index + m[0].length,
    text: m[0],
  }));
}

const unquote = (value) => value.replace(/^"/, '').replace(/"$/, '');

/** @returns {Term|null} */
function termOf(written) {
  const neg = written.length > 1 && written.startsWith('-');
  const raw = neg ? written.slice(1) : written;
  const found = FIELD.exec(raw);
  const value = found ? found[2] : raw;
  const exact = value.startsWith('"');
  const plain = exact ? unquote(value) : value;
  if (!found && !plain) return null;
  return { neg, field: found ? found[1].toLowerCase() : null, value: plain, exact, raw };
}

/** @param {string} text @returns {Query} */
export function parse(text) {
  const groups = [];
  let join = false;
  for (const { text: written } of tokens(text)) {
    if (written === 'OR' || written === '|') {
      join = groups.length > 0;
      continue;
    }
    const term = termOf(written);
    if (!term) continue;
    if (join) groups[groups.length - 1].push(term);
    else groups.push([term]);
    join = false;
  }
  return { groups };
}

const parsed = new Map();

/** `parse` with a small cache: lists ask on every paint. @returns {Query} */
export function parseCached(text) {
  let query = parsed.get(text);
  if (!query) {
    query = parse(text);
    if (parsed.size > 20) parsed.clear();
    parsed.set(text, query);
  }
  return query;
}

/** @returns {((card: any) => boolean)|null} null: the term asks nothing */
function matcher(term, fields, ctx) {
  const field = term.field && fields.find((item) => item.name === term.field);
  if (field) {
    if (!term.value) return null;
    const asked = { ...ctx, exact: term.exact };
    return (card) => {
      try {
        return Boolean(field.match(card, term.value, asked));
      } catch (error) {
        console.warn(`filter field ${field.name} failed`, error);
        return false;
      }
    };
  }
  // an unknown field is a plain word, so that an address still works
  const word = (term.field ? unquote(term.raw) : term.value).toLowerCase();
  return (card) => {
    if (factsOf(card).includes(word)) return true;
    // the conversation may hold the word; only asking for it counts, not excluding it
    return !term.neg && Boolean(ctx.grep?.get(card.ref)?.words?.has(word));
  };
}

/**
 * @param {string} text @param {readonly any[]} [fields] items of core.filter_fields
 * @param {{state?: () => any, drafts?: (ref: string) => boolean,
 *   grep?: Map<string, {words?: Set<string>}>}} [ctx] what the fields and the words look at
 * @returns {(card: any) => boolean}
 */
export function compile(text, fields = [], ctx = {}) {
  const groups = [];
  for (const group of parseCached(text).groups) {
    const any = [];
    for (const term of group) {
      const match = matcher(term, fields, ctx);
      if (match) any.push(term.neg ? (card) => !match(card) : match);
    }
    if (any.length) groups.push(any);
  }
  return (card) => groups.every((any) => any.some((match) => match(card)));
}

/** The words worth looking for inside conversations. @returns {string[]} */
export function grepWords(text) {
  const words = parseCached(text)
    .groups.flat()
    .filter((term) => !term.neg && !term.field && !term.exact)
    .map((term) => term.value.toLowerCase())
    .filter((word) => word.length >= SEARCH_MIN);
  return [...new Set(words)].slice(0, SEARCH_WORDS);
}

/** Whether the query asks a field, or a field for this value (excluding terms do not count). */
export function hasField(text, name, value) {
  return parseCached(text)
    .groups.flat()
    .some(
      (term) =>
        !term.neg &&
        term.field === name &&
        (value === undefined || term.value.toLowerCase() === String(value).toLowerCase()),
    );
}

/** A value as it has to be written after `field:`. */
export function quoteValue(value) {
  return /[\s"|]/.test(value) ? `"${value.replaceAll('"', '')}"` : value;
}
