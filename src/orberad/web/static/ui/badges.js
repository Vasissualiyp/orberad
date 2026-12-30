// The badges of `core.badges`, on the cards of agents and the tiles of machines.

import { h, icon } from '../kernel/dom.js';

// the characters that fit in the width of a badge's text
const BADGE_WIDTH = 14;

const word = (value) => (typeof value === 'string' ? value : '');

/** What a render gave, with only what can be drawn; null for nothing and for rubbish. */
function badgeOf(made) {
  if (!made || typeof made !== 'object') return null;
  const said = typeof made.text === 'number' ? String(made.text) : word(made.text);
  const tone = /^[a-z]+$/.test(word(made.tone)) ? made.tone : '';
  const badge = { glyph: word(made.glyph), text: said, tone, label: word(made.label) };
  return badge.glyph || badge.text ? badge : null;
}

/** The badges of one card, or of one machine for the place `host`. */
export function badgesOf(card, contributions, place = 'card') {
  const found = [];
  const ordered = [...contributions].sort((a, b) => (a.order ?? 1000) - (b.order ?? 1000));
  for (const item of ordered) {
    if (item.place !== place) continue;
    try {
      const badge = badgeOf(item.render(card));
      if (badge) found.push(badge);
    } catch (error) {
      console.warn(`badge ${item.id} failed`, error);
    }
  }
  return found;
}

/**
 * A glyph names an icon of the sprite; one of at most two characters is shown as it is. A badge
 * without text is the bare glyph, and its `label` the tooltip. A long text ends with an ellipsis,
 * and the tooltip then says it whole.
 */
export function badgeNode({ glyph, text: said, tone, label }) {
  const mark =
    glyph && (glyph.length > 2 ? icon(glyph) : h('span', { 'aria-hidden': 'true' }, glyph));
  const kind = `badge tone-${tone || 'neutral'}${said ? '' : ' bare'}`;
  const whole = [...said].length > BADGE_WIDTH ? [said, label].filter(Boolean).join(' · ') : label;
  const body = said && h('span', { class: 'badge-text' }, said);
  return h('span', { class: kind, title: whole || false }, mark, body);
}
