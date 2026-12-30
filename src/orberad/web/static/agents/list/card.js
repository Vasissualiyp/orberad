// One row of the list. An element is made once per agent and then only changed, so that focus
// and scroll position survive every update.

import { titleHint, titleOf } from '../../kernel/cards.js';
import { h, icon, set, text } from '../../kernel/dom.js';
import { absolute, age } from '../../kernel/time.js';
import { shapeOf, wordOf } from '../../kernel/words.js';
import { badgeNode, badgesOf } from '../../ui/badges.js';

export { badgesOf };

const clock = (seconds) =>
  new Date(seconds * 1000).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });

/** What the third line says: what is asked of the reader comes first. */
export function attentionOf(card) {
  if (card.word === 'needs_permission' && card.permission) return card.permission.text;
  if (card.word === 'waiting_input' && card.question?.parts?.length) {
    return card.question.parts[0].text;
  }
  if (card.word === 'limited' && card.limit) {
    const resets = card.limit.reset_at ? ` · resets ${clock(card.limit.reset_at)}` : '';
    return `${card.limit.text}${resets}`;
  }
  return card.attention || (card.word === 'background' ? card.background : '') || '';
}

const MARKS = { done: 'marked done', idle: 'marked idle', working: 'marked in progress' };

function described(card, title, label, elapsed, kids) {
  const parts = [title, label, card.place, elapsed];
  if (card.pinned) parts.push('pinned');
  if (card.mark) parts.push(MARKS[card.mark]);
  if (kids) parts.push(kids === 1 ? '1 subagent' : `${kids} subagents`);
  return parts.filter(Boolean).join(', ');
}

/** A colour of the 256 colour terminal palette, for the dot of a host. */
export function xtermHex(n) {
  if (!Number.isInteger(n) || n < 16 || n > 255) return '';
  const cube = [0, 95, 135, 175, 215, 255];
  const c = n - 16;
  const grey = 8 + (n - 232) * 10;
  const rgb =
    n >= 232 ? [grey, grey, grey] : [cube[(c / 36) | 0], cube[((c / 6) | 0) % 6], cube[c % 6]];
  return `#${rgb.map((v) => v.toString(16).padStart(2, '0')).join('')}`;
}

/** The project and, for another machine, the host that a card shows. */
export function cardExtras(fleet, card) {
  const host = fleet.hosts?.find((one) => one.name === card.host);
  return {
    project: fleet.projects?.find((one) => one.id === card.project_id)?.name,
    host: host && !host.local ? { name: host.name, colour: xtermHex(host.colour) } : null,
  };
}

/**
 * @typedef {{badges?: readonly any[], selected?: boolean, picking?: boolean, picked?: boolean,
 *   cursor?: boolean, grep?: {count: number, snippet: string}|null, project?: string,
 *   host?: {name: string, colour: string}|null, kids?: number, open?: boolean,
 *   orphan?: boolean, menu?: boolean, section?: string, fold?: {id: string, name: string,
 *   count: number, collapsed: boolean}}} CardContext `menu`: draw the button of
 *   the action menu; `section`: the name of the section the card is shown in
 */

/**
 * The buttons beside the link carry `data-act` (menu, kids, pick) and `data-ref`; the list that
 * holds the card listens for them.
 * @param {string} ref
 * @param {{href: (ref: string) => string, open: (ref: string, event: MouseEvent) => void,
 *   nested?: boolean}} opts `nested`: a subagent row under its parent
 */
export function createCard(ref, { href, open, nested = false }) {
  const dot = h('span', { class: 'dot', 'aria-hidden': 'true' });
  const title = h('span', { class: 'card-title' });
  const badges = h('span', { class: 'badges' });
  const when = h('time', { class: 'card-age' });
  const word = h('span', { class: 'word' });
  const facts = h('span', { class: 'card-facts' });
  const project = h('span', { class: 'card-project' });
  const hostDot = h('span', { class: 'host-dot', 'aria-hidden': 'true' });
  const hostName = h('span');
  const host = h('span', { class: 'card-host' }, hostDot, hostName);
  const attention = h('span', { class: 'card-attention' });
  const link = h(
    'a',
    {
      class: nested ? 'card nested' : 'card',
      href: href(ref),
      'data-card': true,
      'data-ref': ref,
      onclick: (event) => open(ref, event),
    },
    h('span', { class: 'card-top' }, dot, title, badges, when),
    h('span', { class: 'card-meta' }, word, facts, project, host),
    attention,
  );
  const el = h('li', { class: 'card-row' }, link);
  let box = null;
  let menu = null;
  let kids = null;
  let fold = null;
  let shown = null;
  let shownKey = '';
  let shownBadges = '';

  /** The controls beside the link come and go with what the list is doing. */
  function controls(card, ctx, name) {
    if (ctx.picking && !box) {
      const input = h('input', { type: 'checkbox', 'data-act': 'pick', 'data-ref': ref });
      box = h('label', { class: 'check card-pick' }, input);
      el.append(box);
    } else if (!ctx.picking && box) {
      box.remove();
      box = null;
    }
    if (box) {
      const input = /** @type {HTMLInputElement} */ (box.children[0]);
      input.checked = Boolean(ctx.picked);
      set(input, 'aria-label', `Select ${name}`);
    }
    if (ctx.menu && !menu) {
      menu = h(
        'button',
        { type: 'button', class: 'btn icon-btn qa', 'data-act': 'menu', 'data-ref': ref },
        icon('more'),
      );
      el.append(menu);
    }
    if (menu) {
      menu.hidden = !ctx.menu;
      set(menu, 'aria-label', `Actions for ${name}`);
    }
    if (ctx.kids && !kids) {
      kids = h('button', { type: 'button', class: 'card-kids', 'data-act': 'kids' });
      set(kids, 'data-ref', ref);
      el.append(kids);
    }
    if (kids) {
      kids.hidden = !ctx.kids;
      set(kids, 'aria-expanded', String(Boolean(ctx.open)));
      kids.replaceChildren(
        icon(ctx.open ? 'chevron-down' : 'chevron-right'),
        h('span', {}, `${ctx.kids} sub`),
      );
    }
  }

  /** The toggle of the project that a master's card folds. */
  function folding(project) {
    if (project && !fold) {
      fold = h('button', { type: 'button', class: 'card-fold', 'data-act': 'project' });
      el.append(fold);
    }
    if (!fold) return;
    fold.hidden = !project;
    if (!project) return;
    set(fold, 'data-project', project.id);
    set(fold, 'aria-expanded', String(!project.collapsed));
    text(fold, `◆ ${project.count} in ${project.name}`);
  }

  function paint(card, ctx, name, elapsed) {
    const { label } = wordOf(card.word);
    set(link, 'data-word', card.word);
    set(link, 'data-unseen', card.unseen ? true : false);
    set(dot, 'data-shape', shapeOf(card));
    text(title, name);
    set(title, 'title', titleHint(card) || false);
    title.classList.toggle('derived', Boolean(card.name && card.name_derived));
    text(when, elapsed);
    set(when, 'title', absolute(card.last_event_at || card.state_since));
    text(word, label);
    // under a section of the same name, or beside the machine's chip, the place says it twice
    const twice = [ctx.section, !nested && ctx.host?.name].includes(card.place);
    const place = !twice && card.place;
    const where = nested ? [elapsed] : [place, card.kind, card.sid];
    text(
      facts,
      where
        .filter(Boolean)
        .map((part) => `· ${part}`)
        .join(' '),
    );
    // a project named like the place would only say it twice
    project.hidden = nested || !ctx.project || ctx.project === card.place;
    text(project, ctx.project);
    host.hidden = nested || !ctx.host;
    text(hostName, ctx.host?.name);
    if (ctx.host?.colour) hostDot.style.setProperty('--g', ctx.host.colour);
    const said = ctx.grep?.snippet || attentionOf(card);
    text(attention, said);
    attention.hidden = nested || !said;
    attention.classList.toggle('snippet', Boolean(ctx.grep?.snippet));
    set(link, 'aria-label', described(card, name, label, elapsed, ctx.kids));
  }

  return {
    el,
    link,
    /** @param {any} card @param {CardContext} ctx */
    update(card, ctx = {}) {
      const elapsed = age(card.last_event_at || card.state_since);
      const name = titleOf(card);
      const list = badgesOf(ctx.grep ? { ...card, grep: ctx.grep } : card, ctx.badges ?? []);
      const signature = JSON.stringify(list);
      set(link, 'aria-current', ctx.selected ? 'page' : false);
      set(el, 'data-cursor', ctx.cursor ? true : false);
      set(el, 'data-picked', ctx.picked ? true : false);
      set(el, 'data-picking', ctx.picking ? true : false);
      set(link, 'data-orphan', ctx.orphan ? true : false);
      controls(card, ctx, name);
      folding(ctx.fold);
      const key = JSON.stringify([elapsed, ctx.project, ctx.host, ctx.grep, ctx.kids, ctx.section]);
      if (signature !== shownBadges) {
        shownBadges = signature;
        badges.replaceChildren(...list.map(badgeNode));
        badges.hidden = !list.length;
      }
      if (card === shown && key === shownKey) return;
      shown = card;
      shownKey = key;
      paint(card, ctx, name, elapsed);
    },
  };
}

export function emptyState(command, copy) {
  return h(
    'div',
    { class: 'empty' },
    h('p', {}, 'No agents yet.'),
    h(
      'div',
      { class: 'copy-line' },
      h('code', {}, command),
      h('button', { type: 'button', class: 'btn', onclick: copy }, icon('copy'), 'Copy'),
    ),
  );
}
