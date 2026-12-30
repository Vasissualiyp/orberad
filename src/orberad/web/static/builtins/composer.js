// What goes with the message box: cards and groups that can be dragged into it, the paperclip
// and the commands for it. The box itself is loaded with the chat.

import { h, icon } from '../kernel/dom.js';
import { referable } from '../kernel/tokens.js';

const attachable = (features, card) => Boolean(features?.uploads) && card?.word !== 'dead';

function paperclip(el, ctx) {
  const button = h(
    'button',
    {
      type: 'button',
      class: 'btn icon-btn composer-attach',
      'aria-label': 'Attach files',
      title: 'Attach files',
      onclick: () => button.dispatchEvent(new CustomEvent('orberad:attach', { bubbles: true })),
    },
    icon('paperclip'),
  );
  el.append(button);
  return {
    update(card) {
      const { features, role } = ctx.sdk.state.get().session;
      button.hidden = role === 'viewer' || !attachable(features, card);
    },
    destroy: () => button.remove(),
  };
}

export function register(points) {
  points.contribute('core.drag_kinds', {
    id: 'agent',
    token: '@agent:',
    preview: (payload) => payload.sid ?? payload.ref,
  });
  points.contribute('core.drag_kinds', {
    id: 'group',
    token: '@group:',
    preview: (payload) => payload.name ?? payload.id,
  });
  points.contribute('core.drag_kinds', {
    id: 'agents',
    token: '',
    preview: (payload) => `${payload.refs.length} agents`,
  });
  points.contribute('core.drag_kinds', {
    id: 'project',
    token: '',
    preview: (payload) => payload.name ?? payload.id,
  });
  // a file of an agent: only plugins take it, so it has no token
  points.contribute('core.drag_kinds', {
    id: 'agent-file',
    token: '',
    preview: (payload) => String(payload?.path).split('/').pop(),
  });
  points.contribute('core.drop_targets', {
    id: 'composer',
    accepts: (kind) => kind === 'files' || referable(points, kind),
    // a plugin's own target for its kind on the same element goes first
    yields: (kind) => !['agent', 'group', 'files'].includes(kind),
    // where panes are being arranged, a chat's body is theirs: only its box takes a reference
    zone: '.chat-composer, .chat-conv:not([data-tiled] *)',
    // the chat the card landed on takes it from here
    drop(payload, ctx) {
      const detail = { kind: ctx.kind, payload };
      ctx.el.dispatchEvent(new CustomEvent('orberad:reference', { bubbles: true, detail }));
    },
  });
  points.contribute('core.chat_slots', {
    id: 'attach',
    place: 'composer-action',
    order: 10,
    mount: paperclip,
  });
  points.contribute('core.agent_actions', {
    id: 'attach',
    label: 'Attach files…',
    icon: 'paperclip',
    group: 'manage',
    order: 43,
    surfaces: ['chat'],
    applies: (card, ctx) => attachable(ctx.features, card),
    run: (card, sdk) => sdk.events.emit('composer.attach', { ref: card.ref }),
  });
  points.contribute('core.commands', {
    id: 'composer.attach',
    label: 'Attach files',
    scope: 'chat',
    palette: 'attach',
    group: 'Compose',
    run(ctx) {
      const ref = ctx.handle?.ref?.() ?? ctx.sdk.state.get().ui.selection[0];
      ctx.sdk.events.emit('composer.attach', { ref });
    },
  });
}
