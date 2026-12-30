// Saving one workspace: the changes made here wait, go out together a moment later, and are laid
// over the server's version when another device was faster. No DOM, so that node tests it.

import { applyOp } from './plan.js';
import { fromWire, toWire } from './tree.js';

const RETRY_MS = 30000;
// what only says where this device looks is never saved
const LOCAL = new Set(['focus', 'target']);

/**
 * The server's workspace laid into the local one: focus and target stay where they can.
 * @returns {any} a Ws
 */
/** Whether `ws` holds what a kept set of changes had made. */
const holds = (ws, made) =>
  ws.name === made.name && JSON.stringify(toWire(ws.root)) === JSON.stringify(made.root);

export function taken(server, ws) {
  const next = { ...ws, name: server.name, rev: server.rev, root: fromWire(server.root) };
  return applyOp(next, { op: 'load', root: next.root }) ?? next;
}

/**
 * @param {{post: (ws: any, opts: {keepalive?: boolean}) => Promise<any>,
 *   schedule: (fn: () => void, ms: number) => any, cancel: (timer: any) => void,
 *   onSaved?: (ws: any) => void, onRebased?: (ws: any) => void, onTaken?: (ws: any) => void,
 *   onGone?: () => void, onError?: (error: any) => void, canSave?: () => boolean,
 *   paused?: () => boolean, delayMs?: number, maxConflicts?: number}} opts `post` sends the whole
 *   workspace with its rev
 */
export function createSync(opts) {
  const { post, schedule, cancel, delayMs = 1000, maxConflicts = 3 } = opts;
  const canSave = opts.canSave ?? (() => true);
  const paused = opts.paused ?? (() => false);
  let current = null;
  let pending = []; // {op, before}: what is not saved yet, and how to take it back
  let timer = null;
  let saving = null;
  let conflicts = 0;
  let dirty = false;

  function disarm() {
    if (timer !== null) cancel(timer);
    timer = null;
  }

  function arm(ms) {
    disarm();
    timer = schedule(() => {
      timer = null;
      void flush();
    }, ms);
  }

  /** The first `count` changes are taken back; those made since are laid over what was before. */
  function takeBack(count) {
    const gone = pending.splice(0, count);
    if (!gone.length) return;
    let next = { ...gone[0].before, rev: current.rev };
    pending = pending.flatMap(({ op }) => {
      const made = applyOp(next, op);
      if (!made) return [];
      const kept = { op, before: next };
      next = made;
      return [kept];
    });
    // where this device looks is not a change: it stays where it can
    current = applyOp(next, { op: 'focus', id: current.focus }) ?? next;
  }

  function conflict(server) {
    if (!server) {
      pending = [];
      return opts.onGone?.();
    }
    conflicts += 1;
    if (conflicts >= maxConflicts) {
      conflicts = 0;
      pending = [];
      current = taken(server, current);
      return opts.onTaken?.(current);
    }
    let next = taken(server, current);
    pending = pending.filter(({ op }) => {
      const made = applyOp(next, op);
      if (made) next = made;
      return made !== null;
    });
    current = next;
    opts.onRebased?.(current);
    if (pending.length) arm(0);
  }

  function failed(error, sent) {
    const { status } = error;
    if (status === 409 && error.extra?.current !== undefined) return conflict(error.extra.current);
    // refused for what it holds: repeating it would be refused again
    if (status === 400 || status === 413 || status === 403) {
      if (status === 403) pending = [];
      else takeBack(sent);
      opts.onError?.(error);
      if (pending.length) arm(delayMs);
      return undefined;
    }
    opts.onError?.(error);
    return arm(RETRY_MS);
  }

  /** @returns {Promise<void>} one save at a time; what is made meanwhile follows it */
  function flush({ keepalive = false } = {}) {
    if (saving) return saving.then(() => (pending.length ? flush({ keepalive }) : undefined));
    disarm();
    // with the server away, changes wait; a page that is being left tries all the same
    if (!pending.length || !canSave() || (paused() && !keepalive)) return Promise.resolve();
    const sent = pending.length;
    // the post goes out before this returns, as leaving a page needs it to
    saving = post(current, { keepalive })
      .then((saved) => {
        current = { ...current, rev: saved.rev };
        pending.splice(0, sent);
        conflicts = 0;
        saving = null;
        if (pending.length) arm(delayMs);
        else opts.onSaved?.(current);
      })
      .catch((error) => {
        saving = null;
        failed(error, sent);
      });
    return saving;
  }

  return {
    /** @returns {any} the workspace with every change made here */
    ws: () => current,
    reset(ws) {
      disarm();
      current = ws;
      pending = [];
      conflicts = 0;
      dirty = false;
    },
    /** Another device's version, when nothing here waits to be saved. */
    take(server) {
      current = taken(server, current);
      dirty = false;
      return current;
    },
    /** @returns {any} the changed workspace, null when the operation does not apply */
    op(ws, op) {
      const next = applyOp(ws, op);
      if (!next) return null;
      current = next;
      if (!LOCAL.has(op.op) && canSave()) {
        pending.push({ op, before: ws });
        arm(delayMs);
      }
      return next;
    },
    flush,
    pending: () => pending.length,
    busy: () => saving !== null || pending.length > 0,
    dirty: () => dirty,
    setDirty() {
      dirty = true;
    },
    /** What is not known to be saved, for the browser to keep while the page goes. */
    unsent() {
      if (!pending.length) return null;
      const made = { name: current.name, root: toWire(current.root) };
      return { id: current.id, ops: pending.map(({ op }) => op), made };
    },
    /**
     * Changes kept by a page that went before they were known to be saved, laid over the server's
     * version like a conflict, unless that version holds them already.
     * @returns {{laid: number, dropped: number}}
     */
    replay(kept) {
      const told = { laid: 0, dropped: 0 };
      if (kept?.id !== current.id || holds(current, kept.made) || !canSave()) return told;
      for (const op of kept.ops) {
        const next = applyOp(current, op);
        if (!next) told.dropped += 1;
        else {
          pending.push({ op, before: current });
          current = next;
          told.laid += 1;
        }
      }
      if (told.laid) arm(0);
      return told;
    },
  };
}
