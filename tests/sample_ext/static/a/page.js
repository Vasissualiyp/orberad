// The page of the sample extension: it shows what its route answers.

export function register(sdk) {
  sdk.points.contribute('core.pages', {
    id: 'sample-a',
    title: 'Sample',
    icon: 'info',
    route: '/app/x/sample-a',
    section: 'more',
    load: async () => view,
  });
}

function view(el, _state, api) {
  const { sdk } = api;
  const box = el.ownerDocument.createElement('p');
  box.setAttribute('data-testid', 'sample-greeting');
  el.append(box);
  let gone = false;
  sdk.api.get('/api/x/sample-a/hello', { name: 'alice' }).then(
    (answer) => {
      if (!gone) sdk.ui.text(box, answer.text);
    },
    () => {
      if (!gone) sdk.ui.text(box, 'The sample extension did not answer.');
    },
  );
  return {
    update() {},
    focus() {},
    destroy() {
      gone = true;
      box.remove();
    },
  };
}
