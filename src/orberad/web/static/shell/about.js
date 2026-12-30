// The About dialog: what runs, its licence and source, the theme and this device.

import { api } from '../kernel/api.js';
import { h } from '../kernel/dom.js';
import { storedTheme } from '../kernel/storage.js';
import { store } from '../kernel/store.js';
import { segmented } from '../ui/form.js';
import { looks, lookSwitch } from './look.js';
import { dialog, toast } from './ui.js';

const THEMES = [
  { value: 'system', label: 'System' },
  { value: 'light', label: 'Light' },
  { value: 'dark', label: 'Dark' },
];

export function chooseTheme(theme) {
  try {
    localStorage.setItem('orberad.theme', theme);
  } catch {
    // without storage the choice lasts until the page is closed
  }
  window.dispatchEvent(new Event('orberad-theme'));
  store.slice('ui').update({ theme });
}

export async function signOut() {
  try {
    await api.post('/api/session/logout', {}, { via: 'click' });
    location.assign('/login');
  } catch (error) {
    toast(`Could not sign out: ${error.message}`, { tone: 'error' });
  }
}

export const themeSwitch = () => segmented(THEMES, storedTheme(), chooseTheme, { label: 'Theme' });

export function showAbout() {
  const session = store.get().session;
  const about = session.about || {};
  const failed = store.get().x.shell?.failed || [];
  const source = about.source || '/about/source.tar.gz';
  const close = h('button', { type: 'button', class: 'btn' }, 'Close');
  const shown = dialog(
    'About',
    h(
      'div',
      { class: 'about' },
      h('p', { class: 'about-name' }, 'orberad ', session.version || ''),
      h(
        'p',
        { class: 'muted' },
        `Interface ${session.interface || '?'} · build ${session.build || '?'}`,
      ),
      h('p', {}, 'Free software under the GNU AGPL v3 or later.'),
      h(
        'p',
        { class: 'about-links' },
        h('a', { href: about.licence || '/about/licence' }, 'Licence'),
        h('a', { href: source }, 'Source code'),
        session.source && h('a', { href: session.source, rel: 'noreferrer' }, session.source),
      ),
      h('div', {}, h('p', { class: 'muted' }, 'Theme'), themeSwitch()),
      looks().length > 0 && h('div', {}, h('p', { class: 'muted' }, 'Design'), lookSwitch()),
      session.device &&
        h(
          'p',
          { class: 'about-device' },
          `Signed in as ${session.device.name} (${session.role || session.device.role})`,
        ),
      failed.map((id) => h('p', { class: 'about-failed' }, `Plugin ${id} failed to load`)),
      h(
        'div',
        { class: 'dialog-actions' },
        h('button', { type: 'button', class: 'btn quiet', onclick: signOut }, 'Sign out'),
        close,
      ),
    ),
  );
  close.addEventListener('click', shown.close);
  close.focus();
}
