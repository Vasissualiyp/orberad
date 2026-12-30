// A plugin's own page: no frame, its own markup, started with startPage.

import { startPage, state } from '@orberad/sdk';

export function register() {}

const box = document.createElement('p');
box.setAttribute('data-testid', 'sample-page');
document.getElementById('app').append(box);

startPage({
  before(sdk) {
    sdk.points.define('sample-d.things', { key: 'id' });
  },
}).then(({ failed }) => {
  const paint = () => {
    const { fleet, conn, session } = state.get();
    const count = Object.keys(fleet.cards).length;
    box.textContent = `${session.role} ${conn.sse} ${count} agents, ${failed.length} failed`;
  };
  state.subscribe((s) => s.conn.sse, paint);
  state.subscribe((s) => s.fleet, paint);
  paint();
});
