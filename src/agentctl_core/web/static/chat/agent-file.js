// A file of an agent taken with the mouse or a pen: from the Files list, from an attachment and
// from a tool row. It is the drag kind `agent-file`, for the drop targets of plugins.

const takes = (target) => {
  try {
    return Boolean(target.accepts('agent-file'));
  } catch (error) {
    console.error(error);
    return false;
  }
};

/**
 * Start the drag of one file, when some target takes one; a finger scrolls instead. The path is
 * what the agent offered or a tool named, and proves nothing about what may be read.
 * @param {any} sdk @param {PointerEvent} event @param {string} ref @param {unknown} path
 * @param {Element} el what the ghost shows
 */
export function grabFile(sdk, event, ref, path, el) {
  if (typeof path !== 'string' || !path || event.pointerType === 'touch' || event.button) return;
  if (!sdk.points.items('core.drop_targets').some(takes)) return;
  sdk.dnd.start('agent-file', { ref, path }, event, { ghost: () => el });
}
