// The sheet that switches the model of an agent.

import { model as switchModel } from '../actions/agent.js';
import { openModelPicker } from '../actions/models.js';

export { modelGroups } from '../actions/models.js';

/** @param {any} card @param {any} sdk */
export function openModelSheet(card, sdk) {
  openModelPicker(sdk, {
    kind: card.kind,
    host: card.host,
    current: card.model,
    label: 'Switch',
    async onPick(id, info) {
      const outcome = await switchModel(sdk, card.ref, id);
      if (!outcome.ok) return false;
      sdk.ui.toast(`Model: ${info.label || info.id} (from the next turn)`);
      return true;
    },
  });
}
