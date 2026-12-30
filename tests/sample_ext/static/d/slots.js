// A stand-in for dictation: while it "records", a line shows above the box, and Send finishes it,
// puts the words in and sends them.

function recorder(el, ctx) {
  const { sdk, chat } = ctx;
  let off = null;
  const line = document.createElement('p');
  line.setAttribute('role', 'status');
  line.setAttribute('data-testid', 'sample-recording');
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn quiet';
  button.textContent = 'Dictate';
  button.setAttribute('aria-pressed', 'false');
  const stop = () => {
    off?.();
    off = null;
    line.textContent = '';
    button.setAttribute('aria-pressed', 'false');
  };
  async function finish() {
    await new Promise((done) => setTimeout(done, 50));
    chat.insert('spoken words', { focus: false });
    stop();
  }
  button.addEventListener('click', () => {
    if (off) return stop();
    off = chat.beforeSend(finish);
    line.textContent = 'Recording…';
    button.setAttribute('aria-pressed', 'true');
  });
  const broken = document.createElement('button');
  broken.type = 'button';
  broken.className = 'btn quiet';
  broken.textContent = 'Break';
  broken.addEventListener('click', () => {
    chat.beforeSend(() => {
      throw new Error('broken on purpose');
    });
    sdk.ui.toast('The next send fails');
  });
  el.append(button, broken, line);
  return { update() {}, destroy: stop };
}

export function register(sdk) {
  for (const place of ['composer-top', 'prompt-action']) {
    const id = `sample-d.${place}`;
    sdk.points.contribute('core.chat_slots', { id, place, mount: recorder });
  }
  const page = (id, title, icon) =>
    sdk.points.contribute('core.pages', {
      id,
      title,
      icon,
      route: `/app/x/${id}`,
      section: 'main',
      load: async () => (el, state) => {
        const box = document.createElement('p');
        box.setAttribute('data-testid', 'sample-route');
        el.append(box);
        const show = ({ route }) => {
          box.textContent = JSON.stringify([route.rest, route.query]);
        };
        show(state);
        return { update: show, focus() {}, destroy: () => box.remove() };
      },
    });
  page('sample-d-glyph', 'Glyph', '⌂');
  page('sample-d-mask', 'Mask', { url: new URL('lamp.svg', import.meta.url).href });
}
