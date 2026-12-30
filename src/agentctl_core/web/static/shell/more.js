// The More sheet of a phone: every page, what the list shows, the theme, About and signing out.

import { h, icon, set } from '../kernel/dom.js';
import { load, save } from '../kernel/storage.js';
import { checkbox, segmented } from '../ui/form.js';
import { openSheet } from '../ui/sheet.js';
import { showAbout, signOut, themeSwitch } from './about.js';
import { looks, lookSwitch } from './look.js';
import { dockPages, followPlugins, openPages, pageCount, pageIcon, pageLink } from './rail.js';
import { badgeText } from './phone-contract.js';

/** Whether the list shows ended agents. */
export const showsEnded = () => Boolean(load('list.ended', false));

/** Keep the choice and tell the lists. */
export function setEnded(sdk, on) {
  save('list.ended', on);
  sdk.events.emit('list.ended', { on });
}

/** @param {any} sdk @param {{onClose?: () => void}} [opts] */
export function openMore(sdk, { onClose } = {}) {
  let sheet = null;
  const then = (run) => () => {
    sheet.close();
    run();
  };
  const state = sdk.state.get();

  // a phone has no edge tabs: its docks are listed with the pages
  const counted = [];
  const listed = [...openPages(sdk), ...dockPages(sdk)];
  const pages = listed.map((page, index) => {
    const link = pageLink(
      page,
      { class: 'more-page', 'data-autofocus': index === 0 },
      pageIcon(page, listed),
      h('span', { class: 'more-title' }, page.title),
    );
    counted.push({ page, link });
    const path = state.ui.route;
    const here = path === page.route || path.startsWith(`${page.route}/`);
    set(link, 'aria-current', here ? 'page' : false);
    // the link has already gone there; the sheet gives up its history entry to that
    link.addEventListener('click', () => sheet.close());
    return link;
  });

  const recount = () => {
    for (const { page, link } of counted) {
      const count = badgeText(pageCount(page, sdk.state.get()));
      link.querySelector('.more-count')?.remove();
      if (count) link.append(h('span', { class: 'more-count' }, count));
    }
  };
  recount();
  const unfollow = followPlugins(sdk, recount);

  const button = (name, label, run) =>
    h('button', { type: 'button', class: 'btn more-item', onclick: run }, icon(name), label);

  const content = h(
    'div',
    { class: 'more' },
    h('nav', { class: 'more-pages', 'aria-label': 'Pages' }, pages),
    h(
      'section',
      { class: 'more-view' },
      h('h3', {}, 'View'),
      checkbox('Show ended', { checked: showsEnded(), onChange: (on) => setEnded(sdk, on) }),
      segmented(
        [
          { value: 'main', label: 'Main' },
          { value: 'all', label: 'All' },
        ],
        state.ui.all ? 'all' : 'main',
        (value) => sdk.state.slice('ui').update({ all: value === 'all' }),
        { label: 'Agents shown' },
      ),
    ),
    h('section', {}, h('h3', {}, 'Theme'), themeSwitch()),
    looks().length > 0 && h('section', {}, h('h3', {}, 'Design'), lookSwitch()),
    // the only way to the palette, and to the commands of plugins, without a keyboard
    button(
      'command',
      'Commands',
      then(() => sdk.events.emit('shell.palette')),
    ),
    button('info', 'About', then(showAbout)),
    window.matchMedia('(any-pointer: fine)').matches &&
      button(
        'keyboard',
        'Keyboard help',
        then(() => sdk.events.emit('shell.help')),
      ),
    button('external', 'Sign out', signOut),
  );
  const closed = () => {
    unfollow();
    onClose?.();
  };
  sheet = openSheet('More', content, { onClose: closed });
  return sheet;
}
