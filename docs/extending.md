# Extending the program

Every part of the base, built-in ones included, adds itself through the same public points. A plugin does the same.
The exact shapes are in [interfaces.md](interfaces.md).

## Contributors

A contributor is an object with `id`, `owner` and `register(api)`, and optionally `requires` and `optional`, the owners
it needs or can use. `owner` is `core` for the base and the plugin's id otherwise; it is the namespace of everything the
plugin defines. `register` only declares things. Its `api` has:

- `points.define(name, item_type, key=...)` and `points.contribute(name, item)`: named lists that anyone may add to.
  A plugin `p` defines only points named `p.*`; the base's are `core.*` (routes, commands, card fields, workers,
  assets, harnesses, settings, rate categories and more).
- `services.provide(name, obj, version=...)`: an object other contributors can `require`, with a version range.
- `bus`, `settings`, `log`, `paths`, `clock`, `actor`, `store(name)`, `journal()`.
- `on_ready(fn)`: `fn(booted)` runs once everything is registered. Services and points can be read from then on.

## Start-up and failure

Contributors are ordered by `requires` and `optional`. All points are defined first, then services are provided, then
items are contributed, so the order of a plugin and whatever extends it does not matter. After that the registry is
frozen until the process ends.

A plugin that raises, or contributes something that is refused, is marked `failed`, and whatever requires it is
`skipped`; the rest starts normally. A failing part of the base stops the program. `orberad doctor` prints the report.

## Feeding contributors in

Installed plugins are fed in by the program. While developing a part that has no manifest, name it as a `module:attr`
entry (`ORBERAD_CONTRIB` is for development only), either in the config file

```toml
[plugins]
extra = ["my_extension:CONTRIBUTOR"]
disabled = ["some-owner"]
```

or in `ORBERAD_CONTRIB`, comma-separated. `attr` may be a contributor, a list of contributors, or a callable returning
either; the module must be importable (`PYTHONPATH`). `disabled` skips an owner and everything that requires it.

**Importing an entry runs its code with your rights.** Naming one is the same trust as installing a program. Only your
environment and your config file can name entries; nothing from a request, a repository or the network can.

## Keep start-up cheap

Every command boots the contributors, so `register` should import nothing heavy. Give route handlers and command targets
as lazy strings: `orberad.kernel.lazy.lazy("package.module:function")` imports on first call, and a command's
target is `"package.module:object"`, imported only when that command runs. A command target has `configure(parser)` and
`run(args, out)`; `args` also carries `json` and `booted`.

## The browser side

A bundle of static files is contributed to `core.assets`; its entry modules export `register(sdk)`. The page imports
them in start-up order, and they add to JavaScript points such as `core.pages` (an entry of the navigation with a lazy
`load`) and `core.badges` (a mark on cards). Import the SDK from `@orberad/sdk`. Text from agents goes into the page only
as text nodes (`sdk.ui.text`), never as HTML.

A command gives a plugin a key, a line in the keyboard help and, with `palette`, a word in the command palette:

```js
export function register(sdk) {
  sdk.points.contribute('core.commands', {
    id: 'sample.hello',
    label: 'Say hello',
    keys: ['g y'],
    scope: 'global',
    palette: 'hello',
    group: 'Other',
    run: () => sdk.ui.toast('Hello'),
  });
}
```

`core.group_actions` adds to the menus of groups and projects in the same way, `core.drop_targets` takes what is
dragged inside the page, and `sdk.dnd.start` starts such a drag.

The browser also carries local events between its parts (never sent to the server), such as `shell.help`, `shell.pane`,
`filter.set`, `list.ended`, `composer.attach` and `answer.digit`; their shapes are in
[interfaces.md](interfaces.md).

## The sample extension

`tests/sample_ext/` is a complete example in three parts, and the tests run it.

- `a.py` (owner `sample-a`) defines the point `sample-a.greetings`, contributes one greeting, provides the service
  `sample-a.greeter`, adds the routes `GET /api/x/sample-a/hello` and `GET /api/x/sample-a/pixel.png` (an image shown
  inline, `Response.inline`) and an asset bundle that asks for the microphone (`permissions`). A plugin's routes live under
  `/api/x/<owner>/` or `/x/<owner>/`.
- `static/a/page.js` adds a page that shows what the route answers.
- `b.py` (owner `sample-b`, `requires = ("sample-a",)`) contributes another greeting to the first plugin's point, uses
  its service after `on_ready`, and adds a card field (shown as `card.x["sample-b"]`), the command `orberad sample-b`, a
  fleet tool and a second bundle.
- `static/b/badge.js` adds a badge to cards that carry the field.
- `c.py` (owner `sample-c`) stands alone: a timeline kind, a notification kind and a channel.

No part changes a file of the base, and without them nothing of them remains. Try it from a clone:

```
PYTHONPATH=tests ORBERAD_CONTRIB=sample_ext.a:CONTRIBUTOR,sample_ext.b:CONTRIBUTOR orberad sample-b hello alice
```

## Panels, timeline kinds, notification kinds and channels, workspace templates

`tests/sample_plugin/` is a plugin that brings one of each, laid out as [plugin-authors.md](plugin-authors.md) says. No
file of the base knows it; its tests run it in a real browser, and without it.

A **panel** is an item of the JavaScript point `core.panels`. Its factory gets the element, the saved state and an api
with `sdk` and `setState`; it can be added to any workspace, moved and saved. A server-side `PanelType` with the same
name checks what is saved:

```js
sdk.points.contribute('core.panels', {
  type: 'tally.counter', title: 'Counter', icon: 'plus', multiple: true,
  defaultState: { n: 0 }, load: async () => counter,
});
```

```python
add("core.panel_types", PanelType("tally.counter", panel_state))  # raises ValueError
```

A **timeline kind** puts journal events of its name on the timeline, with a glyph and the fields its schema names:

```python
add("core.timeline_kinds", TimelineKind("x.tally.count", FIELDS, glyph="T", retention="short"))
api.journal().append(Event("x.tally.count", {"n": 3}, scope="box1/claude-0a1b2c3d"))
```

A **notification kind** is a switch on each device's Notifications page; a **channel** delivers notes. A
`NotifyChannel(id, send, per_device=...)` is called once per device or once per note, and gets the notes of every kind.
It cannot answer a prompt. The service `core.notify` raises a note from inside the server:

```python
add("core.notify_kinds", NotifyKind("tally.ping", "Tally counted"))
add("core.notify_channels", NotifyChannel("tally.log", keep))
booted.services.get("core.notify", ">=1,<2").note("tally.ping", "Counted to 3", ref=ref)
```

A **workspace template** (`core.workspace_templates`) is what "New" in the list of workspaces starts from. `build`
returns a tree of panes; one panel is `{type: 'panel', id, panel, state}`, where `id` is `p-` and 6 to 12 of `a-z` and
`0-9`, and two panes side by side are `{type: 'split', dir: 'h'|'v', ratio, a, b}`.

## Plugins

A plugin that others can install is a directory with a manifest; [plugin-authors.md](plugin-authors.md) says how to
write one and [plugins.md](plugins.md) how people add and remove them.
