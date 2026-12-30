// What the message box decides without a page: the Enter rule, reference tokens and their
// expansion, and who may write.

import { wordOf } from '../kernel/words.js';

export const TOKEN_RE =
  /(?<![\p{L}\p{N}_@])@(?:agent:[A-Za-z0-9_-]+|group:(?:"[^"\n]+"|[\p{L}\p{N}_-]+))/gu;
// the id of a plugin's reference, as core.refs reads it: no punctuation at its end
const OWN_ID = '[A-Za-z0-9_.:/-]{0,127}[A-Za-z0-9_/-]';
export const OWN_ID_RE = new RegExp(`^${OWN_ID}$`);
const QUERY_RE = /(?:^|[\s(])@([^\s@"]*)$/u;
const MAX_AGENTS = 8;
const MAX_GROUPS = 5;
const MAX_REFERENCES = 20;

/**
 * What the composer may do with this agent. `hidden`: there is no box to write in; `why`: the
 * box is there and nothing can be sent.
 * @returns {{hidden?: boolean, why?: string, loading?: boolean}}
 */
export function composerState(card, session) {
  if (session?.role === 'viewer' || session?.read_only || card?.word === 'dead') {
    return { hidden: true };
  }
  if (!card) return { why: 'Loading…', loading: true };
  if (card.word === 'needs_permission') return { why: 'Answer the permission prompt first.' };
  return {};
}

/** A waiting one-part question takes what is written in the box as its answer. */
export function takesTyped(card, session) {
  const parts = card?.question?.parts ?? [];
  if (card?.word !== 'waiting_input' || !session?.features?.answer) return false;
  return parts.length === 1 && Boolean(parts[0].custom) && !parts[0].multi;
}

export const agentToken = (sid) => `@agent:${sid}`;

export function groupToken(name) {
  const plain = /^[\p{L}\p{N}_-]+$/u.test(name);
  return plain ? `@group:${name}` : `@group:"${name.replaceAll('"', '')}"`;
}

/** @returns {{type: 'agent'|'group', value: string}} */
export function parseToken(token) {
  const at = token.indexOf(':');
  const type = token.slice(1, at) === 'group' ? 'group' : 'agent';
  return { type, value: token.slice(at + 1).replace(/^"|"$/g, '') };
}

/** The tokens of the base and of the plugin prefixes (`@job:`), which hold only `[@a-z0-9:-]`. */
function tokenRe(prefixes) {
  if (!prefixes.length) return TOKEN_RE;
  const own = `(?<![\\p{L}\\p{N}_@])(?:${prefixes.join('|')})${OWN_ID}`;
  return new RegExp(`${TOKEN_RE.source}|${own}`, 'gu');
}

/** The distinct tokens of a text, in order of appearance. @returns {string[]} */
export const tokensIn = (text, prefixes = []) => [...new Set(text.match(tokenRe(prefixes)) ?? [])];

/** The token that Backspace at `caret` removes: it ends there, or one space before. */
export function tokenBefore(text, caret, prefixes = []) {
  for (const found of text.matchAll(tokenRe(prefixes))) {
    const end = found.index + found[0].length;
    if (caret === end || (caret === end + 1 && text[end] === ' ')) {
      return { start: found.index, end: caret };
    }
  }
  return null;
}

/** Every occurrence of one token taken out, with the space after it. */
export function removeToken(text, token, prefixes = []) {
  let out = '';
  let from = 0;
  for (const found of text.matchAll(tokenRe(prefixes))) {
    if (found[0] !== token) continue;
    out += text.slice(from, found.index);
    from = found.index + token.length;
    if (text[from] === ' ') from += 1;
  }
  return out + text.slice(from);
}

/** The `@word` being typed at the caret, or null. */
export function refQuery(text, caret) {
  const found = QUERY_RE.exec(text.slice(0, caret));
  return found ? { start: caret - found[1].length - 1, query: found[1] } : null;
}

export function insertAt(value, start, end, text) {
  return { value: value.slice(0, start) + text + value.slice(end), caret: start + text.length };
}

/** A token put where the caret is, apart from the words around it. */
export function insertToken(value, start, end, token) {
  const before = start > 0 && !/[\s(]/.test(value[start - 1]) ? ' ' : '';
  const after = /^\s/.test(value.slice(end)) ? '' : ' ';
  return insertAt(value, start, end, `${before}${token}${after}`);
}

const listed = (card) => !card.sub && card.main !== false;
const newest = (card) => Date.parse(card.last_event_at || card.state_since) || 0;
const lower = (value) => (value ?? '').toLowerCase();

function agentRank(card, q) {
  if (lower(card.name).startsWith(q)) return 0;
  if (lower(card.sid).startsWith(q)) return 1;
  return lower(card.title).includes(q) || lower(card.name).includes(q) ? 2 : null;
}

/**
 * What completes `@query`: agents by name, then sid, then title, newest first, then groups.
 * Nothing completes another kind's reference (`@job:7`): Enter must send it as it was typed.
 * @param {string} query @param {{cards: object, groups?: any[]}} fleet
 * @returns {{type: 'agent'|'group', token: string, card?: any, group?: any}[]}
 */
export function refRows(query, fleet) {
  const only = /^(agent|group):/i.exec(query)?.[1].toLowerCase();
  if (!only && /^[a-z0-9-]+:/.test(query)) return [];
  const q = lower(only ? query.slice(only.length + 1) : query);
  const agents = Object.values(only === 'group' ? {} : fleet.cards)
    .filter((card) => listed(card) && !card.dismissed)
    .map((card) => ({ card, rank: agentRank(card, q) }))
    .filter((found) => found.rank !== null)
    .sort((a, b) => a.rank - b.rank || newest(b.card) - newest(a.card))
    .slice(0, MAX_AGENTS)
    .map(({ card }) => ({
      type: /** @type {const} */ ('agent'),
      token: agentToken(card.sid),
      card,
    }));
  const groups = (only === 'agent' ? [] : (fleet.groups ?? []))
    .filter((group) => lower(group.name).includes(q))
    .sort((a, b) => Number(lower(b.name).startsWith(q)) - Number(lower(a.name).startsWith(q)))
    .slice(0, MAX_GROUPS)
    .map((group) => ({
      type: /** @type {const} */ ('group'),
      token: groupToken(group.name),
      group,
    }));
  return [...agents, ...groups];
}

/** The agent or group a token names, or null. */
export function resolveToken(token, fleet) {
  const { type, value } = parseToken(token);
  if (type === 'agent') {
    const card = Object.values(fleet.cards).find((c) => c.sid === value);
    return card ? { type, card } : null;
  }
  const group = (fleet.groups ?? []).find((g) => lower(g.name) === lower(value));
  return group ? { type, group } : null;
}

function describe(token, fleet) {
  const found = resolveToken(token, fleet);
  if (!found) return `${token} = not found`;
  if (found.card) {
    const { card } = found;
    const title = (card.title || card.name || card.sid).replace(/\s+/g, ' ');
    const where = card.place ? ` in ${card.place}` : '';
    return `${token} = ${card.ref} "${title}" (${wordOf(card.word).label})${where}`;
  }
  const { id, name } = found.group;
  const sids = Object.values(fleet.cards)
    .filter((card) => card.group_id === id && listed(card))
    .map((card) => card.sid);
  const count = `${sids.length} ${sids.length === 1 ? 'agent' : 'agents'}`;
  return `${token} = group "${name}" with ${count}${sids.length ? `: ${sids.join(', ')}` : ''}`;
}

/** The text with a block that says what its tokens stand for. */
export function expandRefs(text, fleet) {
  const tokens = tokensIn(text).slice(0, MAX_REFERENCES);
  if (!tokens.length) return text;
  const lines = tokens.map((token) => describe(token, fleet));
  return `${text}\n\nReferences:\n${lines.join('\n')}`;
}
