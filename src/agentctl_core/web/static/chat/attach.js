// Files waiting to go with a message: limits, names and the line that names them.

export const MAX_FILE = 100 * 1024 * 1024;
export const MAX_MESSAGE = 300 * 1024 * 1024;
export const MAX_FILES = 20;

const HINT = 'Open these files to read them.';

export function sizeText(n) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${Number((n / 1024 / 1024).toFixed(1))} MB`;
}

export const isImage = (file) => /^image\//.test(file.type);

/** A name for pasted data, readable and different from those in `taken`. */
export function pastedName(file, now, taken = []) {
  const two = (n) => String(n).padStart(2, '0');
  const at = new Date(now);
  const day = `${at.getFullYear()}${two(at.getMonth() + 1)}${two(at.getDate())}`;
  const time = `${two(at.getHours())}${two(at.getMinutes())}${two(at.getSeconds())}`;
  const sub = /\/([a-z0-9]+)/i.exec(file.type)?.[1].toLowerCase() ?? 'png';
  const ext = sub === 'jpeg' ? 'jpg' : sub;
  let name = `pasted-${day}-${time}.${ext}`;
  for (let n = 2; taken.includes(name); n += 1) name = `pasted-${day}-${time}-${n}.${ext}`;
  return name;
}

const same = (a, b) =>
  a.name === b.name && a.size === b.size && a.type === b.type && a.lastModified === b.lastModified;

function chip(file) {
  return {
    id: Math.floor(Math.random() * 2 ** 48),
    name: file.name,
    size: file.size,
    type: file.type,
    state: /** @type {const} */ ('queued'),
    progress: 0,
    error: null,
    result: null,
    thumb: null,
    file,
  };
}

const plain = (value) =>
  typeof value === 'string' && value.length > 0 && value.length <= 500 && !/\p{Cc}/u.test(value);

/** Chips, done already, for files on the agent's machine; what is no such file is passed over. */
export function serverChips(files, held = []) {
  const known = new Set(held.map((c) => c.result?.rel));
  const made = [];
  for (const file of Array.isArray(files) ? files : []) {
    const { rel, bytes, mime, name } = file ?? {};
    if (![rel, mime, name].every(plain) || !Number.isSafeInteger(bytes) || bytes < 0) {
      console.warn('not a file that can be attached', file);
      continue;
    }
    if (known.has(rel)) continue;
    known.add(rel);
    made.push({
      ...chip({ name, size: bytes, type: mime }),
      state: 'done',
      progress: 1,
      result: { rel, mime, bytes },
    });
  }
  return made;
}

/**
 * The files of one message, over a copy of `items`.
 * @param {any[]} [items]
 */
export function createChips(items = []) {
  let held = [...items];
  const total = () => held.reduce((sum, c) => sum + c.size, 0);
  return {
    items: () => held,
    total,
    /** Duplicates are passed over; what does not fit is named with the reason. */
    add(files) {
      const added = [];
      const refused = [];
      for (const file of files) {
        if (held.some((c) => same(c.file, file))) continue;
        let why = '';
        if (file.size > MAX_FILE) why = `larger than ${sizeText(MAX_FILE)}`;
        else if (held.length >= MAX_FILES) why = `more than ${MAX_FILES} files`;
        else if (total() + file.size > MAX_MESSAGE) {
          why = `more than ${sizeText(MAX_MESSAGE)} in one message`;
        }
        if (why) {
          refused.push({ name: file.name, why });
          continue;
        }
        const made = chip(file);
        held.push(made);
        added.push(made);
      }
      return { added, refused };
    },
    remove(id) {
      held = held.filter((c) => c.id !== id);
    },
    todo: () => held.filter((c) => c.state !== 'done'),
    results: () => held.filter((c) => c.state === 'done').map((c) => c.result),
    busy: () => held.some((c) => c.state === 'uploading'),
  };
}

/** The message as it is sent: what was typed, then where the files are. */
export function composeText(text, results) {
  if (!results.length) return text;
  const files = results.map((r) => {
    // a path outside the working folder has no short form
    const where = r.in_cwd === false ? r.path : r.rel;
    return `${where} (${r.mime}, ${sizeText(r.bytes)})`;
  });
  const line = `[attached files: ${files.join(', ')}]\n${HINT}`;
  return [text, line].filter(Boolean).join('\n\n');
}

export const canSend = (text, chips) =>
  Boolean(text.trim() || chips.length) && !chips.some((c) => c.state === 'uploading');
