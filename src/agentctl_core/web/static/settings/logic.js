// From a JSON schema to form fields, and from what the fields hold back to values.

export function fieldKind(rule) {
  if (rule['x-secret']) return 'secret';
  if (rule.type === 'boolean') return 'switch';
  if (rule.type === 'string' && rule.enum) return rule.enum.length <= 5 ? 'segmented' : 'select';
  if (rule.type === 'string') return 'text';
  if (rule.type === 'integer' || rule.type === 'number') return 'number';
  if (rule.type === 'array' && rule.items?.type === 'string') return 'lines';
  if (rule.type === 'object' && rule.properties) return 'object';
  return 'json';
}

/** The fields of a schema in the order they are declared; objects one level deep. */
export function fieldsOf(schema, nested = false) {
  return Object.entries(schema?.properties ?? {}).map(([name, rule]) => {
    let kind = fieldKind(rule);
    if (nested && kind === 'object') kind = 'json';
    return {
      name,
      kind,
      rule,
      label: rule.title || name,
      hint: rule.description ?? '',
      restart: Boolean(rule['x-restart']),
      fileOnly: Boolean(rule['x-file-only']),
      fields: kind === 'object' ? fieldsOf(rule, true) : [],
    };
  });
}

/** What a control holds for a value: text, or a boolean for a switch. Secrets are never shown. */
export function toRaw(field, value) {
  const held = value ?? field.rule.default;
  if (field.kind === 'secret') return '';
  if (field.kind === 'switch') return Boolean(held);
  if (held === undefined) return '';
  if (field.kind === 'lines') return held.join('\n');
  return field.kind === 'json' ? JSON.stringify(held, null, 2) : String(held);
}

function number(rule, raw) {
  const value = Number(raw);
  if (!raw.trim() || !Number.isFinite(value)) return { error: 'Give a number.' };
  if (rule.type === 'integer' && !Number.isInteger(value)) return { error: 'Give a whole number.' };
  if (rule.minimum !== undefined && value < rule.minimum) {
    return { error: `At least ${rule.minimum}.` };
  }
  if (rule.maximum !== undefined && value > rule.maximum) {
    return { error: `At most ${rule.maximum}.` };
  }
  const step = rule.multipleOf;
  if (step && Math.abs(value / step - Math.round(value / step)) > 1e-9) {
    return { error: `A multiple of ${step}.` };
  }
  return { value };
}

/** @returns {{value?: any, error?: string}} */
export function fromRaw(field, raw) {
  const { kind, rule } = field;
  if (kind === 'switch') return { value: Boolean(raw) };
  if (kind === 'number') return number(rule, raw);
  if (kind === 'lines') {
    return {
      value: raw
        .split('\n')
        .map((line) => line.trim())
        .filter(Boolean),
    };
  }
  if (kind === 'json') {
    try {
      return { value: JSON.parse(raw) };
    } catch {
      return { error: 'Not valid JSON.' };
    }
  }
  if (rule.maxLength !== undefined && raw.length > rule.maxLength) {
    return { error: `At most ${rule.maxLength} characters.` };
  }
  return { value: raw };
}

/**
 * What differs from what is held, for POST /api/settings. A field left as it was shown is not
 * sent, and a secret only when something was typed (or it is to be cleared).
 * @param {any[]} fields @param {{[name: string]: any}} raw by name; an object's is by name too
 * @param {{[name: string]: any}} held @param {Set<string>} [cleared] secrets to empty
 * @returns {{values: {[name: string]: any}, errors: {[name: string]: string}}}
 */
export function changedValues(fields, raw, held = {}, cleared = new Set()) {
  const values = {};
  /** @type {{[name: string]: string}} */
  const errors = {};
  for (const field of fields) {
    const { name, kind } = field;
    if (kind === 'object') {
      const inner = changedValues(field.fields, raw[name] ?? {}, held[name], cleared);
      for (const [key, error] of Object.entries(inner.errors)) errors[`${name}.${key}`] = error;
      if (Object.keys(inner.values).length) {
        const kept = Object.entries(held[name] ?? {}).filter(
          ([key]) => !field.rule.properties[key]?.['x-secret'],
        );
        values[name] = { ...Object.fromEntries(kept), ...inner.values };
      }
    } else if (kind === 'secret') {
      if (cleared.has(name)) values[name] = '';
      else if (raw[name]) values[name] = raw[name];
    } else if (name in raw && raw[name] !== toRaw(field, held[name])) {
      const read = fromRaw(field, raw[name]);
      if (read.error) errors[name] = read.error;
      else values[name] = read.value;
    }
  }
  return { values, errors };
}

/** The field a server's refusal is about, when it names one. */
export function blamed(message, names) {
  return (
    [...names]
      .sort((a, b) => b.length - a.length)
      .find((name) => message.startsWith(`${name} `) || message.includes(` ${name}`)) ?? null
  );
}

export const scopeLabel = (scope) => (scope === 'device' ? 'This device' : 'This server');

/** One sentence about a request that failed; '' when the signed-out screen says it. */
export function failure(error, what) {
  if (error.status === 0) return 'You are offline: nothing was sent.';
  if (error.status === 401) return '';
  if (error.code === 'planned' || error.code === 'unsupported') {
    return 'This server cannot do that yet.';
  }
  return `${what} failed: ${error.message}`;
}
