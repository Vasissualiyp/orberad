// Ages and times. The server's clock is the reference: a browser's clock may be wrong.

let skew = 0;

/** @param {number|string|undefined} serverTime seconds since 1970 or an ISO time */
export function setServerTime(serverTime, local = Date.now()) {
  const at = typeof serverTime === 'number' ? serverTime * 1000 : Date.parse(serverTime || '');
  if (Number.isFinite(at)) skew = at - local;
}

export function now() {
  return Date.now() + skew;
}

/** "now", "3m", "2h", "5d"; "" when the time is unknown. */
export function age(iso, at = now()) {
  const then = Date.parse(iso || '');
  if (!Number.isFinite(then)) return '';
  const seconds = Math.max(0, (at - then) / 1000);
  if (seconds < 60) return 'now';
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h`;
  return `${Math.floor(seconds / 86400)}d`;
}

export function absolute(iso) {
  const then = Date.parse(iso || '');
  if (!Number.isFinite(then)) return '';
  return new Date(then).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'medium' });
}
