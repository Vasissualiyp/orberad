// Which agents the inbox shows, in which order, and what a bulk answer would do to each.

import { needsYou } from '../../kernel/cards.js';

export const SECTIONS = { needs: 'Needs you', limited: 'Limited', finished: 'Finished' };

const at = (card) => Date.parse(card.state_since || '') || 0;

/** @returns {'needs'|'limited'|'finished'|null} */
export function sectionOf(card) {
  if (card.sub || card.main === false || card.dismissed) return null;
  if (needsYou(card)) return 'needs';
  if (card.word === 'limited') return 'limited';
  return card.word === 'done' && card.unseen ? 'finished' : null;
}

/**
 * Who waits longest comes first; what finished last comes first.
 * @param {any[]} cards @returns {{section: 'needs'|'limited'|'finished', ref: string}[]}
 */
export function inboxRows(cards) {
  const rows = [];
  for (const section of /** @type {const} */ (['needs', 'limited', 'finished'])) {
    const newestFirst = section === 'finished' ? -1 : 1;
    const found = cards
      .filter((card) => sectionOf(card) === section)
      .sort((a, b) => newestFirst * (at(a) - at(b)) || a.ref.localeCompare(b.ref));
    rows.push(...found.map((card) => ({ section, ref: card.ref })));
  }
  return rows;
}

/**
 * One text to several agents. A permission prompt is never answered and no choice is picked for
 * anybody.
 * @param {any[]} cards @param {string} text
 * @returns {{ref: string, action: 'send'|'answer'|'skip', reason?: string, body?: any}[]}
 */
export function bulkPlan(cards, text) {
  return cards.map((card) => {
    const { ref } = card;
    const skip = (reason) => ({ ref, action: /** @type {const} */ ('skip'), reason });
    if (card.word === 'dead') return skip('ended');
    if (card.permission || card.word === 'needs_permission') return skip('permission prompt');
    if (card.question) {
      const [part, ...more] = card.question.parts;
      if (more.length || !part?.custom) return skip('needs a choice');
      const body = { parts: [{ key: part.key, text }], expect_since: card.state_since };
      return { ref, action: 'answer', body };
    }
    return { ref, action: 'send', body: { text } };
  });
}
