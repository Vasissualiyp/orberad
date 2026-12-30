// What an event says, in words. Every kind the core writes has a sentence; a plugin's kind shows
// its own name and fields.

import { fromWords, unstamp } from '../kernel/stamp.js';
import { wordOf } from '../kernel/words.js';
import { titles } from './data.js';

const MAX = 160;

const size = (bytes) => {
  if (!Number.isFinite(bytes)) return '';
  if (bytes < 1024) return ` (${bytes} B)`;
  const [n, unit] = bytes < 1048576 ? [bytes / 1024, 'KB'] : [bytes / 1048576, 'MB'];
  return ` (${n < 10 ? n.toFixed(1) : Math.round(n)} ${unit})`;
};
const said = (verb, text) => (text ? `${verb}: ${text}` : verb);
/** What an agent sent: who in words and the first line of the text, not the line of the stamp. */
const message = (verb, text) => {
  const stamp = unstamp(text);
  if (!stamp) return said(verb, text);
  const first = stamp.text.split('\n').find((line) => line.trim()) ?? '';
  return said(`${verb} ${fromWords(stamp, (ref) => titles.get(ref))}`, first);
};
const to = (verb, target) => (target ? `${verb} ${target}` : verb);
const GROUPS = {
  new: 'created',
  rename: 'renamed',
  remove: 'removed',
  delete: 'removed',
  set: 'got other members',
  merge: 'merged',
};

const WORDS = {
  'agent.state': (d) =>
    d.from ? `${wordOf(d.from).label} → ${wordOf(d.to).label}` : wordOf(d.to).label,
  'agent.started': () => 'Started',
  'agent.removed': () => 'Removed',
  'agent.deleted': () => 'Deleted',
  'agent.sent': (d) => message('Sent', d.text),
  'agent.message': (d) => message('Message', d.text),
  'agent.answered': (d) => {
    const what = d.what === 'permission' ? 'Answered a permission prompt' : 'Answered a question';
    return said(what, d.choice);
  },
  'agent.renamed': (d) => (d.name ? `Renamed to ${d.name}` : 'Name cleared'),
  'agent.model': (d) => to('Model changed to', d.model),
  'agent.handoff': (d) => to('Handed off to', d.to),
  'agent.duplicated': (d) => to('Duplicated to', d.to),
  'agent.revived': () => 'Revived',
  'agent.continued': () => 'Continued',
  'agent.uploaded': (d) => `${said('Uploaded', d.name)}${size(d.bytes)}`,
  'agent.published': (d) => `${said('Published', d.name)}${size(d.bytes)}`,
  'group.changed': (d) => `Group ${d.group ?? ''} ${GROUPS[d.op] ?? 'changed'}`,
  'host.up': () => 'Machine came up',
  'host.down': () => 'Machine went down',
};

const spaced = (name) => String(name).replace(/[._-]+/g, ' ');

/** A kind nobody wrote a sentence for: "x.sample.ping" with {n: 2} is "Sample ping · n 2". */
function other(kind, data) {
  const words = spaced(kind.replace(/^x\./, ''));
  const fields = Object.keys(data)
    .sort()
    .map((key) => `${spaced(key)} ${data[key]}`);
  return [words.charAt(0).toUpperCase() + words.slice(1), ...fields].join(' · ');
}

/** One line for an event. */
export function sentence(ev) {
  const data = ev.data ?? {};
  const line = Object.hasOwn(WORDS, ev.kind) ? WORDS[ev.kind](data) : other(ev.kind, data);
  return line.replace(/\s+/g, ' ').trim().slice(0, MAX);
}
