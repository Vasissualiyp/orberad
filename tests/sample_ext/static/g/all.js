// Two docks (one of which cannot load) and three items of the status place: one that a plugin's
// pill would be, one that stays empty and one that throws.

const el = (tag, text, attrs = {}) => {
  const made = document.createElement(tag);
  made.textContent = text;
  for (const [name, value] of Object.entries(attrs)) made.setAttribute(name, value);
  return made;
};

function notes(sdk) {
  return (host, state, api) => {
    const where = el('p', '', { 'data-sample-where': '' });
    const show = () => (where.textContent = `Looking at ${sdk.nav.current().path}`);
    const input = el('input', '', { 'aria-label': 'A note' });
    const done = el('button', 'Done', { type: 'button', class: 'btn' });
    done.addEventListener('click', () => api.close());
    const stop = sdk.nav.onChange(show);
    show();
    host.append(el('h3', 'Notes of this dock'), where, input, done);
    return {
      update: show,
      focus: () => input.focus(),
      destroy: () => {
        stop();
        window.__ended = (window.__ended ?? 0) + 1;
        host.replaceChildren();
      },
    };
  };
}

/** A pill like a recorder's: a button while nothing runs, its time and a stop while it does. */
function pill(host, { phone }) {
  const start = el('button', 'Rec', { type: 'button', class: 'btn', 'aria-label': 'Record' });
  const stop = el('button', 'Stop', { type: 'button', class: 'btn' });
  const time = el('span', phone ? 'Recording 3:12' : '3:12');
  const show = (on) => {
    start.hidden = on;
    stop.hidden = !on;
    time.hidden = !on;
  };
  start.addEventListener('click', () => show(true));
  stop.addEventListener('click', () => show(false));
  host.append(start, time, stop);
  show(false);
  return { update() {}, destroy: () => host.replaceChildren() };
}

export function register(sdk) {
  sdk.points.contribute('core.docks', {
    id: 'sample-g-notes',
    title: 'Notes',
    icon: 'folder',
    key: 'c',
    order: 1,
    load: async () => notes(sdk),
  });
  sdk.points.contribute('core.docks', {
    id: 'sample-g-broken',
    title: 'Broken',
    icon: '!',
    order: 2,
    load: () => Promise.reject(new Error('made to fail')),
  });
  sdk.points.contribute('core.shell_slots', {
    id: 'sample-g.status',
    place: 'status',
    order: 1,
    mount: (host, ctx) => pill(host, { phone: ctx.phone }),
  });
  sdk.points.contribute('core.shell_slots', {
    id: 'sample-g.empty',
    place: 'status',
    mount: () => ({ update() {}, destroy() {} }),
  });
}
