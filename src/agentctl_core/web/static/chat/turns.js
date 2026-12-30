// The conversation: one element per turn id, changed in place while an answer streams. The
// reader is either at the bottom and follows, or stays exactly where they are.

import { h, set, text } from '../kernel/dom.js';
import { setHtml } from '../kernel/html.js';
import { fromWords, hopWords, unstamp } from '../kernel/stamp.js';
import { absolute } from '../kernel/time.js';
import { toolRow } from './tools.js';

export { inputText, toolLine } from './tools.js';

const NEAR = 80; // px from the bottom that still count as at the bottom
const HIT_MS = 2000; // how long a turn that was opened at stays marked
const OLDER_AT = 400; // px from the top at which earlier turns are asked for

const MARKERS = {
  permission_pending: 'Waiting for permission',
  waiting_input: 'Waiting for your answer',
  limit: 'Usage limit reached',
  api_error: 'API error',
  background_started: 'Background work started',
  background_done: 'Background work finished',
  compact: 'Conversation compacted',
  queued: 'Queued',
  interrupted: 'Interrupted',
  screen: 'From the screen',
};

const PROMPTS = new Set(['permission_pending', 'waiting_input']);

/** "Usage limit reached" and "Interrupted by the user" already say what the label says. */
function noteWords(label, detail) {
  if (detail.toLowerCase().startsWith(label.toLowerCase())) return detail || label;
  return [label, detail].filter(Boolean).join(': ');
}

function markerNote(turn) {
  const label = MARKERS[turn.marker] || (turn.role === 'assistant' ? '' : 'Note');
  const detail = turn.role === 'user' || turn.role === 'assistant' ? '' : turn.text || '';
  const screen = turn.marker === 'screen' && turn.html;
  const words = noteWords(label, screen ? '' : detail);
  return (
    words &&
    h(
      'div',
      { class: 'marker', 'data-marker': turn.marker || false },
      h('div', { class: 'marker-line' }, h('span', {}, words)),
      turn.options?.length
        ? h('div', { class: 'marker-options' }, turn.options.map((o) => o.label).join(' · '))
        : null,
    )
  );
}

function thinkingRow(thinking) {
  const first = thinking.trim().split('\n')[0];
  return h(
    'details',
    { class: 'thinking', 'data-tool': 'thinking' },
    h('summary', {}, h('span', {}, 'Thinking'), h('span', { class: 'thinking-peek' }, first)),
    h('p', {}, thinking),
  );
}

/** A message: one that another agent sent says so above it, in words. */
function sent(text, actions) {
  const stamp = unstamp(text);
  if (!stamp) return [h('div', { class: 'bubble' }, text)];
  const name = (ref) => actions.nameOf?.(ref) ?? '';
  const label = h('div', { class: 'stamp', title: hopWords(stamp) }, fromWords(stamp, name));
  return [label, h('div', { class: 'bubble' }, stamp.text)];
}

/** The content of one server turn. */
function content(turn, actions) {
  if (turn.role === 'user') return sent(turn.text || '', actions);
  const parts = [];
  if (turn.thinking) parts.push(thinkingRow(turn.thinking));
  if (turn.role === 'assistant' && (turn.html || turn.text)) {
    const prose = h('div', { class: 'prose' });
    if (turn.html) setHtml(prose, turn.html);
    else prose.append(h('p', { class: 'plain' }, turn.text));
    parts.push(prose);
    if (turn.text_truncated) parts.push(h('p', { class: 'muted' }, 'Shown in part'));
  }
  for (const tool of turn.tools || []) parts.push(toolRow(tool, actions));
  if (turn.marker || turn.role === 'system' || turn.role === 'event') {
    parts.push(markerNote(turn));
  }
  if (turn.marker === 'screen' && turn.html) {
    const captured = h('div', { class: 'prose captured' });
    setHtml(captured, turn.html);
    parts.push(captured);
  }
  return parts.filter(Boolean);
}

/**
 * A message on its way, until the conversation has it: what was typed, how many files go
 * with it, and while it failed why, Retry and Edit.
 * @param {import('../sdk/types.js').PendingMsg} entry
 * @param {{retry: (id: string) => void, edit: (id: string) => void}} actions
 */
function pendingContent({ id, text: typed, files, state, error }, actions) {
  const failed = state === 'failed';
  const label = failed ? 'Not sent' : state === 'sending' ? 'Sending…' : '';
  const button = (name, run) =>
    h('button', { type: 'button', class: 'btn quiet', onclick: () => run(id) }, name);
  const count = files > 0 && `${files} file${files === 1 ? '' : 's'}`;
  return [
    h('div', { class: 'bubble' }, typed || count),
    typed && count && h('div', { class: 'send-state' }, count),
    label &&
      h(
        'div',
        { class: 'send-state' },
        h('span', {}, label),
        failed && error && h('span', { class: 'muted' }, error),
        failed && button('Retry', actions.retry),
        failed && button('Edit', actions.edit),
      ),
  ].filter(Boolean);
}

/** The first turn that reaches into view, and how far from the top of the view it is. */
function anchorIn(log, list) {
  if (!log.getBoundingClientRect) return null;
  const top = log.getBoundingClientRect().top;
  for (const node of list.children) {
    const box = node.getBoundingClientRect();
    if (box.bottom > top + 1) return { node, at: box.top - top };
  }
  return null;
}

/**
 * @param {{older: () => void, retry: (id: string) => void, edit: (id: string) => void,
 *   loadFull: (ref: string, pre: HTMLElement, button: HTMLElement) => void,
 *   openSubagent?: (subagent: {ref: string, title?: string}) => void,
 *   grabFile?: (event: PointerEvent, path: string, el: Element) => void,
 *   nameOf?: (ref: string) => string}} actions
 */
export function createTurns(actions) {
  const older = h(
    'button',
    { type: 'button', class: 'btn older', hidden: true, onclick: () => actions.older() },
    'Load earlier',
  );
  const list = h('div', { class: 'turns' });
  const log = h(
    'div',
    {
      class: 'scroll log',
      role: 'log',
      'aria-live': 'polite',
      'aria-label': 'Conversation',
      tabindex: '0',
      'data-log': true,
    },
    older,
    list,
  );
  const fresh = h('button', { type: 'button', class: 'btn new-pill', hidden: true });
  const el = h('div', { class: 'log-wrap' }, log, fresh);
  const held = new Map(); // id -> {el, source, status, made}
  let stick = true;
  let unread = 0;
  let hit = null; // the timer of the marked turn

  const behavior = () =>
    globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth';
  const atBottom = () => log.scrollHeight - log.scrollTop - log.clientHeight < NEAR;
  function bottom() {
    log.scrollTop = log.scrollHeight;
    unread = 0;
    fresh.hidden = true;
  }
  log.addEventListener('scroll', () => {
    stick = atBottom();
    if (stick) {
      unread = 0;
      fresh.hidden = true;
    } else if (log.scrollTop < OLDER_AT && !older.hidden) actions.older();
  });
  fresh.addEventListener('click', () => {
    stick = true;
    bottom();
  });
  // banners, the composer, the keyboard and turns that get their real height must not push the
  // newest turn out of sight
  const observer = globalThis.ResizeObserver
    ? new ResizeObserver(() => stick && log.clientHeight && bottom())
    : null;
  observer?.observe(log);
  observer?.observe(list);

  function item(key, source, status, make) {
    let found = held.get(key);
    if (!found) {
      found = { el: h('article', { 'data-turn': key }), source: null, status: null, made: '' };
      held.set(key, found);
    }
    if (found.source === source && found.status === status) return found.el;
    found.source = source;
    // the same turn sent again keeps its elements, and with them a selection
    const made = JSON.stringify(source);
    if (found.made === made && found.status === status) return found.el;
    found.made = made;
    found.status = status;
    const opened = [...found.el.querySelectorAll('details[open]')].map((d) =>
      d.getAttribute('data-tool'),
    );
    found.el.replaceChildren(...make());
    for (const details of found.el.querySelectorAll('details')) {
      if (opened.includes(details.getAttribute('data-tool'))) details.open = true;
    }
    return found.el;
  }

  // A turn that the browser has never laid out has an estimated height, and positions measured
  // over estimates jump. So a new one is laid out for two frames: its real height is remembered.
  function measure(nodes) {
    const frame = globalThis.requestAnimationFrame;
    if (!frame || !nodes.length) return;
    for (const node of nodes) node.style.setProperty('content-visibility', 'visible');
    frame(() =>
      frame(() => {
        for (const node of nodes) node.style.removeProperty('content-visibility');
      }),
    );
  }

  function place(nodes) {
    const keep = new Set(nodes);
    for (const child of [...list.children]) if (!keep.has(child)) child.remove();
    nodes.forEach((node, index) => {
      if (list.children[index] !== node) list.insertBefore(node, list.children[index] ?? null);
    });
  }

  const nodeOf = (id) => held.get(id)?.el;
  // marks that others put on a turn (a find hit, the turn opened at) outlive a redraw
  const MARKS = ['turn-hit', 'find-hit'];
  const classes = (node, base) =>
    set(node, 'class', [base, ...MARKS.filter((m) => node.classList.contains(m))].join(' '));

  return {
    el,
    log,
    clear() {
      held.clear();
      list.replaceChildren();
      stick = true;
      unread = 0;
      fresh.hidden = true;
    },
    /**
     * @param {{turns: any[], pending: any[], working: boolean, hasOlder: boolean,
     *   empty: string, prompt?: boolean}} view `prompt`: the answer panel shows the open
     *   prompt, so its marker turn would only say it twice
     */
    update({ turns, pending, working, hasOlder, empty, prompt = false }) {
      const anchor = stick ? null : anchorIn(log, list);
      const last = list.children[list.childElementCount - 1];
      const nodes = [];
      const asked = prompt ? [...turns].reverse().find((t) => PROMPTS.has(t.marker))?.id : null;
      for (const turn of turns) {
        const node = item(turn.id, turn, '', () => content(turn, actions));
        classes(node, `turn ${turn.role}${turn.id === asked ? ' asked' : ''}`);
        set(node, 'title', absolute(turn.ts) || false);
        nodes.push(node);
      }
      const newest = turns.at(-1);
      const open = working && newest?.role === 'assistant';
      for (const turn of turns)
        held.get(turn.id).el.classList.toggle('streaming', open && turn === newest);
      for (const entry of pending) {
        const node = item(entry.id, entry, entry.state, () => pendingContent(entry, actions));
        classes(node, `turn user pending ${entry.state}`);
        nodes.push(node);
      }
      // counted before the list changes: what comes after the turn that was last
      const after = last ? nodes.length - 1 - nodes.indexOf(last) : 0;
      if (!nodes.length) nodes.push(h('p', { class: 'placeholder' }, empty));
      const added = nodes.filter((node) => node.parentNode !== list);
      measure(added);
      place(nodes);
      const ids = new Set([...turns, ...pending].map((one) => one.id));
      for (const key of held.keys()) if (!ids.has(key)) held.delete(key);
      older.hidden = !hasOlder;
      if (stick) return bottom();
      if (anchor?.node.isConnected) {
        const top = log.getBoundingClientRect().top;
        const moved = anchor.node.getBoundingClientRect().top - top - anchor.at;
        if (Math.abs(moved) >= 0.5) log.scrollTop += moved;
      }
      if (after > 0 && nodes.indexOf(last) >= 0) {
        unread += after;
        text(fresh, `${unread} new`);
        fresh.hidden = false;
      }
    },
    toEnd() {
      stick = true;
      bottom();
    },
    focus() {
      log.focus();
    },
    /** @param {'line-down'|'line-up'|'half-down'|'half-up'|'top'|'bottom'} how */
    scroll(how) {
      if (how === 'bottom') {
        stick = true;
        return bottom();
      }
      if (how === 'top') return log.scrollTo({ top: 0, behavior: behavior() });
      const step = how.startsWith('line') ? 40 : log.clientHeight / 2;
      log.scrollBy({ top: how.endsWith('up') ? -step : step, behavior: 'instant' });
    },
    /**
     * @param {string} id @param {boolean} [mark] centre the turn and mark it for a moment
     * @returns {boolean} whether the turn is here
     */
    scrollTo(id, mark = false) {
      const node = nodeOf(id);
      if (!node) return false;
      stick = false;
      node.scrollIntoView({ block: mark ? 'center' : 'start', behavior: 'instant' });
      if (!mark) return true;
      clearTimeout(hit);
      for (const old of list.querySelectorAll('.turn-hit')) old.classList.remove('turn-hit');
      node.classList.add('turn-hit');
      hit = setTimeout(() => node.classList.remove('turn-hit'), HIT_MS);
      return true;
    },
    /** The turn at the middle of the view. @returns {string} its id, or '' */
    middle() {
      const box = log.getBoundingClientRect();
      const middle = box.top + box.height / 2;
      const found = [...list.children].find((n) => n.getBoundingClientRect().bottom >= middle);
      return (found ?? list.children[list.childElementCount - 1])?.getAttribute('data-turn') ?? '';
    },
    /** Go to your own turn before or after the top of the view. @param {1|-1} dir */
    own(dir) {
      const top = log.getBoundingClientRect().top;
      const mine = /** @type {HTMLElement[]} */ ([...list.querySelectorAll('.turn.user')]);
      const found =
        dir > 0
          ? mine.find((n) => n.getBoundingClientRect().top > top + 4)
          : mine.reverse().find((n) => n.getBoundingClientRect().top < top - 4);
      if (!found) return;
      stick = false;
      found.scrollIntoView({ block: 'start', behavior: 'instant' });
    },
    /** Open or close the tool row nearest the middle of the view. */
    toggleTool() {
      const box = log.getBoundingClientRect();
      const middle = box.top + box.height / 2;
      const far = (n) => Math.abs(n.getBoundingClientRect().top - middle);
      const rows = /** @type {HTMLDetailsElement[]} */ ([...list.querySelectorAll('details.tool')]);
      const near = rows.sort((a, b) => far(a) - far(b))[0];
      if (near) near.open = !near.open;
    },
    destroy() {
      clearTimeout(hit);
      observer?.disconnect();
    },
  };
}
