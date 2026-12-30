// Just enough of a DOM for the modules under test: a tree of elements and text.

class Node {
  constructor() {
    this.parentNode = null;
    this.childNodes = [];
    this.moves = 0;
  }

  get children() {
    return this.childNodes.filter((child) => child instanceof Element);
  }

  get childElementCount() {
    return this.children.length;
  }

  get firstChild() {
    return this.childNodes[0] ?? null;
  }

  get nextSibling() {
    const siblings = this.parentNode?.childNodes ?? [];
    return siblings[siblings.indexOf(this) + 1] ?? null;
  }

  get textContent() {
    return this.childNodes.map((child) => child.textContent).join('');
  }

  set textContent(value) {
    this.replaceChildren(String(value));
  }

  remove() {
    if (!this.parentNode) return;
    const siblings = this.parentNode.childNodes;
    siblings.splice(siblings.indexOf(this), 1);
    this.parentNode = null;
  }

  insertBefore(node, reference) {
    node.remove();
    const at = reference ? this.childNodes.indexOf(reference) : this.childNodes.length;
    this.childNodes.splice(at, 0, node);
    node.parentNode = this;
    this.moves += 1;
    return node;
  }

  append(...nodes) {
    for (const node of nodes) {
      this.insertBefore(typeof node === 'string' ? new Text(node) : node, null);
    }
  }

  replaceChildren(...nodes) {
    for (const child of [...this.childNodes]) child.remove();
    this.append(...nodes);
  }
}

class Text extends Node {
  constructor(value) {
    super();
    this.value = value;
  }

  get textContent() {
    return this.value;
  }
}

export class Element extends Node {
  constructor(tag) {
    super();
    this.tagName = tag.toUpperCase();
    this.attributes = new Map();
    this.listeners = {};
    this.style = { setProperty() {}, removeProperty() {} };
    this.dataset = {};
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this.clientHeight = 0;
    this.open = false;
  }

  setAttribute(name, value) {
    this.attributes.set(name, String(value));
  }

  getAttribute(name) {
    return this.attributes.get(name) ?? null;
  }

  removeAttribute(name) {
    this.attributes.delete(name);
  }

  toggleAttribute(name, force) {
    if (force) this.setAttribute(name, '');
    else this.removeAttribute(name);
  }

  get className() {
    return this.getAttribute('class') ?? '';
  }

  set className(value) {
    this.setAttribute('class', value);
  }

  get hidden() {
    return this.attributes.has('hidden');
  }

  set hidden(value) {
    this.toggleAttribute('hidden', value);
  }

  get classList() {
    const names = () => new Set(this.className.split(' ').filter(Boolean));
    return {
      add: (name) => (this.className = [...names().add(name)].join(' ')),
      contains: (name) => names().has(name),
      toggle: (name, force) => {
        const set = names();
        if (force) set.add(name);
        else set.delete(name);
        this.className = [...set].join(' ');
      },
    };
  }

  addEventListener(name, fn) {
    (this.listeners[name] ??= []).push(fn);
  }

  removeEventListener() {}

  dispatch(name, event = {}) {
    for (const fn of this.listeners[name] ?? []) fn({ preventDefault() {}, ...event });
  }

  /** Elements below this one that pass the test. */
  all(test) {
    return this.children.flatMap((child) => [...(test(child) ? [child] : []), ...child.all(test)]);
  }

  querySelectorAll() {
    return [];
  }

  focus() {}
}

export function installDom() {
  const fake = {
    createElement: (tag) => new Element(tag),
    createElementNS: (_ns, tag) => new Element(tag),
  };
  globalThis.document = /** @type {any} */ (fake);
  return new Element('div');
}
