// What the New agent form decides without a page: paths as a shell completes them, which
// directories to offer first, and what to send.

const HALF_LIFE_DAYS = 7;
const DAY_MS = 86400000;
const KEPT = 100;
const MAX_ROWS = 12;
export const PROMPT_MAX = 100000; // bytes, the server's limit

export const isPath = (text) => text.startsWith('~') || text.includes('/');

/** The directory to list and what of an entry is typed: "~/src/de" -> "~/src/" + "de". */
export function splitPath(text) {
  if (text === '~') return { dir: '~/', prefix: '' };
  const at = text.lastIndexOf('/');
  return { dir: text.slice(0, at + 1), prefix: text.slice(at + 1) };
}

const commonPrefix = (values) =>
  values.reduce((common, value) => {
    let n = 0;
    while (n < common.length && common[n] === value[n]) n += 1;
    return common.slice(0, n);
  });

/**
 * Tab: one match is taken with its slash, several give what they share and stay listed.
 * @param {string} text @param {string[]} matches full paths without a trailing slash
 * @returns {{text: string, list: boolean}}
 */
export function tabComplete(text, matches) {
  if (!matches.length) return { text, list: false };
  if (matches.length === 1) return { text: `${matches[0]}/`, list: false };
  const common = commonPrefix(matches);
  return { text: common.length > text.length ? common : text, list: true };
}

/** Alt+Backspace: the last segment goes, the slash before it stays. */
export function deleteSegment(text) {
  const cut = text.replace(/\/+$/, '');
  const at = cut.lastIndexOf('/');
  return at < 0 ? '' : cut.slice(0, at + 1);
}

/** The name of the directory that would be made, or ''. `listing` belongs to the text. */
export function isNewFolder(text, listing) {
  if (!listing || listing.exists === null || listing.exists === undefined) return '';
  const { prefix } = splitPath(text);
  if (prefix) return listing.entries.includes(prefix) ? '' : prefix;
  return listing.exists ? '' : (text.replace(/\/+$/, '').split('/').pop() ?? '');
}

/** One more start; the newest hundred are kept. */
export function record(entries, { host, kind, cwd }, now) {
  const same = (e) => e.host === host && e.kind === kind && e.cwd === cwd;
  const found = entries.find(same);
  const made = { host, kind, cwd, at: now, n: (found?.n ?? 0) + 1 };
  return [made, ...entries.filter((e) => !same(e))].sort((a, b) => b.at - a.at).slice(0, KEPT);
}

export const score = (entry, now) =>
  entry.n * 0.5 ** (Math.max(0, now - entry.at) / DAY_MS / HALF_LIFE_DAYS);

/** The kept starts with those the server knows of, each of which counts once. */
export function withRecent(entries, recent = []) {
  const known = recent.map((r) => ({
    host: r.host,
    cwd: r.path,
    at: Date.parse(r.ts) || 0,
    n: 1,
  }));
  return [...entries, ...known];
}

const sumBy = (entries, key, now) => {
  const sums = new Map();
  for (const e of entries) sums.set(e[key], (sums.get(e[key]) ?? 0) + score(e, now));
  return sums;
};

/** The directories used on a host, best first. @returns {string[]} */
export function frequentDirs(entries, host, now) {
  const sums = sumBy(
    entries.filter((e) => e.host === host),
    'cwd',
    now,
  );
  return [...sums].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([cwd]) => cwd);
}

export function rankHosts(hosts, entries, now) {
  const sums = sumBy(entries, 'host', now);
  return [...hosts].sort(
    (a, b) => (sums.get(b.name) ?? 0) - (sums.get(a.name) ?? 0) || a.name.localeCompare(b.name),
  );
}

/** How well a word fits a path: 4 its start, 3 the last name, 2 any name, 1 anywhere. */
export function wordScore(path, word) {
  const [all, typed] = [path.toLowerCase(), word.toLowerCase()];
  const parts = all.split('/').filter(Boolean);
  if (all.startsWith(typed)) return 4;
  if (parts.at(-1)?.startsWith(typed)) return 3;
  if (parts.some((part) => part.startsWith(typed))) return 2;
  return all.includes(typed) ? 1 : 0;
}

/**
 * The rows of the path field.
 * @param {string} text
 * @param {{frequent: string[], projects: {name: string, path: string}[],
 *   listing?: {entries: string[]}|null}} data  `listing` is of splitPath(text).dir
 * @returns {{value: string, note: string}[]}
 */
export function suggest(text, { frequent, projects, listing }) {
  const rows = new Map();
  const add = (value, note) => rows.has(value) || rows.set(value, note);
  if (!text) {
    for (const cwd of frequent) add(cwd, 'recent');
    for (const p of projects) add(p.path, 'project');
  } else if (isPath(text)) {
    const { dir, prefix } = splitPath(text);
    for (const cwd of frequent) if (cwd.startsWith(text) && cwd !== text) add(cwd, 'recent');
    for (const name of listing?.entries ?? []) {
      if (name.startsWith(prefix)) add(`${dir}${name}`, '');
    }
  } else {
    const found = [
      ...frequent.map((path) => ({ path, note: 'recent' })),
      ...projects.map((p) => ({ path: p.path, note: 'project' })),
    ].map((row) => ({ ...row, fit: wordScore(row.path, text) }));
    // a stable sort keeps the frequent ones first among equals
    for (const row of found.filter((r) => r.fit).sort((a, b) => b.fit - a.fit)) {
      add(row.path, row.note);
    }
  }
  return [...rows].slice(0, MAX_ROWS).map(([value, note]) => ({ value, note }));
}

export const byteLength = (text) => new TextEncoder().encode(text).length;

/**
 * The body of POST /api/new: only what was filled in. A resumed session has its own directory
 * and takes neither a prompt nor a worktree.
 * @param {{[name: string]: any}} form
 */
export function startBody(form) {
  const skipped = form.resume ? ['prompt', 'worktree'] : [];
  const names = [
    ...['kind', 'cwd', 'host', 'prompt', 'model', 'name', 'tmux_session'],
    ...['resume', 'worktree', 'join_project', 'group'],
  ];
  const found = names
    .filter((name) => !skipped.includes(name))
    .map((name) => [name, name === 'prompt' ? form[name] : form[name]?.trim()])
    .filter(([, value]) => value?.trim());
  return Object.fromEntries(found);
}

/** What the query string of the page asks to have filled in. */
export function prefill(search) {
  const params = new URLSearchParams(search);
  const names = ['host', 'kind', 'cwd', 'group', 'project', 'resume', 'prompt', 'name', 'model'];
  return Object.fromEntries(names.filter((n) => params.get(n)).map((n) => [n, params.get(n)]));
}

/** Why a host cannot be chosen, or ''. `row` is the fleet's HostRow of it. */
export function hostRefusal(row) {
  if (row?.stale) return 'not answering';
  return row && row.interactive === false ? 'no agents can be started there' : '';
}

/**
 * The machine and harness the form settles on: what was just picked, else what the address asked
 * for, else the likeliest. A machine that cannot start an agent is never one of them.
 */
export function pickChoice(answer, asked, wanted, ranked, rows) {
  const usable = (name) =>
    answer.hosts.some((one) => one.name === name) && !hostRefusal(rows.get(name));
  const known = (id) => answer.kinds.some((one) => one.id === id);
  return {
    host:
      [asked.host, wanted.host, ranked[0]?.name, answer.defaults.host].find(usable) ??
      ranked.find((one) => usable(one.name))?.name ??
      '',
    kind: [asked.kind, wanted.kind, answer.defaults.kind].find(known) ?? answer.kinds[0]?.id,
  };
}
