// The drawing of an agent and of a project, as SVG. An element is made once and then only
// changed. State is told by the ring's dashes and the badge's shape, not by colour alone.

import { needsYou, titleOf } from '../kernel/cards.js';
import { wordOf } from '../kernel/words.js';
import { short } from './labels.js';

const SVG = 'http://www.w3.org/2000/svg';
// names stand under their node in lines of their own size, whatever the zoom
const [LINE_1, LINE_2] = ['1.15em', '2.4em'];
const KINDS = { claude: 'C', codex: 'X', opencode: 'O', fake: 'F' };

// Badge shapes of the words, inside a box of 10 around the origin.
const BADGES = {
  needs_permission: 'M-4-4h8v8h-8z',
  waiting_input: 'M0-5 5 0 0 5-5 0z',
  error: 'M0-5 5 4h-10z',
  limited: 'M0-5a5 5 0 1 0 0.1 0M0-2v2h2',
  dead: 'M-4-4 4 4M4-4-4 4',
};

/** An SVG element. @param {string} tag @param {Record<string, any>} [attrs] */
export function svg(tag, attrs, ...children) {
  const el = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attrs ?? {})) attr(el, name, value);
  el.append(...children);
  return /** @type {SVGElement} */ (el);
}

/** Set an attribute only when it differs; null, undefined and false remove it. */
export function attr(el, name, value) {
  if (value === null || value === undefined || value === false) el.removeAttribute(name);
  else if (el.getAttribute(name) !== String(value)) el.setAttribute(name, String(value));
}

export function say(el, text) {
  if (el.textContent !== text) el.textContent = text;
}

/** Who keeps a name when names would collide: the lower, the sooner. */
export const rank = (node) => (needsYou(node.card) ? 0 : node.sub ? 2 : 1);

export function labelOf(card, group) {
  const words = [titleOf(card), wordOf(card.word).label, card.place].filter(Boolean);
  return `${words.join(', ')}, in group ${group}`;
}

const classes = (...names) => names.filter(Boolean).join(' ');

/** What the two drawings of an agent share: its core, ring, initial and badge. */
function agentParts(shape) {
  const parts = {
    halo: svg(shape.tag, { class: 'halo', ...shape.halo }),
    core: svg(shape.tag, { class: 'core', ...shape.core }),
    ring: svg(shape.tag, { class: 'ring', ...shape.ring }),
    hollow: svg(shape.tag, { class: 'hollow', ...shape.hollow }),
    kind: svg('text', { class: 'kind', dy: '0.35em' }),
    badge: svg('path', { class: 'badge' }),
    label: svg('text', { class: 'name' }),
  };
  return parts;
}

function paintAgent(parts, card, rad, nameMax) {
  say(parts.kind, KINDS[card.kind] ?? '?');
  attr(parts.badge, 'd', BADGES[card.word] ?? '');
  attr(parts.badge, 'transform', `translate(${rad * 0.8} ${-rad * 0.8})`);
  say(parts.label, short(titleOf(card), nameMax));
}

export const stateClasses = (card) =>
  classes(
    `w-${card.word}`,
    card.word === 'done' && !card.unseen && 'seen',
    card.host_stale && 'stale',
  );

const circles = (rad) => ({
  tag: 'circle',
  halo: { r: rad + 7 },
  core: { r: rad },
  ring: { r: rad + 2.5 },
  hollow: { r: rad * 0.45 },
});

const diamond = (r) => ({ points: `0,${-r} ${r},0 0,${r} ${-r},0` });

/** @returns {{el: SVGElement, paint: (node: any, how: any) => void}} */
export function createNode(node) {
  const rad = node.rad;
  const parts = agentParts(circles(rad));
  const inner = svg('g', { class: 'in' }, ...Object.values(parts));
  attr(parts.label, 'y', rad);
  attr(parts.label, 'dy', LINE_1);
  const el = svg('g', { 'data-ref': node.ref }, inner);
  return {
    el,
    paint(now, { colour, selected, picked, tucked, group, nameMax }) {
      paintAgent(parts, now.card, rad, nameMax);
      attr(parts.core, 'fill', colour ?? 'var(--muted)');
      el.style.setProperty('--host', colour ?? 'var(--muted)');
      attr(
        el,
        'class',
        classes(
          'nd',
          stateClasses(now.card),
          now.sub && 'sub',
          now.dim && 'dim',
          selected && 'sel',
          picked && 'picked',
          tucked && 'tucked',
        ),
      );
      attr(el, 'transform', `translate(${now.x} ${now.y})`);
      attr(el, 'tabindex', selected ? 0 : -1);
      attr(el, 'aria-label', labelOf(now.card, group));
    },
  };
}

/** A project: a rhombus, or its master agent in the shape of one. */
export function createRhombus(project) {
  const master = Boolean(project.master);
  const rad = project.rad;
  const parts = agentParts({
    tag: 'polygon',
    halo: diamond(rad + 7),
    core: diamond(rad),
    ring: diamond(rad + 4),
    hollow: diamond(rad * 0.4),
  });
  const under = svg('text', { class: 'project-name', y: rad, dy: master ? LINE_2 : LINE_1 });
  const fold = svg(
    'g',
    { class: 'pj-fold', 'data-pid': project.pid, transform: `translate(${rad} ${rad * 0.55})` },
    svg('circle', { r: 7 }),
    svg('text', { dy: '0.35em' }),
  );
  const count = svg(
    'g',
    { class: 'count', transform: `translate(${-rad} ${-rad * 0.6})` },
    svg('circle', { r: 8 }),
    svg('text', { dy: '0.35em' }),
  );
  if (master) attr(parts.label, 'y', rad);
  if (master) attr(parts.label, 'dy', LINE_1);
  const inner = svg(
    'g',
    { class: 'in' },
    ...(master ? Object.values(parts) : [parts.halo, parts.core]),
    under,
    fold,
    count,
  );
  const marks = { 'data-pid': project.pid, 'data-project': project.pid };
  const el = svg('g', { ...marks, 'data-ref': project.master }, inner);
  return {
    el,
    paint(now, { colour, selected, tucked, group, nameMax }) {
      if (master) paintAgent(parts, now.card, rad, nameMax);
      attr(parts.core, 'fill', master ? (colour ?? 'var(--muted)') : 'var(--surface)');
      if (master) el.style.setProperty('--host', colour ?? 'var(--muted)');
      say(under, now.name);
      say(fold.childNodes[1], now.folded ? '+' : '−');
      attr(count, 'display', now.hidden ? null : 'none');
      attr(count, 'class', classes('count', now.warn && 'warn'));
      say(count.childNodes[1], String(now.hidden));
      el.style.setProperty('--g', now.colour ?? 'var(--muted)');
      attr(
        el,
        'class',
        classes(
          'pj',
          master && 'master',
          master && stateClasses(now.card),
          now.dim && 'dim',
          selected && 'sel',
          tucked && 'tucked',
        ),
      );
      attr(el, 'transform', `translate(${now.x} ${now.y})`);
      attr(el, 'tabindex', selected ? 0 : -1);
      const label = master
        ? `${labelOf(now.card, group)}, master of project ${now.name}`
        : `Project ${now.name}, in group ${group}`;
      attr(el, 'aria-label', label);
    },
  };
}
