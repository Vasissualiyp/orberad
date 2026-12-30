// The shape of a prompt or a question, whether an answer to it is complete, and the body that
// carries it.

/** @typedef {{values?: string[], text?: string}} PartValue */

const typed = (part) => part.kind === 'text' || part.kind === 'number' || !part.options?.length;

/** @returns {'permission'|'single'|'multi'|'parts'|null} null: nothing to answer here */
export function shapeOf(card) {
  if (card?.permission) return card.permission.options?.length ? 'permission' : null;
  const parts = card?.question?.parts ?? [];
  if (!parts.length) return null;
  if (parts.length > 1 || typed(parts[0])) return 'parts';
  return parts[0].multi ? 'multi' : 'single';
}

/** How many choices a part takes. */
function limits(part) {
  const min = part.required === false ? 0 : 1;
  const max = part.multi ? (part.options?.length ?? 0) + (part.custom ? 1 : 0) : 1;
  return { min, max };
}

const written = (value) => String(value?.text ?? '').trim();
const count = (value) => (value?.values?.length ?? 0) + (written(value) ? 1 : 0);

/** @param {any} part @param {PartValue} [value] */
export function partValid(part, value) {
  const n = count(value);
  const { min, max } = limits(part);
  if (!n) return !min;
  if (part.kind === 'number' && !Number.isFinite(Number(written(value)))) return false;
  return n >= min && n <= max;
}

/** @param {any} question @param {{[key: string]: PartValue}} values */
export const formValid = (question, values) =>
  question.parts.every((part) => partValid(part, values[part.key])) &&
  question.parts.some((part) => count(values[part.key]));

/**
 * The answer without the state it answers.
 * @param {any} card
 * @param {any} values a permission: the option's number; a question: `PartValue` by part key
 */
export function bodyFor(card, values) {
  if (card.permission) {
    const option = card.permission.options?.find((o) => o.n === values);
    return { choice: String(values), label: option?.label ?? '' };
  }
  const parts = [];
  for (const { key } of card.question.parts) {
    const value = values[key];
    if (!count(value)) continue;
    const part = { key };
    if (value.values?.length) Object.assign(part, { values: value.values });
    if (written(value)) Object.assign(part, { text: written(value) });
    parts.push(part);
  }
  return { parts };
}

/** "choose 1–3 · 2 selected" */
export function rangeText(part, n) {
  const min = part.required === false ? 0 : 1;
  const max = part.options?.length ?? 0;
  return `choose ${min === max ? min : `${min}–${max}`} · ${n} selected`;
}

/** The state an answer to this card's prompt names. */
export const sinceOf = (card) =>
  card.permission ? (card.permission.expect_since ?? card.state_since) : card.state_since;
