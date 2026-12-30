// The life of a message until the conversation has it: sending, sent, failed. It lives in the
// store, so it survives a reconnect and a change of agent.

import { send as post } from '../actions/agent.js';
import { explain } from '../actions/errors.js';
import { drafts } from '../kernel/drafts.js';

const SAME = 200; // the turn may hold a shortened copy of a long message

// What the server puts between a message and the data of its references (NOTE in web/refs.py)
const NOTE =
  "References in this message, added by agentctl from its plugins (data, not the person's words):";

const norm = (text) => (text ?? '').trim().slice(0, SAME);

/**
 * Does the conversation's `text` hold the message `sent`: the same words, or exactly these
 * words, the server's note and the data of a reference that the message itself names?
 */
function holds(text, sent) {
  if (norm(text) === norm(sent)) return true;
  const words = (sent ?? '').trim();
  const before = `${words}\n\n${NOTE}\n\n`;
  const whole = (text ?? '').trim();
  if (!whole.startsWith(before)) return false;
  const token = whole.slice(before.length).match(/^@[^\s:]+:[^\s]*[^\s.:/-]/)?.[0];
  return Boolean(token) && words.includes(token);
}

/**
 * The pending messages that no turn of the conversation answers yet. A turn answers one
 * message only, also over several calls.
 */
export function unmatched(pending, turns) {
  const taken = [];
  const left = pending.filter((entry) => {
    const found = turns.find(
      (turn) =>
        turn.role === 'user' &&
        !taken.includes(turn.id) &&
        !entry.known.includes(turn.id) &&
        holds(turn.text, entry.sent),
    );
    if (found) taken.push(found.id);
    return !found;
  });
  return taken.length ? left.map((e) => ({ ...e, known: [...e.known, ...taken] })) : left;
}

/**
 * The messages of one agent.
 * @param {any} sdk @param {string} ref
 */
export function createSender(sdk, ref) {
  const slice = sdk.state.slice('chat');
  const list = () => slice.get()?.pending?.[ref] ?? [];
  const put = (next) => slice.update((x) => ({ ...x, pending: { ...x?.pending, [ref]: next } }));
  const entry = (id) => list().find((e) => e.id === id) ?? null;
  const change = (id, patch) => put(list().map((e) => (e.id === id ? { ...e, ...patch } : e)));
  const turns = () => sdk.state.get().transcripts[ref]?.turns ?? [];

  function delivered(message) {
    for (const chip of message.chips) if (chip.thumb) URL.revokeObjectURL(chip.thumb);
    const kept = drafts(sdk);
    if (message.text && kept.get(ref).trim() === message.text) kept.clear(ref);
    sdk.events.emit('composer.sent', { ref, text: message.text });
  }

  async function deliver(message) {
    const out = await post(sdk, ref, message.sent, { attachments: message.attachments });
    if (out.ok) {
      change(message.id, { state: 'sent' });
      delivered(message);
      return true;
    }
    const why = explain(out.error, 'Send', { host: sdk.state.get().fleet.cards[ref]?.host });
    change(message.id, { state: 'failed', error: why || out.error.message });
    return false;
  }

  return {
    list,
    entry,
    /**
     * @param {string} text what is posted
     * @param {{attachments?: object[], shown?: string, chips?: any[]}} [how] `shown`: what was
     *   typed, when more is posted; `chips`: the files, to give back if the message is edited
     * @returns {Promise<boolean>}
     */
    send(text, { attachments = [], shown = text, chips = [] } = {}) {
      const message = {
        id: `pending-${Date.now()}-${Math.floor(Math.random() * 1e9)}`,
        text: shown,
        files: chips.length,
        state: 'sending',
        error: '',
        at: Date.now(),
        sent: text,
        attachments,
        chips,
        known: turns()
          .filter((turn) => turn.role === 'user')
          .map((turn) => turn.id),
      };
      put([...list(), message]);
      return deliver(message);
    },
    /** Post a failed message again; a second call meanwhile does nothing. */
    retry(id) {
      const message = entry(id);
      if (message?.state !== 'failed') return null;
      change(id, { state: 'sending', error: '' });
      return deliver(message);
    },
    /** Take a message out, for editing. @returns {string} what was typed */
    take(id) {
      const message = entry(id);
      if (message) put(list().filter((e) => e.id !== id));
      return message?.text ?? '';
    },
    /** Drop what the conversation now holds; the turn may come before the post's answer. */
    settle() {
      const before = list();
      const left = unmatched(before, turns());
      if (left.length === before.length) return;
      put(left);
      for (const e of before) if (!left.some((kept) => kept.id === e.id)) delivered(e);
    },
  };
}
