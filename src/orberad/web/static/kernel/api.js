// Requests to the server: JSON both ways, the CSRF header, the marker of a human act, a time
// limit, and one error type.

import { events } from './events.js';
import { store } from './store.js';

const TIMEOUT_MS = 15000;
const WATCH_MAX = 10; // the server takes no more per stream
const PAUSE_S = [2, 5, 10, 30]; // before a failed watch is repeated, unless the server says

export class ApiError extends Error {
  /** @param {number} status 0 when the server was not reached */
  constructor(status, code, message, extra = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.extra = extra;
    this.retryAfter = 0; // seconds, when the server named them
  }
}

function withQuery(path, query) {
  const params = new URLSearchParams();
  for (const [name, value] of Object.entries(query || {})) {
    if (value !== undefined && value !== null && value !== '') params.set(name, String(value));
  }
  const text = params.toString();
  return text ? `${path}?${text}` : path;
}

export function createApi({
  fetch,
  state = store,
  bus = events,
  timeout = TIMEOUT_MS,
  timers = { set: (fn, ms) => setTimeout(fn, ms) },
  xhr = () => new XMLHttpRequest(),
}) {
  /** The error of an answer that is not a success. */
  function refusal(status, body, retryAfter) {
    const { error, code, ...extra } = body || {};
    if (status === 401) bus.emit('session.lost', {});
    const refused = new ApiError(
      status,
      code || 'internal',
      error || `the server answered ${status}`,
      extra,
    );
    refused.retryAfter = Number(retryAfter) || 0;
    return refused;
  }

  async function request(path, init) {
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), timeout);
    let response;
    let body = null;
    try {
      response = await fetch(path, {
        credentials: 'same-origin',
        ...init,
        signal: abort.signal,
      });
      if (response.status !== 204) body = await response.json().catch(() => null);
    } catch {
      const late = abort.signal.aborted;
      throw new ApiError(
        0,
        late ? 'timeout' : 'network',
        late ? 'the server did not answer in time' : 'the server could not be reached',
      );
    } finally {
      clearTimeout(timer);
    }
    if (response.ok) return body;
    throw refusal(response.status, body, response.headers?.get('retry-after'));
  }

  /** @param {string} path @param {object} [body]
   * @param {{via?: 'click'|'key', keepalive?: boolean}} [opts] `keepalive` lets it outlive the page */
  function post(path, body = {}, { via, keepalive } = {}) {
    const headers = { 'content-type': 'application/json' };
    const csrf = state.get().session.csrf;
    if (csrf) headers['x-orberad-csrf'] = csrf;
    if (via) headers['x-orberad-via'] = via;
    const payload = via ? { ...body, via } : body;
    const sent = { method: 'POST', headers, body: JSON.stringify(payload) };
    return request(path, keepalive ? { ...sent, keepalive } : sent);
  }

  /**
   * Bytes either way: `body` (Blob, ArrayBuffer, typed array or nothing) goes as it is and the
   * answer comes back as the Response. CSRF, `via` and errors as `post`; no time limit, `signal`
   * stops it. The caller's headers never replace the CSRF or `via` header.
   * @param {string} method @param {string} path @param {any} [body]
   * @param {{headers?: Record<string, string>, signal?: AbortSignal, via?: 'click'|'key'}} [opts]
   * @returns {Promise<Response>}
   */
  async function raw(method, path, body = undefined, { headers = {}, signal, via } = {}) {
    const sent = {};
    for (const [name, value] of Object.entries(headers)) {
      if (!/^x-orberad-(csrf|via)$/i.test(name)) sent[name] = value;
    }
    const csrf = state.get().session.csrf;
    if (csrf) sent['x-orberad-csrf'] = csrf;
    if (via) sent['x-orberad-via'] = via;
    let response;
    try {
      response = await fetch(path, {
        credentials: 'same-origin',
        method,
        headers: sent,
        body: body ?? undefined,
        signal,
      });
    } catch {
      if (signal?.aborted) throw new ApiError(0, 'aborted', 'the request was cancelled');
      throw new ApiError(0, 'network', 'the server could not be reached');
    }
    if (response.ok) return response;
    const answer = await response.json().catch(() => null);
    throw refusal(response.status, answer, response.headers?.get('retry-after'));
  }

  const holders = new Map();
  let syncing = null;
  let owed = false; // the server may not know what is watched now
  const pause = (seconds) => new Promise((resolve) => timers.set(resolve, seconds * 1000));

  async function tellWatch() {
    try {
      await pause(0); // changes of the same moment go together
      let failures = 0;
      while (owed) {
        const { tab, sse, watch } = state.get().conn;
        if (sse !== 'open') return; // the next stream asks for it
        owed = false;
        try {
          await post('/api/watch', { agents: watch, tab });
          failures = 0;
        } catch (error) {
          const { status, retryAfter } = error;
          console.warn('cannot watch', error.message);
          // the same request would be refused again
          if (status >= 400 && status < 500 && status !== 408 && status !== 429) continue;
          owed = true;
          const seconds = retryAfter || PAUSE_S[Math.min(failures, PAUSE_S.length - 1)];
          failures += 1;
          await pause(seconds);
        }
      }
    } finally {
      syncing = null;
    }
  }

  /**
   * Tell the server what is watched now. One request at a time: two could swap on their way.
   * One that failed is repeated after a pause, with what is watched then.
   */
  function syncWatch() {
    owed = true;
    syncing ??= tellWatch();
    return syncing;
  }

  /**
   * One file, as the raw body. XHR, because fetch reports no progress while it sends. There is
   * no time limit: a large file on a slow line takes as long as it takes.
   * @param {string} ref @param {Blob & {name?: string}} file
   * @param {{dir?: string, onProgress?: (fraction: number) => void, signal?: AbortSignal}} [opts]
   *   `dir` puts the file into the batch that an earlier answer named
   * @returns {Promise<any>} the Upload
   */
  function upload(ref, file, { dir, onProgress, signal } = {}) {
    return new Promise((resolve, reject) => {
      const request = xhr();
      const aborted = () => new ApiError(0, 'aborted', 'the upload was cancelled');
      if (signal?.aborted) return reject(aborted());
      request.open('POST', withQuery(agentPath(ref, '/upload'), { name: file.name, dir }));
      request.setRequestHeader('content-type', 'application/octet-stream');
      const csrf = state.get().session.csrf;
      if (csrf) request.setRequestHeader('x-orberad-csrf', csrf);
      request.upload.onprogress = (event) => {
        if (event.lengthComputable && event.total) onProgress?.(event.loaded / event.total);
      };
      request.onload = () => {
        let body = null;
        try {
          body = JSON.parse(request.responseText);
        } catch {
          // an answer without JSON is judged by its status
        }
        if (request.status >= 200 && request.status < 300) resolve(body);
        else reject(refusal(request.status, body, request.getResponseHeader('retry-after')));
      };
      request.onerror = () => reject(new ApiError(0, 'network', 'the server could not be reached'));
      request.onabort = () => reject(aborted());
      signal?.addEventListener('abort', () => request.abort(), { once: true });
      request.send(file);
    });
  }

  return {
    get: (path, query) => request(withQuery(path, query), { method: 'GET' }),
    post,
    raw,
    upload,
    /**
     * The agents whose turns `holder` wants; the event stream carries those of every holder.
     * @param {string[]} refs none to let go @param {string} [holder] one name per view
     */
    watch(refs, holder = 'page') {
      holders.delete(holder);
      if (refs.length) holders.set(holder, [...refs]);
      const wanted = [...new Set([...holders.values()].flat())];
      state.slice('conn').update({ watch: wanted.slice(-WATCH_MAX) });
      return syncWatch();
    },
    syncWatch,
    /** Whether the server still has to be told what is watched. */
    owesWatch: () => owed,
  };
}

export const api = createApi({ fetch: (path, init) => globalThis.fetch(path, init) });

/** The address of one agent; a reference is "host/key" and keeps its slash. */
export function agentPath(ref, rest = '') {
  const encoded = ref.split('/').map(encodeURIComponent).join('/');
  return `/api/agents/${encoded}${rest}`;
}
