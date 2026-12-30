// The board of machines: what each one's state is and how they are ordered.

export function hostState(host) {
  if (host.mode === 'off')
    return { key: 'off', label: 'Off in the config', word: 'idle', shape: 'ring' };
  if (host.tmux === false)
    return { key: 'unpolled', label: 'Not polled', word: 'idle', shape: 'ring' };
  if (!host.stale) return { key: 'up', label: 'Up', word: 'done', shape: 'dot' };
  if (host.error) return { key: 'down', label: 'Down', word: 'error', shape: 'cross' };
  return { key: 'waiting', label: 'No answer yet', word: 'idle', shape: 'hollow' };
}

const inOrder = (a, b) =>
  (a.number ? 0 : 1) - (b.number ? 0 : 1) ||
  String(a.number ?? '').localeCompare(String(b.number ?? ''), 'en', { numeric: true }) ||
  a.name.localeCompare(b.name);

/** Machines by their board group, those without one last. @returns {[string, any[]][]} */
export function groupHosts(hosts) {
  const groups = new Map();
  for (const host of [...hosts].sort(inOrder)) {
    const name = host.group || '';
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(host);
  }
  return [...groups].sort(([a], [b]) => (a ? 0 : 1) - (b ? 0 : 1) || a.localeCompare(b));
}

/** "seen 3m ago" from the age of the newest data, '' when unknown. */
export function seenText(seconds) {
  if (seconds === null || seconds === undefined) return '';
  if (seconds < 60) return 'seen just now';
  const [size, unit] = /** @type {[number, string][]} */ ([
    [86400, 'd'],
    [3600, 'h'],
    [60, 'm'],
  ]).find(([size]) => seconds >= size);
  return `seen ${Math.floor(seconds / size)}${unit} ago`;
}

/** The filter that shows one machine's agents. */
export const hostFilter = (name) => `host:"${name}"`;
