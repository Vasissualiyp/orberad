# Writing a plugin

A plugin is a directory with a manifest and a Python package. It adds itself to the program through the same public
points as the built-in parts: [extending.md](extending.md) describes them and [interfaces.md](interfaces.md) has their
exact shapes. How people add and remove plugins is in [plugins.md](plugins.md).

A plugin is code that runs with all the rights of the person who installs it. Nothing sandboxes it.

## Start from the template

```
orberad plugin new demo
orberad plugin check ./orberad-demo
orberad plugin add ./orberad-demo --yes
orberad demo hello alice
```

`new ID [DIR]` writes `./orberad-<id>` unless a directory is given, and refuses one that is not empty. It runs no
`git init`. The last command needs no restart; a running web server does, to show the page. Here the plugin is
**linked**: what is in `./orberad-demo` is what runs.

## From a new plugin to a published update

This is the whole way, as the person who installs your plugin goes it. It needs `git`, with your name and address set,
and a person at a terminal: `orberad` refuses to add or update plugins for an agent. The first line keeps your own set-up
out of it.

```sh
export ORBERAD_HOME="$(mktemp -d)"      # a scratch set-up; leave this line out to install for real
cd "$(mktemp -d)"
orberad plugin new demo
cd orberad-demo
orberad plugin check .
git init -b main
git add -A
git commit -m "demo 0.1.0"
git tag v0.1.0
git init --bare -b main ../orberad-demo.git       # stands for the repository you publish to
git push ../orberad-demo.git main v0.1.0
orberad plugin add "file://$(cd .. && pwd)/orberad-demo.git"
orberad demo hello alice
```

`add` shows what the plugin declares and asks; answer `y`. It prints `Hello, alice`. To see the page, run
`orberad web serve`, open the link it prints and choose Demo, or More and then Demo on a phone.

Now publish a new version and update to it. Raise `version` in `plugin.toml`, change what the plugin does, commit,
tag and push:

```sh
sed -i 's/version = "0.1.0"/version = "0.2.0"/' plugin.toml pyproject.toml
sed -i 's/Hello/Howdy/g' src/orberad_demo/plugin.py tests/test_plugin.py
git commit -am "demo 0.2.0"
git tag v0.2.0
git push ../orberad-demo.git main v0.2.0
orberad plugin update demo --check
orberad plugin update demo
orberad demo hello alice
```

`--check` shows `Update:   0.1.0 ... -> 0.2.0` and changes nothing; `update` shows it again, asks, and then
`hello` prints `Howdy, alice`. A running web server needs `orberad web restart` to take it up.

The plugin was added without a ref, so `update` follows the repository's default branch. One added as
`...orberad-demo.git@v0.1.0` stays on that tag until `orberad plugin update demo --ref v0.2.0`.

The template is a whole, working plugin:

| In it | What it shows |
|---|---|
| `GET /api/x/<id>/hello` and `GET /x/<id>/` | a route that answers data, and a page of its own |
| the command `orberad <id>` | `hello NAME` |
| the fleet tool `<id>_hello` | a tool agents can call |
| a settings schema | one string, `greeting` |
| `static/page.js` | an entry of the web page's navigation that shows what the route answers, on phones too |
| `.gitignore` | keeps byte code out of git: `add` refuses a repository that holds any |
| `tests/` | boots the plugin, calls the route, the command and the tool, and checks the contract |

## Layout

```
plugin.toml                       the manifest
LICENSE                           or LICENSE.md, COPYING
README.md
pyproject.toml
.gitignore                        at least __pycache__/: loading a plugin writes byte code into its directory
src/orberad_<id>/__init__.py         the entry; `-` in the id becomes `_` in the package name
src/orberad_<id>/static/             files of the web page
tests/
```

The loader puts `src/` at the end of the module path and imports from there; nothing is built or installed. `src/`
holds only your package: a plugin with anything else there (a `json.py`, a copy of a library) is not loaded. No
symlinks, no submodules and no file over 10 MB.

## The manifest

```toml
manifest = 1                       # int, required, must be 1
id = "sample"                      # required, ^[a-z][a-z0-9-]{0,39}$, not reserved
name = "Sample"                    # required, 1-60 chars
version = "0.1.0"                  # required, MAJOR.MINOR.PATCH digits only
description = "One plain sentence."  # required, <= 200 chars
license = "AGPL-3.0-or-later"      # required, SPDX expression text, <= 80 chars
homepage = "https://example.com/"  # optional, https URL

[requires]                         # required table; core required
core = ">=1,<2"                    # range over the interface version (orberad.INTERFACE_VERSION)
homebox = ">=0.2,<1"               # other keys: plugin ids -> range over their manifest version

[optional]                         # plugin ids -> range ("" = any); used when present
voice = ""

[python]
dependencies = []                  # PEP 508 strings, <= 30, each <= 200 chars

[system]
commands = []                      # entries: "tmux" or {name, reason, check?, optional?}
services = []                      # entries: "Home Assistant" or {name, reason, setting?, optional?}

[entry]
python = "orberad_sample:contributor" # required; module must be orberad_<id with _> or a submodule
node = "orberad_sample.node:contributor"  # optional; standard library only

[uses]                             # optional, declared by the author, NOT enforced
network = ["api.example.com"]      # arrays of strings, each <= 120 chars, <= 20 entries
files = ["~/notes"]
programs = ["tmux"]
```

- Reserved ids: `core`, `unknown`, `fixture`, `web`, `orberad`, `plugin`, `plugins`, `extra`, `disabled`,
  `paths`, `indexes`, `python`, `trial_timeout_s`, `import_warn_s`, `sample-a`, `sample-b`.
- A range is comma-separated clauses with `>=`, `<=`, `==`, `>` or `<` and `MAJOR.MINOR[.PATCH]`; `""` or `"*"` is any.
- An unknown top-level key or an unknown key in `[uses]` is an error in `check` and a warning at load.
- A command has `name` (looked up on PATH) and `reason` (at most 120 characters). `check` is an argv, run without a
  shell, with a 5 second limit and only after the person agreed; exit 0 means usable. A plain string is a required
  command with no reason.
- A service has `name` and `reason`; `setting` names a key of your settings that must not be empty. A service is only
  text: the base never probes a network address.
- `[python] dependencies` takes no options and no direct URLs.

## The entry and the owner

`[entry] python` names a contributor, a list of contributors, or a callable returning either. Each has `id`, `owner`
and `register(api)`. `owner` must be the manifest's `id`; `requires` and `optional` come from the manifest.

```python
class Plugin:
    id = owner = "demo"

    def register(self, api):
        ...


def contributor():
    return Plugin()
```

`register` only declares things, and every command boots it: import nothing heavy there. Give handlers and command
targets as lazy strings. A plugin that raises is marked `failed`, what requires it is `skipped`, and the rest starts.
A plugin that takes long to load is named on standard error.

`register` and `on_ready` must have no lasting effects: `add`, `enable` and `check` run them in a trial boot with the
real state directory, also when the change is then refused.

## What a plugin adds

| Thing | How | Naming rule |
|---|---|---|
| route | `Route(method, path, handler, Policy(role=...))` to `core.routes` | under `/api/x/<id>/` or `/x/<id>/` |
| command | `CliCommand(name, help, "package.module:object")` to `core.cli` | `<id>`, `<id>-...` or a free word that the README names |
| fleet tool | `McpTool(name, schema, handler)` to `core.mcp_tools`, `orberad mcp` loads the node entry (`[entry] node`) where there is one, else the main entry | `<id>_...` |
| settings | `SettingsSchema(owner, "server", schema)` to `core.settings` | your id as owner |
| audit line | `api.audit("disable", target=name)` when a command or worker changes something: action `x.<id>.disable`; core says who. Fleet tools and node operations write no line. A route says `Policy(audit=..., audit_target="name")` instead | |
| terminal elsewhere | `terminal(host, argv)` of a `core.transports` item: the argv that opens `argv` there in a terminal; optional | |
| web files | `AssetBundle(owner, directory, entries=("page.js",))` to `core.assets` | keep them inside the package |
| timeline kind | `TimelineKind("x.<id>.<name>", schema, glyph="P", retention="normal")` to `core.timeline_kinds`: journal events of that name show on the timeline as that glyph (up to 2 characters), and in words with the schema's fields | `x.<id>.<name>` |
| notification kind | `NotifyKind("<id>.<name>", title, default=True)` to `core.notify_kinds`: a kind each device can turn off; raise one with the service `core.notify` | `<id>.<name>` |
| notification channel | `NotifyChannel("<id>.<name>", send, per_device=False)` to `core.notify_channels`: `send(note, target)` delivers; it cannot answer a prompt | `<id>.<name>` |
| person channel | `PersonChannel("<id>.<name>", title)` to `core.person_channels`: a chat in which the owner reads and answers prompts, see "Answers from your own chat" | `<id>.<name>` |
| panel | an item of the JavaScript point `core.panels`: a tile of workspaces' Edit mode ([extending.md](extending.md)) | `<id>.<name>` |
| panel state | `PanelType("<id>.<name>", check)` to `core.panel_types`: `check(state)` returns the state to save or raises `ValueError` | `<id>.<name>` |
| workspace template | an item of the JavaScript point `core.workspace_templates`: what a new workspace can start as | `<id>.<name>` |

A command target has `configure(parser)` and `run(args, out)`. A tool handler is `handler(args, caller)`.

The settings schema is a JSON schema object, and it is what the Settings page can edit:

```python
schema = {
    "type": "object",
    "properties": {"greeting": {"type": "string", "default": "Hello", "title": "Greeting"}},
}
api.points.contribute("core.settings", SettingsSchema("demo", "server", schema))
```

`api.settings` is your `[plugins.<id>]` section of the config files, overlaid with what was changed in the web page.
Defaults of the schema are not filled in: read with `api.settings.get("greeting", "Hello")`. Without a schema nothing is
editable in the page; the Plugins page says that the settings are in config.toml when the person has a
`[plugins.<id>]` section or a service of yours names a setting. Every setting of a plugin that contributes a login
provider can be changed in the config files only, and the page shows it read-only: keep secrets and who may sign in
there. `api.store(name)` keeps your own state under `<state>/plugins/<id>/`; never write into your
own tree, its files are read-only when installed.

In the web page, put text from agents or the network in only with `sdk.ui.text`, never as HTML.

A page or dock of yours with a message box at its bottom says so with the attribute `data-bottom-box` on that
element: a phone's toasts then stand under the header, not over it.

A route of yours with `step_up=True` in its policy is refused until the person has lately shown that it is them. Give
it to every route that adds or ends a way to act on agents. Wrap the call in `sdk.stepUp` (since sdk 1.10.0,
`requires.core = ">=1.18,<2"`): it asks "Confirm it is you" and calls once more. Your code sees no password or code, and
a person who cancels is not an error to report:

```js
try {
  await sdk.stepUp(() => sdk.api.post('/api/x/demo/link', {}, { via: 'click' }));
} catch (error) {
  if (error.code !== 'step_up') sdk.ui.toast(error.message, { tone: 'error' });
}
```

## Checking

`orberad plugin check PATH` reports errors and warnings: the manifest, the layout, symlinks and large files, the entry
module, and a trial boot in a child process. Errors must be fixed; a missing `README.md`, `tests/` or `pyproject.toml`
is a warning. `orberad plugin check ID` does the same for an installed plugin and compares its files with what was
installed.

## Testing

Add `"orberad.testing.homeguard"` to `pytest_plugins` to have every process your tests start checked for a home
that is not temporary (contract 2.1); a `tests/homeguard.py` of your own may stay beside it. In your own code use
`kernel.paths.expand_user` and `account_home`, never `os.path.expanduser` or `Path.home()`: without `HOME` those give
the real account's home.

Your `tests/conftest.py`:

```python
pytest_plugins = ["orberad.testing.isolation"]
```

Run them in your plugin's directory with `python -m pytest -q`. That `python` must have `orberad` and `pytest`
(`pip install -e "path/to/orberad[dev]"` in a virtual environment gives both).

Every test then has its own `ORBERAD_HOME` and `HOME`, stubs instead of `ssh`, `tmux` and the harnesses, and loopback
connections only. `orberad.testing.plugins` has:

| Helper | Does |
|---|---|
| `contract(tree, beside=())` | returns what is wrong with the plugin; `[]` when nothing is. `beside`: the trees it requires |
| `boot_with(tree)` | boots the base and the plugin in this process |
| `report_of(booted, id)` | the plugin's line of the boot report: `status` and `reason` |
| `fixture_server(tree)` | a real web server over a made-up fleet with hostile texts (`--hostile`); `server.session` is paired as owner, which uses up `server.pair_link` (see below) |
| `home_with(tree, linked=False)` | an `ORBERAD_HOME` that has the plugin, for running `orberad` itself |
| `make_tree(root, id, ...)` | writes a minimal plugin, for example one you depend on |
| `git_repo(tree, bare)` | commits a tree to a bare repository and returns the commit |

`tree` is the directory with `plugin.toml`; several may be given to `boot_with`, `fixture_server` and `home_with`.

```python
from pathlib import Path

from orberad.testing import plugins

TREE = Path(__file__).resolve().parent.parent


def test_contract():
    assert plugins.contract(TREE) == []


def test_hello():
    with plugins.fixture_server(TREE) as server:
        assert server.session.get("/api/x/demo/hello").json() == {"hello": "demo"}
```

A pairing code works once. A browser test gets a link of its own from the session, which may make one in its first ten
minutes: `server.session.post("/api/pair", {"via": "click"}).json()["link"]`.

`contract` boots the plugin alone; name the plugins it requires as `contract(TREE, beside=[other_tree])`.
`testing.twohosts` and `testing.fakessh` (two machines on one) need core from a checkout, as above: the wheel leaves out
the part that stands in for `sshd`, and without it the other machine believes no person.
Each test starts without the `agents.records.context()` of the one before. A browser test that needs launch
arguments (a made-up camera) passes them as `testing.browser.browser_page(..., launch={"args": [...]})`.

## Versions

`version` is semantic: raise MAJOR when you remove or change something others use (a route, a tool, a point, a service,
a setting, a stored format), MINOR when you add, PATCH for fixes. Other plugins write ranges over it.

`requires.core` is a range over the interface version of the base, `orberad.INTERFACE_VERSION`. The base raises
MINOR for additions and MAJOR for anything that can break you, so `>=1.5,<2` means: needs what 1.5 added, works until
the next break.

## Extending another plugin

`tests/plugins_samples/` in the base's sources has such a pair: `good` defines a point and `extender` adds to it.

Put its id and a range in `[requires]`. Then you may contribute to the points it defines (`<its id>.<name>`) and, after
boot, use its services:

```python
def find(booted):
    self.greeter = booted.services.require("sample.greeter", ">=1,<2")


api.on_ready(find)
```

If it is only nice to have, put it in `[optional]`: a contribution to a point that is not there is then ignored, and
`booted.services.get(...)` answers None. You may define points only under your own id.

## Answers from your own chat

A plugin with a chat of its own can let the owner answer a waiting prompt there. It never gets a person's `Actor`, and
core takes none from it: it gets a handle bound to its own channel, and core does the answering (contract 10.11; set
`requires.core = ">=1.16,<2"`). For an agent of another machine, that machine lists your channel too and believes the
request only over SSH ([hosts.md](hosts.md#who-may-answer-from-another-machine)); a refusal there is a `Refused` whose
text says why and what to do: show it in your chat as it is.

```python
class Plugin:
    id = owner = "sample-chat"

    def register(self, api):
        self.api = api
        api.points.contribute("core.person_channels", PersonChannel("sample-chat.owner", "Sample chat"))

    def chat(self):  # call it when a message comes, not in on_ready
        return self.api.person_channel("sample-chat.owner")
```

`orberad mcp` and `orberad node call OP` load your plugin too and have no channels: there `person_channel` is refused
(`unsupported`), and an `on_ready` that fails marks your plugin as failed. Below, `chat` is the handle.

1. **Link.** The owner gets a code from `POST /api/channels/sample-chat.owner/code` (your page sends it, after the
   passkey or password step) and types it in the chat. `chat.redeem(code, subject, name)` gives a `Device`; keep its id.
   `subject` is the chat's own id at your service. `chat.code()` in a command of yours makes a code too, whose chat can
   read and write but never answer.
2. **Each message of the person:** `chat.seen(device_id, subject)`, None when the link ended. Before you send something
   to the chat, `chat.linked(device_id, subject)` asks the same without counting as use.
3. **A prompt.** `prompt = chat.prompt(ref)`: show `prompt.text`, `prompt.input` and `prompt.options` as they are, and
   offer buttons only if `chat.may_answer(device_id) == ""`. A `permission` must also be `prompt.whole` (the word speaks
   of permissions only; a `question` is answered without it), and a `screen` menu is answered on the page only. Keep
   `prompt.digest` and `prompt.since`.
4. **A tap.**

```python
try:
    chat.answer(device_id, subject, ref, shown=digest, expect_since=since, choice="1", label="Yes")
except Refused as error:
    if error.code != "stale":
        raise
    show_again(error.prompt)   # what the agent asks now, or None
```

Call the handle from your own code only, and take no choice for the owner. The owner must list your channel in
`[agents] answer_from` of config.toml, or nothing is answered. A linked chat can answer a prompt and nothing else: it
cannot kill, delete, send by force, trust or change settings.

Plugins run in core's process and could call its inner functions or change its code, so this protects against agents,
other processes and mistakes, not against a malicious plugin the owner installed. A process of the same user that pairs
a browser or writes core's files is not held by it.

## What a record proves

An agent can start agents, so most of what a record says is a claim. Give rights (a tool that reads or changes
something, a message sent in a person's name) only from these two, together with your own store:

| Field | Who can set it | Use it for |
|---|---|---|
| `record.started_by == "person"` | core: a signed-in device's click or key in the web | what that person asked for with this start, on this machine |
| `record.started_by == "plugin:<your id>"` | core: your own code started it (perhaps for an agent: see `spawned_by`), with the surface `plugin:<your id>` | what your store holds about this start, on this machine |
| `started_by` `"cli"`, `"agent"`, `"unknown"`, `""` | a command line not seen inside an agent is no proof of a person; `""` is from before 1.14 or a found agent | nothing |
| `refs`, `origin` | the starting surface; a command line outside agents; an agent not at all, except through a plugin's code | showing and finding, never rights |
| `spawned_by` | core; `"unknown"` for an agent nobody can name, `None` is not "a person" | showing who started whom |
| `handoff_from`, `handoff_to`, `duplicate_of` | core, and any agent may ask for a handoff | links, never passing a right on |

On another machine a start you or a person asked for is `"cli"` (or `"agent"`): it arrives there as a command line. Keep
the ref your start returned in your own store. Never decide from `refs`, `origin`, `spawned_by` or `handoff_from` alone. A card has `started_by` too. Set
`requires.core = ">=1.14"` to rely on it, and `">=1.19"` to rely on `"person"` for a start from the New form.

**Changed in 1.19:** `POST /api/new` wants the mark of a person's click or key press (`via`, or the header
`x-orberad-via`); without it the answer is 403 `human_only`, "this needs a click or a key press". A test of yours that
posts to it adds `"via": "click"`.

When your plugin starts an agent for an agent, pass the actor that names it and set `origin` and refs in your own
namespace (`<id>`, `<id>_...`); refs that no installed plugin's namespace holds pass too. Another plugin's namespace
is refused (`inside_agent`). The namespace is told from your package's name, `orberad_<id>` (contract 8.4), or from the
surface `plugin:<id>`, which a start from a thread of yours needs. Refs you take from an agent's text are that agent's
claims: do not pass on keys in your own namespace.

If you ask people to tag their starts with `orberad new --ref my-tag=7`, say that this works on a command line outside any
agent only: inside one every ref is refused.

## Other machines

`[entry] node` names what runs for this plugin on a machine reached over SSH and in the fleet tools' process. It must
use the standard library only; node operations are named `<id>.<op>`. Without it the main entry is used, except on a
machine that runs the program from an archive, where the plugin is then not loaded.

## Python packages

Avoid them. All enabled plugins share one set of packages beside the base's own, so two plugins can ask for versions
that cannot both be had, the base's versions always win, and machines that run the program from an archive cannot load
a plugin that needs any. They are installed as ready-made wheels only (nothing is built on the person's machine), so
ask only for packages that publish them, with no URL and no tool option. Never put a copy of a package in your tree.
At boot only the names are checked, not the versions.

## Publishing

A plugin is published as a git repository with `plugin.toml` at its top, a licence file, and tags `vX.Y.Z` that match
the manifest's `version`. An index is a git repository with an `index.toml` that lists plugins:

```toml
index = 1

[[plugin]]
id = "sample"
name = "Sample"
description = "One plain sentence."
url = "https://example.com/orberad-sample.git"
```

`tags` and `license` are optional. An index gives names and addresses, not trust.

To try your repository as a person would, with a temporary `ORBERAD_HOME`:

```
ORBERAD_HOME=$(mktemp -d) orberad plugin add "file:///path/to/repository.git"
```

An installed tree holds what git holds: no symlinks, submodules, byte code (`__pycache__`, `*.pyc`) or names that
differ only in case. `orberad plugin push ID HOST` copies only `plugin.toml`, `LICENSE*` and `src/**/*.py` to another machine: a
`[entry] node` must work with those alone, and it gets no trial there.

Before anything is added, the person is shown a notice built from your manifest alone, without running your code: id,
name and version, where it comes from, what it requires, its Python packages, commands and services with their reasons,
what `[uses]` says (marked as your word, not checked), the `check` each command runs, and a warning that a plugin
can do anything they can. Write the
reasons for the person who reads them.
