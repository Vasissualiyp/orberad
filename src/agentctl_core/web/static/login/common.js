// What the sign-in pages share: how typed codes and names look, where to go afterwards, and the
// requests made before there is a session.

/** "abcd-efgh" as typed, shown as "ABCD-EFGH". */
export function formatCode(value) {
  const plain = value
    .replace(/[^a-z0-9]/gi, '')
    .toUpperCase()
    .slice(0, 8);
  return plain.length > 4 ? `${plain.slice(0, 4)}-${plain.slice(4)}` : plain;
}

export function deviceName(userAgent) {
  const browser = /Edg\//.test(userAgent)
    ? 'Edge'
    : /Firefox\//.test(userAgent)
      ? 'Firefox'
      : /Chrome\/|CriOS\//.test(userAgent)
        ? 'Chrome'
        : /Safari\//.test(userAgent)
          ? 'Safari'
          : 'Browser';
  const system = /iPhone/.test(userAgent)
    ? 'iPhone'
    : /iPad/.test(userAgent)
      ? 'iPad'
      : /Android/.test(userAgent)
        ? 'Android'
        : /Windows/.test(userAgent)
          ? 'Windows'
          : /Mac OS X/.test(userAgent)
            ? 'macOS'
            : /Linux/.test(userAgent)
              ? 'Linux'
              : '';
  return system ? `${browser} on ${system}` : browser;
}

/** The code of a "#pair=" (or "#setup=") fragment, or "". */
export function fragmentCode(hash, name = 'pair') {
  const found = new RegExp(`^#${name}=([^&]+)`).exec(hash);
  return found ? formatCode(found[1]) : '';
}

const HOME = '/app/agents';

/**
 * Where to go after signing in: only a page of this app. Anything a browser would read as another
 * site, or rewrite into another path, gives the start page.
 */
export function safeNext(value) {
  if (typeof value !== 'string' || value.length > 300 || !value.startsWith('/app/')) return HOME;
  if (value.includes('//') || value.includes('\\')) return HOME;
  const url = new URL(value, 'https://example.com');
  const same = url.pathname + url.search + url.hash === value;
  return same && url.origin === 'https://example.com' ? value : HOME;
}

/** "4:07" */
/** Seconds left until `until` (ISO) at `now` (ms, the server's), never more than `total`. */
export function remaining(until, now, total) {
  return Math.min(Number(total) || Infinity, (Date.parse(until) - now) / 1000);
}

export function clock(seconds) {
  const left = Math.max(0, Math.ceil(seconds));
  return `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`;
}

/** "abcdefgh" as "abcd efgh", to be typed by hand. */
export function grouped(value) {
  return value.replace(/(.{4})(?=.)/g, '$1 ');
}

export class Failure extends Error {
  /** @param {number} status 0 when the server was not reached */
  constructor(status, code = '', message = '', wait = 0) {
    super(message);
    this.status = status;
    this.code = code;
    this.wait = wait;
  }
}

/**
 * What to tell the person. `refused` is the one text for every refusal of an attempt, whatever
 * the cause was.
 * @param {any} failure a Failure or the API's error
 */
export function explain(failure, refused) {
  if (failure.status === 429) {
    const wait = failure.wait || Number(/in (\d+) s/.exec(failure.message)?.[1]) || 60;
    return `Too many tries. Wait ${wait} s and try again.`;
  }
  if (failure.status === 0) return 'The server could not be reached. Check that it is running.';
  if (failure.status === 403) return refused;
  if (failure.status === 400 || failure.status === 409) return failure.message;
  return `The server could not do this (${failure.status ?? failure.message}).`;
}

/** A JSON POST of the page that has no session yet: the server checks where it comes from. */
export async function post(path, body = {}) {
  let response;
  try {
    response = await fetch(path, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Failure(0);
  }
  const data = await response.json().catch(() => null);
  if (response.ok) return data;
  const wait = Number(response.headers.get('retry-after')) || 0;
  throw new Failure(response.status, data?.code, data?.error, wait);
}
