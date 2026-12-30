// Named objects with a version, offered by one module to the others.

function parse(version) {
  const found = /^(\d+)\.(\d+)(?:\.(\d+))?$/.exec(version);
  if (!found) throw new Error(`not a MAJOR.MINOR[.PATCH] version: ${version}`);
  return [Number(found[1]), Number(found[2]), Number(found[3] || 0)];
}

function compare(a, b) {
  for (let i = 0; i < 3; i += 1) if (a[i] !== b[i]) return a[i] - b[i];
  return 0;
}

const TESTS = {
  '>=': (c) => c >= 0,
  '<=': (c) => c <= 0,
  '==': (c) => c === 0,
  '>': (c) => c > 0,
  '<': (c) => c < 0,
};

/** Whether a version satisfies a range such as ">=1.2,<2"; "" is any. */
export function fits(version, range = '') {
  const have = parse(version);
  return range
    .split(',')
    .map((clause) => clause.trim())
    .filter(Boolean)
    .every((clause) => {
      const found = /^(>=|<=|==|>|<)\s*([\d.]+)$/.exec(clause);
      if (!found) throw new Error(`not a version range: ${range}`);
      const wanted = found[2].includes('.') ? found[2] : `${found[2]}.0`;
      return TESTS[found[1]](compare(have, parse(wanted)));
    });
}

export function createServices() {
  const services = new Map();
  const require = (name, range = '') => {
    const found = services.get(name);
    if (!found) throw new Error(`no service ${name}`);
    if (!fits(found.version, range)) {
      throw new Error(`service ${name} is version ${found.version}, needed ${range}`);
    }
    return found.obj;
  };
  return {
    provide(name, obj, version) {
      parse(version);
      if (services.has(name)) throw new Error(`service ${name} provided twice`);
      services.set(name, { obj, version });
    },
    require,
    get(name, range) {
      try {
        return require(name, range);
      } catch {
        return null;
      }
    },
  };
}

export const services = createServices();
