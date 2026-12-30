// Completion of the filter: what the word at the caret could become.

import { quoteValue, tokens } from './query.js';

const MAX_ROWS = 8;
const WRITTEN = /^(-?)(?:([a-z][a-z0-9_-]*):)?(.*)$/is;

/** The word at the caret. `value` is what of it stands before the caret. */
export function tokenAt(text, caret) {
  const found = tokens(text).find((token) => token.start < caret && caret <= token.end);
  const start = found?.start ?? caret;
  const [, minus, field, value] = WRITTEN.exec(text.slice(start, caret));
  return {
    start,
    end: found?.end ?? caret,
    field: field?.toLowerCase(),
    value: value.replace(/^"/, ''),
    quoted: value.startsWith('"'),
    neg: minus === '-',
  };
}

/**
 * @param {readonly any[]} fields items of core.filter_fields @param {object} ctx
 * @returns {{fields: string[], values: {[field: string]: string[]}}}
 */
export function completionData(fields, ctx) {
  /** @type {{[field: string]: string[]}} */
  const values = {};
  for (const field of fields) {
    try {
      values[field.name] = [...(field.values?.(ctx) ?? [])].map(String);
    } catch (error) {
      console.warn(`filter field ${field.name} failed`, error);
    }
  }
  return { fields: fields.map((field) => field.name), values };
}

const none = { mode: null, rows: [], active: -1 };

/**
 * @param {string} text @param {number} caret
 * @param {{fields: string[], values: {[field: string]: string[]}}} data
 * @returns {{mode: 'value'|'op'|null, rows: string[], active: number}}
 */
export function complete(text, caret, data) {
  const { field, value, neg, quoted } = tokenAt(text, caret);
  const typed = value.toLowerCase();
  if (field && data.fields.includes(field)) {
    const rows = (data.values[field] ?? [])
      .filter((one) => one.toLowerCase().startsWith(typed))
      .slice(0, MAX_ROWS);
    const done = rows.length === 1 && rows[0].toLowerCase() === typed;
    return rows.length && !done ? { mode: 'value', rows, active: 0 } : none;
  }
  const alone = !field && neg && !value; // a lone minus
  if (!alone && (field || quoted || !/^[a-z]{2,}$/i.test(value))) return none;
  const rows = data.fields
    .filter((name) => alone || name.startsWith(typed))
    .slice(0, MAX_ROWS)
    .map((name) => `${name}:`);
  return rows.length ? { mode: 'op', rows, active: -1 } : none;
}

/**
 * The text with the row in place of the word at the caret. `reopen`: values are to be offered.
 * @param {string} text @param {number} caret @param {string} row @param {'value'|'op'} mode
 */
export function applyCompletion(text, caret, row, mode) {
  const token = tokenAt(text, caret);
  const minus = token.neg ? '-' : '';
  const tail = text.slice(token.end);
  let word = minus + row;
  if (mode === 'value') {
    word = `${minus}${token.field}:${quoteValue(row)}${tail.startsWith(' ') ? '' : ' '}`;
  }
  const at = token.start + word.length + (mode === 'value' && tail.startsWith(' ') ? 1 : 0);
  return { text: text.slice(0, token.start) + word + tail, caret: at, reopen: mode === 'op' };
}
