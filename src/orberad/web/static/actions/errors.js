// What a failed request means to a person, and whether an event comes from one.

/**
 * One sentence about a failed action; '' when nothing is to be said (the signed-out screen says
 * it).
 * @param {any} error an ApiError, or any Error @param {string} what "Pin", "Kill"
 * @param {{host?: string}} [ctx]
 * @returns {string}
 */
export function explain(error, what, { host } = {}) {
  const { status, code, message } = error ?? {};
  if (status === 0) return 'You are offline: nothing was sent.';
  if (status === 401) return '';
  if (code === 'viewer' || code === 'read_only') return 'This device can only look, not act.';
  // another machine says why it believes no person here: its words name the way out
  if (code === 'human_only')
    return error.extra?.relay ? message : 'That needs a click or a key from you.';
  if (code === 'stale') return 'The agent moved on: nothing was sent. Look again.';
  if (['dead', 'alive', 'busy', 'subagent', 'permission_pending'].includes(code)) return message;
  if (code === 'conflict') return 'Changed elsewhere: reloaded.';
  if (status === 429) return `Too many at once: wait ${error.retryAfter || 5} s.`;
  if (code === 'planned' || code === 'unsupported') return 'This server cannot do that yet.';
  if (code === 'host_down') return `${host || error.extra?.host || 'The host'} does not answer.`;
  return `${what} failed: ${message}`;
}

/**
 * The human marker of an event: only a trusted click or key press is a person's.
 * @param {any} event @returns {'click'|'key'|null}
 */
export function viaOf(event) {
  if (!event?.isTrusted) return null;
  if (event.type === 'click' || event.type === 'pointerup') return 'click';
  return event.type === 'keydown' ? 'key' : null;
}
