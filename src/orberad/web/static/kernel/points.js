// Extension points, with the server's rules: a plugin defines only points under its own name, a
// key is contributed once, and everything is frozen after start-up.

const OWNER = /^[a-z][a-z0-9-]{0,39}$/;

export const CORE_POINTS = {
  'core.pages': 'id',
  'core.panels': 'type',
  'core.badges': 'id',
  'core.drag_kinds': 'id',
  'core.drop_targets': 'id',
  'core.graph_layers': 'id',
  'core.graph_controls': 'id',
  'core.chat_slots': 'id',
  'core.rail_sections': 'id',
  'core.group_sections': 'id',
  'core.shell_slots': 'id',
  'core.docks': 'id',
  'core.agent_actions': 'id',
  'core.group_actions': 'id',
  'core.commands': 'id',
  'core.filter_fields': 'name',
  'core.themes': 'id',
  'core.workspace_templates': 'id',
};

export function createPoints() {
  const points = new Map();
  let frozen = false;

  function open() {
    if (frozen) throw new Error('extension points are frozen');
  }

  function point(name) {
    const found = points.get(name);
    if (!found) throw new Error(`no extension point ${name}`);
    return found;
  }

  return {
    /** @param {string} name @param {{key?: string, doc?: string}} [opts] */
    define(name, opts = {}, owner = 'core') {
      open();
      if (!OWNER.test(owner) || !name.startsWith(`${owner}.`) || name === `${owner}.`) {
        throw new Error(`${owner} may only define points named ${owner}.<name>, not ${name}`);
      }
      if (points.has(name)) throw new Error(`point ${name} defined twice`);
      points.set(name, { key: opts.key, items: [], keys: new Map() });
    },
    contribute(name, item) {
      open();
      const target = point(name);
      if (target.key) {
        const key = item[target.key];
        if (key === undefined || key === null) throw new Error(`${name}: no ${target.key}`);
        if (target.keys.has(String(key))) throw new Error(`${name}: ${key} contributed twice`);
        target.keys.set(String(key), item);
      }
      target.items.push(item);
    },
    items: (name) => Object.freeze([...point(name).items]),
    get: (name, key) => point(name).keys.get(key) ?? null,
    freeze() {
      frozen = true;
    },
  };
}

export function withCorePoints(registry) {
  for (const [name, key] of Object.entries(CORE_POINTS)) registry.define(name, { key });
  return registry;
}

export const points = withCorePoints(createPoints());
