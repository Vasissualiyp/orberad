// One of everything that sample-f adds. What is dropped on it is kept in window.__dropped.

const el = (tag, text, attrs = {}) => {
  const made = document.createElement(tag);
  made.textContent = text;
  for (const [name, value] of Object.entries(attrs)) made.setAttribute(name, value);
  return made;
};

let extra = 0; // what a badge shows that only the page knows

function drops(sdk) {
  window.__dropped = [];
  sdk.points.contribute('core.drag_kinds', {
    id: 'sample-f-job',
    token: '@job:',
    preview: (payload) => payload.label,
  });
  sdk.points.contribute('core.drop_targets', {
    id: 'sample-f',
    accepts: (kind) => kind === 'sample-f-job' || kind === 'agent-file',
    zone: '[data-ref], [data-group], [data-project], [data-sample-files]',
    drop(payload, ctx) {
      const at = { kind: ctx.kind, payload, ref: ctx.ref, group: ctx.group };
      window.__dropped.push(at);
    },
  });
}

function railSection(host, ctx) {
  const { sdk } = ctx;
  const job = el('button', 'Job one', { type: 'button', class: 'btn' });
  job.addEventListener('pointerdown', (event) =>
    sdk.dnd.start('sample-f-job', { id: 'j1', label: 'Report' }, event),
  );
  const files = el('div', 'Drop a file here', { 'data-sample-files': '' });
  const again = el('button', 'Count', { type: 'button', class: 'btn quiet' });
  again.addEventListener('click', () => {
    extra += 1;
    sdk.badges.refresh();
    sdk.badges.refresh();
  });
  host.append(job, files, again);
  return { update() {}, destroy: () => host.replaceChildren() };
}

function views(sdk) {
  sdk.points.contribute('core.panels', {
    type: 'sample-f-city',
    title: 'City',
    icon: 'folder',
    fleetView: { label: 'City', order: 1 },
    load: async () => (host, state, api) => {
      const open = el('button', `Open from the ${api.surface}`, { type: 'button', class: 'btn' });
      open.addEventListener('click', () => api.open(sdk.state.get().fleet.order[0]));
      host.append(el('h2', 'The city'), open);
      return { update() {}, focus: () => open.focus(), destroy: () => host.replaceChildren() };
    },
  });
}

export function register(sdk) {
  drops(sdk);
  views(sdk);
  sdk.points.contribute('core.rail_sections', {
    id: 'sample-f',
    title: 'Today',
    mount: railSection,
  });
  sdk.points.contribute('core.group_sections', {
    id: 'sample-f',
    title: 'Pins',
    mount: (host) => {
      const line = el('p', '');
      host.append(line);
      return {
        update: (next) => {
          line.textContent = next.project ? '' : `Pinned in ${next.group.name}`;
          if (next.project) line.remove();
        },
        destroy: () => line.remove(),
      };
    },
  });
  sdk.points.contribute('core.badges', {
    id: 'sample-f.host',
    place: 'host',
    render: (host) => ({ text: `via ${host.name}`, tone: 'info' }),
  });
  sdk.points.contribute('core.badges', {
    id: 'sample-f.card',
    place: 'card',
    order: 5,
    render: () => ({ text: `a topic with a long name ${extra}`, tone: 'accent' }),
  });
  sdk.points.contribute('core.commands', {
    id: 'sample-f.here',
    label: 'Say where this is',
    keys: ['u'],
    scope: 'page:groups',
    run: (ctx) => ctx.sdk.ui.toast('This is the groups page'),
  });
}
