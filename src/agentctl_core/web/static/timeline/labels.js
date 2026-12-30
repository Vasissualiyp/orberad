// The column of lane names beside the canvas: only the rows in view are in the document.

import { h } from '../kernel/dom.js';
import { wordOf } from '../kernel/words.js';
import { SEC_H } from './draw.js';
import { visibleRows } from './logic.js';

const plural = (n, one) => `${n} ${one}${n === 1 ? '' : 's'}`;

function laneLabel(p, row, i) {
  const info = p.info(row.lane);
  const ended = row.lane.gone || info.card?.word === 'dead';
  const word = info.card ? wordOf(info.card.word).label : 'Removed';
  const chosen = i === p.cur;
  const dot = h('i', { class: 'tl-dot', 'aria-hidden': 'true' });
  if (info.colour) dot.style.setProperty('--hc', info.colour);
  return h(
    'button',
    {
      class: `tl-lab lane${ended ? ' dead' : ''}${chosen ? ' cur' : ''}`,
      type: 'button',
      title: [info.name, info.kind, info.model, info.host, info.place].filter(Boolean).join(' · '),
      'aria-label': `${info.name}, ${word}`,
      'aria-selected': String(chosen),
      'data-ref': row.lane.ref,
      onclick: () => p.pick(i),
      ondblclick: () => p.agent(row.lane.ref),
    },
    dot,
    h('b', {}, info.name),
    h('span', { class: 'tl-k' }, info.kind),
    h('span', { class: 'tl-m' }, info.model),
    h('span', { class: 'tl-p' }, info.place),
    ended ? h('span', { class: 'tl-end' }, 'ended') : null,
  );
}

function rowLabel(p, row, i) {
  if (row.k === 'lane') return laneLabel(p, row, i);
  if (row.k === 'sec') {
    return h(
      'button',
      {
        class: `tl-lab sec${i === p.cur ? ' cur' : ''}`,
        type: 'button',
        'aria-expanded': String(row.open),
        'data-sec': row.id,
        onclick: () => p.toggle(row),
      },
      h('span', { class: 'tl-car', 'aria-hidden': 'true' }, row.open ? '▾' : '▸'),
      h('b', {}, row.name),
      h('span', { class: 'tl-k' }, plural(row.n, 'agent')),
    );
  }
  return h(
    'button',
    { class: 'tl-lab quiet', type: 'button', onclick: () => p.showQuiet() },
    `+${plural(row.n, 'quiet agent')}: show`,
  );
}

/**
 * @param {HTMLElement} el @param {any} p the instance: rows, tops, scroll, plotH, cur, laneH and
 *   what a click does
 */
export function renderLabels(el, p) {
  if (p.float) return void el.replaceChildren();
  const { rows, tops } = p;
  const [a, b] = rows.length ? visibleRows(tops, p.scroll, p.plotH) : [0, -1];
  const out = [];
  for (let i = a; i <= b; i++) {
    const y = tops[i] - p.scroll;
    if (y > p.plotH || y + SEC_H < 0) continue;
    const made = rowLabel(p, rows[i], i);
    made.style.setProperty('top', `${y}px`);
    made.style.setProperty('height', `${rows[i].k === 'lane' ? p.laneH : SEC_H}px`);
    out.push(made);
  }
  // the rows are drawn anew on every change: the one that has the focus keeps it
  const held = el.contains(document.activeElement) ? document.activeElement : null;
  const key = held && (held.getAttribute('data-ref') ?? held.getAttribute('data-sec'));
  el.replaceChildren(...out);
  if (key) {
    out
      .find((n) => (n.getAttribute('data-ref') ?? n.getAttribute('data-sec')) === key)
      ?.focus({ preventScroll: true });
  }
}
