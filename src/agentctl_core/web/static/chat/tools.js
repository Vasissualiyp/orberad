// The tool rows of a turn. A finished one steps back, a running one moves, a failed one is named.

import { h } from '../kernel/dom.js';

const DIFF_LINES = 30;

const PREFIXES = {
  bash: /^\$\s*/,
  edit: /^(Edit|Write)\s+/,
  read: /^Read\s+/,
  search: /^(Search for|Search|Grep)\s+/,
  web: /^Fetch\s+/,
};

const VERBS = { bash: 'Ran', edit: 'Edited', read: 'Read', search: 'Searched', web: 'Fetched' };

/** "Ran `ls`" as parts: a verb and what it applied to. */
export function toolLine(tool) {
  const verb = VERBS[tool.kind];
  let object = tool.summary || '';
  // the summary often starts with what the verb already says
  const prefix = PREFIXES[tool.kind];
  if (prefix) object = object.replace(prefix, '');
  if (!verb) {
    const name = tool.name || tool.kind || '';
    const said = object.toLowerCase().startsWith(`${name.toLowerCase()} `);
    return { verb: name, object: said ? object.slice(name.length + 1) : object };
  }
  return { verb, object: object || tool.name };
}

const PATH_KEYS = ['file_path', 'path', 'filePath', 'notebook_path', 'filename', 'file'];

/** The one file that a reading or editing tool names; null for another tool. */
export function toolPath(tool) {
  if (tool.kind !== 'read' && tool.kind !== 'edit') return null;
  const found = PATH_KEYS.map((key) => tool.input?.[key]).find((v) => typeof v === 'string');
  return found || null;
}

/** A single argument is shown as itself, more as JSON. */
export function inputText(input) {
  const values = Object.values(input);
  if (values.length === 1 && typeof values[0] === 'string') return values[0];
  return JSON.stringify(input, null, 2);
}

function diffLine(line) {
  let kind = '';
  if (line.startsWith('+') && !line.startsWith('+++')) kind = 'add';
  else if (line.startsWith('-') && !line.startsWith('---')) kind = 'del';
  else if (line.startsWith('@@')) kind = 'hunk';
  return h('span', { class: kind }, `${line}\n`);
}

function diffBlock(diff) {
  const lines = diff.replace(/\n+$/, '').split('\n');
  const block = h('pre', { class: 'diff' }, lines.slice(0, DIFF_LINES).map(diffLine));
  if (lines.length <= DIFF_LINES) return [block];
  const more = h(
    'button',
    { type: 'button', class: 'btn quiet diff-more' },
    `Show all ${lines.length} lines`,
  );
  more.addEventListener('click', () => {
    block.append(...lines.slice(DIFF_LINES).map(diffLine));
    more.remove();
  });
  return [block, more];
}

function outputBlock(output, loadFull) {
  const head = output.head || '';
  const tail = output.tail && !head.endsWith(output.tail) ? output.tail : '';
  const cut = tail && output.lines > head.split('\n').length + tail.split('\n').length;
  const pre = h('pre', {}, [head, cut ? '…' : '', tail].filter(Boolean).join('\n'));
  if (!cut || !output.full_ref) return [pre];
  const button = h('button', { type: 'button', class: 'btn quiet' }, 'Show all output');
  button.addEventListener('click', () => loadFull(output.full_ref, pre, button));
  return [pre, button];
}

/**
 * @param {import('../sdk/types.js').Tool & {subagent?: {ref: string, title?: string}}} tool
 * @param {{loadFull: (ref: string, pre: HTMLElement, button: HTMLElement) => void,
 *   openSubagent?: (subagent: {ref: string, title?: string}) => void,
 *   grabFile?: (event: PointerEvent, path: string, el: Element) => void}} actions
 */
export function toolRow(tool, actions) {
  const { verb, object } = toolLine(tool);
  const output = tool.output;
  const failed = Boolean(output?.is_error);
  const state = failed ? 'error' : output ? 'done' : 'running';
  const input = tool.input && Object.keys(tool.input).length ? tool.input : null;
  const body = h(
    'div',
    { class: 'tool-body' },
    input && h('pre', {}, inputText(input)),
    tool.diff && diffBlock(tool.diff),
    output && outputBlock(output, actions.loadFull),
  );
  const path = toolPath(tool);
  const grab = (event) => actions.grabFile?.(event, path, event.currentTarget);
  const row = h(
    'details',
    { class: `tool ${state}`, 'data-tool': tool.id },
    h(
      'summary',
      path ? { onpointerdown: grab } : {},
      h('span', { class: 'tool-verb' }, verb),
      h('code', {}, object),
      state === 'running' && h('span', { class: 'tool-state' }, 'running'),
      failed && h('span', { class: 'tool-state failed' }, 'failed'),
    ),
    body,
  );
  const sub = tool.subagent;
  if (!sub?.ref || !actions.openSubagent) return row;
  return h(
    'div',
    { class: 'tool-sub' },
    row,
    h(
      'button',
      { type: 'button', class: 'btn quiet', onclick: () => actions.openSubagent(sub) },
      'Open conversation',
    ),
  );
}
