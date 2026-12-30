// What the headers of the list's groups and the cards of masters do: the group's buttons, the
// drag that reorders groups, and the fold of a project.

import { groupList } from '../../kernel/cards.js';
import { loadCss } from '../../kernel/css.js';
import { unlessDismissed } from '../../ui/overlay.js';

/**
 * @param {any} sdk @param {HTMLElement} items the list
 * @returns {{act: {[name: string]: (button: Element, event: Event) => void},
 *   flags: () => {canNew: boolean, canWrite: boolean}, destroy: () => void}}
 */
export function bindSections(sdk, items) {
  loadCss('css/groups.css');
  const group = (button) => {
    const id = button.getAttribute('data-section');
    return groupList(sdk.state.get()).find((one) => one.id === id);
  };

  function grab(event) {
    const grip = /** @type {HTMLElement} */ (event.target).closest?.('.sec-grip');
    if (!grip || event.pointerType === 'touch') return;
    const head = grip.closest('.sec-head');
    const found = groupList(sdk.state.get()).find((g) => g.id === head.getAttribute('data-gid'));
    if (!found) return;
    const payload = { id: found.id, name: found.name };
    sdk.dnd.start('group', payload, event, { ghost: () => head });
  }
  items.addEventListener('pointerdown', grab);

  return {
    act: {
      groupnew: (button) => sdk.nav.go(`/app/new?group=${group(button).id}`),
      // what a click needs is loaded at the click, not with the first screen
      async groupmenu(button, event) {
        const offer = await unlessDismissed(import('../../actions/group-offer.js'));
        offer?.groupMenu(button, 'group', group(button), sdk, { surface: 'list', event });
      },
      async project(button) {
        const sheets = await unlessDismissed(import('../../actions/project-sheets.js'));
        const card = { project_id: button.getAttribute('data-project') };
        const found = sheets?.projectOfCard(sdk.state.get(), card);
        if (found) sheets.foldProject(sdk, found);
      },
    },
    flags() {
      const { session } = sdk.state.get();
      const canWrite = session.role !== 'viewer' && Boolean(session.features?.groups);
      return { canWrite, canNew: canWrite && Boolean(sdk.points.get('core.pages', 'new')) };
    },
    destroy: () => items.removeEventListener('pointerdown', grab),
  };
}
