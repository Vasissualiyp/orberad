// Types of the browser code. The shapes of cards, turns and fleet are the JSON forms of the
// server's dataclasses.

/**
 * @typedef {{ref: string, host: string, key: string, sid: string, kind: string, state: string,
 *   word: string, state_since: string, title?: string, attention?: string, task?: string, place?: string,
 *   cwd?: string, branch?: string, model?: string, name?: string, name_derived?: boolean,
 *   main?: boolean, parent?: string, sub?: boolean, host_stale?: boolean, pinned?: boolean,
 *   label?: string, mark?: string, unseen?: boolean, origin?: string,
 *   refs?: {[namespace: string]: string}, question?: Question, permission?: Permission,
 *   limit?: {text: string, reset_at?: number, window?: string}, background?: string,
 *   last_event_at?: string, started_at?: string, spawned_by?: string,
 *   started_by?: string,
 *   group_id?: string, project_id?: string, dismissed?: boolean,
 *   resumable?: boolean, handoff_from?: HandoffLink, handoff_to?: HandoffLink[],
 *   x?: {[plugin: string]: any}}} Card
 * @typedef {{n: number, label: string, value?: string, description?: string}} Option
 * @typedef {{key: string, text: string, title?: string, kind?: string, options?: Option[],
 *   multi?: boolean, custom?: boolean, required?: boolean}} QuestionPart
 * @typedef {{kind: string, parts: QuestionPart[], id?: string, title?: string}} Question
 * @typedef {{text: string, options?: Option[], expect_since?: string}} Permission
 * @typedef {{ref: string, sid: string, id: string, kind?: string}} HandoffLink
 * @typedef {{source: string, kinds: string[], hosts: string[], defaults: {kind: string,
 *   model: string|null, host: string, cwd: string}, brief: string, transcript: {turns: number,
 *   bytes: number, dropped: number, source: string}, warnings: string[], group_id?: string,
 *   project_id?: string}} HandoffPreview
 * @typedef {{ref: string, eligible: boolean, deleted: boolean, code: string,
 *   why: string}} DeleteResult
 * @typedef {{hits: {ref: string, turn: string, snippet: string, ts: string, words: string[]}[],
 *   partial: boolean}} SearchResult
 * @typedef {{kind: string, host: string, session_id: string, cwd: string, title: string,
 *   ts: string, ref: string|null}} Session
 * @typedef {{sessions: Session[], partial: boolean}} SessionList
 * @typedef {{id: string, name: string, kind?: string, summary?: string, input?: object,
 *   output?: {head?: string, tail?: string, lines?: number, is_error?: boolean,
 *     full_ref?: string}, diff?: string, background?: boolean}} Tool
 * @typedef {{id: string, seq?: number, ts?: string, role: string, text?: string,
 *   html?: string, thinking?: string, tools?: Tool[], marker?: string,
 *   text_truncated?: boolean, options?: {label?: string}[]}} Turn
 * @typedef {{turns: Turn[], cursor: string, first?: string, truncated_before?: boolean,
 *   reset?: boolean}} TurnPage
 * @typedef {{rev: number, epoch: string, cards: Card[], hidden_count?: number,
 *   dismissed_count?: number, all?: boolean}} Fleet
 * @typedef {{id: string, name: string, role: string}} Device
 * @typedef {{update(state: object): void, focus(): void, destroy(): void}} ViewInstance
 * @typedef {{sdk: any, setState(patch: object): void, close(): void, id: string,
 *   open?: (ref: string, opts?: {turn?: string}) => void,
 *   beside?: (ref: string) => void,
 *   surface?: 'fleet'}} ViewApi  `surface`: a `fleetView` of the Agents page; `open`: a list calls it
 *   instead of navigating; `turn`, the turn a conversation search found
 * @typedef {(el: HTMLElement, state: any, api: ViewApi) => ViewInstance} ViewFactory
 */

/**
 * What can be done to a group or a project (point core.group_actions). `target` is a group row,
 * never the Ungrouped circle, or a project.
 * @typedef {{surface: 'list'|'graph'|'groups-page', role: 'owner'|'viewer',
 *   features: {[name: string]: boolean}, via: 'click'|'key', event?: Event|null,
 *   members: Card[]}} GroupActionCtx
 * @typedef {{id: string, label: string, kind: 'group'|'project',
 *   applies: (target: any, ctx: GroupActionCtx) => boolean,
 *   run: (target: any, sdk: any, ctx: GroupActionCtx) => void|Promise<void>, icon?: string,
 *   order?: number, danger?: boolean, zone?: 'quick', confirm?: string}} GroupAction
 * @typedef {import('../graph/model.js').GraphModel} GraphModel
 * @typedef {{g: SVGGElement, model: GraphModel, camera: {x: number, y: number, k: number},
 *   phone: boolean, reduced: boolean, sdk: any, select: (ref: string) => void,
 *   open: (ref: string) => void, now: number, el: HTMLElement,
 *   size: () => {w: number, h: number}, paint: () => void,
 *   setCamera: (camera: {x: number, y: number, k: number}) => void,
 *   fit: (gids?: string[]) => void,
 *   inset: (id: string, sides: {left?: number, right?: number, top?: number,
 *     bottom?: number}|null) => void,
 *   grabKeys: (fn: (event: KeyboardEvent|null) => boolean|void) => () => void,
 *   free: () => {left: number, top: number, right: number, bottom: number},
 *   claimGroups: (on: boolean) => void,
 *   groupBox: (gid: string) => {x: number, y: number, w: number, h: number}|null,
 *   anchor: (ref: string) => {id: string, kind: 'agent'|'project'|'group', x: number,
 *     y: number, rad: number}|null,
 *   armed: Readonly<{kind: 'group'|'project', id: string}>|null,
 *   drag: GraphDrag|null}} LayerCtx  what an item of core.graph_layers gets
 * @typedef {Readonly<{kind: 'agent'|'agents'|'group'|'project', ids: readonly string[],
 *   gid: string|null, at: {x: number, y: number}, target: {kind: string, id: string}|null,
 *   op: string|null, ghost: {x: number, y: number, r: number}|null}>} GraphDrag
 * @typedef {{el: Element, x: number, y: number, sdk: any, event: any,
 *   kind: string, ref?: string, group?: string, project?: string}} DropCtx  what the `drop` of a
 *   drop target gets; `ref`, `group`, `project`: of the nearest `data-ref`, `data-group`,
 *   `data-project` at or above `el`
 */

/**
 * @typedef {{surface: 'list'|'inbox'|'chat'|'tray'|'bulk'|'graph', role: 'owner'|'viewer',
 *   features: {[name: string]: boolean}, via: 'click'|'key', event?: Event|null,
 *   sdk?: any}} ActionCtx
 * @typedef {{id: string, label: string, applies: (card: Card, ctx: ActionCtx) => boolean,
 *   run: (card: Card, sdk: any, ctx: ActionCtx) => void|Promise<void>, icon?: string,
 *   group?: 'open'|'mark'|'manage'|'danger'|'plugin', order?: number, danger?: boolean,
 *   many?: boolean, surfaces?: ('menu'|'tray'|'bulk'|'chat')[], confirm?: string,
 *   zone?: string}} AgentActionItem
 * @typedef {{sdk: any, scope: string, pane: HTMLElement|null, handle: any, count: number,
 *   via: 'key'|'palette', event: Event|null}} CommandCtx
 * @typedef {{id: string, label: string, keys?: string[],
 *   scope: 'global'|'list'|'inbox'|'chat'|'graph'|`page:${string}`, count?: boolean,
 *   palette?: string,
 *   args?: 'text'|'agent'|'theme'|null, group?: string, order?: number,
 *   when?: (ctx: CommandCtx) => boolean,
 *   run: (ctx: CommandCtx, arg?: string) => void|Promise<void>}} Command
 * @typedef {{rel: string, bytes: number, mime: string, name: string}} ServerFile  a file a
 *   plugin's server put on the agent's machine, for `chat.attach`
 * @typedef {{focusComposer: () => boolean,
 *   insert: (text: string, opts?: {focus?: boolean}) => void,
 *   text: () => {value: string, start: number, end: number}, submit: (via?: 'click'|'key') => void,
 *   beforeSend: (fn: () => any) => () => void}} PromptChat  `ctx.chat` of the place
 *   `prompt-action` (the New agent form)
 * @typedef {PromptChat & {attach: (files: ServerFile[]) => void,
 *   openTab: (id: string) => void, scrollToTurn: (id: string) => void}} ChatSlotChat
 * @typedef {{ref: string, card: () => Card|null, sdk: any, phone: boolean,
 *   chat: ChatSlotChat}} ChatSlotCtx  `prompt-action` gets `{sdk, phone, chat: PromptChat}`
 * @typedef {{id: string, place: 'header'|'banner'|'composer-action'|'composer-top'|
 *   'prompt-action'|'tab'|'turn-action', order?: number,
 *   mount: (el: HTMLElement, ctx: ChatSlotCtx) => {update?: (card: Card|null) => void,
 *     destroy?: () => void}}} ChatSlot
 * @typedef {{path: string, page: string, rest: string, turn: string,
 *   query: {[name: string]: string}}} Route  `state.route` of a page's view and `nav.current()`
 * @typedef {string|{url: string}} Icon  a symbol of /static/icons.svg, a text of at most two
 *   characters, or `{url}` of an SVG file among this server's static files
 * @typedef {{id: string, title: string, order?: number,
 *   mount: (el: HTMLElement, ctx: {sdk: any, phone: false}) => {update?: () => void,
 *     destroy?: () => void}}} RailSection  an item of core.rail_sections
 * @typedef {{group: any, project?: any, sdk: any, phone: boolean}} GroupSectionCtx
 * @typedef {{id: string, title: string|((ctx: GroupSectionCtx) => string), order?: number,
 *   mount: (el: HTMLElement, ctx: GroupSectionCtx) => {update?: (ctx: GroupSectionCtx) => void,
 *     destroy?: () => void}}} GroupSection  an item of core.group_sections
 * @typedef {{id: string, place: 'status', order?: number,
 *   mount: (el: HTMLElement, ctx: {sdk: any, phone: boolean}) => {update?: () => void,
 *     destroy?: () => void}}} ShellSlot  an item of core.shell_slots
 * @typedef {{sdk: any, id: string, setState: (patch: object) => void,
 *   close: () => void}} DockApi
 * @typedef {{id: string, title: string, icon: Icon, key?: string, order?: number,
 *   load: () => Promise<(el: HTMLElement, state: {route: Route}, api: DockApi) =>
 *     ViewInstance>}} Dock  an item of core.docks
 * @typedef {{id: string, label: string, icon?: Icon, order?: number, pressed?: () => boolean,
 *   hidden?: () => boolean, run: (event: Event) => void}} GraphControl  of core.graph_controls
 * @typedef {{kind: string, id: string}} GraphFound  what a layer's `hit` answers; a kind other
 *   than agent, project, group or empty is the layer's own
 * @typedef {{id: string, z: number, mount?: (ctx: LayerCtx) => void,
 *   frame: (ctx: LayerCtx) => void, destroy?: (ctx: LayerCtx) => void,
 *   hit?: (ctx: LayerCtx, x: number, y: number,
 *     opts: {purpose: 'press'|'drop'|'menu', exclude?: string}) => GraphFound|null,
 *   tap?: (ctx: LayerCtx, found: GraphFound, event: PointerEvent) => void,
 *   hover?: (ctx: LayerCtx, found: GraphFound|null, event: PointerEvent) => void,
 *   shape?: (ctx: LayerCtx, gid: string) => {x: number, y: number, w: number,
 *     h: number}|null}} GraphLayer  an item of core.graph_layers
 * @typedef {{id: string, place: 'card'|'node'|'chat'|'host', order?: number,
 *   render: (card: any) => {glyph?: string, text?: string|number, tone?: string,
 *     label?: string}|null}} BadgeItem  `host`: render gets a host row
 * @typedef {{nodeR?: number, subR?: number, rhombR?: number, namePx?: number,
 *   nameMax?: number, namesFrom?: number, initialsFrom?: number,
 *   fitMaxK?: number}} LookGraph
 * @typedef {{id: string, label: string, css: string, kind?: 'scheme'|'look',
 *   extra?: string[], light?: string[], dark?: string[], graph?: LookGraph}} ThemeItem
 * @typedef {{id: string, token?: string, preview?: (payload: any) => any}} DragKind  a `token`
 *   `@<prefix>:` lets a message box take the kind, payload `{id, label?}`
 * @typedef {{type: string, title: string, icon?: Icon, multiple?: boolean,
 *   defaultState?: object, load: () => Promise<ViewFactory>,
 *   fleetView?: {label: string, order?: number}}} PanelItem  an item of core.panels
 * @typedef {<T>(fn: () => Promise<T>) => Promise<T>} StepUp  `sdk.stepUp`, since sdk 1.10.0
 * @typedef {{sse?: boolean, plugins?: boolean, before?: (sdk: any) => any,
 *   onLost?: () => void}} StartPageOptions
 * @typedef {{id: string, text: string, files: number, state: 'sending'|'sent'|'failed',
 *   error?: string, at: number}} PendingMsg
 * @typedef {{dir: string, name: string, rel: string, path: string, bytes: number, mime: string,
 *   in_cwd: boolean}} Upload
 * @typedef {{id: number, name: string, size: number, type: string,
 *   state: 'queued'|'uploading'|'done'|'failed', progress: number, error: string|null,
 *   result: Upload|null, thumb: string|null, file: File}} Chip
 * @typedef {{name: string, size: number, mtime: number}} OutboxFile
 * @typedef {{id: string, label?: string, provider?: string, default?: boolean,
 *   denied?: boolean}} ModelInfo
 * @typedef {{ref: string, turn: string, snippet: string, ts: string,
 *   words: string[]}} SearchHit
 * @typedef {{cursor: () => string|null, move: (delta: number) => void,
 *   moveTo: (where: 'first'|'last') => void, page: (dir: 1|-1) => void, open: () => void,
 *   menu: () => void, toggleKids?: () => void, fold?: () => void, foldMode?: () => void,
 *   byGroup?: () => void, pick?: () => void, reply?: () => void,
 *   focusFilter: () => void}} ListHandle
 * @typedef {{ref: () => string|null,
 *   scroll: (how: 'line-down'|'line-up'|'half-down'|'half-up'|'top'|'bottom') => void,
 *   focusComposer: () => boolean, cycleTab: () => void, ownTurn: (dir: 1|-1) => void,
 *   toggleTool: () => void, copyTurn: () => void, find: () => void,
 *   findNext: (dir: 1|-1) => void, answer: (digit: number, via: 'key') => boolean,
 *   menu: () => void}} ChatHandle
 */

export {};
