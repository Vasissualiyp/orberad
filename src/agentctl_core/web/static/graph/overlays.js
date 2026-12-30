// What lies over the graph of a wide screen (the legend and the controls), and the graph's part
// of a phone's More sheet.

import { groupOp, projectOp } from '../actions/groups.js';
import { explain } from '../actions/errors.js';
import { h, icon } from '../kernel/dom.js';
import { load, save } from '../kernel/storage.js';
import { shapeOf, WORDS } from '../kernel/words.js';
import { checkbox } from '../ui/form.js';

const HOSTS_SHOWN = 4;

const masters = (view) => [...view.model().projects.values()].filter((p) => p.master);

const mayWrite = (sdk) => {
  const { session } = sdk.state.get();
  return session.role !== 'viewer' && !session.read_only && Boolean(session.features?.groups);
};

async function write(sdk, run) {
  try {
    await run();
  } catch (error) {
    const message = explain(error, 'Change the graph');
    if (message) sdk.ui.toast(message, { tone: 'error' });
  }
}

/** Folds every project with a master, or unfolds them all when all are folded. */
function foldMasters(view, sdk) {
  const all = masters(view);
  const collapsed = !all.every((p) => p.folded);
  const projects = all.map((p) => p.pid);
  return write(sdk, () => projectOp(sdk, 'collapse_many', { projects, collapsed }));
}

async function arrange(sdk) {
  const yes = await sdk.ui.confirm({
    title: 'Return every circle to the automatic layout?',
    confirmLabel: 'Arrange',
  });
  if (yes) await write(sdk, () => groupOp(sdk, 'layout', { reset: true }));
}

/** The hosts that have a node, and the shapes of the words. */
function legendBody(view) {
  const model = view.model();
  const cards = [...model.nodes.values(), ...masters(view)].map((n) => n.card);
  const names = [...new Set(cards.map((card) => card.host))].sort();
  const dot = (name) => {
    const el = h('span', { class: 'dot' });
    el.style.setProperty('background', view.host(name) ?? 'var(--muted)');
    return h('li', {}, el, name);
  };
  const more = names.length - HOSTS_SHOWN;
  return [
    h(
      'ul',
      { class: 'legend-hosts', 'aria-label': 'Hosts' },
      names.slice(0, HOSTS_SHOWN).map(dot),
      more > 0 && h('li', {}, `+${more}`),
    ),
    h(
      'ul',
      { class: 'legend-words', 'aria-label': 'States' },
      Object.entries(WORDS).map(([word, { label }]) =>
        h(
          'li',
          {},
          h('span', {
            class: 'dot',
            'data-word': word,
            'data-shape': shapeOf({ word, unseen: true }),
            'aria-hidden': 'true',
          }),
          label,
        ),
      ),
    ),
  ];
}

function legend(view) {
  const body = h('div', { class: 'legend-body' });
  const toggle = h('button', { type: 'button', class: 'btn legend-toggle' }, 'Legend');
  const root = h('div', { class: 'graph-legend' }, toggle, body);
  const show = (open) => {
    body.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
  };
  toggle.addEventListener('click', () => {
    const open = body.hidden;
    save('graph.legend', open);
    show(open);
    paint();
  });
  let drawn = '';
  function paint() {
    const model = view.model();
    const key = [...model.nodes.values()].map((n) => n.card.host).join();
    if (body.hidden || key === drawn) return;
    drawn = key;
    body.replaceChildren(...legendBody(view));
  }
  show(load('graph.legend', false));
  return { el: root, paint };
}

const logged = new Set();

/** A function of a plugin's control; undefined when it has none or it throws. */
function ask(item, name, ...args) {
  try {
    const answer = item[name]?.(...args);
    answer?.then?.(null, (error) => console.warn(`graph control ${item.id} failed`, error));
    return answer;
  } catch (error) {
    if (!logged.has(`${item.id} ${name}`)) console.warn(`graph control ${item.id} failed`, error);
    logged.add(`${item.id} ${name}`);
    return undefined;
  }
}

/** The contributed controls that can be shown, in their order. */
function contributed(sdk) {
  const items = /** @type {any[]} */ ([...sdk.points.items('core.graph_controls')]);
  const fine = (item) => typeof item.label === 'string' && item.label !== '';
  const at = (item) => (Number.isFinite(item.order) ? item.order : 0);
  return items.filter(fine).sort((a, b) => at(a) - at(b));
}

const pressable = (item) => typeof item.pressed === 'function';

function iconOf(item) {
  try {
    return item.icon ? icon(item.icon) : null;
  } catch (error) {
    console.warn(`graph control ${item.id} has no icon`, error);
    return null;
  }
}

/** Run one and read the controls again, also when what it started has finished. */
function press(item, event, again) {
  const done = ask(item, 'run', event);
  again();
  done?.then?.(again, again);
}

function contributedButtons(sdk, again) {
  return contributed(sdk).map((item) => {
    const picture = iconOf(item);
    const el = h(
      'button',
      {
        type: 'button',
        class: picture ? 'btn icon-btn' : 'btn',
        'aria-label': item.label,
        title: item.label,
        onclick: (event) => press(item, event, again),
      },
      picture ?? item.label,
    );
    const paint = () => {
      el.hidden = ask(item, 'hidden') === true;
      if (pressable(item)) el.setAttribute('aria-pressed', String(ask(item, 'pressed') === true));
    };
    return { el, paint };
  });
}

function contributedInSheet(sdk) {
  return contributed(sdk)
    .filter((item) => ask(item, 'hidden') !== true)
    .map((item) => {
      if (!pressable(item)) {
        const run = (event) => press(item, event, () => {});
        return h(
          'button',
          { type: 'button', class: 'btn more-item', onclick: run },
          iconOf(item),
          item.label,
        );
      }
      const box = checkbox(item.label, {
        checked: ask(item, 'pressed') === true,
        onChange: () => press(item, new Event('change'), read),
      });
      const input = box.querySelector('input');
      const read = () => void (input.checked = ask(item, 'pressed') === true);
      return box;
    });
}

function controls(view, sdk) {
  const button = (label, run, ...content) =>
    h(
      'button',
      { type: 'button', class: 'btn icon-btn', 'aria-label': label, title: label, onclick: run },
      content,
    );
  const subs = button(
    'Subagents',
    () => sdk.state.slice('ui').update((ui) => ({ ...ui, all: !ui.all })),
    icon('sub'),
  );
  const fold = button('Fold masters', () => foldMasters(view, sdk), icon('diamond'));
  const tidy = button('Arrange', () => arrange(sdk), icon('grid'));
  const el = h(
    'div',
    { class: 'graph-controls', role: 'toolbar', 'aria-label': 'Graph' },
    button('Zoom out', () => view.zoom(1 / 1.25), '−'),
    button('Zoom in', () => view.zoom(1.25), '+'),
    button('Fit', view.fit, icon('maximize')),
    subs,
    fold,
    tidy,
  );
  let others = null; // made at the first paint, when every plugin has contributed
  function paintOthers() {
    if (!others) {
      others = contributedButtons(sdk, paintOthers);
      el.append(...others.map((one) => one.el));
    }
    for (const one of others) one.paint();
  }
  function paint() {
    paintOthers();
    const all = masters(view);
    subs.setAttribute('aria-pressed', String(sdk.state.get().ui.all));
    fold.hidden = !all.length || !mayWrite(sdk);
    fold.setAttribute('aria-pressed', String(all.length > 0 && all.every((p) => p.folded)));
    tidy.hidden = !mayWrite(sdk);
  }
  return { el, paint, paintOthers };
}

/** The legend and controls of a wide screen. `insets` is what the legend takes from a fit. */
export function createOverlays(view, sdk) {
  const parts = [legend(view), controls(view, sdk)];
  for (const part of parts) view.el.append(part.el);
  return {
    paint: () => parts.forEach((part) => part.paint()),
    paintControls: () => parts[1].paintOthers(),
    insets: () => {
      const box = parts[0].el;
      const open = box.querySelector('.legend-body:not([hidden])');
      return { left: open ? box.offsetWidth + 12 : 0 };
    },
    destroy: () => parts.forEach((part) => part.el.remove()),
  };
}

/** The "Graph" section of a phone's More sheet. */
export function moreSection(view, sdk) {
  const item = (name, label, run) =>
    h('button', { type: 'button', class: 'btn more-item', onclick: run }, icon(name), label);
  return h(
    'section',
    { class: 'more-graph' },
    h('h3', {}, 'Graph'),
    checkbox('Subagents', {
      checked: sdk.state.get().ui.all,
      onChange: (all) => sdk.state.slice('ui').update({ all }),
    }),
    masters(view).length > 0 &&
      mayWrite(sdk) &&
      item('diamond', 'Fold masters', () => foldMasters(view, sdk)),
    mayWrite(sdk) && item('grid', 'Arrange', () => arrange(sdk)),
    contributedInSheet(sdk),
    h('div', { class: 'graph-legend' }, legendBody(view)),
  );
}
