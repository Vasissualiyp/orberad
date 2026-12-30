// What a chosen mark or segment tells: the side panel (a sheet on a phone), and the way from a
// time to the conversation at that point.

import { cardOf, groupList, titleOf } from '../kernel/cards.js';
import { hexOf } from '../kernel/colour.js';
import { h } from '../kernel/dom.js';
import { wordOf } from '../kernel/words.js';
import { titles } from './data.js';
import { sentence } from './words.js';
import { clockS, fmtDur, segAt, stamp, WORD_OF } from './logic.js';

export const offset = () => -new Date().getTimezoneOffset();
const OLDER_TOAST = 'That point is older than what the conversation keeps: opened at the end.';
const GONE_TOAST = 'This agent is gone; its conversation cannot be opened.';

/** What an agent is called and where it runs, with or without a card. */
export function agentInfo(sdk, ref, groupId) {
  const state = sdk.state.get();
  const card = cardOf(state, ref) ?? null;
  const [host, key = ''] = ref.split('/');
  const kind = card?.kind ?? key.split('-')[0];
  const sid = card?.sid ?? key.replace(/^[a-z]+-/, '').slice(0, 8);
  const gid = groupId ?? card?.group_id ?? null;
  const row = state.fleet.hosts?.find((one) => one.name === host);
  return {
    ref,
    card,
    host,
    kind,
    sid,
    name: card ? titleOf(card) : (titles.get(ref) ?? sid),
    model: card?.model ? String(card.model).split('/').pop() : '',
    place: card?.place ?? '',
    group: groupList(state).find((g) => g.id === gid)?.name ?? '',
    colour: row && row.colour !== null && row.colour !== undefined ? hexOf(row.colour) : null,
  };
}

/**
 * Show the conversation of `ref` as it was at `ts` (epoch seconds).
 * @param {{sdk: any, data: any, open?: (ref: string, opts?: object) => void,
 *   gone?: boolean}} way `open` is a pane's own way of showing an agent
 */
export async function openAt({ sdk, data, open, gone }, ref, ts) {
  if (gone) return void sdk.ui.toast(GONE_TOAST, { tone: 'warn' });
  let found;
  try {
    found = await data.turnAt(ref, ts);
  } catch (error) {
    return void sdk.ui.toast(`Could not open it: ${error.message}`, { tone: 'error' });
  }
  if (!found.turn) sdk.ui.toast(OLDER_TOAST);
  openAgent({ sdk, open }, ref, found.turn || undefined);
}

export function openAgent({ sdk, open }, ref, turn) {
  if (open) return void open(ref, { turn });
  const ws = sdk.services.get('core.workspace', '>=1,<2');
  if (ws?.shown() && ws.open(ref, { turn })) return;
  sdk.nav.go(sdk.nav.agent(ref) + (turn ? `?turn=${encodeURIComponent(turn)}` : ''));
}

const dot = (word) =>
  h('span', {
    class: 'dot',
    'data-word': word,
    'data-shape': wordOf(word).shape,
    'aria-hidden': 'true',
  });

/** The events of one agent around a time, newest first, with the next page on asking. */
function around({ data, ref, t, res, markRes = res, hot }) {
  const list = h('ul', { class: 'tl-evs' });
  const more = /** @type {HTMLButtonElement} */ (
    h('button', { type: 'button', class: 'btn tl-more', hidden: true }, 'More')
  );
  // the whole of a mark's bucket lies within reach
  const reach = Math.max(60, res * 10, markRes * 1.5);
  let cursor = '';
  let dead = false;
  async function page() {
    more.disabled = true;
    let found;
    try {
      const window = { start: t - reach, end: t + reach };
      found = await data.events({ scope: ref, ...window, cursor, limit: 200 });
    } catch (error) {
      if (!dead) list.append(h('li', { class: 'muted' }, `Could not load: ${error.message}`));
      return;
    } finally {
      more.disabled = false;
    }
    if (dead) return;
    for (const ev of found.events) {
      const at = Date.parse(ev.ts) / 1000;
      const when = h('time', { datetime: ev.ts }, clockS(at, offset()));
      const row = h('li', {}, when, h('span', {}, sentence(ev)));
      if (ev.id === hot) row.className = 'hot';
      list.append(row);
    }
    cursor = found.cursor;
    more.hidden = !found.more || !cursor;
    if (!list.childNodes.length) {
      list.append(h('li', { class: 'muted' }, 'No events around this time.'));
    }
  }
  more.addEventListener('click', () => void page());
  void page();
  return { nodes: [list, more], stop: () => (dead = true) };
}

/** What the chosen segment says: its word, when it began and ended, how long it lasted. */
function lasted(seg) {
  if (!seg) return null;
  const [t, d, c] = seg;
  const word = WORD_OF[c];
  const span = `${stamp(t, offset())} → ${stamp(t + d, offset()).slice(6)} (${fmtDur(d)})`;
  return h('p', { class: 'tl-word' }, dot(word), `${wordOf(word).label} · ${span}`);
}

/**
 * @param {HTMLElement} el the aside, empty and hidden
 * @param {{sdk: any, data: any, onOpen: (sel: any) => void, onAgent: (ref: string) => void,
 *   onFilter: (sid: string) => void, onClose: () => void}} parts
 */
export function createSide(el, { sdk, data, onOpen, onAgent, onFilter, onClose }) {
  let list = null;
  let sheet = null;
  let shown = 0;

  function drop() {
    shown += 1;
    list?.stop();
    list = null;
    const open = sheet;
    sheet = null;
    open?.close();
    el.hidden = true;
    el.replaceChildren();
  }

  /** @param {{lane: any, t: number, id?: string, res: number, markRes?: number}} sel */
  function show(sel) {
    drop();
    const { lane, t } = sel;
    const info = agentInfo(sdk, lane.ref, lane.group);
    const title = [info.name, info.kind, info.model].filter(Boolean).join(' · ');
    const project = info.place === info.group ? '' : info.place;
    const where = [info.host, info.group, project, stamp(t, offset())].filter(Boolean);
    const code = segAt(lane.seg, t);
    const seg = lane.seg.find((s) => s[2] === code && t >= s[0] && t < s[0] + s[1]);
    list = around({ data, ref: lane.ref, t, res: sel.res, markRes: sel.markRes, hot: sel.id });
    const button = (label, run, cls = 'btn') =>
      h('button', { type: 'button', class: cls, onclick: run }, label);
    // a removed agent has no conversation to show: say so instead of offering one
    const removed = lane.gone && !info.card;
    const actions = h(
      'div',
      { class: 'tl-pact' },
      !removed && button('Open conversation here', () => onOpen(sel), 'btn primary tl-open-at'),
      !removed && button('Open agent', () => onAgent(lane.ref)),
      button('Filter to this agent', () => onFilter(info.sid)),
    );
    const body = h(
      'div',
      { class: 'tl-pbody' },
      h('p', { class: 'tl-psub muted' }, where.join(' · ')),
      lasted(seg),
      removed && h('p', { class: 'tl-removed muted' }, 'This agent was removed.'),
      actions,
      ...list.nodes,
    );
    if (sdk.state.get().ui.phone) {
      const mine = shown;
      sheet = sdk.ui.sheet(title, body, {
        className: 'tl-sheet',
        onClose: () => {
          if (mine === shown) onClose();
        },
      });
      return;
    }
    const close = h(
      'button',
      { type: 'button', class: 'btn icon-btn', 'aria-label': 'Close', onclick: onClose },
      sdk.ui.icon('close'),
    );
    el.append(h('div', { class: 'tl-phead' }, h('h3', {}, title), close), body);
    el.hidden = false;
  }

  return { show, hide: drop, destroy: drop };
}
