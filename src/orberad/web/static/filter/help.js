// What can be written into the filter.

import { h } from '../kernel/dom.js';

const ROWS = [
  ['build', 'agents whose title, name, place, kind or host holds the word'],
  ['"lint fix"', 'the phrase as a whole'],
  ['-done', 'without the word'],
  ['host:box', 'on a host; also group: and project:'],
  ['host:"box1"', 'exactly this one'],
  ['state:needs', 'by state; also waiting, ended, bg'],
  ['kind:claude', 'by kind of agent'],
  ['is:unseen', 'also pinned, marked, draft, sub, dismissed, ended'],
  ['group:none', 'in no group'],
  ['a OR b', 'either one; a | b is the same'],
];

/** @param {any} sdk */
export function openHelp(sdk) {
  return sdk.ui.sheet(
    'Filtering',
    h(
      'div',
      { class: 'filter-help-body' },
      h('p', {}, 'Words separated by spaces must all match.'),
      h(
        'dl',
        {},
        ROWS.map(([example, meaning]) => [
          h('dt', {}, h('code', {}, example)),
          h('dd', {}, meaning),
        ]),
      ),
      h(
        'p',
        { class: 'muted' },
        'Words of three letters and more are also sought in conversations.',
      ),
    ),
  );
}
