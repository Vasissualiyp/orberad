// The Counter panel: it keeps one number in its pane, and each count of an agent goes to the
// server, which records it on the timeline and raises a notification.

const TYPE = 'tally.counter';

export function register(sdk) {
  sdk.points.contribute('core.panels', {
    type: TYPE,
    title: 'Counter',
    icon: 'plus',
    multiple: true,
    defaultState: { n: 0 },
    load: async () => counter,
  });
  sdk.points.contribute('core.workspace_templates', {
    id: TYPE,
    label: 'Counter board',
    order: 100,
    // a tree of one panel; an id is "p-" and 6 to 12 of a-z and 0-9
    build: ({ rand }) => {
      const id = `p-${rand().toString(36).slice(2, 10).padEnd(8, '0')}`;
      return { type: 'panel', id, panel: TYPE, state: { n: 0 } };
    },
  });
}

function counter(el, initial, api) {
  const { sdk } = api;
  const doc = el.ownerDocument;
  let n = initial?.n ?? 0;
  const root = doc.createElement('div');
  root.className = 'tally';
  root.style.padding = 'var(--s3)';
  const shown = doc.createElement('p');
  shown.setAttribute('role', 'status');
  const button = doc.createElement('button');
  button.type = 'button';
  button.className = 'btn primary';
  sdk.ui.text(button, 'Count');
  root.append(shown, button);
  el.append(root);
  const paint = () => sdk.ui.text(shown, `Counted ${n}`);
  paint();

  button.addEventListener('click', () => {
    n += 1;
    paint();
    api.setState({ n });
    // of the first agent there is, so that the count has a lane on the timeline
    const ref = Object.keys(sdk.state.get().fleet.cards)[0];
    if (!ref) return;
    sdk.api.post('/api/x/tally/count', { ref, n }).catch((error) => {
      sdk.ui.toast(error.message, { tone: 'error' });
    });
  });

  return {
    update(state) {
      n = state?.n ?? 0;
      paint();
    },
    focus: () => button.focus(),
    destroy: () => root.remove(),
  };
}
