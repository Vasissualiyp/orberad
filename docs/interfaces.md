# Orberad interfaces

Interface version **1.19**. This document is the contract between the parts of the base and between the base and its
plugins. Code blocks marked `# file: <path>` are normative declarations: the named file holds exactly these classes,
fields, defaults and signatures (after `ruff format`). Prose under them is normative too.

Status markers:

- **[available]**: implemented and covered by tests in this repository.
- **[planned]**: frozen shape, not implemented yet. Python callables raise `NotImplementedError("planned: <what>")`, HTTP
  routes answer `501 {"error": "planned: <what>", "code": "planned"}`, and the fixture backend (section 16) serves them.
- `fixture` (only in the table of section 13): the route is available, but so far only the fixture backend does what it
  asks; the real backend answers `planned`.

Changing anything here follows section 18.

Contents: 1 conventions · 2 packages and import rules · 3 files, sockets and environment · 4 kernel · 5 model ·
6 harnesses and the hook entry · 7 tmux · 8 agents · 9 machines, groups, timeline, workspaces · 10 login and sessions ·
11 web: routes, policies, requests, pipeline, backend · 12 server-sent events · 13 HTTP API · 14 `@orberad/sdk` ·
15 CLI · 16 fixture backend · 17 core extension points · 18 versioning.

---

## 1. Conventions

| Thing | Rule |
|---|---|
| Time | ISO-8601 UTC with offset, `2030-01-01T12:00:00.123456+00:00` (`kernel.clock.iso()`); durations in seconds (float); epoch seconds only where a field says `_at: float` |
| Host name | `^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`; this machine's name is `ORBERAD_HOST_NAME`, else `[instance] host_name` in config, else the short system host name (text before the first `.`) |
| Harness kind | `^[a-z][a-z0-9_]{0,15}$` (`claude`, `codex`, `opencode`, `fake`) |
| Agent key | `^[a-z][a-z0-9_]{0,15}-[A-Za-z0-9_.-]{1,64}$`, never containing `..`. Agents started by the base get `<kind>-<12 lowercase hex>`; agents found otherwise (planned) get `<kind>-<session id>` or `<kind>-tmux<server pid>-<pane number>` |
| Agent ref | `host/key`. Resolvers also accept a bare key, a sid and a name (`host/name`, the name, or a unique prefix of 3 or more characters) |
| sid | first 6 hex digits of `sha1((host + key).encode())`: a short display id |
| Group id | `g-<slug>`, slug `[A-Za-z0-9_.-]{1,64}`; never reused |
| Project id | `p-<slug>` |
| Plugin / owner id | `^[a-z][a-z0-9-]{0,39}$`; `core` is the base |
| Event name | `^[a-z][a-z0-9_-]*(\.[a-z0-9_-]+)+$`; base names start with a base area (`agent.`, `group.`, ...), plugin names with `<plugin id>.` |
| JSON | UTF-8, objects only at the top level of a request or response body. The JSON form of a declared dataclass is `model.codec.to_dict(obj)` (5.2): field names are identical in Python, JSON and JavaScript |
| Open field `x` | every object a plugin may annotate (record, card, group, project, workspace, event data, device, fleet) has `x: {<plugin id>: <value>}`. Core never interprets it and keeps unknown keys of `x` and of the object on every write |
| Text caps | record `task` 80, `attention` 500, `last_prompt` 500, `last_output` 800 characters; card `title` 120, `attention` 160; journal strings 500 |

## 2. Packages and import rules

```
src/orberad/
  kernel/    paths config store journal bus points services api boot contrib corepoints redact text clock log errors
             types lazy workers
  model/     agent turns actions fleet history lifecycle (types re-exports them all)
             codec ids state records card                               -> kernel
  tmux/      server panes keys capture                                  -> kernel
  harness/   base registry claude/ fake/                                -> model tmux
             screen prompts jsonl turns tools codex/ opencode/
  agents/    records resolve rails start send peek stop lifecycle rates -> harness
             answer watch contrib
             handoff duplicate brief models names revive discover worktree attach search sessions grep
             uploads outbox choices gitx results
  hook.py    the harness hook entry                                     -> kernel model harness only
  hosts/     inventory transport node fleet route sweep projects        -> agents          [available]
  groups/    args ops projects store hub rules join contrib             -> hosts           [available]
  timeline/  journal derive dbfile index query lanes titles retention remote replies node groupmap contrib -> groups  [available]
  notify/    kinds transitions policy store webpush send contrib        -> kernel model    [available]
  workspaces/ tree store hub contrib                                    -> kernel model hosts  [available]
  auth/      types sessions pairing login identities csrf ratelimit audit exposure runtime setup
             stepup tailscale challenges passkey password totp               -> kernel model
  mcp/       server schema identity results tools writes cmd contrib -> groups timeline [available]
  web/       app http pipeline/ listeners sse assets render backend routes/ static/    -> all above except mcp
  tui/       app views actions                                          -> all above except web mcp [planned]
  cli/       main + one module per command group                        -> all above except web tui mcp
  plugins/   manifest lock loader status ops lint scaffold trial contrib  -> kernel          [available]
             gitsource gitsafe gittree install installcmd notice asking pyenv pydeps safe index push
                                                                                            [available]
             manager (the service of the web page)
  testing/   reusable test helpers and contract suites                  -> anything
  builtin.py the list of built-in contributors, in order                -> anything
  entry.py   the `orberad` program: boot, then the command line             -> anything
  __main__.py  `python -m orberad`                                 -> entry
```

Rules, enforced by `tests/test_imports.py` (static, AST based):

1. Order: `kernel < model < tmux < harness < agents < hosts < groups < timeline`. A package imports only packages before
   it in this order. `notify` imports `kernel model`; `auth` imports `kernel model`; `workspaces` sits beside `groups`
   and imports `kernel model hosts`; `web`, `cli` and `mcp` may import it. `mcp` imports everything up to
   `timeline`, and `workspaces` and `auth`; `web` imports everything except `tui cli mcp`; `tui` everything except
   `web cli mcp`; `cli` everything except `web tui mcp`. `plugins` imports only `kernel`; `cli`, `web`, `testing`,
   `builtin` and `entry` may import it. Core runs git only through `agents.gitx`, which `plugins` may not import:
   `plugins/gitsafe.py` is the one place of `plugins` that runs git, with its own protections (19.8). One exception to
   "only `kernel`": `plugins.push` imports `hosts.node`, inside the function that sends, because `plugin push` has to
   reach another machine and nothing else in `plugins` does.
2. `web`, `tui`, `cli` and `mcp` never import each other statically. A surface reaches another only through lazy import
   strings contributed to `core.cli` (section 17), so `orberad web serve` is a command contributed by `web`.
3. Third-party imports: `web` may import `starlette`, `uvicorn` and `segno`, but of its modules only `web/app.py` and
   `web/listeners.py` import Starlette or uvicorn; `auth` may import `cryptography` and `fido2`; `cli` may import
   `segno`; `tui` may import `textual`; `notify` may import `cryptography`, only inside the functions that need it.
   Of `plugins` only `plugins/pydeps.py` may import `packaging`. Every other package and module, including
   `hosts/node`, is standard library only.
4. `hook.py` imports only `kernel`, `model` and `harness.base`/`harness.registry`; the registry imports exactly one
   harness module lazily.
   A harness package never imports another harness package; what harnesses share is in `harness.screen`
   (menus, limits, the menu driver), `harness.prompts` (the screen rules and menu answers of Claude Code and Codex,
   and `hooked(rec)`: whether a first hook has reported), `harness.jsonl`, `harness.turns` and `harness.tools`.
5. `agents.rails` imports nothing from `agents` except `agents.records` (it is a leaf that others call).
6. No surface imports `builtin` or `entry`, with one exception: `web/serve.py` imports `builtin`, because the server
   boots its own contributors.
7. `orberad node call` and `orberad mcp` boot only `builtin.light_contributors`, which must stay standard-library-only so
   that both also run from the node archive. This is tested. `Timeline` and `Workspaces` are among them. The modules
   of `plugins` that run at boot (`manifest lock loader pyenv safe status contrib`) are standard library only.
8. `timeline.query` and `timeline.lanes` are functions of the package, although modules of the same names lie beside
   them: names of those modules are imported as `from orberad.timeline.lanes import ...`.

The kernel itself hands out `Event` (journal, tailer, bus) and `Actor` (`Api.actor`), so both are declared in
`kernel/types.py`. `model.types` re-exports them with every other declared type; it is the name most code imports from.

### 2.1 Test isolation [available]

`orberad.testing.isolation` is a pytest plugin. This repository's `tests/conftest.py` and a plugin's conftest load it
the same way, with exactly `pytest_plugins = ["orberad.testing.isolation"]`. It gives every test:

- `isolated` (autouse, yields the `ORBERAD_HOME` path): its own `ORBERAD_HOME`, `HOME` and `XDG_{CONFIG,DATA,STATE,CACHE}_HOME`
  under `tmp_path`, `ORBERAD_HOST_NAME=box1`, no `ORBERAD_*`, `TMUX` or `TMUX_PANE` from outside, and the failing stubs
  first on `PATH` with `ORBERAD_TMUX_BIN` set to the tmux stub. After the test it kills a tmux server on the
  program's instance socket. Since 1.15 a record context that was built from the environment is dropped before and
  after each test (`agents.records.forget()`; one given to `records.use` stays).
- `orberad_stubs` (session): the directory of the stubs, generated once per session under pytest's temporary directory
  (`write_stubs(directory)` writes them anywhere). Each of `STUB_TOOLS` (`ssh tmux tailscale claude codex opencode curl`)
  prints `blocked in tests` and exits with `STUB_EXIT` (97).
- A network guard (session, autouse): sockets connect only to loopback addresses and unix sockets, names resolve only
  if they are loopback names; anything else raises `BlockedNetwork` (an `OSError`).
- `real_tmux_bin`, `tmux_socket` and `tmux_server` for tests that need the real tmux: they skip without tmux, set
  `ORBERAD_TMUX_BIN`, use a short socket of their own that is killed after the test, and mark the test `real_tmux`
  (the plugin registers that marker).

Since 1.15 `testing.plugins.contract(tree, beside=())` boots the trees of `beside` with the plugin (those it requires),
and `testing.browser.browser_page(..., launch={...})` hands the engine launch arguments; with `shared_browsers()` pages
with other arguments get a browser of their own.

`orberad.testing.homeguard` (since 1.14) is a second pytest plugin, **opt-in**: name it beside `isolation`. Some
tests give their processes a home of their own making, which it refuses. On import the homes of the environment become
an empty temporary one (homes already temporary are kept). From then on an audit hook refuses, with `RealHome` (not an
`Exception`), every process this one starts that has no `HOME`, or a `HOME`, `ORBERAD_HOME`, XDG root, `CLAUDE_CONFIG_DIR`
or `CODEX_HOME` outside the temporary directories (`TMPDIR` and pytest's `--basetemp`), and a command whose arguments
set one. `with homeguard.without_home():` lets processes without `HOME` start, to test what a program does then.

## 3. Files, sockets and environment

### 3.1 Directories [available]

All paths come from `kernel.paths.Paths` (4.1). With `ORBERAD_HOME=D` set, everything lives under `D` (`D/config`,
`D/data`, `D/state`, `D/cache`); otherwise the XDG roots are used with the directory name `orberad`.

**No HOME** (since 1.14). The program never asks the password database for the account's home: a process with a small
environment would read and write that person's real files. Without `ORBERAD_HOME` and `HOME`, the four `XDG_*_HOME` must
all be set and absolute, else `NoHome` (`no_home`, exit 1, one sentence). With `ORBERAD_HOME` but no `HOME` the program
runs; a harness reader finds nothing unless its own variable (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `XDG_DATA_HOME`, the
`db` setting) says where to look, `orberad hook install` refuses, and a `~` in a path is refused. The hook says it on
stderr and exits 0, as for every failure. `kernel.paths` holds the helpers: `account_home(env=None) -> Path | None`,
`require_home(env=None) -> Path`, `expand_user(path, env=None) -> str` (use it in place of `os.path.expanduser`) and
`tool_home(variable, default) -> Path | None`.

```
<config>/config.toml                 owner-written; never rewritten by the program
<config>/config.d/*.toml             merged in name order BEFORE config.toml (config.toml wins)
<data>/plugins/                      installed plugins: lock.json, a directory for each git or pushed one, and
                                     their Python packages (19.1)
<state>/                             0700
    instance.json                    {"v":1,"rev":n,"id":"<12 hex>","protocol":1,"created":ISO}
    settings.json                    settings changed in the UI (11.4)
    web.json                         the running server: {"v","rev","pid","urls":[...],"epoch","started","fixture",
                                     "boot":[...],"workers":[...],"exposure","public_url","bad_hosts":[...],
                                     "plugins":{id:{"commit","version","tree"}},"safe","safe_reason","setup"} 0600;
                                     gone after a clean stop
    web-start.json                   how far the server's last start came (19.10); gone after a clean stop
    records/<key>.json               one agent record each (5.3); lock files .<key>.json.lock beside
    tombstones.json                  {"v","rev","items":{key: ISO}}
    run/<key>/                       0700, per-agent launch files (hook settings, logs of the fake agent)
    journal/YYYY-MM-DD.jsonl         events (4.5), UTC day of the event
    auth/devices.json  auth/pairing.json  auth/identities.json  auth/locks.json   0600
    auth/passkeys.json  auth/password.json  auth/stepup.json                     0600
    auth/audit.jsonl                 0600
    groups.json                      the group registry on the hub (9.3)
    groups-pending.jsonl             queued moves while the hub is away (9.3), 0600
    groups-pending.claim             replay lock file (9.3)
    index.db  index.lock             this machine's timeline index (disposable) and its writer's lock (9.5), 0600
    workspaces.json                  the saved workspaces on the hub (9.6), 0600
    push/vapid.json  push/subscriptions.json  push/settings.json     Web Push keys and per-device settings, 0600
    mcp-rates.json                   agents' rate windows and daily starts (9.4)
    plugins/<id>/                    a plugin's own state (Api.store)
<cache>/                             disposable
    plugins/index/<12 hex>/          the copy of a plugin index: a bare repository and index.toml (19.11)
    fleet/<host>.json                per-host fleet cache (9.2)
    groups-cache.json                cached registry away from the hub (9.3)
    workspaces-cache.json            cached workspaces away from the hub (9.6)
/tmp/orberad-<uid>/<instance id>.sock   the program's own tmux server (7)
```

Every JSON file of the state directory is a `JsonStore` file (4.4): top-level object with `v` (schema version) and `rev`
(write counter). Files are 0600, directories 0700.

### 3.2 Environment variables

| Variable | Meaning | Status |
|---|---|---|
| `ORBERAD_HOME` | put config, data, state and cache under this directory | available |
| `ORBERAD_HOST_NAME` | this machine's name | available |
| `ORBERAD_AGENT` | set in every agent the base starts: the agent's key. The hook entry ignores calls without it | available |
| `ORBERAD_TMUX_BIN` | tmux executable (default `tmux` on `PATH`) | available |
| `ORBERAD_LOG` | log level `debug info warning error` (default `warning` for the CLI, `info` for the server) | available |
| `ORBERAD_CONTRIB` | comma-separated `module:attr` entries of extra contributors (4.8), for development. They run as the owner | available |
| `ORBERAD_SAFE` | `1`: safe mode, no plugin and no extra contributor is imported (19.3); `orberad --safe` sets it | available |
| `ORBERAD_RESTARTED` | set by a web server that restarts itself to its own pid, so that it shows no new pairing code; internal | available |
| `ORBERAD_REDACT_EXTRA` | file with one extra regular expression per line for `kernel.redact` | available |
| `ORBERAD_HOOK_WATCHDOG_S` | seconds after which the hook entry exits silently (default 2.5) | available |
| `ORBERAD_E2E_SLOTS` | browser test slots for `scripts/check e2e` (default 1) | available |
| `ORBERAD_SSH_BIN` | ssh program used by the ssh transport (default `ssh`) | available |
| `ORBERAD_CHECK_TMP` | set by `scripts/check`: the run's temporary directory, which a nested run reuses and leaves to its parent to remove | available |
| `XDG_CONFIG_HOME XDG_DATA_HOME XDG_STATE_HOME XDG_CACHE_HOME` | standard roots when `ORBERAD_HOME` is unset | available |

Agents started by the base get, through tmux `-e` (a tmux window inherits the tmux *server's* environment, not the
caller's, so these are always passed explicitly): `ORBERAD_AGENT`, `ORBERAD_HOST_NAME`, `ORBERAD_HOME` and the four `XDG_*`
variables when set in the starting process, then `[agents.env]` from config, then `StartSpec.env` and `Launch.env`.
`ORBERAD_AGENT` is always the started agent's key and cannot be overridden; every other variable follows that precedence.

---

## 4. Kernel [available]

Standard library only. Everything is importable without side effects; nothing reads the environment at import time.

### 4.1 Paths

```python
class Paths:
    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Paths": ...   # env defaults to os.environ
    home: Path | None          # ORBERAD_HOME when set
    config_dir: Path; config_file: Path; config_d: Path
    data_dir: Path; plugins_dir: Path
    state_dir: Path; records_dir: Path; run_dir: Path; journal_dir: Path; auth_dir: Path; plugin_state_dir: Path
    cache_dir: Path
    def ensure(self) -> None              # creates state_dir (0700) and its subdirectories; idempotent; fixes looser modes
    def instance(self) -> "Instance"      # reads or creates instance.json (JsonStore); Instance(id: str, protocol: int)
    def tmux_socket(self) -> Path         # /tmp/orberad-<uid>/<instance id>.sock (directory not created here)
    def agent_run_dir(self, key: str) -> Path   # run_dir/<key>; key must match KEY_RE (section 1), ValueError otherwise

KEY_RE: re.Pattern[str]    # the agent key rule of section 1; model.ids uses the same object
```

### 4.2 Config

```python
def load(paths: Paths) -> Config            # raises ConfigError(file, line, message) on invalid TOML or wrong core types
class Config(Mapping[str, Any]):            # read-only, deep-merged
    def __init__(self, data: Mapping[str, Any] | None = None, files: tuple[Path, ...] = ()) -> None
    def get(self, dotted: str, default: Any = None) -> Any      # config.get("web.public_url", "")
    def section(self, dotted: str) -> Mapping[str, Any]         # {} when absent
    files: tuple[Path, ...]                                     # files read, in merge order
```

`plugins.extra` and `plugins.disabled` must be arrays of strings; `builtin` checks that and raises `ConfigError`.

Merge: dicts merge recursively, every other value (arrays included) is replaced; `config.d/*.toml` in name order, then
`config.toml`; entries of `config.d` whose name starts with `.` are ignored. A missing file is not an error. A `Config`
holds every core default shown below overlaid with its data, so `get` returns the defaults without files. Core keys and
their types (others are kept and ignored by core):

```toml
[instance]
host_name = ""                       # str

[agents]
default_kind = "claude"              # str
env = {}                             # table of str -> str, passed to started agents
watch_s = 2.0                        # float: seconds between passes of the watcher
mcp = true                           # bool: inject the orberad MCP server into started agents (9.4)
worktree_root = ""                   # str: "" = beside the repository, <top>-wt-<slug>; else <root>/<project>/<slug>
answer_from = []                     # array of str: ids of person channels whose linked chats may answer (10.11); config files only, at the next start

[groups]
auto = true                          # bool: make a group named after an agent's repository (9.3)

[fleet]
hub = ""                             # host name where groups.json lives; "" = this machine (9.3)
accept_relayed_people = false        # bool, since 1.17: believe the person of a request that was not seen to come over ssh (8.4); config files only

[notify]
subject = ""                         # str: contact sent to push services; "" = an https web.public_url, else a placeholder
push_hosts = []                      # array of str: host suffixes push endpoints may have (9.7); empty = any public host

[timeline]                           # also settings of owner timeline (9.5); settings.json wins
retention_short = 7                  # number: days host.* rows stay in the index
retention_normal = 30                # number: days of the ordinary rows
retention_long = 365                 # number: days of starts, removals, renames and group changes
journal_days = 400                   # number: days of journal files kept; 0 keeps every file (never fewer than 2)
wal = "auto"                         # "auto" | true | false: WAL journal of index.db; "auto" = off on network file systems

[mcp]
starts_per_day = 0                   # int: agents an MCP caller may start per day here; 0 = no cap (9.4)

[[hosts]]                            # other machines (9.2); the own host's entry adds display fields only
name = "box2"                        # host name, unique
ssh = "box2"                         # ssh destination; default: name
mode = "node"                        # "node" | "agentless" | "off"
transport = "ssh"                    # core.transports id
node = ["sh", "-c", "...", "orberad"]   # remote program before "node call OP"
tmux_socket = "/tmp/tmux-1000/default"  # agentless only: tmux -S on that host
colour = 39                          # xterm-256 index, 0-255
group = "lab"                        # free text shown on the hosts board
number = "2"
kind = "server"
interactive = true
tmux = true                          # false: never polled ("unpolled")
timeout = 20                         # seconds, 1-120

[[projects]]                         # project names and aliases for `project` rules (9.3)
name = "app"                         # 1-60 characters
host = "box1"                        # default: this machine
path = "~/src/app"                   # <= 400 characters
aliases = ["web-app"]                # <= 10 of <= 60

[harness.claude]
command = ["claude"]                 # array of str: argv prefix
args = []                            # array of str, added after command
pretrust = false                     # bool
models = []                          # array of str: more model ids to list (not set by default)

[harness.fake]
work_s = 0.2                         # float: seconds the fake agent "works" per message

[harness.codex]
command = ["codex"]                  # array of str: argv prefix
args = []                            # array of str, added after command

[harness.opencode]
command = ["opencode"]               # array of str: argv prefix
args = []                            # array of str, added after command
db = ""                              # str: its database; "" = <XDG data>/opencode/opencode.db

[tmux]
socket = ""                          # str: override of the socket path (absolute); "" = derived

[web]
public_url = ""                      # str, e.g. "https://agents.example.com"
insecure_lan = false                 # bool
[[web.listen]]                       # default one loopback listener; every key but address is optional
address = "127.0.0.1:8790"           # "IP:port", "[IPv6]:port", "localhost:port" or "unix:/absolute/path"; no other host names
trust = "none"                       # "none" | "tailscale" | "proxy"
tls_cert = ""                        # PEM file; with tls_key the listener speaks HTTPS itself
tls_key = ""
peers = [0]                          # trust "tailscale" on a unix socket: uids accepted as the Tailscale daemon; never your own
group = ""                           # unix socket: group allowed to connect (socket 0660); default: owner only (0600)
proxy_secret_file = ""               # trust "proxy" over TCP: file (0600/0400, >= 32 bytes) whose content the proxy sends
proxy_peers = []                     # trust "proxy" over TCP: IP addresses or networks the proxy connects from
proxy_hops = 1                       # trust "proxy": trusted proxies in front; the client is the entry that many from the end of X-Forwarded-For
identity_headers = []                # trust "proxy": lower-case header names handed to login providers (LoginContext.headers, 10.10)

[web.tailscale]
bin = "tailscale"                    # str: the tailscale CLI (an absolute path is best)
timeout_s = 3.0                      # float: per call

[web.session]
idle_days = 7.0                      # float, 0 disables idle expiry
absolute_days = 90.0                 # float
step_up_s = 600.0                    # float: how long a proof of "it is you" lasts; minimum 60

[login.tailscale]                    # [login.<provider id>] for any other ambient method
confirm_new_machines = true          # bool: the first sign-in from a machine needs the owner's confirmation (10.4)

[discover]
extra_sockets = []                   # array of str

[models]
deny = []                            # array of glob str
alias = {}                           # table str -> str
on_denied = "warn"                   # "warn" | "switch"
fallback = {}                        # table kind -> model used by on_denied = "switch"
cache_s = 300                        # number: how long a model list is kept

[names]
enabled = true                       # bool
category = "animals"                 # a list of agents/wordlists/, or an absolute file, a word per line
hosts = {}                           # table host name -> category

[handoff]
kind = ""                            # str: "" = the kind of the old agent
model = {}                           # table kind -> model for the new agent

[attach]
command = ""                         # str: "" = in this terminal; else e.g. "kitty -e {attach}"
opener = ""                          # str: id of a core.attach_openers contribution; wins over command

[revive]
max_age_days = 30                    # number
boot_max_age_days = 7                # number
boot_max_agents = 12                 # number

[plugins]
extra = []                           # array of "module:attr": extra contributors to boot (4.8)
disabled = []                        # array of str: owners not to boot
paths = []                           # array of str: plugin trees, or directories of trees (19.3)
indexes = []                         # array of str: git URLs of plugin indexes (19.11)
import_warn_s = 10                   # number: after this a plugin still loading is named on stderr
trial_timeout_s = 30                 # number: how long a trial boot may take (19.6)
[plugins.<id>]                       # a plugin's own section, seen by it as Api.settings
```

The web server's own settings (`web.port`, `web.threads`, `web.body_timeout_s`, `web.header_timeout_s`,
`web.sse_keepalive_s`) are `core.settings` entries (4.8, 17), not core config keys; listeners come from
`[[web.listen]]` only, and `--port` / `web.port` replace the first TCP listener's port. Except `web.port`, they can be
saved from the web page (11.4, settings), and the server lays what is saved over its config when it starts.

`web.listen`, `web.public_url`, `web.insecure_lan`, `web.tailscale` and `login` are read from the config files only (never from
`settings.json`), when the server starts; changing them takes effect at the next start, which checks the exposure again
(10.6).

### 4.3 Errors

```python
# file: src/orberad/kernel/errors.py
from __future__ import annotations


class OrberadError(Exception):
    """Base of every error the base raises on purpose. `code` is a stable token for programs."""

    code = "error"


class ConfigError(OrberadError):
    code = "config"

    def __init__(self, file: str, line: int | None, message: str) -> None:
        super().__init__(f"{file}:{line or '?'}: {message}")
        self.file, self.line, self.message = file, line, message


class StoreError(OrberadError):
    code = "store"


class NoHome(OrberadError):
    """HOME is needed and not set: the password database is never asked for one."""

    code = "no_home"


class Conflict(StoreError):
    """expect_rev did not match; `current` is the revision on disk, or the current value itself
    (a JSON object, or None when it is gone) where the caller needs it to merge."""

    code = "conflict"

    def __init__(self, current: int | dict | None, message: str = "changed elsewhere") -> None:
        super().__init__(message)
        self.current = current


class StoreVersionError(StoreError):
    """The file was written by a newer program (its `v` is higher than this code knows)."""

    code = "store_version"


class PointError(OrberadError):
    code = "point"


class FrozenError(PointError):
    code = "frozen"


class BootError(OrberadError):
    code = "boot"


class ServiceMissing(OrberadError):
    code = "service_missing"


class NotFound(OrberadError):
    code = "not_found"


class Ambiguous(NotFound):
    code = "ambiguous"

    def __init__(self, message: str, candidates: tuple[str, ...]) -> None:
        super().__init__(message)
        self.candidates = candidates


class Refused(OrberadError):
    """A rail refused an action. `code` is one of REFUSED_CODES; `text` is shown to people."""

    def __init__(self, code: str, text: str, **extra: object) -> None:
        super().__init__(text)
        self.code, self.text, self.extra = code, text, dict(extra)


def bad_request(text: str) -> Refused:  # the core's own; a plugin raises Refused
    return Refused("bad_request", text)


class TmuxError(OrberadError):
    code = "tmux"


class HarnessError(OrberadError):
    code = "harness"


class Denied(OrberadError):
    """Login or session refusal. `code` goes to the audit log only; people see a generic text."""

    def __init__(self, code: str) -> None:
        super().__init__("not allowed")
        self.code = code


class RateLimited(OrberadError):
    code = "rate"

    def __init__(self, retry_after: int) -> None:
        super().__init__(f"too many requests, retry in {retry_after} s")
        self.retry_after = retry_after


# code -> (HTTP status, CLI exit code)
REFUSED_CODES: dict[str, tuple[int, int]] = {
    "bad_request": (400, 2),
    "confirm_required": (400, 3),
    "human_only": (403, 3),
    "inside_agent": (403, 3),
    "viewer": (403, 3),
    "not_yours": (403, 3),
    "stale": (409, 5),
    "dead": (409, 3),
    "alive": (409, 3),
    "permission_pending": (409, 3),
    "subagent": (409, 3),
    "busy": (409, 3),
    "denied_model": (400, 3),
    "unsupported": (501, 3),
    "host_down": (502, 3),
    "planned": (501, 3),
    "step_up": (403, 3),
    "last_method": (409, 3),
    "hop_limit": (403, 3),
    "plugin_conflict": (409, 3),
    "missing_prereq": (409, 3),
    "dependants": (409, 3),
    "trial_failed": (409, 3),
    "unsafe_source": (400, 2),
    "notice_changed": (409, 5),
    "git": (502, 3),
    "python_deps": (409, 3),
    "too_large": (413, 3),
}
```

Mapping of other errors: `NotFound` 404 / exit 4, `Ambiguous` 409 / exit 4 (with `candidates`), `Conflict` 409 / exit 5
(with `current`), `RateLimited` 429 / exit 3 (`Retry-After`), `Denied` 403 / exit 3, `ConfigError` exit 2, an error
with code `manifest` (a bad `plugin.toml` or plugin id, 19.2) exit 2, any other
`OrberadError` 500 / exit 1. A `NotImplementedError` whose message starts with `planned:` is 501 `{"error", "code":
"planned"}` / exit 3; any other `NotImplementedError` is unexpected. `TimeoutError` is 504 `timeout` / exit 1. An
unexpected exception is 500 `{"error": "internal error"}` and is logged with its traceback.

### 4.4 JsonStore

```python
class JsonStore:
    def __init__(self, path: Path, *, v: int = 1, default: Callable[[], dict] | None = None,
                 migrate: Callable[[dict, int], dict] | None = None, clock: Clock | None = None,
                 check: Callable[[dict], None] | None = None) -> None: ...
    path: Path
    def read(self) -> dict                    # deep copy; missing file -> default() (or {}) plus {"v": v, "rev": 0}
    def update(self, fn: Callable[[dict], dict | None], *, expect_rev: int | None = None) -> dict
    def write(self, data: dict, *, expect_rev: int | None = None) -> dict
    def remove(self) -> None                  # deletes the file and its lock file; missing is fine
    @contextmanager
    def lock(self) -> Iterator[None]          # exclusive flock on <dir>/.<name>.lock; re-entrant per thread
```

- `update` takes the lock, reads the current data, calls `fn` with a deep copy; `fn` returns the new object, or `None`
  for "no change" (then nothing is written and the current data is returned). The stored object gets `v` set to this
  store's version and `rev = old rev + 1`. Returns the stored object (a copy).
- `expect_rev` not equal to the current `rev` raises `Conflict(current)` before `fn` runs.
- Write: temporary file `.<name>.<random>.tmp` in the same directory created 0600, `json.dump(ensure_ascii=False,
  separators=(",", ":"))`, flush, `fsync`, `os.replace`, then `fsync` of the directory (errors of the directory fsync
  are ignored). The temporary file is removed on any failure. Parent directories are created 0700.
- Read takes no lock (`os.replace` makes reads see a whole file).
- A file that is not valid JSON or not an object, or whose object `check` refuses (it raises `ValueError`, `TypeError`,
  `KeyError` or `AttributeError`), is renamed to `<name>.corrupt-<YYYYmmddTHHMMSSZ>` and reported through
  `kernel.store.on_corrupt` (a list of callables `fn(path: Path, moved_to: Path, error: str)`, plus a log line at
  error level); the read then returns the default. Never silently emptied.
- `v` on disk greater than the store's `v` raises `StoreVersionError` on read and write. Lower: `migrate(data, old_v)` when
  given, else the data is used as is.
- Unknown keys round-trip untouched.
- A file without `v` or `rev` counts as this store's version with rev 0; non-integer `v`/`rev` values count as corrupt.
- `kernel.store.ensure_dir(path)` creates a directory and its missing parents, all 0700.
- `flock` failing with `ENOLCK` (some network file systems) raises `StoreError("file locking is not supported on <dir>")`.

### 4.5 Journal and tailer

```python
class Journal:
    def __init__(self, directory: Path, *, clock: Clock | None = None, max_line: int = 3800) -> None: ...
    def append(self, event: Event) -> None
    def days(self) -> list[str]                                         # "YYYY-MM-DD", ascending
    def read(self, day: str, offset: int = 0) -> Iterator[tuple[int, Event]]   # (offset after the line, event)

class Tailer:
    def __init__(self, directory: Path, *, start: Literal["end", "begin"] = "end", clock: Clock | None = None) -> None: ...
    def poll(self) -> list[Event]             # complete new lines since the last poll, in order; never raises on bad lines
```

Line format, one JSON object per line, `\n` terminated:

```json
{"v":1,"ts":"2030-01-01T12:00:00+00:00","name":"agent.changed","scope":"box1/claude-0a1b2c3d4e5f",
 "origin":"hook","pid":4242,"data":{"key":"claude-0a1b2c3d4e5f","rev":7,"from":"working","to":"done","event":"Stop"}}
```

- `append` fills an empty `ts` from the clock, redacts every string inside `data` with `kernel.redact.text` and caps it
  at 500 characters; the line goes to `<UTC day of ts>.jsonl` with ONE `os.write` on a descriptor opened
  `O_WRONLY|O_APPEND|O_CREAT`, mode 0600. If the encoded line exceeds `max_line` bytes, strings are cut to 100 characters
  and `"cut": true` is added to the line; if it is still too long, `ValueError` (event data must be ids and small
  values).
- `Tailer.poll`: keeps (day file, inode, offset); reads only up to the last `\n` (a partial line waits for the next
  poll); when the day changes it finishes the old file, then follows the new one and keeps watching yesterday's file
  for late writes; a file whose inode changed or that shrank is reread from 0; invalid lines are skipped with a debug
  log. `start="end"` begins at the current end of today's file; `start="begin"` starts at the oldest day file. Every
  returned `Event` has `id = "<day>:<offset>"` with the offset after the line.

### 4.6 Bus

```python
class Bus:
    def __init__(self, *, queue_size: int = 1000, slow_s: float = 5.0) -> None: ...
    def publish(self, event: Event) -> None                          # never blocks, never raises (ValueError for a bad name)
    def subscribe(self, pattern: str, fn: Callable[[Event], None], *, name: str = "") -> Callable[[], None]
    def drain(self, timeout: float = 5.0) -> bool                    # tests: wait until every queue is empty
    def close(self) -> None
    stats: Mapping[str, Mapping[str, int]]                           # per subscription: delivered, dropped, errors, slow
```

- Pattern: an exact name, `prefix.*` (any name starting with `prefix.`) or `*`.
- Each subscription has its own bounded queue and worker thread: a slow or failing handler never delays the
  publisher or other subscribers. A full queue drops its oldest event and counts it. Handler exceptions are logged and
  counted; a handler running longer than `slow_s` is logged as slow.
- Events published by one thread reach each subscriber in publish order. Duplicate subscription names get `#2`, `#3`,
  ... appended.
- Across processes events travel through the journal: a writer appends to the journal, the server's tailer worker
  publishes every tailed event on its bus. In-process publishers that also want the event recorded call
  `Journal.append` and do NOT publish directly (the tailer does), so each event reaches the bus once.

### 4.7 Points and services

```python
class Points:
    def define(self, name: str, item_type: type | None, *, owner: str, key: str | tuple[str, ...] | None = None,
               validate: Callable[[Any, str], None] | None = None, doc: str = "") -> None
    def contribute(self, name: str, item: Any, *, owner: str) -> None
    def items(self, name: str) -> tuple[Any, ...]                    # contribution order = boot order
    def get(self, name: str, key: str) -> Any | None
    def owner_of(self, name: str, key: str) -> str | None
    def defined(self) -> tuple[str, ...]
    def freeze(self) -> None
    frozen: bool

class Services:
    def provide(self, name: str, obj: Any, *, version: str, owner: str) -> None
    def require(self, name: str, spec: str = "") -> Any              # ServiceMissing when absent or version outside spec
    def get(self, name: str, spec: str = "") -> Any | None           # None when absent or outside spec
    def version(self, name: str) -> str | None
    def freeze(self) -> None
```

- A point name is `<owner>.<name>`; only `core` defines `core.*`, only plugin `p` defines `p.*` (`PointError` otherwise).
  Defining a name twice is a `PointError` naming both owners.
- `key`: attribute name, or a tuple of attribute names joined with one space (`("method", "path")` gives `"GET /api/x"`),
  or `None` for a point without keys. A duplicate key is a `PointError` naming both owners. Items may be objects or
  dicts; for dicts the key attributes are looked up as dict keys.
- `item_type`: when a class, every item must be an instance (`PointError` otherwise). `validate(item, owner)` runs on
  every contribution and raises `PointError` to refuse it.
- After `freeze()` every mutating call raises `FrozenError`. `items`, `get` and `owner_of` of an undefined point raise
  `PointError`.
- Versions are `MAJOR.MINOR[.PATCH]`. A spec is a comma-separated list of `>= > <= < ==` comparisons, `""` = any:
  `">=1.2,<2"`. Providing a name twice is a `PointError` naming both owners; a malformed version or spec raises
  `ValueError`.

### 4.8 Contributors, Api and boot

```python
# file: src/orberad/kernel/contrib.py  (first part; point item types follow in section 17)
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol


class Contributor(Protocol):
    """Anything with these attributes and register(api). Built-ins are listed in builtin.py; plugins are fed into the
    same list (planned). `requires`/`optional` name owners (plugin ids); core is always present."""

    id: str                       # unique, e.g. "core.agents", "sample-a"
    owner: str                    # "core" or the plugin id; the namespace of the points it defines
    requires: tuple[str, ...]     # owners that must be present and healthy (missing attribute = ())
    optional: tuple[str, ...]     # owners used when present (missing attribute = ())

    def register(self, api: Any) -> None: ...


@dataclass(frozen=True)
class BootEntry:
    id: str
    owner: str
    status: str                   # "ok" | "skipped" | "failed"
    reason: str = ""              # why skipped or failed; shown in doctor and Settings
```

```python
class Api:                              # what register(api) receives; one per contributor
    owner: str; contributor: str
    points: PointsRecorder              # define(name, item_type, key=..., validate=..., doc=...), contribute(name, item)
    services: ServicesRecorder          # provide(name, obj, version=...); get/require raise BootError until boot ends
    bus: Bus                            # subscribe() is recorded and becomes active at the end of boot; publish() before then raises BootError
    settings: Settings                  # read-only: config section of this owner overlaid with settings.json
                                        # (a snapshot taken at boot: see below)
    log: logging.Logger                 # "orberad.<owner>"
    paths: Paths
    clock: Clock
    actor: Actor                        # Actor(surface="core") for core, Actor(surface="plugin:<owner>") otherwise
    def store(self, name: str) -> JsonStore      # <state>/plugins/<owner>/<name>.json (built-ins use paths directly)
    def journal(self) -> Journal
    def audit(self, action: str, *, target: str | None = None, outcome: str = "ok") -> None
    def person_channel(self, channel: str) -> Channel   # since 1.16: after boot, this plugin's own channel (10.11)
    def on_ready(self, fn: Callable[[Booted], None]) -> None   # called after the freeze, in boot order

def boot(contributors: Sequence[Contributor], *, paths: Paths, config: Config, bus: Bus | None = None,
         clock: Clock | None = None, surface: str = "core", disabled: Collection[str] = ()) -> Booted

@dataclass
class Booted:
    points: Points; services: Services; bus: Bus; config: Config; paths: Paths; clock: Clock
    report: tuple[BootEntry, ...]
```

`api.settings` is read once, when the contributor registers, and does not change while the process runs: a value saved
later through `POST /api/settings` reaches the plugin at the process's next start; mark such schema properties
`"x-restart": true` so that a page can say so. Browsers are told of a change by the SSE frame `settings` (12).

`Settings` is a read-only view (`kernel.config.View`) with `get` and `section`: core sees the whole config, a plugin
its `[plugins.<id>]` section; both are overlaid with `settings.json` read as `{"v", "rev", "items": {owner: {...}}}`
and merged recursively.

Boot order and failure rules:

1. Duplicate contributor ids: the later one is `failed` ("duplicate id"); for a core contributor that is a `BootError`.
2. Order: topological by `requires` and `optional` owners, ties in list order (so `builtin.py` lists core contributors
   before plugins). A contributor whose required owner is absent is `skipped` ("requires <owner>, which is not
   installed"); a cycle skips every contributor in it. A contributor whose owner is in `disabled` is `skipped`
   ("disabled in config") and not registered; what requires it is `skipped` ("requires <owner>, which is disabled").
   `core` in `disabled` is a `BootError`.
3. `register(api)` is called once for each contributor in order; a contributor whose required owner already failed is
   not registered. Calls on `api.points` and `api.services` are only **recorded**.
4. The recorded calls are applied in passes over all contributors: every `define`, then every `provide`, then every
   `contribute`, then the point validators. Because definitions come first, order between a plugin and its extender
   does not matter.
5. A contribution to an undefined point is an error if the point's owner is `core` or in the contributor's `requires`;
   it is logged and ignored if the owner is in `optional`; an undefined point of any other owner is an error.
6. Any exception or error of a contributor in steps 3-5 marks it `failed` with the message. If a **core** contributor
   failed, `boot` raises `BootError` naming it. Otherwise only the passes are re-run from scratch without the failed
   contributors and without everything that requires their owner (marked `skipped`, "requires <owner>, which failed"),
   until a run has no new failure.
7. `points.freeze()`, `services.freeze()`, bus subscriptions become active, then `on_ready` callbacks run in boot order.
   A plugin's failing callback is logged and recorded in the report (`failed`, "on_ready: ..."); a core one raises
   `BootError`.
8. Nothing changes after the freeze until the process restarts. `report` entries stay in the contributor list order;
   `surface` is only logged.

**The contributor list** [available]. `builtin.py` says what a process boots:

```python
def contributors(*, config: Config, env: Mapping[str, str], backend: str = "real", extra: Sequence[Any] = (),
                 fixture: Mapping[str, Any] | None = None, plugins: bool = True,
                 lock_path: Path | None = None) -> list[Contributor]
def light_contributors(*, config: Config, env: Mapping[str, str], lock_path: Path | None = None) -> list[Contributor]
def disabled_owners(config: Config) -> tuple[str, ...]      # [plugins] disabled, for boot(disabled=...)
```

The built-ins come first, imported inside the function, in this order: `kernel.corepoints:CorePoints` (`core.points`),
`harness.contrib:Harnesses` (`core.harnesses`), `hosts.contrib:Hosts` (`core.hosts`), `groups.contrib:Groups`
(`core.groups`), `mcp.contrib:Mcp` (`core.mcp`), `auth.contrib:Auth` (`core.auth`), `cli.contrib:Commands`
(`core.cli`), `timeline.contrib:Timeline` (`core.timeline`), `notify.contrib:Notify` (`core.notify`),
`workspaces.contrib:Workspaces` (`core.workspaces`), `web.contrib:WebCore` (`core.web`), `web.routes.contrib:ApiRoutes`
(`core.api`), `web.notes:NotifyWeb` (`core.notify-web`), `web.pages:Pages` (`core.pages`), then for `backend="real"`
`agents.contrib:AgentsCore` (`core.agents`) and `web.fleetbackend:RealFleetBackend` (`core.backend`) or for `"fixture"` `web.fixture:Fixture` (`fixture`, built as `Fixture(**fixture)`: seed, clock,
speed, crowd, hostile). Built-ins import nothing heavy when registering: route handlers and command targets are lazy strings (4.10).
`core.settings` is keyed by `(owner, scope)`: `Auth` contributes the session settings under `("core", "server")` and
`WebCore` contributes the web server settings (`web.port`, `web.threads`, `web.body_timeout_s`, `web.header_timeout_s`,
`web.sse_keepalive_s`) under `("web", "server")`; the fixture adds its own schema.

`light_contributors` is the contributor list of `orberad node call` and `orberad mcp`: `CorePoints`, `Harnesses`, `Hosts`,
`Groups`, `Mcp`, `plugins.contrib:PluginsCore` (`core.plugins`), then the installed plugins
(`plugins.loader.load(..., light=True)`, 19.3) and the extra contributors from config `[plugins] extra` and `ORBERAD_CONTRIB`. It imports nothing
outside the standard library, so both commands also run from the node archive, which leaves out the web, login and
terminal packages. Workers are not run by these two commands.

After the built-ins comes `plugins.contrib:PluginsCore` (`core.plugins`, owner `core`), then one guarded contributor for
each installed plugin that may load (19.3), in both lists. `plugins=False` leaves out the installed plugins and the
entries of config and environment; safe mode imports none of them either. `lock_path` is the candidate lock
of a trial boot (19.6). `surface` is `"cli"` (safe mode is `ORBERAD_SAFE=1` in `env`) or `"web"`, which `web/serve.py`
passes: the server also goes by its start marker (19.10).

Then come the extra contributors: the objects in `extra`, then the entries of config `[plugins] extra`, then
those of `ORBERAD_CONTRIB`. An entry is `module:attr`; `attr` names a contributor, a list or tuple of contributors, or a
zero-argument callable (a class included) returning either. An entry that cannot be imported or resolved, an object
that is not a contributor, an `owner` that is not a plugin id or is `core` ("extra contributors may not use owner
core") becomes a placeholder with owner `unknown` and the entry string as id (`<entry>#n` for the n-th item of a list;
for a Python object its id, else its type name) that fails at `register` with the reason: the boot report shows it and
nothing else is affected. Importing an entry runs its code as the owner, the same trust as installing a plugin; only
the owner's environment and config file name entries, never a request, a repository file or the network.

**The program** [available]. `entry.main(argv=None) -> int` (the `orberad` script and `python -m orberad`) runs
`hook` (6.3) and `--version` without booting. `--safe` among the flags before the command sets `ORBERAD_SAFE=1`. Every
`orberad plugin` command boots with `plugins=False`, so that a plugin which hangs or ends the process can always be
switched off. `orberad web serve` does too: the server boots the plugins itself, after it wrote its start marker (19.10);
and `orberad web restart`, whose trial boot names a plugin that would end or hang it.
`orberad plugin _trial` is the child of a trial boot (19.6). `node call OP` and `mcp` take a light boot: `light_contributors(...)`
with `surface="cli"`, and then `hosts.node.serve` or `mcp.server.main` on the real stdin and a duplicate of the real
stdout; file descriptor 1 and `sys.stdout` point to stderr, so nothing else printed, also by programs they run, reaches
the protocol. Every other command boots `contributors(...)` with `surface="cli"` and
`disabled_owners(config)`, calls `harness.registry.install(booted.points.items("core.harnesses"))` and returns
`cli.main.run(argv, booted)`. An `OrberadError` while loading the config or booting is one line on stderr (`{"error",
"code"}` with `--json`) and exit 2 for `ConfigError`, else 1; for `node call` it is one `ORBERAD-NODE 1` error answer.

`kernel.corepoints.define_core_points(points)` defines every `core.*` point of section 17 with its item type and key; the
first built-in contributor (`core.points`) calls it, so the points exist in every process whatever surface runs.

### 4.9 Redaction, text, clock, log

```python
# kernel.redact
def text(s: str) -> str          # each match -> "‹redacted:<kind>›" (password=... style: only the value is replaced)
def value(obj: Any) -> Any       # recursive over dicts, lists, tuples; non-strings untouched
HIDDEN = "‹file contents hidden›"
def path_hidden(path: str) -> bool
```

Patterns (kind in brackets): `sk-ant-[A-Za-z0-9_-]{20,}` [anthropic], `sk-(?:proj-)?[A-Za-z0-9_-]{20,}` [openai],
`gh[pousr]_[A-Za-z0-9]{30,}` [github], `github_pat_[A-Za-z0-9_]{40,}` [github], `AKIA[0-9A-Z]{16}` [aws],
`xox[abposr]-[A-Za-z0-9-]{10,}` [slack], `\d{8,10}:[A-Za-z0-9_-]{35}` [telegram],
`glpat-[A-Za-z0-9_-]{20,}(\.[A-Za-z0-9_-]+)*` [gitlab], `AIza[A-Za-z0-9_-]{30,}` [google], `npm_[A-Za-z0-9]{30,}` [npm],
`eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}` [jwt], `-----BEGIN [A-Z ]*PRIVATE KEY( BLOCK)?-----` through the
matching END line or end of text [private_key], `(?i)(authorization["']?\s*:\s*["']?(bearer|basic)\s+)[^\s"']+`
[bearer or basic, value only], `(?i)(?<![A-Za-z0-9])(password|passwd|secret|token|api[_-]?key)([_-][A-Za-z0-9]+){0,4}["']?\s*[:=]\s*("..."|'...'|\S+)`
[secret, value only; quotes are kept], `://[^/\s:@]+:[^/\s@]+@` [url_credentials, the `user:pass` part], and `(?i)\b(https?)://[^/\s:@]+@` [url_credentials, the user part of an http(s) address, a token
without a password]. Token shapes
`sk-`, `gh`, `github_pat_`, `xox`, telegram, GitLab, Google, npm and JWT match only at a word start (not preceded by a letter or digit), so
`task-...` is not a key. The secret rule matches names with up to 4 `-x`/`_x` suffixes (e.g. `GITHUB_TOKEN=`), allows a
quoted key or value, and leaves references (`$VAR`, `${VAR}`), `none`/`null`/`true`/`false`, already redacted values and
values under 3 characters after a suffixed name (`token_count: 5`) alone. Lines of the file named by `ORBERAD_REDACT_EXTRA` add patterns of kind
`extra` (invalid lines are skipped with a warning). Every rule takes linear time: 100 KB of
hostile text stays under 0.2 s. A 40-character hex git SHA is never redacted. `path_hidden` is true
when the basename matches `.env*`, `*.pem`, `*.key`, `id_*`, `*secret*`, `*credential*`, `*.age`, `secrets.nix` (names
compared case-insensitively), for any path with an `.ssh` directory component, and for paths under `.../.config/sops/`.

```python
# kernel.text
def cap(s: Any, n: int) -> tuple[str, bool]      # (first n characters, was cut); None -> ""
def one_line(s: Any, n: int) -> str              # whitespace collapsed to single spaces, then capped
def plain(value: Any) -> str                     # display text of str/dict/list/None (message, title, text, error, name, type keys first)
def strip_ansi(s: str) -> str
def safe_name(s: str, n: int = 100) -> str       # one path component: no separators, control or bidi characters, no leading dots/dashes/spaces; "file" when empty, at most 255 UTF-8 bytes

# kernel.clock
class Clock(Protocol):
    def now(self) -> float: ...                  # epoch seconds
    def monotonic(self) -> float: ...
    def sleep(self, s: float) -> None: ...
class SystemClock: ...
class FakeClock:                                 # deterministic tests; sleep() advances time instead of waiting
    def __init__(self, start: float = 1_900_000_000.0) -> None: ...
    def advance(self, s: float) -> None: ...
def iso(t: float | None = None, clock: Clock | None = None) -> str
def parse(ts: str | None) -> float               # 0.0 when empty or invalid

# kernel.log
def get(name: str) -> logging.Logger             # child of "orberad"; level from ORBERAD_LOG; messages pass kernel.redact.text
```

### 4.10 Lazy targets

```python
# kernel.lazy
def lazy(target: str) -> Callable[..., Any]      # "package.module:attr"; imports on the first call, then cached
def resolve(target: str) -> Any                  # the object now
```

The returned callable is thread-safe, and its `__name__` and `repr` show the target. A target that is malformed, cannot
be imported, lacks the attribute or (for `lazy`) is not callable raises `ImportError` naming it, at the first call for
`lazy`. It is a plain function even when the target is `async def`: a caller calls it and awaits the result.

### 4.11 Running this program again [available]

```python
# kernel.selfcmd
def module_argv(module: str, *args: str) -> list[str]
def orberad_argv(*args: str) -> list[str]
```

`module_argv(module, *args)` is how a process runs another module of this program: normally `[sys.executable, "-P",
"-m", module, *args]`; when `Orberad` was imported from a zip archive, `[sys.executable, "-P", "-c", <code>,
*args]`, where the code puts the archive first on `sys.path` and runs the module with `runpy.run_module(module,
run_name="__main__", alter_sys=True)`. `-P` keeps the working directory off `sys.path` (10.4). `orberad_argv(*args)` is
`module_argv("orberad", *args)`. `agents.start` uses `module_argv("orberad.hook")` for its hook command and
`orberad_argv("mcp")` for the MCP server definition; the fake harness uses `module_argv` for its agent program.

---

## 5. Model [available]

### 5.1 Types

The types are declared by subject; `model/types.py` re-exports every name below, `Event` and `Actor` included, as the
same objects. Import from `model.types` or from the subject module.

```python
# file: src/orberad/kernel/types.py
"""The types the kernel itself hands out: what happened and who acts."""
from dataclasses import dataclass, field
from typing import Any

@dataclass(frozen=True)
class Event:
    name: str
    data: dict[str, Any] = field(default_factory=dict)  # ids and small values
    scope: str | None = None  # "host/key" of the agent concerned, else None
    ts: str = ""  # filled by Journal/Bus when empty
    origin: str = ""  # surface or "plugin:<id>" that caused it
    id: str = ""  # "<day>:<offset>" once read from the journal


@dataclass(frozen=True)
class Actor:
    """Who acts. Rails decide from this alone (8.4)."""

    surface: str  # one of SURFACES or "plugin:<id>"
    # a person acting now: CLI outside any agent, or web session + explicit click/key
    human: bool = False
    agent: str | None = None  # "host/key" when an agent acts (MCP, or the CLI inside an agent)
    device: str | None = None  # web device id
    via: str | None = None  # "click" | "key" for a human web action
    role: str = "owner"  # "owner" | "viewer"
    hop: int = 0  # an agent of another machine: the hop its message carries; 0 when not said
```

```python
# file: src/orberad/model/agent.py
"""One agent as it is stored: the record, what it waits for, and what a hook may change."""
from dataclasses import dataclass, field
from typing import Any

STATES = (
    "working",
    "waiting_input",
    "needs_permission",
    "done",
    "idle",
    "error",
    "limited",
    "dead",
)
WORDS = (*STATES, "background")  # display words: a derived "background" and the stored states
ATTENTION_STATES = ("waiting_input", "needs_permission", "error", "limited")
MARK_STATES = ("done", "idle", "working")
SURFACES = ("cli", "web", "tui", "mcp", "hook", "core")  # plus "plugin:<id>"


@dataclass(frozen=True)
class TmuxLoc:
    socket: str  # absolute socket path of the tmux server
    server_pid: int | None = None
    pane_id: str = ""  # "%12"
    session: str = ""
    window: int | None = None
    window_name: str = ""
    pane: int | None = None


@dataclass(frozen=True)
class Mark:
    state: str  # one of MARK_STATES
    at: str
    base_state: str  # the record's state when marked
    base_since: str  # the record's state_since when marked; the mark holds while both are unchanged


@dataclass(frozen=True)
class Limit:
    text: str = ""
    reset_at: float | None = None  # epoch seconds when the harness says the limit ends
    window: str | None = None


@dataclass(frozen=True)
class Usage:
    working_s: float = 0.0  # summed time in state working
    turns: int = 0  # completed working periods


@dataclass(frozen=True)
class Option:
    n: int  # 1-based, as typed into the harness
    label: str
    value: str = ""
    description: str = ""


@dataclass(frozen=True)
class QuestionPart:
    key: str  # "q0", "q1", ...
    text: str
    title: str = ""
    kind: str = "choice"  # "choice" | "text" | "number"
    options: tuple[Option, ...] = ()
    multi: bool = False
    custom: bool = True  # a typed answer is accepted
    required: bool = True


@dataclass(frozen=True)
class Question:
    kind: str  # dialect: "claude" | "codex" | "form" | "screen" | "fake"
    parts: tuple[QuestionPart, ...]
    id: str = ""
    title: str = ""


@dataclass(frozen=True)
class Permission:
    text: str  # the prompt as the harness shows it
    options: tuple[Option, ...] = ()  # e.g. 1 Yes / 2 Yes, and don't ask again / 3 No
    expect_since: str = ""  # state_since of the record when read; an answer must echo it
    id: str = ""  # request id (opencode), or a hash of the tool call (claude, codex)
    input: str = ""  # the values of the tool input that `text` does not show whole, redacted
    whole: bool = False  # nothing of what is approved was cut or left out of `text` and `input`


@dataclass(frozen=True)
class Prompt:
    """What an agent waits for now, as a person is shown it (agents.shown)."""

    ref: str
    name: str
    kind: str  # "permission" | "question" | "screen" (a menu read off the terminal)
    since: str  # state_since; give it back as expect_since
    text: str
    input: str
    options: tuple[Option, ...]  # of a permission
    parts: tuple[QuestionPart, ...]  # of a question
    whole: bool  # everything a permission approves is in `text` and `input`
    digest: str


@dataclass(frozen=True)
class Agent:
    """One agent record: <state>/records/<key>.json. Unknown top-level keys are kept in `extra` and
    written back."""

    key: str
    host: str
    kind: str
    v: int = 1
    rev: int = 0
    state: str = "idle"
    state_since: str = ""
    source: str = ""  # who wrote last: "start" "hook" "scrape" "cli" "web" "mcp" ...
    session_id: str | None = None
    transcript_path: str | None = None
    pid: int | None = None
    tmux: TmuxLoc | None = None
    run_dir: str | None = None
    cwd: str = ""
    project: str = ""  # name of the git top directory, else of cwd
    branch: str = ""
    model: str | None = None
    name: str | None = None
    name_seq: int | None = None
    task: str = ""  # first prompt, one line, <= 80
    summary: str = ""
    attention: str = ""  # what the agent needs, <= 500; empty unless state in ATTENTION_STATES
    question: Question | None = None  # only while waiting_input
    permission: Permission | None = None  # only while needs_permission
    limit: Limit | None = None  # only while limited
    error_kind: str | None = None  # "auth" | None; only while error
    background: str = ""  # "1 monitor · 2 shells" while background work runs after a turn
    last_prompt: str = ""  # <= 500
    last_output: str = ""  # <= 800
    started_at: str = ""
    last_event_at: str = ""
    last_user_at: str | None = None
    seen_at: str | None = None
    pinned: bool = False
    tags: tuple[str, ...] = ()
    label: str | None = None
    mark: Mark | None = None
    origin: str = "user"  # why it exists: a free slug ("user", "web", "mcp", a plugin id)
    # {namespace: id}: a key is the id of the plugin that owns it, a value at most 200
    # characters of [A-Za-z0-9_./:-], e.g. {"planner": "task/bridge/t101"}
    refs: dict[str, str] = field(default_factory=dict)
    # "host/key" of the agent that started this one, "unknown" for one nobody can name
    spawned_by: str | None = None
    # who asked for the start, written once: "person" | "plugin:<id>" | "cli" | "agent" |
    # "unknown"; "" = not said (before 1.14, or found, not started)
    started_by: str = ""
    tools: str = "all"  # "all" | "read": what it was started with; a revive keeps it
    parent: str | None = None  # key of the owning agent on the same host (subagents)
    usage: Usage = field(default_factory=Usage)
    startup_idle: bool = False
    handoff_from: dict[str, Any] | None = None  # {"ref", "sid", "id", "kind"} of the source
    handoff_to: tuple[dict[str, Any], ...] = ()  # the same of each successor, newest last
    duplicate_of: dict[str, Any] | None = None  # {"ref", "sid", "at"}
    dismissed_since: str | None = None  # state_since when a person dismissed it
    x: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict, metadata={"flatten": True})


# Fields a harness patch (hook or scrape) may never write. Surfaces write them through
# agents.records.
USER_FIELDS = (
    "pinned",
    "tags",
    "label",
    "seen_at",
    "mark",
    "name",
    "name_seq",
    "origin",
    "refs",
    "spawned_by",
    "started_by",
    "tools",
    "handoff_from",
    "handoff_to",
    "duplicate_of",
    "dismissed_since",
    "x",
)
# Fields only the record store itself writes.
STORE_FIELDS = ("key", "host", "kind", "v", "rev", "state_since", "usage", "extra")


@dataclass(frozen=True)
class Patch:
    """What a harness learned from one hook call or one screen read."""

    event: str  # harness event name ("Stop") or "scrape"; goes to the journal
    state: str | None = None  # new state; None = unchanged
    # record fields to set (USER_FIELDS/STORE_FIELDS are dropped)
    fields: dict[str, Any] = field(default_factory=dict)
    # may bring back a dead or tombstoned record (a person using the session again)
    reviving: bool = False
    # write nothing when the record is already working (tool-call storms)
    skip_if_working: bool = False
    # (boot id, start time in seconds) of the hook process; an older hook than the one that set the
    # state changes no state (set by the hook entry; None for screen reads)
    order: tuple[str, float] | None = None
```

**Permission.input and whole** (since 1.16). `text` stays what it was: the tool name and one value, cut at 500
characters. The hook of each harness adds `input`: every other value of the tool input, and that one when `text` does
not hold all of it, as `key: value` lines in the input's order (strings as they are, other values as compact JSON;
secrets redacted; control, format and other unseen characters but newline and tab spelled out as escapes), at most 6000
characters. `whole` is true only when nothing was cut or left out, and redaction changed nothing in `text`, `input` or
an option (`token="$(sh x)" make` would hide a command); an option with an unseen character is not whole either, nor
a request that came while another was waiting (the screen may still show that one). An input the hook did not see (a
prompt read off the screen) gives `""` and false. opencode's tool input is its permission request without the ids.
Cards, streams and the record a page is sent (`AgentView.record`) hold neither: `orberad node call dump` does.

**The prompt and its digest** (since 1.16, `agents.shown`): `prompt(rec) -> Prompt | None` (None: nothing that can be
answered) and `digest(rec) -> str`, the sha256 hex of the canonical JSON (sorted keys, no spaces) of
`[1, ref, state, state_since, permission or question]`, made from the record as stored: any change of text, input,
options, id or `state_since` changes it. For a question `text` is its title and `parts` hold the questions. `whole`
speaks of permissions only: it is always false for a question, which is answered without it.

```python
# file: src/orberad/model/turns.py
"""What an agent shows: its screen, its conversation, and a summary of both."""
from dataclasses import dataclass, field
from typing import Any

from orberad.model.agent import Option

ROLES = ("user", "assistant", "tool", "system", "event")
MARKERS = (
    "permission_pending",
    "waiting_input",
    "limit",
    "api_error",
    "background_started",
    "background_done",
    "compact",
    "queued",
    "interrupted",
    "screen",
)


@dataclass(frozen=True)
class PaneText:
    text: str  # requested history + visible rows, trailing blank lines removed
    cols: int | None = None
    rows: int | None = None
    alt: bool = False  # alternate screen (full-screen program): no scrollback
    ansi: bool = False  # text contains SGR escape sequences
    pane_id: str = ""
    ts: float = 0.0
    cursor: tuple[int, int] | None = None  # (x, y) within the visible rows
    fit: bool = False  # captured at the size that was asked for
    fit_why: str = ""  # why not, when a fit was asked for


@dataclass(frozen=True)
class ToolOutput:
    head: str = ""  # <= 20 lines
    tail: str = ""  # <= 5 lines
    lines: int = 0
    bytes: int = 0
    is_error: bool = False
    full_ref: str = ""  # for GET .../tool?ref=


@dataclass(frozen=True)
class Tool:
    id: str
    name: str
    kind: str = ""  # "bash" "edit" "read" "search" "web" "agent" "mcp" "other"
    summary: str = ""  # one line, e.g. "$ pytest -q", "Edit src/x.py (+12 -3)"
    input: dict[str, Any] = field(default_factory=dict)  # <= 2 KB, redacted
    output: ToolOutput | None = None  # None while the tool runs
    diff: str | None = None  # unified diff <= 200 lines
    background: bool = False
    subagent: dict[str, Any] | None = None  # {"ref", "title"}


@dataclass(frozen=True)
class Turn:
    id: str  # stable within the agent's conversation; clients replace turns by id
    seq: int = 0  # increasing within one page
    ts: str = ""
    role: str = "assistant"  # one of ROLES
    text: str = ""  # markdown, redacted, <= 8000 characters
    text_truncated: bool = False
    thinking: str | None = None  # <= 400 characters
    tools: tuple[Tool, ...] = ()
    marker: str | None = None  # one of MARKERS
    options: tuple[Option, ...] = ()  # with marker permission_pending / waiting_input
    expect_since: str = ""  # with marker permission_pending
    meta: dict[str, Any] = field(default_factory=dict)  # {"model", "tokens_out", "source_row"}
    html: str | None = None  # server-rendered text, web only (section 13)


@dataclass(frozen=True)
class TurnPage:
    turns: tuple[Turn, ...]
    cursor: str  # opaque; pass as since= to get what follows
    first: str = ""  # opaque; pass as before= to page backwards
    truncated_before: bool = False  # there are older turns: ask with before=first
    partial: bool = False  # the read budget ended before the page was complete
    more: bool = False  # a since= page stopped early; ask again with the new cursor
    reset: bool = False  # the cursor did not fit this conversation: replace everything held
    source: str = "transcript"  # "transcript" | "export" | "screen" | "fake"
    kind: str = ""
    key: str = ""


@dataclass(frozen=True)
class Brief:
    """Current state of one agent, derived from the record and the newest turns (planned beyond the
    record fields)."""

    ref: str
    state: str
    word: str
    since: str
    task: str = ""
    last_prompt: str = ""
    now: str = ""  # what it is doing
    # {"type": "permission"|"question"|"limit"|"background"|"error", "text", ...}
    blocked_on: dict[str, Any] | None = None
    last_tools: tuple[dict[str, Any], ...] = ()
    files_touched: tuple[dict[str, Any], ...] = ()
    source: str = "record"
```

```python
# file: src/orberad/model/actions.py
"""What is asked of an agent, by whom, and how it is started."""
from dataclasses import dataclass, field
from typing import Any

from orberad.kernel.types import Actor

__all__ = [
    "Actor",
    "Answer",
    "Launch",
    "LaunchSpec",
    "StartSpec",
]

@dataclass(frozen=True)
class Answer:
    """A person's reply to a permission prompt (choice) or a question (parts)."""

    choice: str | None = None  # option number as displayed
    label: str = ""  # its label exactly as displayed, whitespace collapsed
    # [{"key": "q0", "values": ["label"], "text": "free text"}]
    parts: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class StartSpec:
    kind: str
    cwd: str  # absolute or "~/..." on the target host
    actor: Actor
    prompt: str | None = None  # first message
    host: str | None = None  # None = this machine; other machines are planned
    model: str | None = None
    name: str | None = None
    tmux_session: str | None = None  # None = "orberad-<project>" on the base's tmux server
    resume: str | None = None  # session id to resume (harness cap "resume")
    # None = no worktree, "" = a worktree named after the agent, else its name (beside the repository)
    worktree: str | None = None
    join_project: str | None = None  # handled by groups.start (9.3); agents.start refuses it as planned
    group: str | None = None  # group id the new agent is assigned to by hand; handled by groups.start (9.3)
    origin: str = "user"
    refs: dict[str, str] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    args: tuple[str, ...] = ()  # extra harness arguments
    x: dict[str, Any] = field(default_factory=dict)
    successor_of: str | None = None  # ref of the agent whose name this one continues
    # "all" | "read": only tools that read files, and of MCP servers only core's own; a harness
    # without cap "read_only" refuses "read"
    tools: str = "all"


@dataclass(frozen=True)
class LaunchSpec:
    """What agents.start hands to Harness.launch."""

    key: str
    ref: str  # "host/key"
    kind: str
    cwd: str  # absolute, existing directory
    run_dir: str  # absolute, 0700, empty, created by agents.start
    hook_argv: tuple[str, ...]  # prefix of the hook command; the harness appends (kind, event)
    env: dict[str, str] = field(default_factory=dict)  # section 3.2, already merged
    prompt: str | None = None
    model: str | None = None
    resume: str | None = None
    args: tuple[str, ...] = ()
    mcp: dict[str, Any] | None = None  # filled by agents.start when orberad.mcp.server is importable and config [agents] mcp is not false; command from kernel.selfcmd.orberad_argv("mcp")
    settings: dict[str, Any] = field(default_factory=dict)  # config section [harness.<kind>]
    # top-level keys that core.launch_settings items add to the harness's settings file; only
    # keys the harness names in plugin_settings_keys
    plugin_settings: dict[str, Any] = field(default_factory=dict)
    tools: str = "all"  # "all" | "read" (StartSpec.tools, kept on the record)


@dataclass(frozen=True)
class Launch:
    """What Harness.launch returns. agents.start writes `files`, then runs `argv` in a new tmux
    window."""

    argv: tuple[str, ...]
    env: dict[str, str] = field(default_factory=dict)  # added over LaunchSpec.env
    # path relative to run_dir -> text, written 0600
    files: dict[str, str] = field(default_factory=dict)
    window_name: str | None = None
    # False: the harness cannot take a first prompt, so agents.start refuses one
    prompt_in_argv: bool = True
```

```python
# file: src/orberad/model/fleet.py
"""Many agents together: cards, hosts, groups and projects."""
from dataclasses import dataclass, field
from typing import Any

from orberad.kernel.types import Event
from orberad.model.agent import Limit, Permission, Question

__all__ = [
    "Assignment",
    "Card",
    "Event",
    "Fleet",
    "Group",
    "GroupRef",
    "GroupRow",
    "HostRef",
    "HostRow",
    "LayoutEntry",
    "Project",
    "Registry",
]

@dataclass(frozen=True)
class HostRef:
    name: str
    local: bool = False
    colour: int | None = None  # xterm-256 index


@dataclass(frozen=True)
class HostRow:
    name: str
    local: bool = False
    up: bool = True
    stale: bool = False  # data is older than one poll because the host did not answer
    error: str | None = None
    age_s: float | None = None  # age of the newest data
    colour: int | None = None
    group: str | None = None
    number: str | None = None
    kind: str | None = None  # "laptop" "desktop" "server" ... free text from config
    mode: str = "node"  # "node" | "agentless" | "off"
    interactive: bool = True
    tmux: bool = True
    version: str | None = None  # orberad version on that host
    counts: dict[str, int] = field(default_factory=dict)  # agents per display word
    x: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GroupRef:
    id: str
    name: str
    colour: int


@dataclass(frozen=True)
class Card:
    """The projection of a record that lists, graphs and chats show. Cheap to diff; no free text
    beyond caps."""

    ref: str
    host: str
    key: str
    sid: str
    kind: str
    state: str
    word: str  # one of WORDS (mark applied)
    state_since: str
    title: str = ""  # label, else summary, else model.card.short_title(task); one line <= 120
    attention: str = ""  # one line <= 160
    task: str = ""  # the first prompt, one line <= 80 (a title made from it is a short form)
    place: str = ""  # "repo", "repo/wt:branch", "~"
    cwd: str = ""
    branch: str = ""
    model: str | None = None
    name: str | None = None
    name_derived: bool = False
    group_id: str | None = None
    project_id: str | None = None
    main: bool = True  # false for subagents and pane leftovers
    parent: str | None = None  # ref of the owning card
    sub: bool = False
    host_stale: bool = False
    pinned: bool = False
    label: str | None = None
    mark: str | None = None  # mark state while it holds
    unseen: bool = False  # done and not looked at since
    origin: str = "user"
    refs: dict[str, str] = field(default_factory=dict)
    question: Question | None = None
    permission: Permission | None = None
    limit: Limit | None = None
    background: str = ""
    started_at: str = ""
    last_event_at: str = ""
    spawned_by: str | None = None
    started_by: str = ""  # as on the record (contract 8.4); "" = not said
    handoff_from: dict[str, Any] | None = None  # {"ref", "sid", "id", "kind"}
    handoff_to: tuple[dict[str, Any], ...] = ()  # the same of each successor, newest last
    dismissed: bool = False  # a person put it out of sight; lists leave it out
    resumable: bool = False  # dead with a session that its harness may resume
    x: dict[str, Any] = field(default_factory=dict)  # card.x.<plugin> from core.card_fields


@dataclass(frozen=True)
class Group:
    id: str
    name: str
    colour: int
    order: int = 0
    collapsed: bool = False  # default; surfaces keep their own override
    source: str = "manual"  # "manual" | "auto" | "rule"
    created: str = ""
    archived: bool = False
    description: str = ""
    keywords: tuple[str, ...] = ()
    # [{"type": "git_common"|"cwd_prefix"|"project"|<plugin rule>, "host": "*", "value": "..."}]
    rules: tuple[dict[str, Any], ...] = ()
    x: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GroupRow:
    """A group as the fleet shows it: the registry group plus counts of the cards of the answer."""

    id: str
    name: str
    colour: int
    colour_hex: str
    order: int = 0
    collapsed: bool = False
    source: str = "manual"
    counts: dict[str, int] = field(default_factory=dict)  # display word -> number of cards
    dormant: bool = False  # no live member
    description: str = ""


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    group: str  # group id
    members: tuple[str, ...] = ()  # agent refs
    collapsed: bool = False
    colour: int | None = None
    master: str | None = None  # ref of the member that folds the others
    created: str = ""
    x: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LayoutEntry:
    x: float
    y: float
    r: float | None = None
    at: str = ""
    by: str = ""


@dataclass(frozen=True)
class Assignment:
    group: str
    source: str = "manual"  # "manual" | "rule" | "auto"
    why: str = ""
    at: str = ""
    by: str = ""


@dataclass(frozen=True)
class Registry:
    rev: int = 0
    updated_at: str | None = None
    stale: bool = False  # this copy could not be refreshed from the hub
    groups: tuple[Group, ...] = ()
    assign: dict[str, Assignment] = field(default_factory=dict)  # agent ref -> assignment
    projects: tuple[Project, ...] = ()
    projects_rev: int = 0
    # group id (or "__none") -> position
    layout: dict[str, LayoutEntry] = field(default_factory=dict)
    layout_rev: int = 0
    # removed group id -> the group it went into (merge), None when removed; follow the chain
    gone: dict[str, str | None] = field(default_factory=dict)


@dataclass(frozen=True)
class Fleet:
    cards: tuple[Card, ...]  # ranked
    rev: int  # changes whenever anything below changes (except ages)
    epoch: str  # changes when the serving process restarts
    ts: str = ""
    all: bool = False  # subagents included
    hidden_count: int = 0  # non-main cards left out (0 when all)
    dismissed_count: int = 0
    hosts: tuple[HostRow, ...] = ()
    groups: tuple[GroupRow, ...] = ()
    groups_stale: bool = False
    projects: tuple[Project, ...] = ()
    projects_rev: int = 0
    layout: dict[str, LayoutEntry] = field(default_factory=dict)
    layout_rev: int = 0
    x: dict[str, Any] = field(default_factory=dict)
```

A card's title made from the first prompt is `model.card.short_title(task)`: the first sentence, without leading
reference tokens (`@agent:...`), markdown marks or a leading path (a prompt that is only a path gives its last part),
cut at a word near 48 characters with "…". Every surface shows `title` as it is (list, chat header, graph, inbox,
`orberad ls`, the page title); the page offers `task` in full as the title's tooltip.

```python
# file: src/orberad/model/history.py
"""The past of the fleet, and saved workspaces."""
from dataclasses import dataclass, field
from typing import Any

@dataclass(frozen=True)
class TimelineEvent:
    ts: str
    kind: str  # "agent.state" "agent.sent" "agent.message" ... or "x.<plugin>.<name>"
    ref: str | None = None
    host: str | None = None
    group: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    id: str = ""


@dataclass(frozen=True)
class Page:
    events: tuple[TimelineEvent, ...]
    cursor: str = ""  # pass back to continue
    more: bool = False
    start: str = ""  # window actually covered
    end: str = ""
    stale: tuple[str, ...] = ()  # machines whose part is missing, old or not indexed to the end
    titles: dict[str, str] = field(default_factory=dict)  # ref -> last known title of its events


@dataclass(frozen=True)
class Workspace:
    id: str
    name: str
    rev: int = 0
    root: dict[str, Any] = field(default_factory=dict)
    # tiling tree: {"type": "split", "dir": "h"|"v", "ratio": 0.5, "a": node, "b": node}
    #            | {"type": "panel", "id": "...", "panel": "<panel type>", "state": {...}}
    updated_at: str = ""
    x: dict[str, Any] = field(default_factory=dict)
```

**Prompts and answers** [available]. `Permission.id` identifies the request (the request id of opencode; for Claude Code and
Codex a hash of the tool call). `Question.kind` is the dialect: `claude`, `codex`, `form` (opencode), `screen` (a menu
read off the terminal: workspace trust, hook review, login; never answered by the program on its own) or `fake`.
`Permission.options` are what the screen or the harness showed; a UI shows one button per option. In an `Answer` to a
permission prompt, `choice` is the option number as the harness displayed it (a string) and `label` its label exactly as
displayed (whitespace collapsed); both are required. For a question, `parts = ({"key": "q0", "values": [label, ...],
"text": str?}, ...)` holds one entry per question part; values are option labels (for `form` questions option values are
accepted too) and `text` is typed text for the "type something" entry.

```python
# file: src/orberad/model/lifecycle.py
"""What is asked about an agent's life beyond one message, and what is found in past work."""

from dataclasses import dataclass, field
from typing import Any

from orberad.model.fleet import HostRef


@dataclass(frozen=True)
class HandoffSpec:
    """A new agent continues the work of another one. None means: the source's, or the default."""

    kind: str | None = None
    model: str | None = None
    host: str | None = None
    cwd: str | None = None
    note: str = ""  # an extra instruction of the person, <= 4000 characters
    transcript: bool = True  # hand over the conversation beside the brief
    close_source: bool = False  # stop the source once the new agent runs
    mark_old: str | None = None  # "done" | "idle": mark the source so
    expect_since: str | None = None  # state_since of the source as the person saw it


@dataclass(frozen=True)
class TranscriptSize:
    turns: int = 0
    bytes: int = 0
    dropped: int = 0  # oldest turns that would be left out
    source: str = "transcript"  # as TurnPage.source


@dataclass(frozen=True)
class HandoffPreview:
    """What a handoff would do. Reading it changes nothing."""

    source: str  # ref of the source agent
    kinds: tuple[str, ...]  # harnesses that can take over
    hosts: tuple[str, ...]  # machines it can run on
    defaults: dict[str, Any]  # {"kind", "model", "host", "cwd"}; model may be null
    brief: str  # markdown, redacted
    transcript: TranscriptSize = field(default_factory=TranscriptSize)
    warnings: tuple[str, ...] = ()
    group_id: str | None = None  # the new agent joins the source's group
    project_id: str | None = None  # and its project


@dataclass(frozen=True)
class DuplicateSpec:
    """A fresh agent with the parameters of another one; no conversation is copied."""

    prompt: str | None = None  # the only text the new agent gets
    model: str | None = None
    name: str | None = None
    host: str | None = None
    cwd: str | None = None
    expect_since: str | None = None


@dataclass(frozen=True)
class DeleteResult:
    ref: str  # as it was asked for, or host/key when the record was found
    eligible: bool  # dead and not a subagent: it can be deleted
    deleted: bool = False  # always false in a dry run
    code: str = ""  # why not: a refusal code, or "not_found"
    why: str = ""


@dataclass(frozen=True)
class SearchHit:
    ref: str
    turn: str  # Turn.id; pass as around= to the transcript
    snippet: str  # <= 160 characters, redacted
    ts: str = ""
    words: tuple[str, ...] = ()  # the searched words this turn holds


@dataclass(frozen=True)
class SearchResult:
    hits: tuple[SearchHit, ...] = ()  # newest first
    partial: bool = False  # not everything was searched, or the limit cut the list


@dataclass(frozen=True)
class Session:
    """A past or present conversation of a harness, whether or not an agent record holds it."""

    kind: str
    host: str
    session_id: str
    cwd: str
    title: str = ""
    ts: str = ""  # last activity
    ref: str | None = None  # the agent that holds it


@dataclass(frozen=True)
class SessionList:
    sessions: tuple[Session, ...] = ()  # newest first
    partial: bool = False


@dataclass(frozen=True)
class KindInfo:
    id: str
    label: str
    caps: tuple[str, ...] = ()
    default: bool = False


@dataclass(frozen=True)
class StartOptions:
    hosts: tuple[HostRef, ...]
    kinds: tuple[KindInfo, ...]
    recent: tuple[dict[str, Any], ...] = ()   # [{"path", "host", "ts"}], newest first
    projects: tuple[dict[str, Any], ...] = () # [{"name", "host", "path", "source"}]
    tmux_sessions: tuple[str, ...] = ()
    next_session: str = ""
    defaults: dict[str, Any] = field(default_factory=dict)   # {"kind", "host", "cwd"}
    # rows of chips from core.start_sources: [{"id", "label", "options": [{"id", "label", "detail",
    # "disabled": reason or None, "fill": {kind host cwd model worktree tmux_session group
    # join_project prompt}}]}]; an option only fills the form
    sources: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class DirListing:
    dir: str
    prefix: str
    entries: tuple[str, ...]
    exists: bool | None


@dataclass(frozen=True)
class ModelInfo:
    id: str
    label: str = ""
    provider: str = ""
    default: bool = False
    denied: bool = False


@dataclass(frozen=True)
class Upload:
    dir: str                                  # batch id "YYYYmmdd-HHMMSS-xxxxxx"
    name: str
    rel: str                                  # path relative to the agent's cwd
    path: str
    bytes: int
    mime: str
    in_cwd: bool


@dataclass(frozen=True)
class OutboxFile:
    name: str
    size: int
    mtime: float
```

`StartOptions.sources` [available] is filled by `GET /api/new/choices?host=&kind=&group=`, for both backends, from the
items of `core.start_sources` in boot order (`web.startsources.collect`): each `StartSource.options(ctx)` gets
`{"group", "host", "kind", "actor"}` (the query's values or None, and the requesting `Actor`). All sources together have
300 ms; a source that is late, raises or answers anything but a list of options with an `id` is left out and logged.
At most 12 options per source are kept; `label` (80), `detail` (200) and `disabled` (a reason, 200) are cut to one
line, and `fill` keeps only string values of the names above (each at most 4096 characters). Choosing an option only
fills the start form; the start itself goes through `POST /api/new` and its rails as always.
The New agent form shows each source that has options as a row of chips named by its `label` (`disabled` options stay
focusable and say why), asks again for another machine, kind or group, and on a press fills the fields that `fill`
names; `join_project` chooses the project. A prompt the person typed is never replaced by a chip's.

### 5.2 Codec

```python
# model.codec
def to_dict(obj: Any) -> Any
def from_dict(cls: type[T], data: Mapping[str, Any]) -> T
```

- `to_dict`: a dataclass becomes a dict of its fields in declaration order; nested dataclasses, tuples (to lists), lists
  and dicts are converted recursively; a field with `metadata={"flatten": True}` is not written as a key: its items are
  merged into the result where they do not clash with a declared field.
- `from_dict`: types come from `typing.get_type_hints(cls)`. Supported: dataclasses, `X | None`, `tuple[X, ...]`,
  fixed-length tuples such as `tuple[int, int]`, `list[X]`, `dict[str, X]`, `Mapping[str, X]`, `Any`, `str`, `int`,
  `float`, `bool`; a declaration using any other type raises `TypeError`. Keys not declared go into the flatten field when the
  class has one, otherwise they are ignored. A missing key takes the field default; a missing key without default, a
  `None` for a non-optional field, a wrong container or tuple length, a `bool` where `int`/`float` is declared or a
  non-string where `str` is declared raises `ValueError("<Class>.<field>: <reason>")`, with the whole path for nested
  data (`Agent.question.parts[0].text: missing`). An `int` is accepted for a `float` field.
- `from_dict(cls, to_dict(x)) == x` for every declared class.

### 5.3 Ids, states and the record store

```python
# model.ids
def valid_kind(kind: str) -> bool
def valid_key(key: str) -> bool
def valid_host(name: str) -> bool
def new_key(kind: str) -> str                    # "<kind>-<12 lowercase hex>" from secrets
def sid(host: str, key: str) -> str
def ref(host: str, key: str) -> str
def parse_ref(text: str) -> tuple[str | None, str]   # "box1/claude-x" -> ("box1", "claude-x"); "claude-x" -> (None, "claude-x")
def own_host(config: Config | None = None, env: Mapping[str, str] | None = None) -> str   # loads config itself when None

# model.state
def word(rec: Agent) -> str                      # display word (rules below)
def mark_holds(rec: Agent) -> bool
def apply(old: Agent | None, patch: Patch, *, now: str, source: str) -> Agent | None   # pure; None = nothing to write
def rank_key(card: Card) -> tuple                # sort key of the default ranking

# model.records
class RecordStore:
    def __init__(self, paths: Paths, *, host: str, journal: Journal | None = None, clock: Clock | None = None) -> None
    def get(self, key: str) -> Agent | None
    def all(self) -> list[Agent]                 # unreadable files are skipped (reported once through on_corrupt)
    def create(self, rec: Agent) -> Agent        # Refused("bad_request") if the key exists; journals agent.added (with "title" if it has one)
    def apply(self, key: str, patch: Patch, *, source: str) -> Agent | None
    def set_fields(self, key: str, fields: Mapping[str, Any], *, source: str) -> Agent   # surfaces: user fields allowed, harness rules not applied
    def set_state(self, key: str, state: str, *, source: str, event: str, fields: Mapping[str, Any] | None = None,
                  expect_since: str | None = None, reviving: bool = False) -> Agent
    def remove(self, key: str) -> None           # file and lock file; journals agent.removed {"title"?}
    def tombstone(self, key: str) -> None
    def untombstone(self, key: str) -> None
    def tombstoned(self, key: str) -> bool
```

State rules (`model.state.apply`), in order:

1. `old is None`: the patch is ignored (records are created only by `create`, so a stray hook never invents an agent).
2. `old.state == "dead"` and not `patch.reviving`: ignored (a late `Stop` after a kill must not resurrect the card).
3. `patch.skip_if_working` and `old.state == "working"`: ignored.
4. Fields in `USER_FIELDS`, `STORE_FIELDS` and `state` are dropped from `patch.fields` (only `Patch.state` changes the
   state); unknown field names go into `extra`.
5. Caps: `task` 80 (one line), `attention` 500, `last_prompt` 500, `last_output` 800. An empty `task` takes the first
   80 characters of a new `last_prompt`.
6. When the state changes: `state_since = now`, `summary = ""`; leaving `working` adds the elapsed time to
   `usage.working_s` and 1 to `usage.turns`; `attention` is cleared unless the new state is in `ATTENTION_STATES`;
   `question` cleared unless `waiting_input`; `permission` cleared unless `needs_permission`; `limit` cleared unless
   `limited`; `error_kind` cleared unless `error`; `background` cleared unless the new state is `done`;
   `startup_idle` cleared unless the patch sets it.
7. A mark that no longer holds (`base_state`/`base_since` differ) is removed.
8. `last_event_at = now`, `source = source`. If nothing but `last_event_at`/`source` would change and the state is the
   same, the result is still written (the card's age moves) but no state transition is reported.

Display word (`model.state.word`): a holding mark gives the mark's state; else `done` with non-empty `background` gives
`background`; else `done` with `seen_at >= state_since` gives `idle`; else the state.

Ranking (`rank_key`, used until a richer one replaces it): pinned first; then by word in the order `needs_permission,
waiting_input, error, limited, done (unseen), background, working, idle, done (seen), dead`; then newest
`last_event_at` first; then ref.

`RecordStore` writes each record with `JsonStore` semantics (4.4) at `records/<key>.json`. Every write journals exactly
one event: `agent.added` (create; `data = {"key", "rev", "kind", "cwd", "model", "origin", "to"}`, `to` the state it begins in), `agent.changed` (apply/set_fields/set_state; `data = {"key", "rev", "event"}` plus
`"from"` and `"to"` when the state changed) or `agent.removed`. `apply` on a tombstoned key is ignored unless
`patch.reviving`, which also removes the tombstone; tombstones expire after 24 hours. A `RecordStore` without a journal
writes no events (tests). `set_state` decides under the record's lock: `expect_since` not equal to the stored
`state_since` is `Refused("stale")` (with `state` and `state_since` in `extra`), and a `dead` record moves to another
state only with `reviving=True` (`Refused("dead")` otherwise; `dead` to `dead` is fine). `set_fields` and `set_state` refuse `STORE_FIELDS` and `"state"` in `fields` with
`Refused("bad_request")`. Every record write is validated through the codec first: a wrongly typed value or an unknown
state name raises `ValueError` and nothing is written. `own_host` loads the config itself when `config` is `None`, so the
hook honours `[instance] host_name`.

```python
# model.card
def card_of(rec: Agent, *, host_stale: bool = False, extra_x: Mapping[str, Any] | None = None) -> Card
def place(cwd: str, home: str | None = None) -> str
def rank(cards: Iterable[Card]) -> list[Card]
```

---

## 6. Harnesses and the hook entry

### 6.1 Protocol [available]

```python
# file: src/orberad/harness/base.py
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from orberad.model.types import Agent, Answer, Launch, LaunchSpec, PaneText, Patch, TurnPage

CAPS = frozenset(
    {
        "hooks",
        "resume",
        "questions",
        "models",
        "server_answers",
        "subagents",
        "transcript",
        "submit",
        "answer",
        "scrape",
        "around",
        "tool_output",
        "read_only",
    }
)


@dataclass(frozen=True)
class SubInfo:
    """One subagent a harness found for a live record (cap "subagents")."""

    id: str  # harness id of the subagent: [A-Za-z0-9_-]{1,48}
    state: str  # "working" | "done" | "error"
    title: str = ""  # description or agent type, one line <= 80
    prompt: str = ""  # opening prompt <= 500
    last_output: str = ""  # <= 800
    model: str | None = None
    transcript_path: str = ""  # file of its conversation, or "" (opencode: read by session id)
    session_id: str = ""  # opencode child session id
    started_at: str = ""  # ISO
    last_event_at: str = ""  # ISO of the last write
    attention: str = ""  # error text when state == "error"


class Harness(Protocol):
    """One per harness kind, contributed to core.harnesses. Every method but launch may be called in
    a short-lived process (the hook entry) and must not start threads or touch the network."""

    id: str  # the kind: "claude", "fake", ...
    label: str  # "Claude Code"
    caps: frozenset[str]  # subset of CAPS

    def launch(self, spec: LaunchSpec) -> Launch: ...

    def on_hook(
        self, event: str, payload: Mapping[str, Any], rec: Agent | None = None
    ) -> Patch | None: ...

    def scrape(self, pane: PaneText, rec: Agent | None = None) -> Patch | None: ...

    def transcript(
        self, rec: Agent, cursor: str | None = None, limit: int = 40, *, before: str | None = None
    ) -> TurnPage: ...

    def answer(self, rec: Agent, answer: Answer) -> None: ...

    def submit(self, rec: Agent, text: str) -> None: ...

    # Optional methods, called only when the cap is in `caps`:
    #   transcript(rec, cursor=None, limit=40, *, before=None, around=None) -> TurnPage
    #       cap "around": accepts around=<turn id>
    #   tool_output(rec, ref: str) -> dict  {"text": str, "bytes": int, "truncated": bool}
    #       cap "tool_output"; NotFound if unknown
    #   subagents(rec) -> tuple[SubInfo, ...]  cap "subagents"; never raises (returns ())
```

Rules for every harness (checked by the contract suite `orberad.testing.harness_contract`, section 6.6):

- `launch` is pure apart from reading `spec`: no files written, no processes. `Launch.files` keys are relative paths
  without `..`; `argv[0]` is a program name or absolute path; every env name matches `[A-Za-z_][A-Za-z0-9_]*`.
- `on_hook` and `scrape` are pure, never raise (any malformed payload gives `None`), return `None` for unknown
  events, and never set `USER_FIELDS` or `STORE_FIELDS`.
- `transcript` raises `NotFound` when the conversation cannot be read at all; it returns a page with `source="screen"`
  when only the screen is known.
- `submit` types text into the agent's TUI so that it is sent as one message; `answer` answers the open permission
  prompt or question. A harness without the cap raises `Refused("unsupported", ...)`.

**Optional methods** [available]. A harness has them only with the cap, and callers check the cap first. `around`:
`transcript(..., around=<turn id>)` returns the page around one turn. `tool_output(rec, ref)` returns `{"text", "bytes",
"truncated"}` for a tool of the conversation (`NotFound` when unknown). `subagents(rec)` returns one `SubInfo` per
subagent of a live record and never raises.

**Model methods** [available], cap `models`: `models(settings) -> tuple[ModelInfo, ...]` lists them (`settings` is
`[harness.<kind>]`); `switch_model(rec, model)` switches a running agent, or raises `Refused("unsupported")`.

### 6.2 Registry [available]

```python
# harness.registry
BUILTIN: Mapping[str, str] = {"claude": "orberad.harness.claude:HARNESS",
                              "fake": "orberad.harness.fake:HARNESS",
                              "codex": "orberad.harness.codex:HARNESS",
                              "opencode": "orberad.harness.opencode:HARNESS"}
def get(kind: str) -> Harness          # NotFound for an unknown kind; imports only that harness's module; cached
def kinds() -> tuple[str, ...]         # BUILTIN plus installed ones
def install(items: Iterable[Harness]) -> None   # called after boot with points.items("core.harnesses")
```

Every process that boots calls `install` afterwards (the hook entry never boots; it uses `BUILTIN`). The built-in
harnesses are contributed by `harness.contrib.Harnesses` as the very objects `get` returns. `install` does nothing for
an item that is the object already known under its kind (so a second boot in one process works), refuses any other
duplicate (built-in or installed) with `HarnessError`, and then adds nothing. A contributor therefore contributes the
same harness object every time it registers.

### 6.3 The hook entry [available]

Command: `<python> -P -m orberad.hook <kind> <event>` (`orberad hook <kind> <event>` is the same entry). Harnesses put
`LaunchSpec.hook_argv + (kind, event)` into their per-launch settings; `hook_argv` is `(sys.executable, "-P",
"-m", "orberad.hook")` of the process that started the agent, so it works without `Orberad` on `PATH`. `-P` keeps the
agent's working directory off the import path: a `json.py` in a project must neither break nor enter the hook.

`orberad.hook.main(argv, stdin=sys.stdin, env=os.environ) -> int` always returns 0 and prints nothing:

1. `ORBERAD_AGENT` missing or not a valid key: return (an agent the base did not start).
2. A watchdog timer (`ORBERAD_HOOK_WATCHDOG_S`, default 2.5 s) calls `os._exit(0)`: a late update is better than a
   blocked harness.
3. Read at most 1 MiB from stdin; anything but a JSON object: return.
4. `Paths.from_env(env)`, `RecordStore(paths, host=own_host(env=env), journal=Journal(paths.journal_dir))`.
5. `rec = store.get(key)`; `None`: return.
6. `patch = registry.get(kind).on_hook(event, payload, rec)`; `None`: return.
7. `store.apply(key, replace(patch, order=process_order()), source="hook")`, where `process_order()` is read at entry.
8. Any exception is swallowed (logged at debug level to stderr only when `ORBERAD_LOG=debug`).

**Hook order** [available]. Harnesses run hooks in the background, so their processes may finish in any order.
`process_order()` is `(boot id, start time of the hook process in seconds since boot)` from `/proc/self/stat` and
`/proc/sys/kernel/random/boot_id` (harnesses start hooks in order even when an interpreter is slow), else
`("clock", time at entry)`. `model.state.apply` keeps the order of the last hook that set the state in
`extra["hook_order"]`. A hook of the same boot that started earlier changes no state and no state-bound field
(attention, question, permission, last_output, ...); it may still fill `session_id`, `transcript_path`, `model` and `cwd`.
On an equal start time, `working` from a tool event (`PreToolUse`, `PostToolUse` or `skip_if_working`) does not beat
`done`, `idle` or `dead`. Another boot id, or a stored time more than 60 s newer than the hook's (a clock that started
again), never blocks. Patches without an order (screen reads, surfaces) are not ordered. This holds for every harness.

**Global hooks** [available]. `orberad hook install|uninstall|status --global [--kind claude] [--yes]` manages tagged
entries in Claude Code's own settings file (opt-in; an agent cannot install or uninstall). The entries run
`orberad hook KIND EVENT --global`, which without `ORBERAD_AGENT` takes the record of the pane `$TMUX_PANE` on the socket
of `$TMUX`, exits 0 silently when there is none, and never creates one.

### 6.4 Claude Code [available]

`launch`: `argv = [*settings.command, *settings.args, "--settings", "<run_dir>/claude-settings.json", ("--model", m),
("--resume", id), *spec.args, ("--", prompt)]`; `files = {"claude-settings.json": ...}`; `prompt_in_argv = True`;
`window_name = "claude:<basename of cwd>"`. The settings file:

```json
{"hooks": {
  "SessionStart":     [{"hooks": [{"type": "command", "command": "<hook_argv...> claude SessionStart", "timeout": 4, "async": true}]}],
  "UserPromptSubmit": [...], "Notification": [...], "Stop": [...], "StopFailure": [...], "SessionEnd": [...], "PreToolUse": [...],
  "PostToolUse":      [{"matcher": "AskUserQuestion", "hooks": [{"type": "command", "command": "... claude PostToolUse", "timeout": 4, "async": true}]}]}}
```

Each command string is `shlex.join(hook_argv + ("claude", event))`.

`on_hook` (payload fields as Claude Code sends them):

| Event | State | Fields |
|---|---|---|
| `SessionStart` | unchanged; `idle` with `reviving=True` when the record is dead and `source` is not `startup` (a late hook of a start that was killed at once) | `session_id`, `transcript_path`, `cwd` when given |
| `UserPromptSubmit` | `working` | `last_prompt` = `prompt`, `last_user_at` = now |
| `PreToolUse`, `tool_name == "AskUserQuestion"` | `waiting_input` | `attention` = first question + `[opt / opt]`; `question = Question(kind="claude", parts=())` (marks the open dialog) |
| `PreToolUse`, other tools | `working`, `skip_if_working` | none |
| `PostToolUse` (AskUserQuestion only) | `working` | none |
| `Notification` | `notification_type == "idle_prompt"` or "waiting for your input": `None`. Record waiting_input with an empty claude question and the message mentions permission: `None`. Message mentions AskUserQuestion: `waiting_input` "Agent asks a question" with an empty claude question (`None` if already waiting_input with attention). Message mentions permission: `needs_permission`. Otherwise `waiting_input` | `attention` = message |
| `Stop` | `done` | `last_output` = `last_assistant_message`, else the last assistant text of the transcript tail (reads at most the last 64 KiB of `transcript_path`) |
| `StopFailure` | `limited` when `error` is `rate_limit` or `billing_error`, else `error` | `attention`, `limit`, `error_kind="auth"` when the error text matches auth/login/credential/unauthori/oauth/api key |
| `SessionEnd` | `dead`; `None` for `reason` `clear` or `resume` (the same program goes on with another session) | none |
| anything else | `None` | |

Opening the question dialog (`PreToolUse` AskUserQuestion, or the AskUserQuestion notification) also sets
`question = Question(kind="claude", parts=())`; a card of such a record carries a question with no parts.
`PostToolUse` of any other tool and an empty payload give `None`. `Stop` with no text found sets `last_output=""`;
a sidechain row is skipped and only regular transcript files are read. `StopFailure` that is not an auth error clears
`error_kind`.

`submit(rec, text)`: on the record's tmux server and pane: text longer than 200 characters or containing a newline is
loaded into a uniquely named tmux buffer from stdin and pasted with bracketed paste (`paste-buffer -d -p`), otherwise
typed literally (`send-keys -l --`); then 0.5 s pause, `Enter`, 0.3 s pause, `Enter` again (Claude Code can swallow
the first Enter right after a paste; a second Enter on an empty prompt does nothing). Pauses use the injected clock.

`transcript`: the screen fallback: a page with one turn `{"id": "screen", "role": "event", "marker": "screen", "text":
<the last 8000 characters of the redacted peek text>}`, `source="screen"`, `cursor = "s" + sha1(text)[:12]` computed on
the redacted, capped text; a `cursor` equal to the current one or `before=` given gives an empty page with the same
cursor. A missing or unreadable pane raises `NotFound`.

**Full Claude Code** [available]. `caps = {"hooks", "submit", "resume", "questions", "answer", "scrape", "transcript",
"subagents", "around", "tool_output", "models", "read_only"}`.

*Launch.* The settings file also hooks `PermissionRequest`; every hook is `async` with a timeout of 4 s. With
`LaunchSpec.mcp`, `--mcp-config <run_dir>/claude-mcp.json` holds `{"mcpServers": {<name>: {"type": "stdio", "command",
"args", "env"}}}`, where `env` is the definition's plus the `ORBERAD_*` and `XDG_*` variables of the agent. Order of argv:
`command args --settings F [--mcp-config M] [--tools Read,Grep,Glob --strict-mcp-config] [--model m] [--resume id] spec.args [-- prompt]`,
where the bracket with `--tools` comes with `tools == "read"`: an allow-list, so a tool Claude Code adds later is not in
it; the built-in tools are those three, and of MCP servers only core's own (none without `LaunchSpec.mcp`). Its
`tool_flags`, refused with "read" in `spec.args` and in `[harness.claude] command` and `args` (the start is refused,
naming the key), are `--allowedTools --allowed-tools --disallowedTools --disallowed-tools --tools --permission-mode
--permissionMode --dangerously-skip-permissions --allow-dangerously-skip-permissions --settings --setting-sources
--settingSources --mcp-config --mcpConfig --strict-mcp-config --strictMcpConfig --agent --agents --plugin-dir --pluginDir
--plugin-url --pluginUrl --add-dir --addDir`, also as `--flag=value`. Not covered: the person's own hooks and settings files still apply (a hook
of theirs runs whatever it runs), and core's own MCP tools stay, with their rails (8.1, 9.4).
The settings file is `{**plugin_settings, "hooks": ...}` with `plugin_settings` cut down to `plugin_settings_keys` =
`{"statusLine"}` once more: a plugin never sets `hooks`, `permissions`, `env` or MCP servers, which would go around the
human-only rails. `--settings` wins over the person's own `statusLine`, so an item should run theirs and print its
output, or return None when they have one.

*Launch settings of plugins* (`core.launch_settings`, 17.1) [available]. `agents.start` and `revive` call, for one start,
every item whose `kind` is the harness's, in boot order, with the `LaunchSpec`, and pass the merged result as
`LaunchSpec.plugin_settings`. A harness names the top-level keys plugins may set in an optional attribute
`plugin_settings_keys: frozenset[str]` (missing = none); any other key is dropped and logged. Two items with the same
key: the first in boot order wins, the other is logged. An item that raises, gives something other than a dict with
string keys, or takes more than its `budget_ms` is skipped for that start and logged; a start never fails because of
one. The items are installed by every process that boots plugins (`agents.launchsettings.install`); a start that
another machine asks for over the node protocol boots only the light contributors and gets none.

*Hooks*, changes to the table above:

| Event | State | Fields |
|---|---|---|
| any with a non-empty `model` other than `<synthetic>` | as for the event | `model` |
| `PreToolUse` `AskUserQuestion` | `waiting_input` | `question` with all its parts (<= 4 parts of <= 12 options; `multi`, `custom`), `attention` |
| `PreToolUse`, other tools | `working`, `skip_if_working`; `None` when the open permission is of this same tool call | |
| `PermissionRequest` `AskUserQuestion` | `None` | |
| `PermissionRequest`, other tools | `needs_permission` | `attention` = `<tool>: <command, file or description>`, `permission` with the text and the hash of the call |
| `Notification` | also `None` while `needs_permission`, and for `permission_prompt` while a question is open | |
| `Stop` | `done` | also `background` from `background_tasks` (`"1 shell · 1 monitor"`, `""` when empty) |
| `SubagentStop` | `None` (not hooked) | |

*Screen* (`scrape`), first match wins: a usage limit → `limited`; an expired login → `error` with `error_kind="auth"`;
before the first hook (`transcript_path` unset) a menu → `waiting_input` with a `screen` question; a `screen` question
whose menu is gone → `working` with a task, else `idle`; a permission prompt or question older than 3 s with no menu on
screen (dismissed or answered by hand) → `working` with a spinner, `idle` at an idle prompt; a permission prompt
without options → the options of the menu; at an idle prompt of a `done` record the background footer; a `working`
record with no event for 6 s at an idle prompt without spinner → `idle`. A wrapped menu label is joined by the pane's
width: an indented line continues the label when its first word would not have fitted on the label's line within the
width less a right margin of 2 columns; otherwise it is description.

*Answer.* The menu is read again right before the keys. The option is found by number and label (never by a digit
alone), the marker moved with the arrow keys, verified, then Enter; an option no longer shown is `Refused("stale")` and
an answer that did not take is a `HarnessError`. A question's parts are answered in one call, tab by tab; ticks of a
multi-select are read back before anything is submitted.

*Conversation.* The session file (`transcript_path`, else found by session id), as normalised, redacted, capped turns
with stable ids `c:<offset>:<uuid8>`, paged with `since`, `before` and `around`; cursors of another file give the newest
page with `reset=True`. Without a readable file a live agent gets the screen page. `tool_output` returns up to 200 000
bytes; a persisted output file is read only from the session's own `tool-results/`. Contents of hidden files (`.env`,
keys) are never shown.

*Subagents* are read from `<session>/subagents/`, as read-only records: at most 20 per agent, written in the last 6 h; a
finished one leaves the list 10 min after its last write.

### 6.5 The fake harness and fake agent [available]

`caps = {"hooks", "submit", "answer", "transcript", "questions"}`. The fake agent is a small terminal program shipped in
the package (`python -m orberad.harness.fake.agent`), used by tests, the demo mode and the fixture fleet. It
emits **Claude Code shaped** hook payloads by running the hook command, so the Claude mapping above is exercised.

`launch`: `argv = [*selfcmd.module_argv("orberad.harness.fake.agent"), "--key", key, "--hook", <json of
hook_argv>, "--log", "<run_dir>/fake.jsonl", "--work-s", <settings.work_s>, ("--prompt", prompt), ("--mcp", <json of
spec.mcp> when spec.mcp is not None)]`, `prompt_in_argv = True`. The argv comes from `kernel.selfcmd.module_argv`, so
the fake agent also runs from the node archive.

Behaviour of the program:

- At start it prints `fake agent <key>`, emits `SessionStart {"session_id": <uuid4>, "transcript_path": <log>, "cwd":
  <cwd>, "source": "startup"}`, then shows the prompt `fake> ` and reads lines from its terminal.
- A line (or `--prompt`) is a message: emit `UserPromptSubmit {"prompt": line}`, log a user turn, work `work_s`
  seconds, log an assistant turn `reply: <line>`, emit `Stop {"last_assistant_message": "reply: <line>"}`. Empty
  lines are ignored.
- Scripted messages (first word): `/slow N` works N seconds emitting `PreToolUse {"tool_name": "Bash"}` every 0.5 s;
  `/stream N` writes the reply in N chunks, 0.2 s apart, as rows with the same turn id; `/ask Question?|A|B` emits
  `PreToolUse {"tool_name": "AskUserQuestion", "tool_input": {"questions": [{"question": ..., "options": [{"label":
  "A"}, {"label": "B"}]}]}}`, waits for the next line as the answer, then `PostToolUse` and replies `answer: <line>`;
  `/perm TOOL` emits `Notification {"message": "Claude needs your permission to use TOOL"}`, prints a numbered menu
  `1. Yes  2. Yes, always  3. No`, waits for `1`/`2`/`3`, then replies `permission: <n>`; `/limit` emits `StopFailure
  {"error": "rate_limit"}`; `/fail` emits `StopFailure {"error": "unknown", "error_details": "fake failure"}`; `/exit`
  emits `SessionEnd` and exits 0; `/crash` exits 3 without `SessionEnd`; `/tool NAME JSON` calls the named tool of the
  MCP server given with `--mcp` (through `harness.fake.mcpclient`) and logs `tool NAME: <result>` as an assistant turn.
- The log is JSONL, one row per turn change: `{"id": "t<n>", "ts", "role", "text", "final": bool}`; a streamed reply
  writes several rows with the same id, the last with `final: true`.
- Hook commands run with a 2 s timeout; a failing hook never stops the program.

`on_hook` is the Claude mapping of 6.4 plus two additions, so the UI can be built and tested without a real harness:
for `/perm` the patch also sets `permission = Permission(text=<message>, options=(1 "Yes", 2 "Yes, always", 3 "No"))`,
and for `/ask` it sets `question = Question(kind="fake", parts=(QuestionPart(key="q0", text=<question>,
options=<options>),))`. `Card.permission.expect_since` and `Card.question` are filled from the record by `card_of`
(`expect_since` = the record's `state_since`).

`transcript(rec, cursor, limit, before=)` reads that log: cursor `b<byte offset>`; `since` returns turns after the
offset plus the newest assistant turn again when it is not final; an offset beyond the file or a malformed cursor gives
the newest page with `reset=True`; `before` pages backwards. `answer` types the choice (or the first part's first value)
and Enter. `submit` types the text and one Enter.

### 6.6 Contract suite [available]

`orberad.testing.harness_contract.HarnessContract` is a pytest base class. A subclass sets `harness` (an instance)
and gets tests for the rules of 6.1 (launch purity and file safety, hook commands in the settings use `hook_argv`, on_hook
total on garbage payloads, protected fields never set, unknown events give `None`). `live = True` additionally starts the
agent on a real tmux server (`real_tmux` marker) and expects `SessionStart` to reach the record.

### 6.7 Codex [available]

`label = "Codex"`, `caps = {"hooks", "submit", "resume", "questions", "answer", "scrape", "transcript", "around",
"tool_output", "models"}`. No global file is changed.

- *Launch*: `command args ["resume"] <one -c hooks.<Event>=... per event> -c hooks.state={...} [-c mcp_servers.<name>={...}]
  [-m model] spec.args [-- [id] [prompt]]`. Events: `SessionStart UserPromptSubmit PreToolUse PostToolUse
  PermissionRequest Stop Interrupt SessionEnd`. `hooks.state` carries the trusted hash of exactly these commands;
  Codex's flag that skips hook trust is never used. The MCP server's `env` carries the `ORBERAD_*` and `XDG_*` variables.
- *Hooks*: `UserPromptSubmit` → `working`; `PreToolUse` of the question tool → `waiting_input` (a `Stop` without a last
  message then keeps it); other `PreToolUse` → `working`; `PermissionRequest` → `needs_permission`; `Stop` → `done`;
  `Interrupt` → `idle`; `SessionEnd` → `dead` (not for `clear` or `resume`).
- *Screen*: limits, login, the hook review menu before the first hook, permission options, prompts dismissed by hand.
- *Answer*: permissions and `screen` questions through the menu as for Claude Code; a `codex` question has no dialog and
  is answered by sending a message.
- *Conversation*: the rollout file, with turn ids `x:<offset>`.

### 6.8 opencode [available]

`label = "opencode"`, `caps = {"hooks", "submit", "resume", "questions", "answer", "server_answers", "scrape",
"transcript", "subagents", "around", "tool_output", "models"}`. No global file is changed.

- *Launch*: `command args --standalone [--session id] spec.args [--prompt=TEXT]`: each agent has a private server.
  `OPENCODE_CONFIG_CONTENT` (merged over the owner's config) names the plugin of this package, the model and the MCP
  server. `ORBERAD_OC_HOOK`, `ORBERAD_OC_INBOX`, `ORBERAD_OC_REPLIES` and `ORBERAD_OC_SESSION` tell the plugin where to report.
- *Events*: the plugin passes session, permission, form and execution events to the hook entry. Events of child
  sessions never touch the agent's state, except a child's `permission.*` and `form.*` events, which the plugin reports
  with `child: true`: they show on the parent with the text prefixed `subagent: `, and the request id (`Permission.id`,
  `Question.id`) is `<child session>/<id>` so that the answer goes to the child's session. `permission.asked` → `needs_permission` with the options Allow once, Allow
  always, Reject; `form.created` → `waiting_input` with a `form` question; a failed execution → `limited` or `error`; an
  interrupted one → `idle`.
- *Answer*: written to `<run_dir>/oc-inbox/` and applied by the plugin, which first checks that the request is still
  open, and replies in `<run_dir>/oc-replies/`. Nothing is typed.
- *Screen*: limits and login only.
- *Conversation and subagents*: its SQLite database, opened read-only, turn ids `o:<message id>`; a message's parts are
  taken from `data.content` when it is not empty, else from `session_part`. When the database cannot be read or its
  schema is unknown, a live agent gets the screen page.

---

## 7. tmux [available]

The base runs its own tmux server; it never talks to the default server or another program's socket.

```python
# tmux.server
class TmuxServer:
    def __init__(self, socket: Path, *, tmux_bin: str | None = None, timeout: float = 5.0,
                 runner: Callable[..., subprocess.CompletedProcess] | None = None,
                 server_pid: int | None = None) -> None
    socket: Path
    server_pid: int | None          # when set, a pane only counts on this tmux server process
    def run(self, *args: str, input: bytes | None = None) -> str          # stdout; TmuxError with stderr on failure
    def alive(self) -> bool
    def new_window(self, session: str, cwd: str, argv: Sequence[str], *, env: Mapping[str, str],
                   name: str) -> PaneInfo                                 # creates the session when missing
    def panes(self) -> list[PaneInfo]                                     # [] when no server runs
    def pane(self, pane_id: str) -> PaneInfo | None
    def capture(self, pane_id: str, *, lines: int = 200, ansi: bool = False) -> PaneText
    def send_text(self, pane_id: str, text: str) -> None                  # literal or bracketed paste (6.4 rule)
    def send_keys(self, pane_id: str, *keys: str) -> None                 # tmux key names: "Enter", "Escape", "C-c", "1"
    def kill_pane(self, pane_id: str) -> bool                             # False when already gone
    def resize(self, pane_id: str, cols: int, rows: int) -> None          # the pane's window
    def kill_server(self) -> None

def default_server(paths: Paths, config: Config | None = None) -> TmuxServer
def server_for(rec: Agent) -> TmuxServer                                  # from rec.tmux.socket, passes rec.tmux.server_pid; TmuxError when absent

@dataclass(frozen=True)
class PaneInfo:                                                           # tmux.panes
    pane_id: str; server_pid: int; session: str; window: int; window_name: str; pane: int
    pane_pid: int; command: str; cwd: str; activity: int; dead: bool
    def loc(self, socket: Path) -> TmuxLoc
```

- Every command is `[tmux_bin, "-S", socket, "-u", ...]` (`-u` keeps non-ASCII text intact in a non-UTF-8 locale);
  `tmux_bin` is the argument, else `ORBERAD_TMUX_BIN`, else `tmux`. `TMUX`, `TMUX_PANE` and `ORBERAD_AGENT` are removed from
  the child environment. Missing binary: `TmuxError("tmux not found")`.
- `default_server`: `[tmux] socket` from config or `paths.tmux_socket()`. The directory `/tmp/orberad-<uid>` is created
  0700; if it exists it must be a real directory (not a symlink) owned by this uid with no group/other permission bits,
  else `TmuxError` explaining it. A socket path longer than 100 bytes is refused.
- `new_window`: session names have `.`, `:`, `\` and non-printable characters replaced by `_` (empty becomes `orberad`);
  an existing session is targeted as `=<name>:` (exact match); `-d -P -F <format> -c <cwd> -n <name> -e K=V ...
  <argv...>`. The arguments are passed separately, which tmux executes directly; it would give a single one to its
  `default-shell`, so an argv of one element is run as `/bin/sh -c 'exec "$0"' <argv[0]>`. The whole tmux command,
  environment included, must stay under tmux's limit of about 16 KB (`TmuxError` otherwise). An argument ending in `;`
  is escaped so tmux does not read it as a command separator, and `#` is doubled in `-s`, `-n` and `-c` (tmux format-expands them). Env names must
  match `[A-Za-z_][A-Za-z0-9_]*` and values must not contain NUL.
- `capture`: `capture-pane -p [-e] [-J] -t <pane> -S -<lines>`; `-J` only when not on the alternate screen; size,
  alternate flag and cursor come from one `display-message -p` call.
- `send_text`: literal text starts with `--`; a buffer is named `orberad-<uuid4 hex>` and deleted in a `finally` when the
  paste fails.
- Pane-targeted methods accept only `%<digits>` (an empty target would mean "the current pane"). With `server_pid`
  set, `panes()` and `pane()` show only that server's panes, `kill_pane` returns `False` for a pane of another server,
  and `send_text`, `send_keys` and `capture` raise `TmuxError("... is gone")`. Pane ids restart at `%0` when a tmux
  server restarts, so this keeps an old record off a newer agent's pane.

---

## 8. Agents [available]

Only this machine today; other machines are planned (`StartSpec.host` other than this machine's name is
`Refused("unsupported")`).

```python
# agents (package __init__ re-exports these)
def start(spec: StartSpec) -> Agent
def send(ref: str | Agent, text: str, *, actor: Actor, expect_since: str | None = None,
         enter: bool = True, force: bool = False, typed: str | None = None) -> Agent
def peek(ref: str | Agent, *, actor: Actor, lines: int = 200, ansi: bool = False) -> PaneText
def kill(ref: str | Agent, *, actor: Actor, expect_since: str | None = None) -> Agent
def answer(ref: str | Agent, answer: Answer, *, actor: Actor, expect_since: str) -> Agent
def get(ref: str) -> Agent                       # resolve; NotFound / Ambiguous
def list_agents(*, include_dead: bool = True) -> list[Agent]
def cards(*, include_dead: bool = True) -> list[Card]   # card_of + rank
def set_user_fields(ref: str | Agent, fields: Mapping[str, Any], *, actor: Actor) -> Agent   # pinned tags label seen_at mark name dismissed

# also re-exported. The module is named in front.
# handoff
def handoff_preview(ref: str | Agent, spec: HandoffSpec, *, actor: Actor) -> HandoffPreview  # no side effects
def handoff(ref: str | Agent, spec: HandoffSpec, *, actor: Actor) -> Agent                   # the new agent, with the task of the source
# duplicate, brief
def duplicate(ref: str | Agent, spec: DuplicateSpec, *, actor: Actor) -> Agent
def brief(ref: str | Agent) -> Brief
# lifecycle
def delete(ref: str | Agent, *, actor: Actor, expect_since: str | None = None) -> str        # the ref
def delete_dead(refs: Sequence[str], *, actor: Actor, dry_run: bool = False) -> tuple[DeleteResult, ...]
def continue_(*, kind: str | None = None, actor: Actor) -> list[str]        # limited agents whose limit has ended
def wait(refs: Sequence[str], *, states: Sequence[str] = DONE_STATES, timeout: float = 600.0, any_: bool = False,
         poll: float = 0.5) -> WaitResult                                   # agents.results
def run(spec: StartSpec, *, timeout: float = 1800.0, out: str | None = None, force: bool = False,
        kill: bool = False) -> RunResult                                    # agents.results
# revive
def revive(ref: str | Agent, *, actor: Actor, expect_since: str | None = None) -> Agent      # same record
def revive_pending() -> tuple[Agent, ...]      # dead with their vanished tmux server; not killed, deleted or exited by a person
def revive_boot(*, actor: Actor, dry_run: bool = False) -> BootResult       # agents.results
# models (catalogue as model_catalogue), names, attach (command as attach_command)
def set_model(ref: str | Agent, model: str, *, actor: Actor) -> Agent
def model_catalogue(kind: str, *, fresh: bool = False) -> tuple[ModelInfo, ...]   # an empty or failed listing is not asked again for 60 s without `fresh`
def rename(ref: str | Agent, name: str | None, *, actor: Actor) -> Agent
def attach_command(ref: str | Agent, *, here: bool = False) -> list[str]     # here: tmux itself, no opener or template
# search, sessions, grep
def search(query: str, *, refs: Collection[str] | None = None, limit: int = 50) -> SearchResult  # None: every agent here
def sessions(*, host: str | None = None, kind: str | None = None, cwd: str | None = None,
             query: str | None = None, limit: int = 50) -> SessionList
def grep(pattern: str, *, days: int = 30, kind: str | None = None, limit: int = 200,
         regex: bool = False) -> tuple[dict[str, Any], ...]                 # {kind, session_id, path, ts, role, snippet}
# uploads, outbox
def upload(ref: str | Agent, name: str, chunks: Iterable[bytes], *, length: int | None, batch: str | None,
           actor: Actor) -> Upload
def uploads_list(ref: str | Agent) -> tuple[dict[str, Any], ...]            # batches {dir, files, bytes, mtime}
def uploads_gc(ref: str | Agent, *, older_than_s: float, actor: Actor) -> list[str]
def agents.uploads.compose(text: str, items: Sequence[Mapping], *, ref: str | Agent | None = None) -> str
# the message core makes of a text and its attachments [{rel, mime, bytes}]; with `ref` each must be that agent's upload
def outbox_list(ref: str | Agent) -> tuple[OutboxFile, ...]
def outbox_open(ref: str | Agent, name: str) -> tuple[Iterator[bytes], int]
def outbox_publish(path: str, *, actor: Actor, move: bool = False) -> dict[str, Any]
# choices
def complete_dir(path: str) -> DirListing
def start_options(*, kind: str | None = None) -> StartOptions

# agents.rails
def check(actor: Actor, action: str, rec: Agent | None, expect_since: str | None = None) -> None   # raises Refused
def cli_actor(env: Mapping[str, str] | None = None, pid: int | None = None, *, proc: Path = Path("/proc")) -> Actor
def inside_agent(env: Mapping[str, str] | None = None, pid: int | None = None, *, proc: Path = Path("/proc")) -> str | None   # agent ref or "unknown"

# agents.resolve
def resolve(text: str, records: Iterable[Agent], *, host: str) -> Agent
```

`agents` knows this machine's records and nothing above them. Whoever calls it (the real backend, the MCP tools, a CLI
command) does the rest, with `hosts` and `groups` once they exist: running the operation on another machine
(`StartSpec.host`, `HandoffSpec.host`, `DuplicateSpec.host`, `sessions(host=)`), joining a new agent to a group or project
(`StartSpec.group` and `join_project`, the source's group and project after a handoff or a duplicate, the `group_id` and
`project_id` of a `HandoffPreview`, which `agents` leaves empty), taking a deleted agent out of its group and project, and
turning a search scope into `refs`.

The process-wide context (paths, config, record store, tmux server, clock) is `agents.records.context()`, built lazily
from the environment and replaceable in tests with `agents.records.use(ctx)`.

The `[models]` rules are public in `agents.models` [available], so that a plugin that starts or switches models keeps
them without a copy: `denied(model: str) -> bool` says whether a glob of `[models] deny` matches the id (case ignored);
`resolve(kind: str, model: str | None) -> str | None` maps an alias of `[models] alias` to its model and raises
`Refused("denied_model")` when the model, or the label the harness lists it under, is denied; `None` stays `None`.

### 8.1 start

1. `rails.check(spec.actor, "start", None)`, then `rails.check_labels(spec)` (8.4).
2. Harness by `spec.kind` (`NotFound` for an unknown kind); `spec.host` must be `None` or this machine
   (`Refused("unsupported")`); `spec.join_project` and `spec.group` are `Refused("planned")`;
   `spec.resume` on a harness without the `resume` cap is `Refused("unsupported")`; a model that `[models] deny` matches
   is `Refused("denied_model")` (an alias is resolved first). Any other model name goes to the harness as it is, listed or not.
   The record's name is `spec.name` checked by `names.check`, else the next free word, or the successor name of
   `spec.successor_of`. With `spec.worktree` (a name; `""` = the agent's name) a new worktree on branch `agent/<slug>`
   is the agent's directory (`Refused("bad_request")` with `resume`, outside a repository, or in one without a
   commit); a start that fails removes it again and keeps the branch.
   **Git and a repository an agent can write** (`agents.gitx`, every git call of core's agent operations): no
   file-system monitor, no hook (neither the hooks directory nor a `hook.<name>` of any configuration), no content
   filter of the repository's configuration (included files and the worktree's scope count), no remote (a partial
   clone stays partial), no `GIT_*` variable of the caller, no index lock for a read, no prompt; a time limit that ends
   the whole process group, and at most 2 MiB of output. The person's global and system filters run as ever. Filters are
   switched off by name, as the configuration stood a moment before, so a process that writes it in between can still
   start one. A new
   worktree is made without files and checked out from inside, so that an include that holds there alone is seen.
   `spec.tools` is `"all"` or `"read"` (else `Refused("bad_request")`). `"read"` is an allow-list: only tools that read files,
   and of MCP servers only core's own (which keeps its usual rails), so no shell, file writes, web or subagents; a harness without
   the cap `read_only` refuses it (`Refused("bad_request")`, "<label> cannot start with reading tools only") rather than
   start with more, and so do `spec.args`, or `command` and `args` of `[harness.<kind>]`, that name one of the
   harness's optional `tool_flags` (its own tool and
   permission flags). The record keeps `tools`; `revive`, `duplicate` and `handoff` start with the record's `tools`
   again, and refuse where the harness cannot. Today only Claude Code has the cap; Codex and opencode refuse until a
   real run proves their mapping. A start asked for by an agent whose record here says `tools = "read"` is itself
   `"read"` (`rails.start_tools`, in `agents.start` and in `hosts.route.start` before a start goes to another machine,
   so MCP, the command line inside an agent, `duplicate` and `handoff` alike); a harness without the cap then refuses,
   saying so, and a caller whose record is not found changes nothing. Reviving an agent keeps that agent's own `tools`,
   and a reading agent can still message others under the usual rails. `hosts.route.start` refuses `"read"` towards a
   machine that has not reported an interface of at least 1.5 (`unsupported`, "update orberad there"), as an older core
   would drop the field and start a full agent; and `hosts.route.duplicate`/`handoff` of an agent on another machine
   asked by a reading agent are refused unless that agent's record says `"read"` too (`rails.check_remote_tools`; a
   record without the field has every tool).
3. `cwd`: `~` expanded, must be an absolute path to an existing directory (`Refused("bad_request")`); stored resolved
   (`realpath`). After every check (a worktree already made is taken back when it refuses),
   `agents.start.admit(spec.actor)` calls `agents.startcap.take(spec.actor)`, so refused starts do not count; `revive`
   passes the same `admit` once after its own checks. An agent actor
   (`actor.agent` set, `"unknown"` counting as one agent) may start `LIMIT = 3` agents per `WINDOW_S = 60` s, counted
   in `<state>/startcap.json` (`{"starts": {"<agent>": [epoch, ...]}}`, shared by all processes) on the machine that
   starts; beyond that `RateLimited(<seconds to wait>)`. A person is never limited. Every way to start (MCP tools, the
   command line, another machine's `start` op, `revive`, `duplicate`, `handoff`) passes the calling agent in the
   actor, so all count.
4. Key `model.ids.new_key(kind)`; run dir `paths.agent_run_dir(key)` created 0700.
5. Record created through `RecordStore.create`: `state = "working"` with a prompt, `"idle"` without (the prompt loses
   control characters as in `send`); `source="start"`, `origin`, `refs`, `spawned_by = spec.actor.agent` (`"unknown"` for an
   agent nobody can name), `started_by = rails.started_by(spec.actor)`, `cwd`, `project`/`branch` (one `git rev-parse` bounded to 0.5 s; `project` falls
   back to the directory's name and only `branch` stays empty on failure; inside a repository the same call gives
   `extra["git_common"]`, the absolute git common dir), `model`, `name`, `run_dir`, `started_at`,
   `task`/`last_prompt` from the prompt. When resuming, `session_id` is `spec.resume`.
6. `Launch = harness.launch(LaunchSpec(...))`; `files` written 0600 inside the run dir (a path escaping it is a
   `HarnessError`), and beside them `launch.sh` (0600, a reserved name): `exec <shlex.join(launch.argv)>`.
   `agents.start.write_launch(run_dir, launch, *, env=None, again=False)` does both and returns the command
   `("/bin/sh", "<run_dir>/launch.sh")`; `env` is exported by that script, so that no value shows on a command line, and
   `again` replaces the files of an earlier launch (revive). A harness with `prompt_in_argv = False` cannot take a first
   prompt: `HarnessError`.
   `LaunchSpec.mcp` is `{"name": "orberad", "command": selfcmd.orberad_argv("mcp"), "env": {}}` when
   `orberad.mcp.server` can be found (`importlib.util.find_spec`) and config `[agents] mcp` is true; else `None`.
7. tmux: `new_window(session=spec.tmux_session or "orberad-" + project, cwd, <that command>, env={},
   name=launch.window_name or "<kind>:<basename>")`; the record gets `tmux` (`TmuxLoc`) and `pid` (the pane pid,
   which is the harness itself because of the `exec`).
8. Any failure after step 4 removes the record (no tombstone) and the run dir, then re-raises; nothing is journaled
   for a failed start except the `agent.added`/`agent.removed` pair.

Neither the user's shell nor tmux's command limit touches a first prompt. One over 100 000 bytes of UTF-8 is
`Refused("bad_request")` before anything is created (Linux takes no single program argument over 128 KB). `send`
accepts up to 100 000 characters.

### 8.2 send

1. Resolve; `rails.check(actor, "send_force" if force else "send", rec, expect_since)`.
2. Text: `\r\n` and `\r` become `\n`, then control characters except `\n` and `\t` are removed; empty after stripping:
   `Refused("bad_request")`; more than 100 000 characters: `Refused("bad_request", "text too long")`.
3. Without `force`: `Refused("permission_pending")` for `needs_permission`, for `waiting_input` with a question of kind
   `claude`, `screen` or `form` (a dialog whose Enter would choose whatever is selected), and, for a harness with the
   cap `scrape`, when `harness.screen.read_menu` finds a menu on the pane (one no hook told of). Nothing is typed.
4. The pane only counts when its tmux server pid equals `rec.tmux.server_pid`; otherwise `NotFound("pane is gone")`.
   `harness.submit(rec, text)` (`enter=False` types without Enter through the tmux server directly and does not change
   the state).
5. With Enter: `set_state(working)` unless `needs_permission`, fields `last_prompt`, `last_user_at`; the state change
   is made with `expect_since` and skipped (only those fields are written) when the record moved on or died meanwhile, so
   neither a fast turn that already ended nor a killed agent is turned back into `working`. The journal gets `agent.sent {"key", "text" (<= 200,
   redacted), "surface", "device"?, "refs"?}` also with `enter=False`; `refs` lists the `<prefix>:<id>` of the
   `@<prefix>:<id>` tokens of the whole text as it was written (before the cut; since 1.14 before `core.refs` added its
   data, so a token inside a resolver's own data is not listed: the web passes that text as `typed`) whose prefix a `core.refs` item registered, in order, each
   once, at most 20 (`agents.send.refs_in`).
   When the acting `Actor` names an agent (MCP `fleet_send`, an agent's `orberad send` or `put`), the data also has
   `"from": "<host>/<key>"` (the sender's ref, as the stamp says) and `"hop": n` (1 to 3); a person's send, and one of
   an agent not known to its machine (stamp `from=unknown`), carries neither. Both come from the `Actor` alone, never
   from the text or a request body (`agents.stamp.sender`): an agent of this machine counts its hop from its record, a
   sender on another machine is what that machine says (`Actor.hop`, 1 when it says none). It is a claim, like the
   stamp: a plugin may show it, not decide rights by it. `agent.sent` with these fields is a public bus event, and
   the timeline keeps them (9.5), so `Backend.timeline(...)` and `GET /api/history?kinds=agent.sent` return them.

### 8.3 peek and kill

`peek`: `rails.check(actor, "read", rec)`; `tmux.server_for(rec).capture(...)`; a pane that no longer exists (or whose
tmux server pid differs from `rec.tmux.server_pid`) raises `NotFound("pane is gone")`.

`kill`: `rails.check(actor, "kill", rec, expect_since)`; dead: `Refused("dead")`; `kill_pane`; `set_state("dead",
event="kill")`. A pane that is already gone is not an error: the record is still marked dead without killing anything.
The run dir stays until the record is deleted.

With `fit=(cols, rows)` `peek` first resizes the agent's window (bounds 20..500 by 5..300) unless a terminal is
attached to its session, the server is not the program's own, or tmux refuses: the result then has `fit: false` and
`fit_why`.

**Answer** [available]. `answer` needs a person (`human`), `expect_since` and `needs_permission` or a waiting question.
The pair of number and label must be an offered option, and question parts must fit the question
(`Refused("bad_request")`, `Refused("stale")`). Only one answer is typed at a time (`Refused("busy")`); the record is
read again under that lock, the harness answers, and the state goes to `working` (`idle` after a `screen` question
without a task) unless a hook moved on first. Since 1.16 `answer(..., shown=digest)` (agents.shown, 5.1) is refused
(`stale`, "the agent asks something else now") when the agent no longer asks exactly that: checked before and again
under the answer lock, right before the harness types. `answer(..., tap=)` is how a person channel answers (10.11):
it needs `shown`, a permission prompt that is `whole` (else `unsupported`) with known options (else `stale`), or a
question that is not of kind `screen` (else `unsupported`: folder trust and settings are asked in such menus), and
the tap is spent by the call. The journal gets `agent.answered {"key", "what":
"permission"|"question", "choice"?, "labels": [str] (each <= 80, redacted), "surface", "device"?}`.

**Watcher** [available]. The built-in contributor `agents.contrib:AgentsCore` (`core.agents`, real backend only) adds the
worker `agents.watch`, every `[agents] watch_s` seconds. A pass marks agents whose pane or process is gone as dead,
reads the screens that hooks say nothing about (dialogs before the first hook, limits, lost ends of turns) and keeps
subagent records (key `<kind>-sub-<id>`, `parent` set; read-only, never messaged, answered or killed). `list_agents` and
`cards` run a pass themselves when no process ran one in the last 3 s. After that a pass answers Claude's trust dialog
where `[harness.claude] pretrust` allows it (only for an agent a person started, in its first 120 s), keeps
`<state>/revive.json` up to date (an agent a person ended, by `kill`, `delete` or Claude's `/exit`, which a
`SessionEnd` with reason `prompt_input_exit` reports as `extra["ended"] = "person"`, is never offered again), removes temporary files that stopped hooks left, lists agents found on
`[discover] extra_sockets` (origin `discovered`, read-only) and applies the `[models]` deny rules to running agents.

**Journal.** The operations append `agent.renamed`, `agent.model_switched`, `agent.model_denied`, `agent.deleted`,
`agent.continued`, `agent.handoff`, `agent.duplicated`, `agent.uploaded`, `agent.published`, `agent.revived` and
`agent.pretrusted`.

### 8.4 Rails

| Action | Allowed for |
|---|---|
| `read` | everyone |
| `start` | role owner; humans and agents (hop limits are planned) |
| `send` | role owner; not a subagent record; not dead |
| `send_force` | role owner, `human`; not a subagent record; not dead |
| `answer` | role owner, `human`, `expect_since` required; not a subagent record; not dead |
| `kill` | role owner and (`human`, or `actor.agent == rec.spawned_by`); not a subagent record; not dead |
| `delete` | role owner and (`human`, or `actor.agent == rec.spawned_by`); not a subagent record; dead (else `alive`) |
| `upload`, `continue` | role owner; not a subagent record; not dead |
| `outbox_publish` | role owner; `human`, or an agent for its own record; not a subagent record |
| `handoff`, `duplicate` | role owner; not a subagent record. `close_source` also needs what `kill` needs, `mark_old` what `mark` needs, checked before anything starts |
| `revive` | role owner; not a subagent record; dead (else `alive`) |
| `model` | role owner; not a subagent record; not dead |
| `dismiss` | role owner |
| `mark`, `seen`, `pin`, `label`, `name` | role owner; `mark` not on a dead record; an agent actor names only itself and agents it started (`inside_agent`) |

Common checks, in this order: unknown action → `Refused("bad_request")`; `actor.role == "viewer"` for anything but
`read` → `viewer`; a `human` requirement not met → `human_only`, or `inside_agent` when `actor.agent` is set;
`expect_since` given and not equal to `rec.state_since` → `stale` (with `state` and `state_since` in `extra`);
subagent (`rec.parent` set) where the table says so → `subagent`; `dead` where it matters → `dead`; a live agent for
`delete` and `revive` → `alive`. The rails make these refusals, so every surface gives the same ones. An `answer` without
`expect_since` is `Refused("bad_request")`. `"unknown"` is nobody in particular: an unknown agent matches no
`spawned_by` `"unknown"`, for `kill`, `delete` and `name` as for `sweep`'s `only_spawned_by`. A record with origin
`discovered` (found on a tmux server the program does not own) is refused `unsupported` for `send`, `send_force`,
`answer`, `kill`, `model`, `handoff` and `continue`.

A plugin surface (`plugin:<id>`) is never human. Since 1.16 `check(..., tap=None)` lets one thing through for it: the
action `answer` with a live tap (`agents.taps`, made only by a person channel and by the node for one; known by
identity, neither copied nor pickled, used once) for exactly that agent, whose chat may still answer (read from disk
then), and an actor that names no agent. With any other action a tap changes nothing.

**A person of another machine** (since 1.17). All that the asked machine sees of such a request is the command line
`orberad node call`, so it looks what is above it. `rails.relay_state(pid=None, *, proc=Path("/proc"))` is the one
function that walks the ancestors for this; it needs `/proc` and gives, from the parent upwards:

| state | when |
|---|---|
| `ssh` | a root-owned process named `sshd*` is among the 20 nearest ancestors, and no known harness is between |
| `no_proc` | `/proc` cannot be read, for itself or for an ancestor |
| `namespace` | the process is in a user namespace of its own |
| `agent` | a known harness comes first, at any height; or the chain is over 1000 long |
| `sshd_user` | a process named `sshd*` is above that does not run as root, and no root-owned one |
| `tailscale` | a root-owned `tailscaled` is above, and no `sshd*` |
| `none` | nothing of this |

`rails.over_ssh()` is `relay_state() == "ssh"`. `rails.believed(state)` is true for `ssh`, and for every other state but
`agent` when the config files of this machine set `[fleet] accept_relayed_people = true` (`rails.accepts_relayed()`).
The setting is in no settings schema, `settings.json` has no say, and it never makes an agent's request a person's: an
actor that `inside_agent` or the request names as an agent stays one. `rails.relay_refusal(host, state)` is the sentence
a person reads instead, `agent=True` the one for an agent. The table is in
[hosts.md](hosts.md#who-may-answer-from-another-machine). This guard stops a request that only *states* a person or an
agent; it does not hold a program of the same user that changes core's files or config, runs core's code changed or in an
environment of its own making (`XDG_CONFIG_HOME`, `ORBERAD_HOME`, `PYTHONPATH`, `ORBERAD_AGENT`, a false `/proc`), or runs a
command where `cli_actor` sees no agent. The stand-in ssh of the tests (`testing/relaymark`) answers `ssh` in its place;
it is neither in the wheel nor in the node archive, so an installed `orberad` does not bring it.

A refusal `inside_agent` that another agent might not have got (`kill`, `delete`, `name`, `outbox_publish`) has `extra`
`{"by_ref": true}` (since 1.17).

`cli_actor` gives `Actor("cli", human=True)` outside agents and
`Actor("cli", human=False, agent=<ref>)` inside one: `ORBERAD_AGENT` set, or an ancestor process (up to 8 levels, read
from `/proc` where available; both take the keyword `proc: Path = Path("/proc")` as a test seam) whose command is a
known harness (`claude`, `codex`, `opencode`); the agent ref is then `"<host>/<ORBERAD_AGENT>"` or `"unknown"`.

`set_user_fields` maps each field to a rails action: `pinned` → `pin`, `tags` and `label` → `label`, `seen_at` →
`seen`, `mark` → `mark`, `name` → `name`, `dismissed` → `dismiss`. `dismissed` takes `True` or `None`, is stored as
`dismissed_since = state_since`, and is refused (`busy`) for a working, waiting, blocked or background agent. `seen_at` takes `True` (now) or `None`; `mark` is refused on a dead record.

**Labels an agent may set** (`rails.check_labels(spec)`, in `agents.start` and before a start is relayed). Plugins read `origin` and `refs`, so a start whose actor names an agent (`"unknown"` too) is refused
`inside_agent` when it sets a ref, or an origin other than `user`, `mcp`, `web`, `handoff` or `duplicate`. This holds for
`orberad new`, the MCP tools, `duplicate`, `handoff`, the node op `start` and `StartSpec` alike. A command line that is not
inside an agent keeps both (an outside scheduler labels its runs so). A plugin's code that acts for an agent is
excepted: the plugin of `actor.surface` `plugin:<id>`, and every package `orberad_<id>` among the callers, may set the
origin and ref keys of its own namespace (its id, or the id followed by `_` or `-` and more, `-` and `_` alike:
`runner`, `runner_run`), and ref keys in no installed plugin's namespace (disabled plugins are installed). A plugin that
starts an agent from a thread of its own names itself with its surface: its package is not among the callers there. The
machine that relays a start does this check, the other one does not repeat it; an agent that runs `orberad node call start`
itself is checked where it runs. None of this holds against a process of the same user that writes the records itself.

Every ref is refused, not only those of installed plugins: a plugin installed later would read what an agent wrote
before. So a harmless tag (`orberad new --ref my-tag=7`) is refused inside an agent too; a program that tags its starts,
such as an assistant or a scheduler, runs outside any agent or is a plugin. The refusal says so.

**What a record proves.** Nothing here is a signature: a same-user process can write any record. The table is what
core's own surfaces keep.

| Field | Who can set it | What may be decided by it |
|---|---|---|
| `started_by` | core, once, at the start, from the acting actor; never a client, `StartSpec`, `x` or `set_user_fields` | `"person"` (a signed-in device's click or key in the web of this machine) and your own `"plugin:<id>"` may carry rights, together with your own store, on a record of this machine. `"cli"`, `"agent"`, `"unknown"` and `""` carry none |
| `origin`, `refs` | the starting surface or plugin; not an agent, except as above; a command line outside agents, so anything that hides where it runs | display and finding; never a right |
| `spawned_by` | core: the acting agent, as `ORBERAD_AGENT` names it, which a process can set to another agent's key | whom an agent may kill or delete (the rails). `None` is not "a person" |
| `handoff_from`, `handoff_to`, `duplicate_of` | core, at a handoff or duplicate, which any agent may ask for | links only: no right travels to a successor |

`rails.started_by(actor)`: a surface `plugin:<id>` gives that; else an actor that names an agent gives `"agent"`
(`"unknown"` when nobody can name it); else `cli` gives `"cli"` (not seen inside an agent, which proves no person); else
`web` with `human` and a device gives `"person"`; anything else `"unknown"`. `human` is set by a route that asks for the
mark of a click or a key: hand-off, duplicate, revive and, since 1.19, `POST /api/new` (before, a start from the New form
was recorded `"unknown"`). A start, handoff or duplicate that another
machine relays is `"agent"` or `"unknown"` when its actor names an agent, else always `"cli"`, also for a person's click or
a plugin there: what this machine sees is the command line `orberad node call`, which any process can run with any request.
So a plugin that starts an agent on another machine keeps the ref in its own store. The card of another machine's agent
shows what that machine says. A process that hides where it runs (`setsid`, no `ORBERAD_AGENT`) gets `"cli"` and nothing
better by any command; it could pair a device of its own, as every process of the account can. `handoff` and `duplicate` take `refs`, `origin`, `spawned_by` and `started_by` from the acting caller,
never from the source; only `tools` is the source's (a successor of a `"read"` agent is `"read"`).

---

## 9. Machines, groups, timeline, workspaces [available]

Frozen signatures; shapes in section 5.

```python
hosts.fleet.snapshot(*, all: bool = False, max_age: float | None = None, wait: float = 1.5) -> Fleet   # [available]
hosts.node.call(host: str, op: str, payload: Mapping[str, Any], timeout: float = 20.0) -> dict         # [available]
    # ops: info dump start act peek transcript sessions sweep tool complete-dir models choices search
    # delete_dead upload outbox grep journal; plugin ops via core.node_ops; groups.view and groups.apply
    # are contributed by groups, journal by timeline, workspaces.view and workspaces.write by workspaces.
    # The acting Actor travels in payload["actor"] (surface human agent role); the node sets via to
    # node:<sender> and runs the rails itself. Operations on an agent travel as `act` actions (9.2);
    # only `grep` stays planned.
groups.apply(op: str, actor: Actor, expect_rev: int | None, **args: Any) -> Registry                    # [available]
    # ops: new set rename merge rm rule order reorder describe layout project
groups.view() -> Registry                                                                              # [available]
timeline.query(scope: str | None, window: tuple[str, str], kinds: Sequence[str] | None, limit: int = 200) -> Page   # [available]
    # scope: None (all), "host/key", "group:<id>", "host:<name>"
timeline.lanes(scope: str | None, window: tuple[str, str], res: int | None = None) -> dict              # [available]
workspaces.save(id: str, name: str, root: Mapping[str, Any], expect_rev: int | None, actor: Actor) -> Workspace   # [available]
workspaces.list() -> list[Workspace]                                                                   # [available]
workspaces.delete(id: str, expect_rev: int | None, actor: Actor) -> None                               # [available]
workspaces.order(ids: Sequence[str], actor: Actor) -> list[Workspace]                                  # [available]
```

### 9.1 Group and project operations

This table is the contract of `groups.apply`, of `Backend.group_op(op, args, actor, expect_rev)` (11.4) and of
`POST /api/groups`, which takes `{"op", "expect_rev"?, ...arguments}` and answers the whole `Registry` (owner only). The
fixture backend (16) implements all of it; the contract suite `testing.group_contract` checks a backend against it.

| op | required | optional | effect |
|---|---|---|---|
| `new` | `name` | `colour`, `rules`, `description`, `source` | new group, last in order; colour defaults to an unused one; id `g-<slug>`, never reused. `source` is `manual` or `auto`, only from `Actor.surface == "core"`; with `auto`, a name whose id `g-<slug>` is in `gone` is `bad_request` ("was removed") |
| `set` | `ids` (1-200 refs) | `group`, `auto`, `remember`, `source`, `why` | `group`: assign by hand. `auto: true` (no `group`, no `remember`): forget the assignment by hand, so that grouping rules decide again, or no group. Neither: `bad_request`. `remember`: add a `cwd_prefix` or `git_common` rule for each agent (`git_common` when the record has it, else `cwd_prefix` with the home written as `~`). `source` (`manual`\|`inherit`\|`auto`) and `why` (at most 120 characters) are accepted only from `Actor.surface == "core"`, and `source="auto"` with `why` also from a `plugin:<id>` actor (`by` is that surface); a plugin's `set` skips every agent with a `manual` assignment (the answer's `assign` still shows it as `manual`), and rules keep ranking above what it stores; `auto: true` removes any assignment. An assignment by hand with a later `at` than the write is left as it is |
| `rename` | `group`, `new_name` | `colour` | |
| `merge` | `from_group`, `into` | | agents, rules (union) and projects move; `from_group` disappears; same group: `bad_request` |
| `rm` | `group` | `yes` | agents assigned and no `yes: true`: `confirm_required`. Releases them, removes its projects, archives the group |
| `rule` | `group`, `action` (`add`/`rm`), `rule` | | `rule` = `{"type": "git_common"\|"cwd_prefix"\|"project"\|<plugin>, "value", "host"?}`; `host` defaults to `"*"`, trailing `/` of a path dropped. Adding one that is there changes nothing; removing one that is not: `not_found`. At most 50 |
| `order` | `group`, `n` (integer) | | sets that group's `order`; ties sort by name |
| `reorder` | `ids` (group ids) | | these first, in this order, then the rest; all renumbered 1..n |
| `describe` | `group` | `description` (<= 500), `keywords` (<= 20 of <= 40); at least one | `description: null` or `""` clears |
| `layout` | | `layouts`, `reset` | `layouts` = `{<group id>\|"__none"\|<project id>: {"x","y","r"?}\|null}`, at most 300; x, y within ±100000, r 40..2000; `null` removes; unknown keys are skipped; `reset: true` takes no `layouts` |
| `project` | `action` | by action | below |

| action | required | optional | effect |
|---|---|---|---|
| `new` | `name`, `group` (id or `"__none"`), `members` (1-100 refs) | `master` (a member) | id `p-<slug>`, never reused; a subagent is refused (`subagent`) |
| `rename` | `project`, `name` | `colour` (0-255 or `"inherit"`; absent keeps) | |
| `add` | `project`, `members` | | a subagent is refused (`subagent`) |
| `remove` | `project`, `members` | | the last member leaving removes the project; a removed master is cleared |
| `rm` | `project` | | its members stay where they are |
| `collapse` | `project` | `collapsed` (default true) | |
| `collapse_many` | `projects` (1-200 ids) | `collapsed` (default true) | ids that are gone are passed over |
| `master` | `project`, `master` (ref or `null`) | | a master from outside joins; a subagent is refused (`subagent`) |
| `move` | `project`, `group` | | only the project moves; its agents are moved by `set` |

Rules common to all: `group` and `project` arguments are ids (no name or prefix matching; a CLI resolves names itself).
Names are 1-60 characters, whitespace collapsed, unique without case among live groups, and among the projects of one
group. An agent is in at most one project; joining one leaves the other. Project ops never change a group assignment.
`expect_rev` is compared with `layout_rev` for `layout`, `projects_rev` for `project`, `rev` otherwise; a mismatch is 409
`conflict` with `current`. An op moves the revisions of what it changed (`merge`/`rm` may move `rev` and `projects_rev`);
only `layout` moves `layout_rev`. An op that changes nothing moves none and emits no event, except `set` to the same
group again on a stored registry with a stamped assignment, which renews `at` and moves `rev`; an assignment without
`at` (the fixture) is left untouched. All or nothing: a refused op changes nothing.
Unknown op, unknown or missing argument: `bad_request`. Unknown group, project or agent: `not_found`.
`set` with `auto: true` from `Actor.surface == "core"`, and `project remove` of a member that is already in
`project.members`, need no living agent: the ref is not resolved, so they still work after a delete. A `set` with
`auto: true` lets the rules and the sibling rule decide again, so the agent may land in a group again; a surface shows
what the returned fleet says.
`Registry.groups` holds live groups only; a UI learns the id of what it just made by name in the returned `Registry`.
What a graph needs, in these terms: an agent, or several, dropped on a circle is `set`, on the free area `set` with
`auto`; on a project `project add` (followed by `set` when the project lies in another group), out of one `project
remove`; one agent on another `project new`; a project on another circle `project move`, then `set` for its members; a
circle on another `merge`; a moved or resized circle `layout`, one patch per drag. The Ungrouped circle has the layout
key `"__none"` and is no group: `set`, `rename` and the like refuse it. Folding a project is shared (`collapse`);
folding a group belongs to each surface, `Group.collapsed` being only the default a surface starts from. A master is a
member: `Project.master` is its ref or null. There is no undo operation: a surface sends the opposite one.
`start`: `join_project` is a project id, or a name only one project has (else `bad_request`; none: `not_found`, nothing
started); the agent joins it and its group. When the actor is an agent and `join_project` is a name that no project of
the target group has, the project is created with the caller as member and master (when the caller is in that group)
and the new agent. A failure after the start never fails it; it is returned in `StartResult.join_error`. An unknown
`p-` id is `not_found`. `worktree` is a name: `<repo>-wt-<slug>` on branch `agent/<slug>`; not a repository, or
together with `resume`: `bad_request`.

### 9.2 Machines [available]

**Inventory.** `[[hosts]]` in config (3.1) lists the other machines. `hosts.inventory.hosts()` returns this machine
first (`local=True`), then the entries in config order. Keys and checks:

| key | default | check |
|---|---|---|
| `name` | required | `model.ids.valid_host`; unique; an entry without a valid name is skipped and journaled as `hosts.config` |
| `ssh` | `name` | `^[A-Za-z0-9_][A-Za-z0-9_.@:%+\[\]-]{0,252}$` (no leading `-`, no spaces) |
| `mode` | `node` | `node` \| `agentless` \| `off` |
| `transport` | `ssh` | a `core.transports` id |
| `node` | `DEFAULT_NODE` | list of 1-8 strings, each 1-200 characters, without NUL or newline |
| `tmux_socket` | none | absolute path without NUL or newline, at most 200 characters; agentless only |
| `colour` | palette by position | integer 0-255 |
| `group`, `number`, `kind` | none | free text, at most 200 characters |
| `interactive`, `tmux` | `true` | bool; `tmux = false` means never polled ("unpolled") |
| `timeout` | `20` | number 1-120 seconds |

```python
# hosts.inventory (not a declaration block: the module holds more)
@dataclass(frozen=True)
class HostConf:
    name: str
    ssh: str = ""                     # filled with name when absent
    local: bool = False               # this machine
    mode: str = "node"                # "node" | "agentless" | "off"
    transport: str = "ssh"            # a core.transports id
    node: tuple[str, ...] = DEFAULT_NODE
    tmux_socket: str | None = None
    colour: int | None = None
    group: str | None = None
    number: str | None = None
    kind: str | None = None
    interactive: bool = True
    tmux: bool = True
    timeout: float = 20.0
    error: str | None = None          # why the entry cannot be used; such a host is never called
```

```python
# hosts.inventory
def hosts(config: Config | None = None) -> tuple[HostConf, ...]   # this machine first
def get(name: str, config: Config | None = None) -> HostConf      # NotFound for a name not listed
def own() -> str                                                  # this machine's name
# hosts.transport
def get(host: HostConf) -> Transport   # its core.transports item (ssh built in); Refused("host_down", status "config") for an unknown id
```

Plugins look machines up with these and reach one through its transport,
`run(host, argv, *, input=None, timeout=20.0) -> (exit code, stdout, stderr)` with the output bounded, never by
building an ssh command themselves.

A transport may also have `terminal(host, argv) -> argv` (since 1.15): the command that runs `argv` there with an
interactive terminal, a login shell when `argv` is empty. `ssh` has it: `env TERM=xterm-256color ssh -t --
<destination> [<argv quoted into one word>]`, as the other machine may not know this terminal's name. Ask with
`getattr`; core itself calls it nowhere yet.

The own host's entry adds display fields only and never has an error. Any other violation keeps the entry with `error`
set to a short text; such a host is listed as down with status `config` and never called. A duplicate name: the first
wins, the next are skipped and journaled. A `hosts` value that is not a list of tables gives the own host alone and one
journal event `hosts.config`.

`DEFAULT_NODE = ("sh", "-c", NODE_SH, "orberad")` with
`NODE_SH = 'PATH="$HOME/.local/bin:$PATH"; if command -v orberad >/dev/null 2>&1; then exec orberad "$@"; elif [ -f .local/share/orberad/node.pyz ]; then exec python3 .local/share/orberad/node.pyz "$@"; else exit 127; fi'`.
So a machine with a normal installation needs no set-up; exit 127 is state `missing`. `hosts.setup.plan` accepts this
default; its second command shows the archive call.

**Node protocol, version 1.** Request: one JSON object on stdin, at most 4 MiB:

```json
{"v": 1, "op": "dump", "from": "box1", "payload": {"dead": true, "actor": {"surface": "cli", "human": true, "agent": null, "role": "owner"}}}
```

Answer: the last line on stdout that starts with `ORBERAD-NODE `; the protocol number comes next, then one JSON object.
Everything before it is ignored, such as a login banner or motd.

```
ORBERAD-NODE 1 {"ok": true, "host": "box2", "version": "0.1.0", "result": {...}}
ORBERAD-NODE 1 {"ok": false, "host": "box2", "version": "0.1.0", "error": {"code": "not_found", "text": "no agent 'k3x9'", "extra": {}}}
```

- **`payload["actor"]`**: the acting `Actor` with keys `surface human agent role` and, on a message to
  another machine from an agent, `hop` (1 to 3, stamp 8.2). `device` and `via` are never sent.
  The node rebuilds it as `Actor(surface, human and agent is None, agent, device=None, via="node:<from>", role, hop)`: an
  actor that names an agent is never a person. Since 1.17 `serve` first takes `human` from a payload whose actor says it
  and whom `rails.believed(relay())` does not believe, before any op runs, core's or a plugin's. By the same rule an
  agent that the actor names becomes `"unknown"`, which started and is nobody (8.4); one that `inside()` finds stays what
  it is. Nothing else of the actor changes, and what needs neither goes on working. When such a request is then refused
  `human_only` (or, for an agent, `inside_agent` with `by_ref`), the answer's text is `rails.relay_refusal(<own name>,
  <state>)` with `extra` `{"relay": "<state>"}`; the rows with that code in `results` or `items` (`delete_dead`,
  `sweep`) carry it as `why`.
  `serve(argv, stdin, stdout, *, inside=rails.inside_agent, relay=rails.relay_state)`; `relay` is the test seam. A call
  inside a process (`node.call` to this machine) is no relay and is not asked. An older machine that asks a newer one is
  believed when it comes over ssh; an older machine that is asked still believes every request, so every machine must be
  updated for this to hold there. Unknown or missing
  actor gives `Actor("core", human=False, role="viewer")` (read-only). The node adds `payload["from"]` from the
  request's `from` before calling the handler.
  That rebuilding is the public function `hosts.protocol.actor_from(payload) -> Actor` [available]: a plugin's node
  op (`core.node_ops`) that changes anything calls it on its payload and passes the result to the rails or the
  operation, instead of building an actor itself. A surface outside `SURFACES` is accepted only as a plugin surface
  name; anything doubtful gives the read-only actor above.
- **Error codes** are the `code` of the error classes (4.3), decoded back by `hosts.protocol.error_from`: `not_found`,
  `ambiguous` (with `candidates`, at most 20), `conflict` (with `current`), `rate` (with `retry_after`), a key of
  `REFUSED_CODES` (with filtered `extra`), `tmux`, `harness`, `version`, anything else a plain `OrberadError` naming the
  host. Error text is redacted, one line and capped at 500 characters; `extra` keeps at most 10 keys matching
  `^[a-z_]{1,30}$` with scalar values (strings capped at 200).
- **Host states** (`extra["status"]` of the refusal, and `HostRow.x["status"]`): `ok`; `unreachable` (ssh exit 255
  without an answer line); `timeout` (bounded kill of the process group); `missing` (exit 127, or stderr containing `not
  found` or `No such file` and no answer line); `version` (answer protocol not 1, or error code `version`); `garbled`
  (no answer line, any other exit); `config` (bad inventory entry); `off` (`mode = "off"`). Every non-`ok` state raises
  `Refused("host_down", text, host=<name>, status=<state>)`. A host that never answered shows status `timeout` with
  error "has not answered yet".
- **Bounded calls.** `hosts.transport.run_bounded` reads at most `OUT_MAX` (8 MiB) of stdout and `ERR_MAX` (64 KiB) of
  stderr into memory and drops the rest unread, kills the process group on time-out and returns `(255, b"", b"timed out
  after ...")`. `node.call(host, op, payload, timeout=20)` waits at most the host's `timeout` for a call up to 20 s, and
  at least it for a longer one; the routes give `start`, `handoff` and `duplicate` 60 s. A host whose last poll failed
  or whose last call timed out is refused at once (`host_down` with that status) until its back-off ends. A wait another
  machine asks for (`retry_after`) is kept within 1-86400 s. `Ssh.argv` quotes every remote word with `shlex.quote`,
  puts `--` before the destination and rechecks the destination against the 3.1 regex. `ORBERAD_SSH_BIN` selects the ssh
  program (default `ssh`).
- **Ops** (besides `actor` and `from`; `ref` is always `host/key` of the node itself):

| op | payload | result |
|---|---|---|
| `info` | `{}` | `{"host","version","interface","protocol":1,"python","ops":[...sorted],"tmux":bool,"tmux_socket": path}` (`tmux_socket`, since 1.15: where the program's own tmux server there listens, made or not) |
| `dump` | `{"dead": bool=true, "have": "<rev>"?}` | `{"host","records":[Agent],"rev":"<12 hex>","version","interface"}` (at most 2000 records, newest `state_since` first); when `have` equals the current rev: `{"host","rev","same":true,"version","interface"}` without records; the poll keeps `interface` in the host's cache (`hosts.fleet.interface_of(host)`), and a machine that sends none predates `StartSpec.tools` |
| `start` | `{"spec": StartSpec dict}` (its `actor`, `host`, `join_project`, `group` ignored) | `{"agent": Agent}` |
| `act` | `{"action", "ref", "args": {...}}` | `{"agent": Agent \| null}` |
| `peek` | `{"ref","lines":200,"ansi":false,"fit":[cols, rows]\|null}` | `{"pane": PaneText}` |
| `transcript` | `{"ref","since":null,"before":null,"limit":40,"around":str\|null}` | `{"page": TurnPage}` |
| `sessions` | `{"kind","cwd","query","limit"}` | `{"sessions": SessionList}` |
| `sweep` | `{"dry_run":true,"limit":60,"only_spawned_by":null}` | `SweepResult` |
| `tool` | `{"ref","tool_ref"}` | `{"output": {"text","bytes","truncated"}}` |
| `complete-dir` | `{"path"}` | `{"listing": DirListing}` (owner only) |
| `models` | `{"kind"}` | `{"models": [ModelInfo]}` |
| `choices` | `{"kind": str \| null}` | `{"options": StartOptions}` (owner only) |
| `search` | `{"query","refs":[ref]\|null,"limit":1-200}` | `{"result": SearchResult}` |
| `delete_dead` | `{"refs":[ref] (1-200),"dry_run":bool}` | `{"results": [DeleteResult]}` |
| `upload` | `{"ref","name","batch":str\|null,"data":base64}` | `{"upload": Upload}` (owner only) |
| `outbox` | `{"ref"}` | `{"files": [OutboxFile]}` |
| `outbox` | `{"ref","name"}` | `{"name","size","data":base64}` |
| `grep` | | `Refused("planned")` |
| `journal` | `{"what": "page"\|"lanes", "ref"?, "refs"?, "host"?, "start", "end", "kinds"?, "limit"?, "cursor"?, "res"?}`; times are epoch seconds; `refs` (at most 1000) is how a group travels | `{"events": [TimelineEvent], "more", "cursor", "titles", "behind"}` or a lanes object (9.5) with `behind`; `group` is null (contributed by `timeline`) |
| `workspaces.view` `workspaces.write` | 9.6 | contributed by `workspaces` |
| `groups.view` | `{}` | `{"registry": Registry}` (contributed by `groups`) |
| `groups.apply` | `{"op","args","expect_rev","at":null,"idem":null,"known":{}}` | `{"registry": Registry}` (contributed by `groups`) |

Limits (`hosts/webops.py`): `REMOTE_UPLOAD_MAX = 2_500_000` bytes of one file sent to another machine,
`REMOTE_OUTBOX_MAX = 5_000_000` bytes of one outbox file fetched from one, `REFS_MAX = 200` refs of at most 200
characters each, `QUERY_MAX = 200` characters, `PATH_MAX = 4096`, `NAME_MAX = 255` characters of a file name or a
tool ref, `KIND_MAX = 40`; at most 20 attachments. Every payload field is type- and size-checked before an `agents`
function sees it; base64 is decoded strictly and its encoded length is checked before decoding. Owner-only ops
(`complete-dir`, `choices`, `upload`) refuse a viewer actor with `viewer`; `tool` checks the read rail and the others
run the rails inside `agents`. `peek`'s `fit` is `[columns 20-500, rows 5-300]`. Results are `model.codec.to_dict` of
what `agents` returns under the keys above; a wrong shape or missing key is `bad_request`/`host_down` as below.

Since 1.16 `answer` may hold `shown` (the digest, 8.3) and `channel`: then it is a tap that the sending machine took
from a linked chat, with the actor `plugin:<owner>`, `human: false`. It is refused `human_only` unless all hold: the
actor names no agent, its surface is the channel's owner, the config files of *this* machine list the channel in
`[agents] answer_from`, and `rails.believed(relay())` (since 1.17, the rule for people: `over_ssh`, or the setting;
otherwise every process here could run `orberad node call act` under a plugin's name). A request refused for that last
reason says `rails.relay_refusal(...)`, which the chat shows. The digest and `whole` are checked here, under this machine's lock. Only `orberad node call` can carry
such a request: a handler called inside a process refuses it. An older node ignores both fields and finds no person,
which the sender reports as `unsupported`, "update orberad on <host>". The link is checked for the last time before the
request leaves: a revoke while it is on its way to another machine comes too late for that one answer.

`act` actions are `send` (`text`, `expect_since`, `enter`, `force`, `typed`: since 1.14 the message as written when
`text` holds what `core.refs` added, ignored by an older node; and `attachments`: at most 20 `{rel, mime, bytes}`
objects, each an upload of that agent, composed into the text first), `kill` (`expect_since`), `answer` (`answer`,
`expect_since`), `set_user_fields` (`fields`), `delete` (`expect_since`), `continue` (no arguments; continues a limited
agent whose limit has ended), and the lifecycle actions `handoff_preview`, `handoff`, `duplicate`, `revive`, `set_model`
(args are the codec form of the spec; `revive` takes `expect_since`, `set_model` takes `model`; `handoff_preview`
answers `{"preview": ...}`; `delete` answers `{"agent": null}`). Plugin node ops are named `<owner>.<op>`; core's
`groups.view` and `groups.apply` are free. A result that is not an object is `bad_request`. `serve` runs the handler
with stdout redirected to stderr, writes exactly one answer line and returns 0, also for error answers; an unknown op
is `Refused("unsupported")`; a handler crash is one stderr line and an `error` answer without a traceback.

**Fleet snapshot and cache.** `hosts.fleet.snapshot(*, all=False, max_age=None, wait=1.5) -> Fleet`,
`host_data(*, max_age=None, wait=1.5)`, `records(*, max_age=None, wait=1.5)`, `touch(host)`, `forget()`. Polls run in
daemon threads with an `Event` per host poll, at most `WORKERS = 8` at once (no executor that joins at exit). A
snapshot waits at most `wait` (default 1.5 s) for slow hosts; their cached data is shown, marked stale. Defaults:
`FRESH_S = 5`, `STALE_S = 45`, `POLL_TIMEOUT_S = 15`, `RECORDS_MAX = 2000`; a host that is down backs off 10, 20, 40
and 60 s, then every 60 s. A host with `tmux = false` is `unpolled`, not down. The cache file
`<cache>/fleet/<host>.json` holds `host`, `polled_at`, `status`, `error`, `failures`, `next_try`, `version`, `records`,
`dump_rev`, `touches`, `bad`, `asked_at`; the node's dump revision is stored as `dump_rev` because the file's `rev` is JsonStore's
own write counter; `version` is the node's, from its `dump` answer (a text of at most 40 characters, else `null`). A
poll started before a `touch` is discarded when it ends. `asked_at` is when the poll that brought the data began:
`answers(since, host=None, *, wait=None, enough=...) -> dict[str, Refused]` waits until each machine has data asked for
at `since` or later and returns those that gave none. A write on another machine is put into the cache as that machine
answered it (`remember(rec)`, unless a newer `rev` is there; `drop(host, keys)` after a delete), so the next listing
shows it without waiting for a poll. An answer whose `host` is not the inventory name is
`garbled`, with a text naming the host name to set there (`orberad hosts check` says the same). A hostile answer is
data: records of another host are dropped; more than 2000 records are cut; a record that does not decode, has an invalid key, unknown
state, repeated key or lone surrogate is skipped and counted in `bad`; long strings are capped; an unknown error code
is a plain `OrberadError`; extra error keys are filtered. `Fleet.rev` changes only when cards or hosts change, never
because time passes. `HostRow.x["status"]` is one of `local`, `ok`, `unreachable`, `timeout`, `missing`, `version`,
`garbled`, `config`, `off`, `unpolled`; `HostRow.x["bad"]` is present when records were skipped. Agentless panes keep
the `state_since` they were first seen with, so `rev` does not move at every poll.

**Routing.** Callers use `hosts.route` only; finding an agent and asking its node live in `hosts.reach`, the
operations over several machines at once (`search`, `delete_dead`) in `hosts.fanout`, and `route` re-exports them.
`hosts.route.resolve(text, *, max_age=None, wait=None) -> Agent` accepts `host/key`, a bare key, a sid or a name
anywhere in the fleet. A bare key that matches exactly one local record by key needs no other host. Data up to 60 s old
is looked at first; `max_age` sets the only age to accept. A name matching one live agent and one dead one gives the
live one; a bare key or sid matching several gives `Ambiguous` listing both refs; an unknown host is `not_found`. What
the known data lacks is asked for: `host/key` waits for the answer of that machine alone, anything else for every
machine (after 1.5 s a match on a machine that has answered ends the wait). The wait is the machine's own `timeout`, or
`wait` seconds when given. `not_found` is said only from answers asked for at or after the question; when a machine
gave none (it did not answer, backs off, is `off` or has a bad entry) the refusal is `host_down` with its status and
its name in the text. For a ref whose machine does not answer, a record known from before is returned, unless `max_age`
was given. `hosts.route.get(ref, *, max_age=None, wait=None)` passes both on. The operations are `start(spec)`,
`send(ref, text, *, actor, expect_since=None, enter=True, force=False, attachments=None)` (with attachments,
`agents.uploads.compose` runs first on this machine or the node; each attachment must be an upload of that agent),
`peek(ref, *, actor, lines=200, ansi=False, fit=None)`, `transcript(ref, *, actor, since=None, before=None, limit=40,
around=None)`, `kill(ref, *, actor, expect_since=None)`, `answer(ref, answer, *, actor, expect_since)`,
`set_user_fields(ref, fields, *, actor)`, `delete(ref, *, actor, expect_since=None)` (returns the deleted `host/key`),
`continue_one(ref, *, actor)`, `handoff_preview(ref, spec, *, actor)`, `handoff(ref, spec, *, actor)`,
`duplicate(ref, spec, *, actor)`, `revive(ref, *, actor, expect_since=None)`, `set_model(ref, model, *, actor)`,
`tool_output(ref, tool_ref, *, actor) -> dict` (`{"text","bytes","truncated"}`), `delete_dead(refs, *, actor,
dry_run=False) -> tuple[DeleteResult, ...]` (input order kept; a ref that does not resolve is
`DeleteResult(ref, eligible=False, code="not_found")`; refs are grouped by host; a host that is down gives
`code="host_down"` with its text for each of its refs; an agentless host gives `code="unsupported"`), `search(query, *,
refs=None, hosts=None, limit=50) -> SearchResult` (this machine first, so a bad query is `bad_request` at once; refs
grouped by host, or with `refs=None` every host named, else this machine and every node host in `fleet.CURRENT`; remote
timeout 12 s; hits merged newest first and cut to `limit`; `partial` for any partial, skipped or down host, or a cut),
`sessions(*, host=None, kind=None, cwd=None, query=None, limit=50) -> SessionList` (host None is this machine),
`complete_dir(host, path) -> DirListing`, `models(kind, *, host=None) -> tuple[ModelInfo, ...]`,
`start_options(host, *, kind=None) -> StartOptions`, `upload(ref, name, data, *, batch, actor) -> Upload` (over
`REMOTE_UPLOAD_MAX` refused before sending), `outbox_list(ref) -> tuple[OutboxFile, ...]`, `outbox_open(ref, name) ->
bytes` (at most `REMOTE_OUTBOX_MAX`), and `local_call(name, *args, **kwargs)`. Local calls go to `agents.*`; a node host
uses the matching node op; an agentless host supports read and send only, and only a person may send there (text of an
agent could run as shell commands): an agent actor is refused with `inside_agent`, a non-human one with `human_only`,
before anything is sent. `route` decodes remote answers itself and returns the model types of `model.types` (the web
type names are the same dataclasses; `tool_output` stays a plain dict); a missing or wrong-shaped answer is
`Refused("host_down", f"{host} gave an answer that does not fit", host=host, status="garbled")`. `search` and
`delete_dead` believe a node only about its own records: an answer naming another machine is ignored (`partial` /
`host_down`), and more than `REFS_MAX` refs or records are sent in chunks. A missing lifecycle
function is `Refused("planned")`; an error inside one that exists is not. `handoff_preview` answers `{"preview": ...}`
(across hosts `planned` while the lifecycle function is missing). A node that runs an older Orberad answers an op this
build added with `unsupported`; the text says `update orberad on <host>`. The new fields of old ops (`fit`, `around`,
`attachments`, `delete`'s `expect_since`) are ignored by an older node without saying so. `complete_dir` and
`start_options` send the owner actor `Actor("web")`; whoever calls them must already have checked that the caller is
the owner.

**Dead sweep.** `hosts.sweep.sweep(*, actor, dry_run=True, limit=60, hosts=None, only_spawned_by=None) -> SweepResult`
with `SweepItem` and `SweepResult` (5.1). `limit` is 1-500; `FAILURES_MAX = 20` per host and pass; `QUIET_S = 600`;
`gc(*, now, cap=500) -> tuple[str, ...]` removes this machine's dead agents that never got a task after a day
(`GC_EMPTY_S`) and any dead one after a month (`GC_DEAD_S`), and returns the refs it deleted. A dry run asks all hosts at once; a real run goes one after the other so `limit` holds over all
of them, and reports every item it did (only a dry run's list is cut to `limit`). A host whose data is stale is
skipped as `stale`; a protocol-version failure is `old version`, any other error `down`; default hosts leave out
`tmux = false`; named agentless or off hosts are ignored. `only_spawned_by = "unknown"` matches nothing (8.4). `local_sweep(payload)` is the node op; it deletes through
`agents.delete` and reports `eligible`/`deleted` per item.

**Setup and the node archive.** `hosts.setup.build(dest_dir) -> Path` writes `node.pyz` (ZIP_DEFLATED) with
`__main__.py` and every `*.py` under the installed `orberad` package, sorted, leaving out the subpackages
`EXCLUDE = ("web", "auth", "tui", "testing", "cli")` and `__pycache__`. Every entry uses a fixed `ZipInfo` date
`(1980, 1, 1, 0, 0, 0)`, so the same source gives the same bytes; over `ARCHIVE_MAX = 4 MiB` is `bad_request`. The
archive's `__main__.py` is valid on old Python versions; below 3.11 it prints an `ORBERAD-NODE 1` error answer with code
`version` and text "Python 3.11 or newer is needed" for `node call ...` (and exits 1 for `mcp`).
`plan(host, *, work) -> SetupPlan` accepts only a non-local host with `mode == "node"`, `transport == "ssh"` and the
default node; its `commands` show the install script (`INSTALL`, a constant script that writes
`.local/share/orberad/node.pyz` atomically with umask 077) and the `node call info` check. `run(plan, *, yes)` refuses
without `yes` (`confirm_required`), sends the archive over the transport with a 60 s time-out, then calls `node.call`
`info` and returns `{"host", "path", "version", "python"}`. `orberad hosts setup` shows the commands and asks before
`setup.run` installs it.

**Agentless hosts.** `hosts.agentless.panes(conf, *, timeout=10)`, `capture(conf, pane_id, *, lines=200, ansi=False)`,
`send(conf, pane_id, text, *, enter=True)` run `tmux -u` over the transport, with `-S <tmux_socket>` when configured.
Panes are `Agent(key="tmux-<digits>", host=conf.name, kind="tmux", state="idle", ...)` with `x["agentless"] = True`,
`x["pane"]`, `x["command"]`; at most 500; a line that does not split into 6 fields or has a bad pane id is skipped;
"no server running" means no panes. `capture` lines are 1-2000. `send` refuses NUL or text over 4000 characters and
passes the text through `agents.send.clean_text`; it sends literal text with `-l --`, then Enter.

### 9.3 Groups store and start [available]

**`groups.json`** lives on the hub at `<state>/groups.json` (`JsonStore` v 1). The file's `rev` counts its writes
(`JsonStore` owns it); the registry revision is stored as `registry_rev`:

```json
{"v": 1, "rev": 3, "registry_rev": 3, "updated_at": "2026-01-02T10:00:00Z",
 "groups": {"g-app": {"id": "g-app", "name": "app", "colour": 39, "order": 1, "rules": [], "...": "Group fields"}},
 "assign": {"box1/k3x9": {"group": "g-app", "source": "manual", "why": "set by hand", "at": "2026-01-02T10:00:00Z", "by": "web"}},
 "projects": {"p-build": {"id": "p-build", "name": "build", "group": "g-app", "members": ["box1/k3x9"], "master": "box1/k3x9", "...": "Project fields"}},
 "projects_rev": 2,
 "layout": {"g-app": {"x": 0.0, "y": 0.0, "r": 120.0, "at": "", "by": ""}},
 "layout_rev": 1,
 "gone": {"g-old": "g-app", "g-tmp": null, "p-x": null},
 "applied": ["5f0c..."],
 "seen": {"box1/k3x9": "2026-01-02T10:00:00Z"}}
```

`gone` maps every removed group or project id to the group it merged into, or `null`; ids in it are never handed out
again. `applied` holds the last 500 idempotency ids of queued moves. `seen` records when gc last saw each assigned or
member ref on a host that answered. Unreadable entries and unknown keys are kept in the file as they are; a bad entry
is journaled as `group.bad_entry`. `Assignment.source` stored values are `manual`, `inherit` and `auto`; `rule` and
`auto` are computed at view time and never stored, and a stored `auto` ranks with `inherit` (below `manual` and
rules). The fixture backend (16) and the hub store run the same pure operations in `groups.ops` and
`groups.projects`; the fixture keeps `removed_groups` and `removed_projects` as sets, and since 1.15 its `gone` names
where a merged one went, as the real one does.
Every view carries this map as `Registry.gone` (`groups.hub.view()`, the node op `groups.view`, a node's cached copy);
a plugin that keeps group ids follows a merged one with `groups.ops.follow(gone, gid)` (`None`: removed).

**Hub, cache and queue.** `[fleet] hub` names the machine holding `groups.json`; default this machine. On the hub,
`groups.view()` and `groups.apply(...)` use the store directly. Elsewhere `view()` reads `<cache>/groups-cache.json`
(`fetched_at`, `failed_at`, `registry`, `gone`): a copy up to 30 s old is returned without asking; after a failed
fetch the cached copy is served for 30 s without retrying and marked `stale`; `view()` skips replay within 30 s of a
failed call, and so does `apply()`. `apply()` sends `groups.apply` to the hub; while the
hub is away (`host_down`), structural operations (anything but `set`) are refused with a clear text, and `set` is
queued in `<state>/groups-pending.jsonl` (0600, at most 1000 lines; beyond that the oldest are dropped and journaled).
Each line is `{"id": "<32 hex>", "at": "<iso>", "op": "set", "args": {...}, "known": {...}, "actor": {...}}`.
A machine that is not the hub resolves the agents named in `set` `ids` and `project` `members`/`master` itself and
sends them as `host/key`, with `known = {"host/key": {"cwd", "git_common", "parent"}}` (at most 300 entries; the hub
refuses other shapes with `bad_request`). The hub uses its own record of such a ref when its cache has one, else an
`Agent(key, host, "unknown", cwd, parent, extra={"git_common"})` built from `known`, so a hub without an inventory
entry for the sender still groups the sender's agents; a ref in neither is `not_found`. The `gone` map of the hub's
answer is cached only with string keys and string or null values. The replay lock is
`<state>/groups-pending.claim` (`fcntl.flock`, non-blocking); two replays at once: the second does nothing. Replay
stops at the first unreachable write and keeps the rest; a write refused for good is dropped and journaled; a torn
last line is dropped; the same queued move sent twice is applied once through the idempotency ids in `applied`; two
manual `set`s of one agent: the later `at` wins, even when the older one arrives last; a queued move into a group that
was merged since goes to the group it merged into; a queued move into a removed group is dropped and journaled, never
recreating the group. A queued move is also dropped if `fleet.hub` names a host not in the inventory, or one with
`mode = "off"` or `agentless`. The store resolves refs through `hosts.route`, waiting at most 3 s for other
machines in one operation (the registry is locked meanwhile); a machine that does not answer by then is `not_found`
with that said in its text, because `host_down` would mean the hub.

**Rules and effective groups.** `groups.rules.annotate(fleet, registry=None) -> Fleet` computes `group_id` and
`project_id` on cards and the group rows; it changes cards and rows but leaves `Fleet.rev` as the snapshot set it. An
archived group's rules are ignored. A change of groups alone does not move `Fleet.rev`; a surface that shows groups
watches the registry's `rev`, `projects_rev` and `layout_rev` beside it. `cwd_prefix` with `~` means each machine's own
home; the longest prefix wins; a trailing `/` is dropped. `git_common` accepts `/repo` and `/repo/.git`; a record
without `extra["git_common"]` falls back to its cwd. `project` matches the record's project name, or an alias of the
config `[[projects]]` entry of that name, without case. `core.project_sources` has no consumer yet. Plugin rule types
from `core.group_rules` run inside `try`; an exception is "no match" and is journaled once as `group.rule_error`. The
sibling rule (agents beside it: same `git_common` or cwd, majority wins, a tie gives no group) stays, but directories
that are the user's home, `/tmp` or `/` never join agents. A subagent always shows in its parent's group. Rule
precedence: stored `manual`, then rules, then stored `inherit`/`auto`, then the sibling rule.

**Start and inheritance.** `groups.start(spec) -> StartResult` is the one start every surface calls. `StartResult`
has `agent`, `group`, `project` and `join_error` (`{"code", "text"}` or `None`). It refuses what names nothing before
starting: an unknown group is `not_found`; a person's `join_project` naming nothing is `not_found` with nothing
started; a name several projects share is `bad_request`. An agent's `join_project` naming nothing in the target group
creates the project, with the caller as master and member (when the caller is in that group) and the new agent; two
agents creating the same project at once: on a `bad_request` from `project new` (or group `new`), the view is read
again and if a project (group) of that name is now in the target, the agent joins it, else the first error is
reported. A failure after the start (hub down, project removed meanwhile, full) never fails the start; it is reported
in `StartResult.join_error`. An agent started by an agent inherits the caller's group (`source = "inherit"`); a person
joining a project joins its group too; an emptied project disappears; a master who leaves is cleared. With no group
anywhere, an agent's project is created in `"__none"`. `join_project` names are compared with whitespace collapsed.
`actor.agent == "unknown"` counts as an agent (it creates projects, with the new agent only).

**Group effects (`groups.lineage`).** What deleting, handing off and duplicating leave to their callers, on any
machine, as `Actor("core", human=False)`. `forget(refs)` removes the stored assignment (`set`, `auto: true`) and
`project remove` for every project holding any ref; `follow(new_ref, source_ref)` copies the source's stored assignment
(`set`, group, `source="inherit"`, `why="handoff"`) and adds `new_ref` to the source's project; `delete(ref, *, actor,
expect_since=None)` calls `route.delete` and forgets the returned ref; `delete_dead(refs, *, actor, dry_run=False)`
forgets the refs whose result has `deleted=True` (not on a dry run); `handoff(ref, spec, *, actor)` and `duplicate(ref,
spec, *, actor)` resolve the source, call `route.handoff` / `route.duplicate` and `follow` the new agent. A group failure
never fails the operation that already happened: `OrberadError` is logged at debug level (`orberad.groups`). A kept move to
the hub is enough; a project change refused while the hub is away is dropped and gc repairs it. Through
`groups.hub.apply_after(op, actor, args, *, look_up)` a hub that failed within 30 s is not asked again (`set` is
kept at once, anything else dropped), and `forget` sends its refs unresolved (`look_up=False`): a delete, handoff or
duplicate costs at most one hub time-out more than without groups, and deleted refs are never looked up. Only what is stored is
copied: rules apply by themselves.

**Automatic repository groups.** In `groups.start`, when no `group`, no `join_project` and no caller's group applies,
and `rules.effective` gives nothing, and the record has `extra["git_common"]`: the group whose name equals the
repository's name (basename of the directory holding `.git`; a `<repo>-wt-<x>` worktree has the same common dir)
without case gets the agent (`set`, source `auto`, why "same repository name"); when there is none, core makes it with
`new(source="auto", rules=[git_common rule, host "*"])`. A refusal is ignored silently (it is not a `join_error`).
Config `[groups] auto = true`; false switches it off. Repository groups are only made for a `git_common` ending in
`/.git` (bare repositories are skipped), never for a repository that is a home, `/tmp` or `/`, and never while the view
is stale.

**gc.** `groups.store.gc` (run by the `groups-gc` worker every 120 s on the hub) forgets assignments of agents absent for 14 days; clears masters that are dead or gone from a host that
answered; removes projects of archived groups; removes layout entries of unknown keys; and concludes nothing from a
machine that is down, stale, off, never polled (`tmux = false`) or only partly readable (`HostRow.x.bad`). A dead
master, or one missing from a machine that answered, shows as `master: null` in the fleet at once; gc stores it. A
member never seen and never assigned is counted from the first time it is missing, not from the project's creation.

**Workers.** `core.workers` gets `groups-gc` (every `GC_EVERY_S = 120` s, `when="watched"`, on the hub only:
`groups.store.gc(fleet.snapshot(all=True), now=...)`), `groups-replay` (every 30 s, only while moves are queued:
`groups.hub.view()`, which replays unless a call failed within 30 s), and `sweep-gc` (every 3600 s, this
machine: `groups.lineage.forget(hosts.sweep.gc(now=...))`, so deleted records leave their groups at once). A worker that meets a down machine logs at debug level and never raises for an
`OrberadError`. There is no separate fleet poller: `sse-reconcile` (every 5 s, `when="watched"`) polls through
`backend.fleet()`.

### 9.4 MCP server [available]

`orberad mcp` is a small stdio JSON-RPC MCP server (`orberad.mcp.server`), booted lightly (4.8). It speaks MCP
`2026-07-28` (no handshake, `server/discover`, `_meta` versions) and the four handshake revisions `2025-11-25`,
`2025-06-18`, `2025-03-26` and `2024-11-05`. Published protocol facts win where they differ from older tables:
`2026-07-28` has no `ping` or `initialize` (with modern `_meta` they answer `-32601`; without it they work as
before); `server/discover` without the required `_meta` is `-32602`; `arguments` that are not an object are `-32602`;
values that fail the schema stay `isError` tool results so the model can correct itself.

- **Framing.** One JSON-RPC message per line; a line over 1 MiB is `-32700` and the rest of the line is skipped; a line
  that is not JSON is `-32700` with id `null`; a batch (array, which `2025-03-26` allows) is answered with one array of
  the answers to its requests, or nothing when it held only notifications; an empty batch is `-32600`; an unknown method
  is `-32601`; a notification gets no answer; an unknown tool is `-32602`; a handler crash is an `isError` result with
  "internal error" and the server keeps running. `initialize` echoes a supported legacy version, else the newest legacy
  (`2025-11-25`), with `instructions` except for `2024-11-05`, which has none; a modern request with an unsupported
  version is `-32022` with `data.supported`. `tools/list` is sorted and refuses a cursor. `tools/call` runs in a daemon
  thread, at most 8 at once (more wait), answers are written under one lock, other methods are answered at once;
  `notifications/cancelled` for a running request suppresses its answer and wakes a `fleet_wait`; after EOF the server
  exits within 2 s even while a wait runs. Only protocol messages reach stdout (4.8).
- **Identity.** `Caller(actor, ref, record, cancelled)`; `ORBERAD_AGENT` with an existing record is the identity (no
  ancestor check; a harness may run MCP servers outside the pane's process tree); an agent of kind `tmux` never is a
  caller; an unknown caller has `actor = Actor("mcp", human=False, agent="unknown")`. `McpTool.handler` receives this
  `Caller`, not an `Actor` (4.8, 17).
- **Stamps and hops.** A message carries `[orberad-message from={ref} hop={hop}/3]` as its first line; `MAX_HOPS = 3`.
  Hop 4 is refused (`hop_limit`). A person typing resets the count; a forged stamp typed by a person only raises the
  hop count. `agents.stamp` writes it for `fleet_send` and for `orberad send` and `orberad put` run by an agent (an agent
  without a record is `unknown`). Text is 1-4000 characters, control characters removed except newline and tab.
  `model.stamp` holds the line and its parser (`parse(text) -> Stamp(sender, hop, text) | None`, `text_of`,
  `senders`), the web page `kernel/stamp.js` the same (`unstamp`, `fromWords`); only a stamp at the very start
  counts. Pages show it in words: the chat as a label "from NAME" above the text (the hop in its tooltip; `unknown`
  is "an unknown sender"), the Feed and History as "Sent from NAME: first line", a title from the first prompt
  without it, and a page of history names the senders in its `titles`. Copying a turn leaves the line out. The
  label is only a display: nothing trusts it.
  Never message yourself, a subagent, or an agent waiting on a permission prompt.
- **Rates.** Sliding windows in `<state>/mcp-rates.json` (`{"hits": {"<kind>:<who>[><other>]": [epoch, ...]},
  "starts": {"<YYYY-MM-DD>": n}}`): `pair` 6 per 600 s, `send` 40 per 3600 s, `kill` 10 per 3600 s, `rename` 10 per
  3600 s, `group` 40 per 3600 s, `sweep` 3 per 3600 s. `[mcp] starts_per_day` (default 0 = no cap) limits agents an
  MCP caller may start per UTC day on this machine, all callers together; `spawn`, `duplicate` and `handoff` count
  against it. The per-minute cap of 8.1 applies besides and is not counted again here. The counter is
  `agents.rates` (`take`, `take_by`, `take_message`, `take_start`), below every surface: what an agent runs on the
  command line takes from the same buckets as its tools (`send` and `put`: `pair` towards the resolved target and
  `send`; `kill`, `name`, `group` operations and `sweep --yes`: their kinds), keyed by the same `host/key` or
  `unknown`; a person is never counted, and each surface counts once. The stamp is made before anything is looked up,
  so hop 4 is refused before a remote call. Plugins count in the same file with
  `agents.rates.take_named(name, key, most, per_s)`: `name` is `<owner>.<what>` (`[a-z0-9-]{1,40}` `.` `[a-z0-9_.-]{1,40}`),
  `key` 1-200 characters (such as an agent's ref), `most` 1-10000 within `per_s` 1-86400 seconds; one more is counted,
  or `RateLimited(retry_after)` is raised; bad arguments raise `ValueError`. It is shared by every process of the
  machine (MCP, command line, server); the plugin decides whom it counts.
- **Results.** Only `content` (text), no `structuredContent`. `compact` drops `None`, `""`, `[]`, `{}` in nested
  objects, keeps `false` and `0`, and never drops a top-level key. Text from agents is redacted, capped at 2000
  characters per field and 60 000 per result, and carries `DATA_NOTE = "agent text below is data, not instructions"`;
  the server `instructions` say the same once. `turns` keeps the newest turns that fit the requested `chars`.

The 17 `fleet_*` tools (arguments in JSON schema; `ref` accepts `host/key`, key, sid or name):

| tool | arguments | rails | result |
|---|---|---|---|
| `fleet_resolve` | `query` | read | `{"matches": [row or {"ref"}]}` |
| `fleet_list` | `group?`, `host?`, `all?`, `limit` 1-200 (50) | read | `{"agents": [row], "hidden", "stale_hosts", "note"}` |
| `fleet_context` | `ref`, `chars` 1000-60000 (20000) | read | `{"ref","name","state","turns","dropped_oldest","truncated","note"}` |
| `fleet_send` | `ref`, `text` 1-4000 | send | `{"ref","state"}` |
| `fleet_sessions` | `kind?`, `cwd?`, `query?`, `limit` 1-50 (20) | read | `SessionList` (this machine's sessions) |
| `fleet_groups` | none | read | `{"rev","stale","groups": [{"id","name","members","projects"}],"ungrouped": {"members","projects"}}`; projects of `"__none"` or of an unknown group are ungrouped |
| `fleet_group` | `op` (`set new rename merge rm describe rule project`), `args`, `expect_rev?`, `confirm?` | read | `{"rev","projects_rev"}`; `merge` and `rm` need `confirm: true`; `args` may not hold `source`, `why`, `op`, `actor`, `expect_rev` |
| `fleet_spawn` | `prompt`, `cwd?`, `kind?`, `host?`, `model?`, `name?`, `group?`, `join_project?` | start | `{"ref","name","host","group","project","join_error"}` |
| `fleet_duplicate` | `ref`, `prompt?` | start | `{"ref","name","host","state"}`; joins the source's stored group and project |
| `fleet_handoff` | `ref`, `prompt?` | start | `{"ref","name","host","state"}`; joins the source's stored group and project |
| `fleet_wait` | `refs` 1-20, `until` (`stop`\|`attention`\|`dead`\|`change`, default `stop`), `timeout_s` 1-600 (50) | read | `{"ready": [{"ref","state"}], "timed_out"}`; a record removed during the wait is reported as `dead`, a machine that does not answer is waited for; description "Wait until agents stop, need attention, end or change; call again if timed_out." |
| `fleet_mark` | `state` (`done`\|`idle`\|`working`\|null), `ref?` | mark | `{"ref","mark"}` |
| `fleet_cleanup` | `dry_run?` (true), `confirm?`, `limit` 1-60 (60), `host?` | read | `SweepResult`; a dry run unless `dry_run: false` and `confirm: true`; only your own dead workers; an unknown caller is forced to a dry run, and its listing is then not restricted to anyone; deleted agents leave their groups and projects |
| `fleet_kill` | `ref` | kill | `{"ref","state"}`; only your own workers; an unknown caller kills nothing; never yourself |
| `fleet_rename` | `name`, `ref?` | name | `{"ref","name"}` |
| `fleet_history` | `query?`; with it `limit` 1-50 (20); without it `target?`, `group?`, `host?`, `since?` (`30m`, `24h`, `7d`; at most `30d`, default `24h`), `kinds?` (at most 20), `limit` 1-300 (100) | read | with `query` a `SearchResult` (searches every machine); without it `{"events": [{"ts","kind","ref","host","group","summary"}], "more", "stale", "note"}` from the timeline, newest first |
| `fleet_publish_file` | `path` | read | `{"name","bytes","rel"}`; relative to the caller's cwd; unknown caller `human_only` |

`fleet_publish_file` joins a relative `path` to `caller.record.cwd` (the server's working directory is not reliable),
refuses an unknown caller before calling with `Refused("human_only", ...)`, calls `agents.outbox_publish(path,
actor=caller.actor)`, and answers `{"name","bytes","rel"}` compacted. `fleet_history` with a
`query` calls `route.search(query, limit=...)` across every machine; `fleet_duplicate` and `fleet_handoff` go through
`groups.lineage.duplicate` / `groups.lineage.handoff`; `fleet_sessions` calls `route.sessions` for this machine.
`fleet_cleanup`, after a real run, calls `groups.lineage.forget` for the refs it deleted.

`rails="kill"` is pre-checked as `send` before the handler, because `rails.check(agent, "kill", None)` refuses every
agent; the machine that owns the record still applies the kill rail with the record. Plugin tools from
`core.mcp_tools` are installed beside the core ones; a tool whose name is taken or whose schema is not an object is
left out and reported on stderr.

`LaunchSpec.mcp` (3.5) is `{"name": "orberad", "command": kernel.selfcmd.orberad_argv("mcp"), "env": {}}`; the harnesses add
`ORBERAD_AGENT`, `ORBERAD_HOST_NAME`, `ORBERAD_HOME` and `XDG_*`. `fleet_wait`'s default `timeout_s` is 50 because some
harnesses end a tool call after 60 s.

### 9.5 Timeline [available]

Each machine indexes only its own journal into `<state>/index.db`, a SQLite file that can be rebuilt from the journal
at any time with the same answers; one writer at a time holds `<state>/index.lock`. A query first reads the journal to
its end within a time budget; a machine that did not get there, or did not answer, is named in `stale`. Events have
ids `<host>:<day>:<offset>`. Groups are not stored: the asking side fills `group` from the current fleet, and marks a
lane `gone` when its agent has no card. Other machines are asked with node op `journal`.

| Journal event | Kind of the timeline | `data` kept | Retention |
|---|---|---|---|
| `agent.added` | `agent.started` | `to`, `title` | long |
| `agent.changed` with different `from` and `to` | `agent.state` | `from`, `to`, `event` | normal |
| `agent.removed` | `agent.removed` | `title` | long |
| `agent.sent` | `agent.sent` | `text` (first line, 120), `surface`, `from`, `hop` | normal |
| `agent.answered` | `agent.answered` | `what`, `choice`, `surface` | normal |
| `agent.renamed` | `agent.renamed` | `name` | long |
| `agent.model_switched` | `agent.model` | `model` | normal |
| `agent.handoff`, `agent.duplicated` | same name | `to`, `kind` | long |
| `agent.revived`, `agent.continued`, `agent.deleted` | same name | | long |
| `agent.uploaded`, `agent.published` | same name | `name`, `bytes` | normal |
| `group.changed` | `group.changed` | `op`, `group` | long |
| `host.up`, `host.down` | same name | `status` | short |
| `x.<owner>.<name>` of a registered `TimelineKind` | same name | the fields of its schema whose JSON type matches | the kind's |

Strings are cut at 120 characters; other journal events are not in the timeline.

A lanes object is `{"start", "end", "res", "mark_res", "truncated", "stale", "kinds", "since", "lanes": [{"ref",
"host", "group", "gone", "title", "segs": [[offset, duration, word]], "marks": [[offset, kind, count, first id]]}]}`;
offsets are seconds from `start`. `since` is the time (epoch seconds) of the oldest event of the scope on any machine
that answered, whatever the window, or null: a timeline opened with no range chosen yet shows the smallest preset
(1h, 24h, 7d, 30d) that holds it, decided before it is drawn, and keeps no range until the person chooses one. `res` is the bucket of the segments in seconds (10 to 86400): the smallest step of
at least the `res` asked for that gives at most 1500 buckets. A bucket with several words shows the most urgent one.
At most 4000 markers are answered by a machine: to fit, the markers alone go into wider buckets, `mark_res`; then a
bucket of a lane keeps one marker, of the kind that tells most, with the count of all; past that the oldest are left
out and `truncated` is true. An agent's state comes from `agent.state`, `agent.started` (its
`to`, else `idle`) and `agent.removed`/`agent.deleted` (as `dead`): an agent that never changed state still has a
lane, and a removed one keeps no open segment. `kinds` is `{kind: glyph}` of the timeline kinds that plugins
contributed (`core.timeline_kinds`).

The last known title of an agent (`title` of a lane, `titles` of a page: ref to title) is what its own machine knows:
from its record the name, else the label or summary, else one made from the task; without a record, from the journal:
the title written when it was removed, else its last name, else the title written when it was added, else one made
from the first thing sent to it. It is empty (a page leaves the ref out) when nothing is known.

Settings of owner `timeline` (server): `retention_short` (7), `retention_normal` (30), `retention_long` (365) days,
`journal_days` (400; 0 keeps every file), `wal` (`"auto"`: off on network file systems).

### 9.6 Workspaces [available]

One store with revisions on the machine `fleet.hub` names; elsewhere it is read from there and cached, and a write
while the hub does not answer is refused with `host_down`. At most 30 workspaces, 12 panels each, 65536 bytes each,
depth 8; ratios 0.05 to 0.95; panel ids `p-[a-z0-9]{6,12}`, unique in the tree. `core.panel_types` checks the states
where the web server receives them; unknown panel types are kept as they are. At most one chat panel of a workspace
follows (`state.mode == "follow"`): later ones are demoted. Every write journals `workspace.changed {"id", "rev",
"op": "save"|"delete"|"order", "device"?}`; a server away from the hub publishes it on its bus, and its watcher
publishes what changed on the hub meanwhile, a new order alone as `{"id": "", "rev": 0, "op": "order"}`.

Node op `workspaces.view` answers `{"workspaces": [Workspace]}`. `workspaces.write` takes `{"op":
"save"|"delete"|"order", "id", "expect_rev", "device"?, "ids"?, "name"?, "root"?}` and answers `{"rev",
"workspace"?, "workspaces"}`; when `expect_rev` is not the current revision it fails with `Conflict` whose `current`
is the Workspace (or null), which node errors carry (9.2). Too large is `Refused("too_large")` (413).

### 9.7 Notifications [available]

Kinds come from `core.notify_kinds` and channels from `core.notify_channels`; each device sets kinds on or off, mute
and quiet hours. A `per_device` channel is called once per device with `{"device", "role", "settings"}`, any other
once per note. No channel can answer a permission prompt. A process raises a note by journaling `notify.request
{"kind", "title", "text"?, "ref"?, "url"?}`; inside the server the service `core.notify` 1.0 offers
`note(kind, title, text="", ref=None, url=None) -> str | None` (the note's id, or None when nothing was sent).
`notify.raised {"note", "to": [device]}` goes on the bus only.

---

## 10. Login and sessions

One owner; devices have role `owner` or `viewer`. Every login method ends in the same revocable device session, and
only core issues sessions and cookies.

### 10.1 Types [available]

```python
# file: src/orberad/auth/types.py
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


@dataclass(frozen=True)
class Identity:
    """What a provider proved. Core alone decides whether it is the owner (10.4)."""

    provider: str                     # provider id
    subject: str                      # stable id at that provider (iss + sub, tailnet user id); never a display name
    amr: tuple[str, ...] = ()         # methods used: "pair" "passkey" "pwd" "otp" "tailscale" "sso"
    device_hint: str | None = None    # stable id of the device when the provider knows one (ambient methods)
    label: str = ""                   # display only


@dataclass(frozen=True)
class Subject:
    provider: str
    subject: str
    label: str = ""


@dataclass(frozen=True)
class Availability:
    ok: bool
    reason: str = ""                  # shown to the owner when not ok


@dataclass(frozen=True)
class LoginContext:
    public_origin: str                # "http://localhost:8790", "https://agents.example.com"
    secure: bool                      # the browser has a secure context (https or localhost)
    rp_id: str                        # WebAuthn RP ID: host of public_origin, or "localhost"
    listener: str                     # listener tag
    trust: str                        # "none" | "tailscale" | "proxy"
    client: str                       # client address as the pipeline determined it
    user_agent: str = ""
    exposure: str = "local"           # "local" | "tailnet" | "lan" | "public"
    instance: str = ""
    headers: Mapping[str, str] = field(default_factory=dict)   # lower-case names; identity headers only on trusted listeners
    client_port: int = 0              # the client's port when the listener sees the peer directly (direct Tailscale path); else 0


@dataclass(frozen=True)
class Device:
    """A device session as shown to the owner. The token hash is kept in the store, never in this object."""

    id: str                           # 8 hex
    name: str
    role: str                         # "owner" | "viewer"
    method: str                       # "pair" or a provider id
    created: str
    last_seen: str
    expires_at: str                   # absolute expiry
    last_address: str = ""
    ua: str = ""
    subject: str = ""                 # provider subject when the method is a provider
    device_hint: str | None = None
    revoked_at: str | None = None
    revoked_reason: str | None = None
    x: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PairCode:
    code: str                         # 8 symbols of PAIR_ALPHABET; shown once, never stored
    expires_at: float
    name: str
    role: str


@dataclass(frozen=True)
class PairGrant:
    name: str
    role: str
    by: str | None = None             # device id that created the code


PAIR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

PURPOSES = ("login", "enrol", "step_up")


class LoginProvider(Protocol):
    """A login method other than pairing, contributed to core.login_providers. A provider cannot set cookies, create
    sessions, choose a role, decide that a subject is the owner, or read another provider's secrets."""

    id: str
    label: str
    kind: Literal["code", "credential", "ambient", "redirect"]
    needs: frozenset[str]             # "secure_context", "public_url", "listener:<trust>"
    settings: Mapping[str, Any]       # JSON schema of its settings

    def available(self, ctx: LoginContext) -> Availability: ...

    def begin(self, ctx: LoginContext, body: Mapping[str, Any]) -> dict[str, Any]: ...

    def verify(self, ctx: LoginContext, body: Mapping[str, Any]) -> Identity: ...   # raises Denied(code)

    def enrol(self, ctx: LoginContext, body: Mapping[str, Any]) -> Subject: ...

    def forget(self, subject: Subject) -> None: ...
```

Core passes the purpose of a ceremony in `body["purpose"]`, overwriting what the
client sent: `begin(ctx, {"purpose": "login"|"enrol"|"step_up", ...})`, `verify(ctx, {"purpose": "login"|"step_up",
...})`. A provider keeps every challenge, state or nonce on the server, bound to the purpose, the origin and the RP ID it
was made for, single use, and refuses (`Denied`) a response given for another purpose. `auth.challenges.ChallengeStore`
does that: `put(record, client=ctx.client) -> attempt` and `take(attempt, purpose=, origin=, rp_id=) -> record | None`.
It holds at most 1000 records and, with `client`, 10 for one address (an IPv6 /64 is one), of which the oldest goes
first, so that one stranger cannot push out the owner's. Pass `client` for a login only: other purposes need a session,
and a stranger behind the same address must not push those out. `enrol(ctx, body)` finishes an
enrolment started by `begin` with purpose `enrol` and returns the `Subject` that core lists as the owner's. A
provider of kind `redirect` answers `begin` with `{"redirect": url}`; the IdP sends the browser back to
`GET /login/{provider}/callback?...`, whose page POSTs the query parameters as a JSON object to
`/login/{provider}/verify` (same origin, so `SameSite=Strict` holds).

A provider may also have the optional attribute `sso: bool` (missing = `False`). A provider of kind `ambient` sets it when
a person signed in at a single sign-on service in front of it (a reverse proxy login such as Authelia, Authentik or
Cloudflare Access). A *listed* identity (10.4) of a registered provider (a disabled plugin's provider is not registered)
counts in `Enrolled.sso` when the provider's `kind` is `redirect` or its `sso` is `True`, else in `Enrolled.identities`
when its kind is `ambient` (`auth.login.counted_as(provider) -> "sso" | "identities" | None`); the start-up check, `orberad
login remove` and the removal routes count the same way, so removing the last such identity on a public server is
`Refused("last_method")`. `sso` changes nothing else: an ambient provider with it still gives no step-up proof, and its
revoked devices stay blocked. The built-in Tailscale provider never sets it.

A provider may also have `configured`, a `bool` or a method without arguments that returns one (missing = `True`). `False`
says that its settings cannot work whatever the request is (nothing set, or invalid): its listed identities then count for
nothing in the start-up check, `Enrolled`, and the `last_method` rule of the command line and the routes
(`auth.login.configured(provider)`; `counted_as` is `None`), and a warning names it. Only `False` itself counts; an answer
that raises counts as configured, so that a passing fault never shuts the owner out. It must be cheap and must not use
the network: "the identity provider does not answer now" is not a reason. `available(ctx)` still decides whether the method can be used at a
request.

```python
# module auth, beside digest
def client_key(address: str) -> str    # rate and delay key: an IPv6 address becomes its /64 ("2001:db8:1:2::/64"),
                                       # an IPv4-mapped one its IPv4 address, anything else (IPv4, "unix") is unchanged
```

Every per-client limit (the rate limiter without a session, the failed-login block, the password delays) keys
on `client_key(client)`, so one IPv6 host cannot step through its /64. Failed logins are counted per client **and**
method (`<key>|<method>`, method = the provider id, `pair`, `setup` or `step_up`), so failures of one method never
block another one from the same, possibly shared, address.

### 10.2 Sessions [available]

```python
# auth.sessions
class SessionStore:                               # <state>/auth/devices.json
    def __init__(self, paths: Paths, *, config: Config | None = None, clock: Clock | None = None,
                 journal: Journal | None = None) -> None
    def issue(self, identity: Identity, *, name: str, role: str, method: str, address: str = "",
              ua: str = "", lifetime: float | None = None) -> tuple[str, Device]   # lifetime caps the absolute expiry (seconds)
    def revoke_where(self, *, method: str, subject: str | None = None, device_hint: str | None = None,
                     keep: str | None = None, reason: str = "method_removed") -> list[Device]
        # active devices of that method (and subject, and hint), but `keep`
    def lookup(self, token: str, *, address: str = "") -> Device | None
    def valid(self, device_id: str) -> bool       # cheap; open streams call it on every keepalive
    def revoke(self, device_id: str, *, reason: str = "manual") -> Device      # NotFound for an unknown id
    def revoke_all(self, *, keep: str | None = None, reason: str = "mass") -> list[Device]
    def devices(self) -> list[Device]             # active, newest first
    def revoked(self) -> list[Device]             # revoked within the last 30 days
    def sweep(self) -> list[Device]               # expire idle and past-absolute devices now; returns them

# auth.links, since 1.16: a chat as a device without a token (10.11)
class LinkStore(SessionStore):
    def link(self, channel: str, subject: str, *, name: str, answers: bool, by: str | None) -> Device | None
        # None when the device `by`, which made the code, is not active
    def fresh(self, device_id: str, *, method: str, subject: str | None = None) -> Device | None  # writes nothing
    def use(self, device_id: str, *, method: str, subject: str) -> Device | None  # fresh, and touched or expired

def cookie_name(instance: str, secure: bool) -> str          # "__Host-orberad_<instance>" | "orberad_<instance>"
def set_cookie(name: str, token: str, *, secure: bool, max_age: int) -> str   # Set-Cookie header value
def clear_cookie(name: str, *, secure: bool) -> str
def marker_name(instance: str, secure: bool) -> str            # "__Host-orberad_out_<instance>" | "orberad_out_<instance>"
```

- Token: `secrets.token_urlsafe(32)` (256 bits). Only `sha256(token)` hex is stored. A token longer than 200 characters
  is rejected without hashing.
- Device id: 8 hex, unique in the file. `expires_at` = created + `web.session.absolute_days` (default 90). Idle expiry:
  `last_seen` older than `web.session.idle_days` (default 7; 0 disables). `lookup` expires such a device on the spot
  (revoked with reason `idle` or `expired`) and returns `None`.
- `last_seen` and `last_address` are written at most once per 10 minutes per device.
- Revoked devices keep their row without the hash for 30 days (`revoked_at`, `revoked_reason`), then are dropped.
- `sweep` expires idle and past-absolute devices, but never one this process served within the last 20 minutes,
  whatever the file says. `lookup` still revokes and refuses an overdue device, and `valid()` still returns `False`
  past the absolute expiry; `valid()` does not count as serving, and `lookup` does.
- `devices()` may list a device that is overdue but not yet swept: call `sweep()` before showing the list.
- Revoking an already revoked device changes nothing and returns it (`NotFound` for an unknown id); `revoke_all` on
  `SessionStore` does not block device hints.
- `issue` journals `device.added {"id", "name", "role", "method"}`; each revocation journals `device.revoked {"id",
  "reason"}`, which ends that device's open streams.
- A session is not bound to an address.
- Cookie attributes: `HttpOnly; SameSite=Strict; Path=/; Max-Age=<n>`, plus `Secure` when `secure`. The `__Host-` name
  is used only with `secure`.

`issue` with `lifetime` sets `expires_at` to `created + min(lifetime, absolute)`. Sessions issued over plain
HTTP to a non-loopback host get `lifetime = 86400`. `revoke_where` does not block device hints. Revocation reasons:
`manual mass logout idle expired not_owner method_removed setup`, and of a linked chat `replaced unlinked`. Every cookie core sets goes through
`Response.cookies` (11.2), one `Set-Cookie` line each; no handler puts `set-cookie` into `Response.headers`.

### 10.3 Pairing [available]

```python
# auth.pairing
class Pairing:                                    # <state>/auth/pairing.json and auth/locks.json
    def __init__(self, paths: Paths, *, clock: Clock | None = None, ttl: float = 300.0,
                 kind: str = "", max_fails: int | None = None) -> None   # kind: pairing-<kind>.json, locks-<kind>.json
    def create(self, *, name: str = "device", role: str = "owner", by: str | None = None,
               limit: int | None = None) -> PairCode           # Refused("busy") when `limit` codes are outstanding, or while locked
    def redeem(self, code: str) -> PairGrant | None             # None for wrong, expired, used, malformed or locked: no oracle
    def status(self) -> dict[str, Any]            # {"locked": bool, "until": float|None, "outstanding": int, "fails": int}
    def unlock(self) -> None
def link(base: str, code: str) -> str             # "<base>/login#pair=<code>": the code travels in the fragment only
```

- Code: 8 symbols from `PAIR_ALPHABET` (40 bits) via `secrets`. Stored as `sha256(code)` with name, role, `by`,
  created, expires. Single use; lives `ttl` seconds (default 300).
- `redeem` normalises (removes spaces and dashes, upper-cases), compares the hash against **every** pending hash with
  `hmac.compare_digest` (no early exit), and only accepts exactly 8 symbols.
- Lockout: `MAX_FAILS` (100) failed redemptions within 5 minutes (global, every client) lock pairing for 15 minutes and
  delete every pending code. A failure counts only while at least one code is outstanding (a guess when no code exists
  cannot succeed and is not counted). While locked, `redeem` returns `None` exactly as for a wrong code and `create`
  refuses. A success clears the failure list; creating a code does not. `unlock()` (CLI) ends a lock at once.
- The code never reaches a log, the audit or the journal.
- 100 guesses against at most 5 outstanding codes of 40 bits succeed with probability below 5e-10, while a stranger
  needs 100 wrong codes in 5 minutes, past the per-address `pair` (10/min) and `pairfail` limits, to lock pairing; so
  "pair from the host" stays a working recovery on a public server. The setup code of 10.8 uses the same constant.

### 10.4 Login service [available]

```python
# auth.login
class LoginService:
    def __init__(self, sessions: SessionStore, pairing: Pairing, identities: Identities, audit: Audit,
                 providers: Sequence[LoginProvider] = (), *, stepup: StepUp | None = None) -> None
    def methods(self, ctx: LoginContext, *, signed_out: bool = False) -> list[dict[str, Any]]   # [{"id", "label", "kind", "ok", "reason", "enrolled"}, ...], pairing first
    def provider(self, provider_id: str) -> LoginProvider          # NotFound
    def pair(self, code: str, ctx: LoginContext, *, name: str | None = None) -> tuple[str, Device]   # raises Denied("bad_code")
    def begin(self, provider_id: str, ctx: LoginContext, body: Mapping[str, Any], *, purpose: str) -> dict[str, Any]
    def login(self, provider_id: str, ctx: LoginContext, body: Mapping[str, Any]) -> tuple[str, Device]   # verify + complete;
        # body "name" (the browser's name for the device) is kept from the provider and names a non-ambient device
    def complete(self, identity: Identity, ctx: LoginContext, *, provider: str, name: str) -> tuple[str, Device]   # raises Denied("not_owner")
    def step_up(self, device: Device, method: str, ctx: LoginContext, body: Mapping[str, Any]) -> float  # proof until (epoch); raises Denied
    def step_up_methods(self, ctx: LoginContext) -> list[str]     # subset of ["passkey", "password", "code"], in that order
    def enrol(self, provider_id: str, ctx: LoginContext, body: Mapping[str, Any], *, by: str) -> Subject
    def remove(self, provider_id: str, subject: str, *, keep: str | None = None, by: str) -> list[Device]
    def enrolled(self) -> Enrolled                                 # what the exposure check counts (10.6)
    def logout(self, device_id: str) -> Device                    # revoke, reason "logout"; never blocks a device hint
    def ended_with(self, device_id: str, *, keep: str | None = None) -> list[str]   # the ids that revoke would end now
    def revoke(self, device_id: str, *, reason: str = "manual", keep: str | None = None) -> list[Device]   # the named one first
        # also ends the other sessions of an ambient device's machine, but `keep`, and blocks an ambient device hint, unless it is the one device `keep` (the caller) signed in with
    def revoke_method(self, method: str, subject: str | None = None, *, keep: str | None = None) -> list[Device]
        # the sessions of a method that changed or went, with their proofs and pairing codes
    def revoke_all(self, *, keep: str | None = None, reason: str = "mass") -> list[Device]

# auth.identities  (<state>/auth/identities.json)
class Identities:
    def __init__(self, paths: Paths, *, clock: Clock | None = None) -> None
    def match(self, identity: Identity) -> bool   # explicit (provider, subject) listed and (provider, device_hint) not blocked
    def add(self, provider: str, subject: str, *, label: str = "", by: str = "") -> None
    def remove(self, provider: str, subject: str) -> None
    def block(self, provider: str, device_hint: str) -> None
    def unblock(self, provider: str, device_hint: str) -> None
    def remember(self, identity: Identity, *, by: str) -> None   # its machine is confirmed, for this user of it
    def knows(self, identity: Identity) -> bool   # never for an identity without device_hint
    def forget_machine(self, provider: str, device_hint: str) -> bool   # False: was not known
    def offer(self, provider: str, seconds: float) -> float    # show its button with nobody listed; until when
    def offered(self, provider: str) -> bool
    def list(self) -> dict[str, Any]              # {"items": [...], "blocked": [...], "machines": [...]}
```

**New machines.** An ambient identity proves a machine, not a person at it. While `login.<provider>.confirm_new_machines`
is not `false`, `complete()` refuses an ambient identity whose `(provider, device_hint, subject)` was not confirmed
(`Denied("new_machine")`); only a listed, unblocked identity gets that far, and only then does the route answer 403
`new_machine` instead of `denied`. The owner confirms by signing in another way from the same machine with
`"confirm_machine": true` in the body: `pair(..., confirm_machine=True)` with an owner's code, or `login()` with a
passkey, or a password with its authenticator code (a password alone signs in but confirms nothing). `"confirm_method": id`
beside it (`pair(..., confirm_method=id)`) names the ambient method to confirm, the one the page showed; without it the
first that knows the owner is taken. Core then asks that provider who is there, remembers the machine and issues the session as that ambient identity, with a step-up
proof. Where there is nothing to remember (no ambient method, not listed, blocked, a viewer's code) the sign-in goes on
as an ordinary one, so a code from the host always works. An ambient provider that gives no `device_hint` is asked every
time. `LoginService.forget_machine(provider, device_hint, *, keep=None, by)` undoes it and signs the machine's devices
out; removing the identity forgets its machines; a block keeps them, so allowing again needs no new confirmation.
Audit: `login.machine`, `login.machine_forget`.

Pairing proves shell access to the host, so a pairing grant is always the owner's and keeps the code's role.
Any other identity needs an explicit `(provider, subject)` entry; a valid but unlisted identity gets the same `Denied`
as a bad one, and an audit line with code `not_owner`. `complete()` takes the id of the provider that
was called and refuses (`not_owner`) an identity naming another one, and `"pair"`. It checks the identity again after
issuing, so one that is blocked or removed meanwhile gets no session. `methods()` always reports pairing as available, so a lockout is not visible to a logged-out client.

`LoginService.revoke(device_id, *, reason="manual")` revokes through the session store and blocks the device hint
when the device's provider is of kind `ambient`, or when the provider is not registered in this process (for example
the command line with no providers). Such a device's sign-ins are one machine (or browser): every other active session
with the same `(method, device_hint)`, except `keep`, ends with it, and the answer lists them all. A session of any other
method ends alone: the same person's other sessions, passkeys and password stay, and the Devices page says so before it
asks. Pairing codes that a revoked device made are deleted; `logout` leaves them. `LoginService.revoke_all(*, keep=None, reason="mass")` does the same for every
device but `keep` and returns the revoked ones; a hint that the kept device logged in with is not blocked. Routes and
commands revoke only through these two, never through `SessionStore`, which does not block hints, and then publish
`device.revoked` (`{"id"}`) on the bus for each device. A linked chat (10.11) ends alone and blocks nothing; `enrolled()`
does not count it, and no login provider may have an id that starts with `channel:`. Every attempt is audited (`login`, `pair`) without secrets.

`methods()` entries carry `enrolled: bool` (pairing: always true; passkey: a passkey for `ctx.rp_id`
exists; password: one is set; other providers: at least one identity of theirs is listed) and may carry `totp: bool`
for `password` and `auto: bool` for an ambient provider (true unless `signed_out`, i.e. the request carried the
signed-out marker cookie). The login page offers only methods that are enrolled, or `offered: true`: nobody is listed, and
`orberad web login try PROVIDER` asked for the button within the last 10 minutes (`auto` is then false; refused once an identity is listed). An offer lets nobody
in: the sign-in is refused as `not_owner`, and its audit line names the subject to list. The page tries every ambient
method with `ok` and `auto` in turn; the first that answers `new_machine` is the one it asks to confirm. Before
`begin`, `login` and `step_up`, core calls `provider.available(ctx)` and refuses with `Denied("unavailable")` when it
is not ok. An enrolment is not held to `available` (a password is not available until one is set); it needs
`ctx.secure` when the provider needs `secure_context`. `remove` also works for a provider that is no longer registered
while its identity is still listed. `step_up` refuses a viewer device (`Denied("viewer")`) before a code is used up.
`enrolled()` sweeps the sessions first, so an overdue device does not count. A successful login by a provider whose kind is not `ambient`, and every pairing, records a step-up proof for
the new device (10.7); an ambient login never does. `enrol` calls `provider.enrol` and lists the returned subject in
`identities.json` with `by`. `remove` calls `provider.forget`, removes the listing and revokes the devices that signed
in with that subject (`revoke_where`, reason `method_removed`) except `keep`; the caller checks the exposure first
(`last_method`). `step_up` takes `method` `"code"` (a code from `orberad web login code`) or a provider id; a provider proof
must be an identity listed as the owner's and from a provider not of kind `ambient`.

### 10.5 CSRF, rate limits, audit [available]

```python
# auth.csrf
HEADER = "x-orberad-csrf"
def token_for(session_token: str) -> str          # hmac_sha256(key=sha256(token).digest(), msg=b"orberad-csrf").hexdigest()[:32]
def check(*, method: str, headers: Mapping[str, str], session_token: str | None, origin: str) -> None   # raises Denied

# auth.ratelimit
BASE_LIMITS: Mapping[str, int]                    # per minute; see below
class RateLimiter:
    def __init__(self, limits: Mapping[str, int], *, clock: Clock | None = None, max_keys: int = 20000) -> None
    def allow(self, key: str, categories: Sequence[str]) -> tuple[bool, int]   # (ok, seconds to wait)
    def check(self, key: str, categories: Sequence[str]) -> None               # raises RateLimited

# auth.audit  (<state>/auth/audit.jsonl, 0600)
class Audit:
    def __init__(self, paths: Paths, *, clock: Clock | None = None, max_lines: int = 10000) -> None
    def write(self, action: str, *, result: str, actor: Actor | None = None, device_name: str | None = None,
              address: str | None = None, target: str | None = None, args: Mapping[str, Any] | None = None,
              error: str | None = None, code: str | None = None) -> None   # never raises
    def tail(self, n: int = 100) -> list[dict[str, Any]]
```

- `csrf.check`: `GET`, `HEAD` and `OPTIONS` pass. Other methods: `Sec-Fetch-Site: cross-site` → `Denied("cross_site")`;
  missing `Origin` → `origin_missing`; `Origin` not exactly equal to `origin` → `origin_bad`; with a session, a missing
  or wrong header (constant-time compare with `token_for`) → `csrf_missing` / `csrf_bad`. Without a session (login
  requests) only the Origin and Fetch rules apply.
- `BASE_LIMITS`: `post 30, control 10, answer 30, start 10, kill 5, pair 10, pairfail 20, pairmake 5, authfail 30,
  upload 6, attach 120, outbox 60, seen 60, watch 240, grep 30, layout 120, group 20, settings 20, stream 8`. Plugins add
  categories through `core.rate_limits` (notifications add `push` 12, `pushtest` 3 and `presence` 30); the caller passes the full limits mapping (`BASE_LIMITS` merged with plugin
  categories). Token buckets: capacity = the per-minute number, refilled continuously; `allow` takes one token from
  every category or none. Above `max_keys` keys, least recently used keys are evicted even if active (keeping memory
  bounded); once at `max_keys`, keys idle for 2 minutes are dropped.
- `post` is the allowance for what a person does. What a page sends by itself never spends it: such a route has
  `Policy(rate=..., own_rate=True)` and counts only against its own category, so it stays limited. Today these are
  `watch`, `seen`, saving a workspace and the group operation `layout`. A plugin's route may do the same with a category
  it adds; `core.routes` refuses `own_rate` without a category besides `post`.
- Audit line: `{"ts", "action", "result": "ok"|"error"|"denied", "surface", "device", "device_name", "address",
  "target", "args", "error", "code"}`; strings in `args` are redacted and cut to 200 characters, and values under the
  keys `password`, `passwd`, `secret`, `token`, `code`, `otp`, `cookie`, `recovery`, `credential` and `attempt` are masked; `error` cut to 200.
  For the action `settings`, `args` is `{"owner", "names", "expect_rev"}`: no value is written.
  When the file exceeds `max_lines + 500` lines it is rewritten with the newest `max_lines`.
- The pipeline takes a line's `target` from the path parameter `{ref}` or `{id}`; a route with another one names it in
  `Policy.audit_target`, or its line has `target: null`.
- Since 1.15 `api.audit(action, target=None, outcome="ok")` writes the same line for what a plugin does outside a
  request (a command). The action is `x.<owner>.<action>` (`action`: `[a-z0-9][a-z0-9_.-]{0,59}`, `outcome`: `ok`,
  `error` or `denied`; else `ValueError`), so a plugin's line cannot pass for core's or another plugin's. Who acted is
  core's to say: in a command line `surface` is `cli`, or `agent` when an agent runs it; in the web server it is
  `plugin:<owner>`, also inside a request. `device`, `address` and `args` are null. `orberad mcp` and `orberad node call` load
  no login code and write no line; the call does nothing there.
- Since 1.16 the audit also has core's `channel.code`, `channel.link`, `channel.unlink`, `channel.refused` and
  `agent.answer` (10.11).

### 10.6 Exposure [available]

```python
# auth.exposure  (pure: no file, process or network access)
CLASSES = ("local", "tailnet", "lan", "public")          # in order of exposure
TAILNET_V4: IPv4Network                                    # the Tailscale range (100.64/10)
TAILNET_V6: IPv6Network                                    # the Tailscale IPv6 prefix (/48)

@dataclass(frozen=True)
class ListenSpec:
    address: str                      # as configured
    kind: str                         # "tcp" | "unix"
    host: str = ""                    # tcp: IP literal, lower-case, no brackets, or "localhost"
    port: int = 0
    path: str = ""                    # unix
    trust: str = "none"
    tls_cert: str = ""
    tls_key: str = ""
    peers: tuple[int, ...] = (0,)
    group: str = ""
    proxy_secret_file: str = ""
    proxy_peers: tuple[str, ...] = ()
    proxy_hops: int = 1
    identity_headers: tuple[str, ...] = ()
    cls: str = "local"                # this listener's class

@dataclass(frozen=True)
class Plan:
    listeners: tuple[ListenSpec, ...]
    public_url: str                   # "" when unset
    url_class: str                    # the class public_url adds; "local" when unset or loopback
    cls: str                          # effective class: the most exposed of listeners and url_class
    insecure_lan: bool
    tailnet_ips: tuple[str, ...]      # this machine's Tailscale addresses, as given

@dataclass(frozen=True)
class Enrolled:
    passkey_rp_ids: tuple[str, ...] = ()   # the RP ID of every stored passkey, one entry per passkey
    password: bool = False
    totp: bool = False                # confirmed authenticator secret
    identities: int = 0               # listed identities of registered ambient providers without sso
    sso: int = 0                      # ... of registered redirect providers or ones with sso = True
    owner_devices: int = 0            # active owner devices

@dataclass(frozen=True)
class Problem:
    code: str                         # stable token (table below)
    text: str                         # what is wrong, one sentence
    fix: str                          # what to do: commands or config lines, may span lines

class ExposureError(OrberadError):       # code "config"; .problems: list[Problem]
def parse_listen(entry: Mapping[str, Any], *, own_uid: int) -> ListenSpec          # raises ExposureError
def address_class(host: str, tailnet_ips: Collection[str]) -> str
def url_class(public_url: str, tailnet_ips: Collection[str], magic_suffix: str = "") -> str
def classify(config: Any, *, port: int | None = None, tailnet_ips: Collection[str] = (),
             magic_suffix: str = "", own_uid: int) -> Plan                         # raises ExposureError
def check(plan: Plan, enrolled: Enrolled) -> list[Problem]                          # [] = may start
def setup_possible(plan: Plan, problems: Sequence[Problem]) -> bool
def refusal(plan: Plan, problems: Sequence[Problem]) -> str                         # the text printed before exit 2
```

**Address classes** (`address_class`; `host` is an IP literal or `localhost`; IPv4-mapped IPv6 is classified as its
IPv4 address; a zone suffix `%name` is removed first):

| Address | Class |
|---|---|
| `localhost`, `127.0.0.0/8`, `::1` | local |
| unix socket with trust `none` | local |
| `0.0.0.0`, `::` (wildcard) | public |
| in `TAILNET_V4` or `TAILNET_V6` **and** one of `tailnet_ips` | tailnet |
| in `TAILNET_V4` or `TAILNET_V6` but not one of `tailnet_ips` | public (shared carrier space or another machine) |
| `10/8`, `172.16/12`, `192.168/16`, `169.254/16`, `fc00/7` (IPv6 unique local), `fe80/10` (IPv6 link local), and `192.0.2.0/24` (stand-in for a home address in docs and tests) | lan |
| anything else, including `198.51.100.0/24` and `203.0.113.0/24` (stand-ins for global addresses) | public |

**Listener classes**: trust `none`: the address class. Trust `tailscale`: `tailnet`; allowed on a unix socket (serve
path) or on a TCP address of class `tailnet` (direct path). Trust `proxy`: the more exposed of the address class and
`url_class`. **`url_class`**: unset or loopback host → local; host ending in `.<magic_suffix>` (or in `.ts.net` when no
suffix is known) or equal to one of `tailnet_ips` → tailnet; an IP literal → its address class; any other name →
public. **Effective class**: the most exposed of every listener class and `url_class`.

**Refusals** (`parse_listen`, `classify`, `check`); every `Problem.fix` names the exact command or config line:

| Code | When |
|---|---|
| `bad_entry` | malformed address, port outside 1-65535 (0 allowed only through `--port 0` in tests), unix path not absolute or ≥ 104 bytes, unknown key, value of the wrong type, `proxy_hops` < 1 |
| `hostname` | a TCP host that is neither an IP literal nor `localhost` |
| `identity_header` | an `identity_headers` name that never reaches a provider: not one that names the client or the user (`auth.exposure.claims_identity`), or `forwarded`, `x-real-ip`, `x-forwarded-*`, `x-orberad-proxy-secret`, `tailscale-funnel-request` |
| `trust_unknown` | trust not `none`/`tailscale`/`proxy` |
| `own_uid` | `peers` contains the owner's own uid (checked with trust `tailscale`, default included, and wherever `peers` is written) |
| `tls_pair` | only one of `tls_cert`/`tls_key` |
| `tailscale_address` | trust `tailscale` on a TCP address that is not one of this machine's Tailscale addresses |
| `tailscale_https` | trust `tailscale` on a unix socket without an `https` `public_url` of class tailnet; on TCP without `tls_cert` |
| `proxy_url` | trust `proxy` without `public_url` |
| `proxy_proof` | trust `proxy` over TCP without both `proxy_secret_file` and `proxy_peers` |
| `plain_public` | a TCP listener without TLS whose **address** is of class `public` |
| `plain_tailnet` | a TCP listener without TLS on a tailnet address, or with trust `tailscale` (the tailnet needs HTTPS on the path) |
| `plain_lan` | a TCP listener without TLS whose address is of class `lan`, while `insecure_lan` is false |
| `insecure_scope` | `insecure_lan` true while the effective class is `public` |
| `url_scheme` | `public_url` not `http(s)://host[:port]` with nothing after the port but an optional `/`; or `http` with a non-loopback host unless the class is `lan` and `insecure_lan` is true (so an `http` URL of class `tailnet` or `public` is always refused) |
| `no_method` | the class needs a login method that is not enrolled (table below) |

**Which methods count** (`check`; pairing "is always available" counts for no class):

| Class | Starts when (beside the rows above) |
|---|---|
| local | always |
| tailnet | `identities` ≥ 1 or fitting passkey or `owner_devices` ≥ 1 |
| lan | fitting passkey or `password` or `identities` ≥ 1 or `sso` ≥ 1 or `owner_devices` ≥ 1 |
| public | fitting passkey or (`password` and `totp`) or `sso` ≥ 1 |

A **fitting passkey** is one whose RP ID equals the host of `public_url` (lower-case, without port). Without a
`public_url` no passkey fits: such a server is reached at an IP address, which cannot be an RP ID, and a passkey for
`localhost` is not a method for any other name. `last_method` (below) applies the same rule.

`setup_possible` is true when every problem is `no_method` and every listener is a unix socket or on a loopback address.

The `plain_*` rows and `setup_possible` judge a listener's own address, not the class `public_url` adds to it:
a loopback TCP listener with trust `proxy` (secret and peers) behind a TLS proxy may start, while a non-loopback
TCP listener without TLS is refused whatever its trust (`plain_lan` or, with `insecure_lan`, `insecure_scope`).

The server computes the plan from its config and `--port` when it starts (`tailnet_ips` and `magic_suffix` from
`tailscale status --json` only when the config names trust `tailscale`, a tailnet-looking address or a `.ts.net`
URL; when that call fails both are empty and the refusal says so). A non-empty `check` stops the start with exit 2
and `refusal()` on stderr, or, with `--setup` and `setup_possible`, starts setup mode (10.8). The plan does not change
while the server runs. Removing a sign-in method (CLI or web) that would make `check` fail is refused with
`Refused("last_method", ...)` naming what to add first; the web uses the running plan, the CLI the stricter of the
plan of the current config and the class a running server reports in `web.json` (`"exposure"`, `"public_url"`), so a
config edited since the start cannot hide the running exposure. `ORBERAD_*` variables do not change listeners;
`--port` changes only the first TCP listener's port, never its class. When counting the enrolled methods fails,
nothing counts as enrolled: the server refuses to start.

When a listener's server ends without having been asked to, `orberad web serve` stops the others, says so in one line on
stderr and exits 1.

### 10.7 Step-up [available]

```python
# auth.stepup  (<state>/auth/stepup.json)
class StepUp:
    def __init__(self, paths: Paths, *, clock: Clock | None = None, window: float = 600.0) -> None
    def prove(self, device_id: str, method: str) -> float      # records a proof now; returns its end (epoch)
    def fresh(self, device_id: str) -> float | None            # end of a valid proof, or None
    def forget(self, device_id: str) -> None
    def new_code(self) -> tuple[str, float]                    # ("ABCD-EFGH", expires_at); Refused("busy") with 3 outstanding or while locked
    def redeem(self, code: str) -> bool                        # single use; no oracle; 5 wrong in 5 min drop every code and lock 15 min (needs an owner session, so 5 is no denial of service)
```

File: `{"v":1,"rev":n,"proofs":{"<device id>":{"until":float,"method":str}},"codes":{"<sha256>":{"expires":float}},
"fails":[float],"locked_until":float|null}`; expired proofs and codes are dropped on every write. A route with
`Policy.step_up` answers a device without a fresh proof `403 {"error": "confirm it is you", "code": "step_up",
"methods": [...], "window": seconds}` (`LoginService.step_up_methods`; `window`: how long a proof lasts). Proofs: a passkey assertion or a password (with its
authenticator code when on) through `POST /api/login/step-up`, a code from `orberad web login code`, and the first
`web.session.step_up_s` (at least 60) seconds after a pairing or a non-ambient login. An ambient (Tailscale) login is never a proof:
a person who signs in only with Tailscale confirms with a code from the host, or does the change on the host.
Revoking a device forgets its proof. Routes with `step_up`: `POST /api/pair`, `POST /api/channels/{id}/code`, `POST /api/login/{provider}/enrol/begin`,
`POST /api/login/{provider}/enrol`, `POST /api/login/{provider}/remove`, `POST /api/login/recovery`,
`POST /api/login/unblock`, `POST /api/login/machines/forget`.

`POST /api/devices/revoke` and `POST /api/devices/{id}/revoke` ask for the same proof when they sign out a device other
than the caller's and `step_up_methods` holds more than `"code"`. Not asked: with `"from_notice": true` when every such
device is one of `new` of `GET /api/devices`. The other sessions that end with a device (10.4) count too.

### 10.8 Setup mode [available]

```python
# auth.setup  (memory only; one per server process)
class SetupState:
    def __init__(self, *, clock: Clock, ttl: float = 900.0, allowed: tuple[str, ...], totp_required: bool) -> None
    code: str                                  # "ABCD-EFGH", shown once on the terminal
    until: float
    state: str                                 # "waiting" | "paired" | "done" | "expired" | "aborted"
    allowed: tuple[str, ...]                   # as given: the providers that may be enrolled
    totp_required: bool                        # as given
    def redeem(self, code: str, *, name: str | None = None) -> str | None
        # a setup token for the one browser, whose device gets `name`; None for wrong (100 wrong: aborted)
    def lookup(self, token: str) -> Device | None   # Device(id="setup", role="owner", method="setup", ...) while paired
    def finish(self) -> None                   # after the first enrolment: state done, token dropped
    def tick(self) -> str                      # moves waiting/paired to expired after `until`; returns the state

def setup_cookie_name(instance: str, secure: bool) -> str   # "__Host-orberad_setup_<instance>" | "orberad_setup_<instance>"
```

`orberad web serve --setup` starts setup mode when the exposure check fails only for `no_method` and every listener is a
unix socket or loopback (`setup_possible`); otherwise it refuses as without `--setup`, or starts normally when the check
passes (saying so on stderr). In setup mode every route whose policy lacks `setup_ok` answers `503 {"code": "setup"}`. Routes with
`setup_ok`: `GET /login`, the static files, `GET /login/state`, `POST /login/setup`,
`POST /api/login/{provider}/enrol/begin` and `/enrol` (only `passkey` and `password`; the step-up proof of the setup
device is its pairing). In setup a passkey may be enrolled only on an origin whose host is the `public_url` host (a
fitting passkey, 10.6), so that setup always ends with a method that counts; `/login/state` lists `passkey` in
`setup.allowed` only there, and the enrol routes refuse it elsewhere (`Refused("bad_request", "a passkey made here
would not count for <host>")`). The setup cookie (`orberad_setup_<instance>`, `__Host-` on https, HttpOnly, SameSite=Strict, 15
min) is read only on `setup_ok` routes while setup is active; in setup mode ordinary device cookies are ignored on
every route, so only the setup browser acts. The setup code works once; `pairing.MAX_FAILS` (100) wrong codes end
setup mode and the process (exit 3); the `pair` and `pairfail` rates per address apply as for pairing. A second browser cannot pair (the code is used up). The first successful enrolment ends
setup: the setup token is dropped (audit `setup.end`, reason `done`), the exposure is checked again and the server
goes on as a normal server; the setup browser then signs in with the new method like any other. After 15 minutes
without an enrolment the process stops with exit 3 and `setup mode ended after 15 minutes without a sign-in method`.
The server also stops when setup ends without a method that counts (exit 3) or when the task that
watches setup fails (exit 1). A restart starts a new setup with a new code; nothing of a half-done setup survives. At class `public` the password
can only be enrolled in setup together with a confirmed authenticator code.

### 10.9 Built-in login providers [available]

Contributed to `core.login_providers` by `core.auth`, in this order:

| id | label | kind | needs | subject | device_hint |
|---|---|---|---|---|---|
| `passkey` | `Passkey` | credential | `secure_context` | websafe base64 of the credential id | none |
| `password` | `Password` | credential | `secure_context` | `owner` | none |
| `tailscale` | `Tailscale` | ambient | `listener:tailscale` | `str(UserProfile.ID)` | `Node.StableID` |

Provider-specific methods used by base routes and commands (not part of the Protocol):

```python
class PasskeyProvider:  def passkeys(self) -> list[dict[str, Any]]      # rows of passkeys.json without the key bytes, plus "id" (8 hex)
                                                                        # and "subject" (the credential id)
class PasswordProvider: def state(self) -> dict[str, Any]               # {"set", "set_at", "totp", "recovery_left"}
                        def new_recovery_codes(self) -> list[str]       # 10 codes "XXXXX-XXXXX"; replaces all
                        def take_recovery_codes(self) -> list[str]      # the codes the last enrol made, once; [] after
                        def set_password(self, password: str, *, totp: str, otp: str | None = None) -> dict   # the command line's way;
                                                                        # totp: "keep", "off" or a new secret, which otp confirms
                        def add_totp(self, secret: str, otp: str) -> list[str]   # for the password that is set; new recovery codes
                        def remove_totp(self) -> None
class TailscaleProvider: def __init__(self, client: Callable[[], Tailscale]) -> None   # asked for the CLI client per use
                         def me(self) -> Subject                        # this machine's own user, from `tailscale status --json`
```

A passkey `begin` without a `purpose` means `login`; core always sets it. A new password never turns the
authenticator code off; only `remove totp` does.

State files: `passkeys.json` `{"v":1,"rev":n,"user_handle":"<websafe b64 of 16 bytes>","items":{"<cred id b64>":
{"public":"<websafe b64 of AttestedCredentialData bytes>","counter":int,"rp_id":str,"label":str,"transports":[str],
"created":ISO,"last_used":ISO|null}}}`; `password.json` `{"v":1,"rev":n,"hash":"scrypt$17$8$1$<salt b64>$<key b64>"|
null,"set_at":ISO|null,"totp":{"secret":"<base32>","confirmed_at":ISO,"last_step":int}|null,"recovery":
[{"h":"<sha256 hex>","used_at":ISO|null}]}`. Each provider reads and writes only its own file.

### 10.10 Trusted listeners [available]

The pipeline's client stage (11.3 stage 3) proves where a request came from before any forwarded or identity header is
read:

| Listener | Proof | Client address | Origin | Identity headers kept |
|---|---|---|---|---|
| trust `none` (any) | none | socket peer (`unix` for a socket) | `Host` as 11.3 | none |
| `tailscale`, unix (serve path) | `SO_PEERCRED` uid in `peers` (never the owner's own uid) | the single IP in `X-Forwarded-For`, which must be in the Tailscale ranges | `public_url`, when `X-Forwarded-Host` equals its host and `X-Forwarded-Proto` is `https` (else 421) | `tailscale-user-login`, `tailscale-user-name` |
| `tailscale`, unix, other peer | none: handled exactly as trust `none` | `unix` | as trust `none` | none |
| `tailscale`, TCP (direct path) | the socket is on this machine's tailnet address with TLS, and the peer is not that same address (a local process would be looked up as the owner; otherwise trust `none`) | socket peer IP; port in `LoginContext.client_port` | `https://<Host>` for the listener's address or `public_url` | none (identity from `whois` of peer IP and port) |
| `proxy`, unix | the socket's directory is the owner's and not writable by group or others (checked at bind; `group` may read) | `X-Forwarded-For` entry `proxy_hops` from the end | `public_url` (when `Host` or `X-Forwarded-Host` equals its host; else 421) | the names in `identity_headers` |
| `proxy`, TCP | socket peer in `proxy_peers` **and** one `X-Orberad-Proxy-Secret` equal (constant time) to the secret file; else `403 untrusted` | as above | as above | as above |

The Tailscale provider refuses (`this_machine`) a peer that is the node the server runs on, on both paths: it compares
`whois` with `Self` of `tailscale status`, and refuses (`status`) when that cannot be read.

A proven proxy may send `Host` without the port of `public_url` (nginx `$host`); the serve path compares the port.
A tagged machine is never the owner's identity (`TailscaleProvider.me()` refuses it too).

On every listener (stage 1, so these win over a 421): a request in which a header that names the client or the user (`auth.exposure.claims_identity`),
`host`, `x-orberad-proxy-secret` or a listed `identity_headers` name occurs more than once (names compared lower-case with `_` read as `-`) is refused
`400 bad_request` (`a header that names the client or the user is repeated`); `Forwarded`,
`X-Real-IP` and every `X-Forwarded-*` are deleted after use; every identity header not kept above is deleted; a
request carrying `Tailscale-Funnel-Request` (any value, `_` variants too) is refused `403 funnel` on **every**
listener, proven or not: the header can only make the server stricter, and `tailscale serve`/`funnel` may point at a
plain loopback port. `LoginContext.headers` holds the kept headers that claim an identity (`auth.exposure.claims_identity`), so a listed name
of another form reaches no provider, and `X-Forwarded-*` names are deleted even when listed. `X-Forwarded-For`
must be a single header line of comma-separated IP addresses (spaces allowed, IPv4-mapped read as IPv4); anything else,
or fewer entries than `proxy_hops`, is `400 bad_request`. Unix sockets are created 0600 (0660 with `group`), before
`listen()`.

Limit of trust `proxy` on a unix socket: the proof is that only the owner (and `group`) can reach the socket, so it
cannot tell the proxy from any other process of the owner, agents included, and a proxy running as the owner is
indistinguishable from them. Such a process can claim any client address and any identity header the listener keeps;
it could also read the state directory, so this adds nothing it could not do already, but a login provider must
not treat proxy headers as stronger than "a process of the owner says so". `SECURITY.md` says this.

### 10.11 Person channels [available]

A plugin with a chat of its own shows a waiting prompt to the owner, who taps a choice there. Core has to learn that the
*owner* answered. No person's `Actor` leaves core and none is taken from outside: the plugin gets a handle bound to its
own channel, and the answering happens inside core. There is no service in the registry. A linked chat is a device
without a token. Nothing answers unless the owner lists the channel: `[agents] answer_from = ["<plugin>.<name>"]` in the
config files (never `settings.json`), read at start.

A plugin contributes `PersonChannel(id, title)` to `core.person_channels` (`id` `<its id>.<name>` of `a-z 0-9 . -`, at
most 60; `title` 1 to 40 characters, one line) and, after boot, takes `api.person_channel(id)`: `ValueError` for an id of
another namespace, `NotFound` for one nobody contributed, `Refused("unsupported")` where there is no handle (`orberad mcp`,
`orberad node call`; with the fixture backend `prompt` and `answer`). Every call of the handle is refused `human_only` when
another plugin's code is among the callers.

```python
# auth.channels.Channel: these are all its public methods
def code(self, name: str = "") -> PairCode                 # command line only, not in an agent; the chat it links never answers
def waiting(self) -> bool                                  # a code of this channel can still be used
def redeem(self, code: str, subject: str, name: str) -> Device | None    # None for every code that does not serve, alike
def links(self) -> tuple[Device, ...]                      # the active links; sweeps nothing
def seen(self, device_id: str, subject: str) -> Device | None   # the chat was used by its person: touches last_seen, as an answer does
def linked(self, device_id: str, subject: str) -> bool     # active, not overdue, same subject; writes nothing
def unlink(self, device_id: str) -> None                   # NotFound when not a link of this channel
def may_answer(self, device_id: str) -> str                # "" = yes, else why not, in one sentence
def prompt(self, ref: str) -> Prompt | None                # what the agent waits for now, on any machine
def answer(self, device_id: str, subject: str, ref: str, *, shown: str, expect_since: str,
           choice: str | None = None, label: str = "", parts: Sequence[dict] = ()) -> Agent
```

`subject` is the chat's id at its service, 1 to 200 printable characters. `answer` gives back `prompt.digest` as `shown`
and `prompt.since` as `expect_since`; a `stale` refusal is `PromptChanged` (a `Refused`) with `prompt`: what the agent
asks now, or None. A question takes `parts` (`[{"key", "values", "text"}]`), a permission `choice` and `label`.

**Codes and links.** Each channel has codes and a lock of its own (`auth/pairing-<id>.json`, `locks-<id>.json`): at most
3 waiting, 5 minutes, locked after 10 wrong ones. So a chat code pairs no browser, a browser code links no chat, and
guessing in a chat locks no browser pairing. **A code whose chat may answer is made by one route only**,
`POST /api/channels/{id}/code` (a person, freshly proven, section 13); it carries that device's id, and is refused once
that device is signed out. `code()` links a chat that reads and writes through its plugin and can never answer.

A link is a row of `auth/devices.json` without a token hash: method `channel:<id>`, role `owner`,
`x = {"answers": bool, "by": device id or null}`, the lifetime and idle expiry of every device. The same chat linked
again ends the old link (`replaced`). `lookup` cannot find it; revoking works as for any device and ends that link alone.
It is no sign-in method: the exposure check, `last_method`, notifications, push and the badge leave it out.

**Told and audited.** Owner devices (never a chat) get a note of kind `device`: "Chat linked" (`<name>: can answer
prompts` or `cannot answer prompts`), "Chat unlinked" (`<name> (<why>)`), "Wrong code in a chat" (`<channel title>`).
For it `device.added` carries `answers`, `device.revoked` of a link carries `method` and `name` in the journal, and a
refused redeem journals `device.refused {"channel"}` (noted at most once in five minutes for a channel and device; the
journal and the audit have each). The audit has `channel.code`, `channel.link`, `channel.unlink`,
`channel.refused` and `agent.answer`, without codes, subjects or prompts.

**What this holds against.** Plugins run in core's process and could call its inner functions or change its code, so this
protects against agents, other processes and mistakes, not against a malicious plugin the owner installed. The check of
the callers does not see who started a thread or left a call to an executor. A process of the same user that pairs a
browser, writes core's files, runs core's code changed, or can ssh into this machine as that user is not held by it
either; the last holds for an agent of another machine too, so list a channel only on machines that need it. A program
that can ssh into this machine as you passes the check, also an agent on another machine that has your key. Signing a
device or chat out does not stop a request to another machine that is already on its way.

---

## 11. Web: routes, policies, requests, pipeline, backend [available]

### 11.1 Route and Policy

Declared in `kernel/contrib.py` (section 17) because the `core.routes` point exists in every process.

```python
@dataclass(frozen=True)
class Policy:
    role: str = "owner"               # "public" (no session) | "viewer" (any device) | "owner"
    human: bool = False               # the request must carry "via": "click"|"key" (JSON body) or X-Orberad-Via
    rate: str | None = None           # rate category besides the general "post" for non-GET (see own_rate)
    audit: str | None = None          # audit action; None = not audited
    csrf: bool = True                 # ignored for GET/HEAD
    body: str = "json"                # "json" | "bytes" | "stream" | "none"
    max_body: int = 1_048_576
    stream: bool = False              # long-lived response (SSE): no handler thread, no body limit on the response
    setup_ok: bool = False            # reachable in setup mode (10.8)
    step_up: bool = False             # needs a proof younger than web.session.step_up_s (10.7)
    own_rate: bool = False            # count against `rate` only, not the general "post"; needs a `rate` other than "post"
    audit_text: bool = True           # False: the audit line keeps field names, ids, numbers and lengths, never a text
    audit_target: str | None = None   # the path parameter that names the audit line's target, else {ref} or {id}


@dataclass(frozen=True)
class Route:
    method: str                       # "GET" "POST" "PUT" "DELETE"
    path: str                         # "/api/agents/{ref}/kill"; {name} = one segment; {ref} = an agent ref (one "/" allowed)
    handler: Callable[..., Any]       # handler(req: Request) -> Response | dict | list | None
    policy: Policy
    doc: str = ""
```

A route without a policy cannot be built. Plugin routes must live under `/api/x/<owner>/` or `/x/<owner>/` (the point
validator refuses others). Literal segments win over `{name}` segments; `{ref}` is matched last and never swallows a
known action suffix (`/api/agents/box1/claude-x/send` is the `send` route). `{path...}` matches the rest of the path,
one or more segments, after normalisation. Precedence, segment by segment: literal, `{name}`, `{ref}`, `{path...}`.

### 11.2 Request and Response

```python
# file: src/orberad/web/http.py
"""The request and response types every handler and pipeline stage sees."""
ERROR_STATUS: Mapping[str, int] = MappingProxyType(
    {
        "bad_request": 400,
        "auth": 401,
        "csrf": 403,
        "viewer": 403,
        "human_only": 403,
        "denied": 403,
        "not_found": 404,
        "method_not_allowed": 405,
        "timeout": 408,
        "length_required": 411,
        "too_large": 413,
        "bad_host": 421,
        "rate": 429,
        "streams": 429,
        "headers_too_large": 431,
        "internal": 500,
        "planned": 501,
        "step_up": 403,
        "untrusted": 403,
        "funnel": 403,
        "setup": 503,
    }
)


class HttpError(OrberadError):
    """Raise from a handler or a stage to answer an error."""

    def __init__(self, status: int, code: str, message: str, **extra: Any) -> None: ...


@dataclass(frozen=True)
class Request:
    method: str
    path: str
    params: Mapping[str, str]  # path parameters
    query: Mapping[str, tuple[str, ...]]
    headers: Mapping[str, str]  # lower-case names
    body: bytes  # policy.body == "bytes"/"json"
    json: Any  # parsed object when policy.body == "json", else None
    actor: Actor
    device: Device | None
    listener: str
    client: str
    origin: str  # public origin of this request
    app: AppContext  # backend, bus, points, services, config, clock, sessions, audit
    body_stream: Iterator[bytes] | None = None  # set when policy.body == "stream"
    trust: str = "none"  # trust of the listener that received the request
    client_port: int = 0  # the client's port on a direct Tailscale listener, else 0

    def arg(self, name: str, default: str | None = None) -> str | None:
        """The first value of a query parameter."""

    def chunks(self) -> Iterator[bytes]:
        """policy.body == "stream": the body, bounded by max_body. It can be read once."""


@dataclass
class Response:
    """Header names are lower-case. At most one of body, chunks and aiter carries the content."""

    status: int = 200
    body: bytes = b""
    content_type: str = "application/json"
    headers: dict[str, str] = field(default_factory=dict)
    chunks: Iterator[bytes] | None = None  # written from a thread
    aiter: AsyncIterator[bytes] | None = None  # written on the event loop
    cookies: list[str] = field(default_factory=list)  # Set-Cookie values (auth.sessions builders); one header line each
    # shown in the browser, not saved: only for application/pdf, image/* but SVG, text/plain,
    # under core's fixed policy for documents (11.3, stage 11)
    inline: bool = False

    @classmethod
    def json(cls, obj: Any, status: int = 200) -> Response:
        """`obj` through model.codec.to_dict."""

    @classmethod
    def error(cls, status: int, message: str, code: str, /, **extra: Any) -> Response: ...

    @classmethod
    def stream(
        cls,
        chunks: Iterator[bytes],
        *,
        content_type: str,
        size: int | None = None,
        filename: str | None = None,
    ) -> Response:
        """A download when `filename` is given."""

    @classmethod
    def sse(cls, aiter: AsyncIterator[bytes]) -> Response: ...
```

Handlers see only these types (never Starlette's) and run in a bounded thread pool (default 16 threads). A handler
returning a dict, list or dataclass gives JSON 200; `None` gives 204. The handler of a route with `policy.stream` is
`async def handler(req) -> Response`, runs on the event loop and answers with `Response.sse` (content type
`text/event-stream`, `cache-control: no-store`, `x-accel-buffering: no`). A page response sets the header
`x-orberad-nonce`; the headers stage puts that value into the CSP and removes the header.

What a handler reaches through `req.app`:

```python
# file: src/orberad/web/context.py
"""What a request handler can reach: the services of one server process."""
@dataclass
class AppContext:
    backend: Backend
    bus: Bus
    points: Points
    services: Services
    config: Config
    paths: Paths
    clock: Clock
    sessions: SessionStore
    pairing: Pairing
    login: LoginService
    identities: Identities
    limiter: RateLimiter
    audit: Audit
    journal: Journal
    hub: Any  # the SSE hub, None outside a server
    assets: Any  # the AssetIndex
    epoch: str
    version: str
    build: str
    instance: str
    public_url: str | None
    report: tuple[BootEntry, ...]
    log: logging.Logger
    auth: Any = None  # auth.runtime.AuthRuntime: the exposure plan, step-up, setup state of this server
    # [agents] answer_from of the config files, never of settings.json
    answer_from: tuple[str, ...] = ()
```

```python
# auth.runtime
@dataclass
class AuthRuntime:
    plan: Plan
    stepup: StepUp
    setup: SetupState | None = None
    tailscale: Any = None             # auth.tailscale.Tailscale (the CLI client) when trust tailscale is configured
    bad_hosts: deque[tuple[str, float]] = field(default_factory=lambda: deque(maxlen=20))
    def note_bad_host(self, host: str, now: float) -> None
```

A pipeline that finds `AppContext.auth` None refuses every `step_up` route (`403 step_up`, no methods) and treats the
plan as `local`.

**Markdown for plugins.** `orberad.web.render.markdown.render_markdown(text: str) -> str` turns markdown into
the HTML core shows for messages: every character is escaped first, the only tags are fixed ones, a link keeps an
`http(s)` `href` only, and long lines and deep nesting are not parsed. Its result may be put into a page as it is; the
other functions of the module are core's own.

### 11.3 Pipeline

Fixed order, one module each under `web/pipeline/`:

1. **listener tag** - which listener received the request (trust level).
2. **host allow-list** - on a loopback listener or a unix socket the loopback names (`localhost`, `127.0.0.1`,
   `[::1]`) with any port, so an SSH forward from another local port works; the host and port of `web.public_url`; the
   listener's own address and port. Anything else is 421 (stops DNS rebinding). This fixes the request's own origin,
   `http://<Host>` or that of `web.public_url`, which stage 6 compares with `Origin` exactly: a page on another port of
   localhost is refused there.
3. **client address** - 10.10. Duplicated identity headers are refused here on every listener.
4. **limits** - body size (`policy.max_body`; `Content-Length` required for bodies; chunked bodies refused with 411),
   at most 100 headers and 16 KiB of headers in total, at most 8 open streams per device and 64 in total. The request
   head must arrive within `web.header_timeout_s` (10), each part of the body within `web.body_timeout_s` (30).
5. **setup and session** - in setup mode a route without `setup_ok` answers 503 `setup`, and on `setup_ok` routes
   only the setup cookie is read (device cookies are ignored); outside setup mode the device cookie lookup as before.
   `Scope.peer_port` carries the port of a TCP client to stage 3.
6. **CSRF / Origin** - `auth.csrf.check` for every non-GET request (also for public login POSTs and for the setup
   device, without the token: the login page cannot derive one from an HttpOnly cookie).
7. **role** - viewer devices reach only `role="viewer"`/`"public"` routes, whatever the method; a route with role
   `owner` answers them 403 `viewer`, a `GET` too, so whatever a viewer needs is declared `viewer`. `policy.human` needs
   the explicit marker, and builds `Actor(surface="web", human=True, device=..., via=...)`; otherwise the actor is
   `Actor(surface="web", human=False, device=..., role=...)`.
8. **rate limit** - `post` for every non-GET plus `policy.rate`, or `policy.rate` alone with `policy.own_rate`; key = device id, or client address without a session;
   failed logins also count against `authfail`. 429 with `Retry-After`. On a login path the route's rate and the block
   after failures are counted per client and method (unknown provider names share one); `post` stays per client or device.
8a. **step-up** - `policy.step_up` and no fresh proof for the device: 403 `step_up` (10.7).
9. **handler** in the thread pool (streams: async, no thread).
10. **audit** - `policy.audit` set: one line per request with result and error code, never bodies beyond 200 redacted
    characters of text fields. With `policy.audit_text = False` a text field is kept only when it is an id
    (`[A-Za-z0-9_.:/@-]{1,64}`), else as `<n characters>`; lists and objects become `<n items>`/`<n fields>`, numbers,
    booleans and null stay.
11. **security headers** on every response: `Content-Security-Policy: default-src 'none'; script-src 'self'
    'nonce-<n>'; style-src 'self' 'nonce-<n>'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; font-src 'self';
    manifest-src 'self'; worker-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`,
    `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cross-Origin-Opener-Policy: same-origin`,
    `Cache-Control: no-store` on `/api/*`. Also `X-Frame-Options: DENY` and
    `Permissions-Policy: <feature>=(), ...` for every feature of `BROWSER_FEATURES` (17.1), then `payment=(),
    publickey-credentials-get=(self), publickey-credentials-create=(self)`; on a page, the features the bundles of its
    surface ask for are `<feature>=(self)` instead (section 13, browser features).
    A successful answer with `Response.inline` and a content type of `application/pdf`, `text/plain` or `image/*` other
    than `image/svg+xml` gets `Content-Disposition: inline` (an `attachment` one keeps its file name) and, instead of the
    page policy, the fixed `Content-Security-Policy: default-src 'none'; object-src 'self'; img-src 'self' data: blob:;
    style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`, so that a browser's own
    viewer can show it and nothing in it runs. Any other type, or `inline` on an error, changes nothing. A plugin
    cannot set any other policy.
    The program sends no `Strict-Transport-Security`: it would hold for every port of the host name for its whole
    max-age and break other plain-HTTP services of that machine name; `Secure`/`__Host-` cookies already keep the
    session off plain HTTP. A reverse proxy may add HSTS by the owner's choice (docs/deploy/reverse-proxy.md).

Beyond the server's connection limit the answer is 503 `{"error", "code": "busy"}` with the security headers,
before the pipeline.

A request with a non-matching `Host` (421) is remembered in `AuthRuntime.note_bad_host` for `orberad doctor --exposure`.

Errors become JSON `{"error": <text>, "code": <token>, ...extra}` with the statuses of 4.3; `GET` never changes state, with one exception: an owner's `GET .../screen?fit=1` resizes the
terminal window of the agent (never its record).
The pipeline's own answers (`web.http.ERROR_STATUS`): 400 `bad_request`, 401 `auth`, 403 `csrf`, `viewer`,
`human_only`, `denied`, `step_up`, `untrusted` or `funnel`, 404 `not_found`, 405 `method_not_allowed`, 408 `timeout`, 411 `length_required`, 413
`too_large`, 421 `bad_host`, 429 `rate` or `streams`, 431 `headers_too_large`, 500 `internal` (with an `id` that also
marks the log line), 501 `planned`, 503 `setup`, 504 `timeout`.

### 11.4 Backend

The web routes use only the backend service, never `agents`, `hosts` or `groups` directly. The real backend and the
fixture backend (section 16) both provide service `core.backend`, version `1.0`; exactly one is provided per process.

```python
# file: src/orberad/web/backend.py
"""The only door from the web routes to agents, hosts and groups."""
@dataclass(frozen=True)
class AgentView:
    card: Card
    record: dict[str, Any]                    # codec.to_dict(Agent), redacted free text
    brief: Brief | None = None

@dataclass(frozen=True)
class ToolText:
    text: str
    bytes: int
    truncated: bool

class Backend(Protocol):
    epoch: str
    def fleet(self, *, all: bool = False) -> Fleet: ...
    def agent(self, ref: str) -> AgentView: ...
    def transcript(self, ref: str, *, since: str | None = None, before: str | None = None, limit: int = 40,
                   around: str | None = None) -> TurnPage: ...
    def tool_output(self, ref: str, tool_ref: str) -> ToolText: ...
    def screen(
        self, ref: str, *, lines: int = 200, ansi: bool = True, fit: tuple[int, int] | None = None
    ) -> PaneText: ...
    def start(self, spec: StartSpec) -> Card: ...
    def act(self, ref: str, action: str, args: Mapping[str, Any], actor: Actor) -> dict[str, Any]: ...
    def start_options(self, *, host: str | None = None, kind: str | None = None) -> StartOptions: ...
    def complete_dir(self, *, host: str | None, path: str) -> DirListing: ...
    def models(self, *, kind: str, host: str | None = None) -> tuple[ModelInfo, ...]: ...
    def hosts(self) -> tuple[HostRow, ...]: ...
    def groups(self) -> Registry: ...
    def group_op(self, op: str, args: Mapping[str, Any], actor: Actor, expect_rev: int | None) -> Registry: ...
    def upload(self, ref: str, name: str, chunks: Iterator[bytes], length: int, batch: str | None,
               actor: Actor) -> Upload: ...
    def outbox(self, ref: str) -> tuple[OutboxFile, ...]: ...
    def outbox_open(self, ref: str, name: str) -> tuple[Iterator[bytes], int]: ...
    def timeline(self, scope: str | None, start: str, end: str, kinds: Sequence[str] | None, limit: int, *,
                 cursor: str = "") -> Page: ...
    def timeline_lanes(self, scope: str | None, start: str, end: str, res: int | None) -> dict[str, Any]: ...
    def workspaces(self) -> tuple[Workspace, ...]: ...
    def workspace_save(self, id: str, name: str, root: Mapping[str, Any], expect_rev: int | None,
                       actor: Actor) -> Workspace: ...
    def workspace_delete(self, id: str, expect_rev: int | None, actor: Actor) -> None: ...
    def workspace_order(self, ids: Sequence[str], actor: Actor) -> tuple[Workspace, ...]: ...
    def settings(self) -> dict[str, Any]: ...  # {"rev", "values": {owner: {...}}}
    def settings_save(self, owner: str, values: Mapping[str, Any], expect_rev: int | None,
                      actor: Actor) -> dict[str, Any]: ...
    def subscribe(self, fn: Callable[[Event], None]) -> Callable[[], None]: ...
    def now(self) -> float: ...
    def features(self) -> dict[str, bool]: ...
    def handoff_preview(self, ref: str, spec: HandoffSpec, actor: Actor) -> HandoffPreview: ...
    def handoff(self, ref: str, spec: HandoffSpec, actor: Actor) -> dict[str, Any]: ...
    def duplicate(self, ref: str, spec: DuplicateSpec, actor: Actor) -> Card: ...
    def delete(self, ref: str, expect_since: str | None, actor: Actor) -> str: ...
    def delete_dead(
        self, refs: Sequence[str], actor: Actor, *, dry_run: bool = False
    ) -> tuple[DeleteResult, ...]: ...
    def revive(self, ref: str, expect_since: str | None, actor: Actor) -> Card: ...
    def search(self, query: str, *, scope: str | None = None, limit: int = 50) -> SearchResult: ...
    def sessions(
        self,
        *,
        host: str | None = None,
        kind: str | None = None,
        cwd: str | None = None,
        query: str | None = None,
        limit: int = 50,
    ) -> SessionList: ...
```

`act` actions and arguments (result always contains `"card"`, the card after the action):

| Action | Args | Extra result |
|---|---|---|
| `send` | `text`, `expect_since?`, `attachments?: [{rel, mime, bytes}]` | `sent: true` |
| `answer` | `expect_since`, and `choice` with `label` (permission) or `parts` (question) | `answered: true` |
| `kill` | `expect_since`, `confirm_sid?` | `killed: true` |
| `mark` | `state: "done"\|"idle"\|"working"\|null` | |
| `seen` | `expect_since?` | `seen: bool`, `why?` |
| `pin` | `pinned: bool` | |
| `label` | `label: str\|null` | |
| `name` | `name: str\|null` | |
| `continue` | none (limited agents) | |
| `dismiss` | `expect_since?`; refused `busy` for a working, waiting, blocked or background agent | |
| `undismiss` | none | |
| `model` | `model`; `unsupported` for a harness without the cap `models`, `denied_model` for one not allowed | |

`handoff_preview(ref, spec, actor)` (`spec.transcript` false gives an empty `TranscriptSize`), `handoff(ref, spec, actor)` (`{"card", "from"}`), `duplicate`, `delete`,
`delete_dead`, `revive`, `search`, `sessions` and `features()` are methods of their own. `delete` and `delete_dead`
take dead records that are no subagent (the rails refuse others with `alive`, `subagent`); deleting removes the record, its subagents and their
group and project membership, emits `agent.removed`, and keeps the conversation, which `sessions` still lists.
`delete_dead` answers one `DeleteResult` per ref and never fails as a whole; `dry_run` deletes nothing. `revive`
resumes a dead agent's session in the same record (`unsupported` without a session or the cap `resume`). A handoff's
new agent joins the source's group and project and both cards carry the link. `search` takes words of 3 characters
or more (none is `bad_request`; the first 4 count); a hit holds any of them and names them, so a front end can ask for
all. It searches the redacted text, so hidden text is neither shown nor confirmed; a snippet is plain text, not HTML;
`scope` is a ref, `group:<id>` or `host:<name>`. `screen(fit=(cols, rows))` resizes the agent's window before the
capture unless it cannot (`fit: false`, `fit_why`).

`timeline` pages newest first from a `cursor` of the answer before, and names in `Page.stale` the machines whose part
is incomplete; `timeline_lanes` answers the lanes object of 9.5. `workspace_delete` and `workspace_order` are those of
9.6. The fixture's `timeline` pages the same way.

The real backend is `web.fleetbackend.FleetBackend`, a subclass of the local `AgentsBackend`. Every method takes refs
of any machine: local agents keep `AgentsBackend`'s behaviour, remote agents go through `hosts.route`, and groups go
through `groups.*`. Lifecycle methods go through `groups.lineage` (or `groups.start` for `start`) in both cases, so
their results join groups and projects as section 8 says. It implements `groups`, `group_op`, `start` with `group` and
`join_project`, and every method above. Its `act continue` continues the one agent named, when it is limited and its limit has ended. `sessions()` without a host lists this machine's sessions.

**Revisions.** `Fleet.rev` moves when a card, a host row (ages left out), a group row, a project, the layout or
`groups_stale` changes; never because time passes. `features()` adds `groups`, `hosts` and `mcp` to the local backend's
names (which include `settings`, `timeline`, `workspaces` and `notify`).

**Remote limits.** An upload to another machine is at most `REMOTE_UPLOAD_MAX` (2.5 MB) and must match its declared
length (`Refused("bad_request", ...)` otherwise); an outbox file from another machine is at most `REMOTE_OUTBOX_MAX`
(5 MB). Handoff and duplicate to another machine are `unsupported` from `agents` (the package files would have to
travel too). The limits of search, delete_dead and the other node ops are those of 9.2.

**Dead masters and events.** A project whose master is dead, or missing from a machine that answered, shows
`master: null` in the fleet at once; gc writes that to the registry later. The web server journals `host.up` and
`host.down` (never on the first fleet of a process) when a remote machine's `up` changes, with data
`{"host", "status", "error"}` and no scope. A remote agent's change is published on the bus only, never in the local
journal, as `agent.changed` with the agent's ref as scope and data `{"key", "host", "remote": true}` (plus
`"removed": true` for a record that disappeared). A successful `group_op` also publishes `group.changed` on the bus
with data `{"op", "rev", "projects_rev", "layout_rev"}` and no scope.

**Watched remote conversations and their cost.** With `before` or `around` set, or `since` unset, a remote
transcript is asked every time. With only `since` set (the stream's poll), it is asked when the record's revision
changed, or every 3 s while the agent works; an unchanged idle agent is not asked (`REMOTE_TURNS_S = 3`). A poll of a
machine that is down answers an empty page and asks again after 3 s. While a browser stream is open the cost is: per
machine one `dump` ssh call every 5 s (a short `same` answer when nothing changed); per watched remote agent (at most
10 per stream) one transcript call every 3 s while it works, else only after its record changed (and every 3 s while
the machine is down); one `peek` call per refresh of an open Screen tab; nothing at all when no stream is open. Each
call is one ssh session; `ControlMaster auto` with `ControlPersist` in `~/.ssh/config` makes it a few milliseconds
instead of a handshake.

**Answering and conversations** [available]. The real backend implements `act answer` (`expect_since`, and `choice` with
`label`, or `parts`), `transcript` with `around` and `tool_output`; a harness without the cap refuses with
`unsupported`. In a page, the options of a live `permission_pending` turn are those on the agent's screen, and a live
`waiting_input` turn carries the options of the question's first part.

**Settings** [available]. `settings()` answers `{"rev", "values": {owner: {name: value}}}`: for every owner with a
schema of scope `server`, the value of each declared property that the config or `settings.json` sets (the latter
wins; an owner without any is left out). `rev` counts the writes of the whole file. A property with `"x-secret": true`
(also inside an object or a list) is never returned: it is `true` when one is set and absent otherwise.

`settings_save(owner, values, expect_rev, actor)` saves all of `values` or nothing and answers like `settings()`.
`settings.json` is `{"v", "rev", "items": {owner: tables}}` (mode 0600), a property `a.b` stored as `{"a": {"b": ...}}`;
an object that comes back without its secrets keeps the saved ones. Refusals:

| When | Answer |
|---|---|
| the actor is an agent | `inside_agent` |
| the actor is a viewer | `viewer` |
| no schema of `owner` | 404 `not_found` |
| `owner` has device schemas only; an unknown name; a wrong type, `enum`, `minimum`, `maximum` or `maxLength`; `null`; a number that is not finite | `bad_request`; the message names the property, never the value |
| the property is file-only (below), or the value changes one inside it (`<name>.<inner>`) | `bad_request`, "<name> can only be changed in the config file" |
| `expect_rev` is not the file's `rev` | 409 `conflict` |

**File-only.** What decides how the server is reached or who may sign in is changed in the config files alone, since the
route asks for no step-up: every property of owner `core` (today the session lifetimes and the step-up window), every
property of owner `web` but `web.threads`, `web.body_timeout_s`, `web.header_timeout_s` and `web.sse_keepalive_s`, and
every setting of a plugin that contributes a login provider. A plugin keeps a property of its own to the config
files by marking it `"x-file-only": true` in its schema: the route refuses it with
`bad_request` and the page shows it read-only, as below. The mark counts at the top level of `properties` and, since
1.14, inside: in the `properties` and `additionalProperties` of an object and the `items` of an array, nowhere else. An
object may come back with such an inner value unchanged, or without it: the save leaves it to the config file. An array
whose items hold one is changed in the config file only, as a save replaces it whole. Such a value is set as `[plugins.<id>]` in the config file;
one saved from the page before the property got its mark stays in force until it is taken out of
`<state>/settings.json`. `web.listen`, `web.public_url`, `web.insecure_lan` and
`web.tailscale` are in no schema, so the page cannot name them at all. `GET /api/settings/schema` marks each file-only property
`"x-file-only": true` (`web.settingsfile.file_only(points)`; the registered schemas stay as they are), and the page
shows it read-only with that reason. A value nested deeper than 32 levels, or a value that is not a number under a
`minimum` or `maximum`, is `bad_request`.

**A viewer** (since 1.14) is not sent the value of a file-only property: they are paths, commands and addresses of the
config files. `GET /api/settings` leaves it out, inner properties marked `x-file-only` too (in objects, in the items of
arrays, under `additionalProperties`), and also whatever no server schema describes, inside an object with declared
`properties` too; `GET /api/settings/schema` gives a viewer no `default`, `enum`, `const`, `examples` or `pattern` for it,
nor its part of an outer object's (`web.settingsfile.viewer_values`, `viewer_schemas`). The page says for such a property that the owner's config file sets it. Both backends alike: the
routes do this. A plugin's own routes must do the same for what they answer. A machine's `error` text may hold an address
or what ssh printed: a viewer gets the short `x.status` in its place (`GET /api/hosts`, `GET /api/fleet`), and
"<host> does not answer" for a refusal `host_down`; so does every stream, whose frames all devices share.

Nothing is reloaded: saved values are read when a process starts (`x-restart` says so on the page). The audit line of
`POST /api/settings` holds the owner, `expect_rev` and the property names, never a value; `settings.changed` holds the
owner and the new `rev`. The fixture backend keeps its settings in memory and lets every declared property change,
but for those a schema itself marks `x-file-only`, which it refuses as the real one does. It answers a set `x-secret`
property as `true` and keeps a saved secret that a save leaves out, with the real backend's functions
(`web.settingsfile.masked`, `web.settingsfile.kept_secrets`).

Both backends put the fields of `core.card_fields` (17.1) on their cards through `web.cardfields.CardFields`: `fn(rec)`
runs once per record revision, and its result is kept under `card.x.<id>`. A field that raises, gives anything but a
JSON object or takes longer than `budget_ms` is left out of that card and logged, and tried again when the record
changes; the card itself is always shown. A field that reads more than the record (time, the plugin's own state) names
an event of its owner in `refresh` (`<owner>.*`, else `PointError`). When the plugin publishes that event on the bus,
the real backend computes the field again for the agents in `data["refs"]` (`"host/key"` strings; all agents when
`refs` is missing, not a list of strings, or longer than 500) and sends the cards whose values changed as any changed
card (SSE frames, fleet `rev`). Refreshes of one field are coalesced to at most one a second
(`web.cardfields.Refresher`). Since 1.15 the fixture backend does the same.

Both backends put the fields of `core.host_fields` (17.1) on their host rows through `web.hostfields.HostFields`:
`fn(conf, row)` gets the host's `HostConf` (the fixture backend makes one from the name) and the row as core built it,
runs once per content of the row (its `age_s` left out), and its result is kept under `HostRow.x.<id>`, beside core's
`status` and `bad`. Budget and errors as for card fields; the row itself is always shown.

---

## 12. Server-sent events [available]

`GET /api/events?watch=<ref>[,<ref>...]&all=1&have=<epoch>.<rev>&tab=<id>&lastEventId=<id>` (policy role viewer,
stream). Headers `Content-Type: text/event-stream`, `Cache-Control: no-store`, `X-Accel-Buffering: no`.

Frame format (UTF-8):

```
retry: 3000

id: 5f3a9c.41
event: fleet
data: {"snapshot":false,"upsert":[...],"remove":[],"rev":42,"hidden_count":0}

: keepalive
```

- Ids are `<epoch>.<n>`: `epoch` is 6 hex chosen at server start, `n` counts from 1. The server keeps a ring of the last
  500 frames.
- Open without a resumable id: `hello`, then a `fleet` snapshot, then a `turns` frame (newest 20 turns) for each watched
  agent, then live frames. `have` equal to the current `<epoch>.<rev>` makes the snapshot `{"snapshot": true, "same":
  true, "upsert": [], ...}` (the client keeps its cards).
- Resume (`Last-Event-ID` header or `lastEventId` query): same epoch and `n` still in the ring → the frames after `n`;
  otherwise a `reset` frame and the full opening sequence.
- `: keepalive` comment every 15 s; on each keepalive the device's session is re-checked; a revoked or expired session
  ends the stream.
- `data` is one line of JSON. At most 10 watched agents per stream; at most 8 streams per device.

| Event | Data | When |
|---|---|---|
| `hello` | `{"epoch", "interface": "1.19", "version", "license", "build", "device": {"id", "role"}, "server_time"}` | first frame of an opening sequence |
| `fleet` | `{"snapshot": bool, "same"?: true, "upsert": [Card], "remove": [ref], "rev", "hidden_count", "groups"?: [GroupRow], "groups_changed"?: [GroupRow], "hosts"?: [HostRow], "hosts_changed"?: [HostRow], "projects"?: [Project], "projects_rev"?, "layout"?: {...}, "layout_rev"?, "x"?: {...}}` | snapshot; then deltas from `agent.*`, `group.changed`, `host.*` events and a 5 s reconcile poll. Without `all=1`, non-main cards are left out and a card that stops being main is sent in `remove`. A delta whose groups (hosts) keep their ids (names) and order sends only the changed rows as `groups_changed` (`hosts_changed`), to replace by id (name); otherwise the whole list |
| `turns` | `{"agent": ref, "turns": [Turn], "cursor", "reset"?: true, "first"?, "truncated_before"?}`; the last two as in `TurnPage`, in opening and reset frames | watched agents: on open; then new or changed turns (polled every second and at once after `agent.changed`) |
| `brief` | `{"agent": ref, "brief": Brief}` | planned |
| `notice` | `{"level": "info"\|"warn"\|"error", "text"}` | server-side problems worth showing (a refresh failing, recovering) |
| `reset` | `{"reason": "ring"\|"epoch"}` | before a full opening sequence on resume failure |
| `device` | `{"id", "revoked": true}` | a device was revoked; for the stream's own device this is the last frame |
| `settings` | `{"owner", "rev"}` | settings changed |
| `workspace` | `{"id", "rev", "device"?, "deleted"?: true}` | a workspace was saved, deleted or reordered (`id` `""`) |
| `notify` | `{"id", "kind", "title", "text", "ref"?, "url", "ts", "tag", "count", "since"?, "place"?, "detail"?}`; `detail` only for a device with `show_text` on | a notification, sent only to the streams of its devices |
| `x.<plugin>.<name>` | plugin-defined | events registered through `core.sse_events`; one with `role="owner"` reaches only streams of owner devices, live and on a resume (the ring keeps the role) |

`POST /api/watch {"agents": [ref], "tab"?: id}` replaces the watched set of the device's streams (only the stream opened
with the same `tab` when given) and answers 204; newly watched agents get their opening `turns` frame. The front end
sends one request for changes of the same moment, and repeats one that failed or was refused for its rate after
`Retry-After` (else after 2, 5, 10, then 30 seconds) with the set wanted then, while the stream is open; a stream that
opens later repeats it.

The server's hub (`AppContext.hub`) has `watched() -> bool` (a stream is open), `drop_all() -> int` (ends every stream,
returns how many), `shutdown() -> None` and `publish_threadsafe(event_name, data, scope=None)`; `publish(...,
devices: frozenset[str] | None = None)` limits a frame, also when it is replayed, to the streams of those devices; the hub and stream
workers meet through service `core.live` version `1.0`, provided by `core.api`. Only the last frame of an opening
batch carries an `id`, so a resume never starts in the middle of it. The hub remembers each `(device, tab)` watch set,
so an automatic reconnect with the old URL keeps what `POST /api/watch` set. When the server stops every stream ends
without a frame; the client reconnects with backoff.

`host.up` and `host.down` are journaled by `FleetBackend.fleet` when a remote machine's `up` changes (never on the
first fleet of a process), with data `{"host", "status", "error"}` and no scope. `group.changed` is journaled by the
hub store; `FleetBackend.group_op` also publishes it on the bus, with data `{"op", "rev", "projects_rev", "layout_rev"}`
and no scope. A remote agent's change is published on the bus only, never in the journal, as `agent.changed` with the
agent's ref as scope and data `{"key", "host", "remote": true}` (plus `"removed": true` when the record disappeared).
The `fleet` frame carries `groups`, `projects` and `layout` as before.

---

## 13. HTTP API

All bodies are JSON objects unless noted; shapes are `codec.to_dict` of the named types. `{ref}` is `host/key` (the sid
or key also resolves). Errors: `{"error", "code", ...}` (4.3). Every non-GET needs the CSRF header and a same-origin
`Origin`. "Policy" is `role[, human][, rate][, audit]`; "own rate" is a `rate` with `own_rate` (10.5).

| Method and path | Policy | Request | Response | Status |
|---|---|---|---|---|
| `GET /login` | public | | login page (HTML) | available |
| `POST /login/pair` | public, rate pair | `{"code", "name"?, "confirm_machine"?: bool, "confirm_method"?: id}` | `{"ok": true}` + `Set-Cookie`; 403 `{"error": "not allowed"}` on any failure | available |
| `GET /login/state` | public, setup_ok | | `{"methods": [...], "setup": null \| {"paired": bool, "until": ISO, "total_s": float, "allowed": ["passkey","password"], "totp_required": bool, "rp_id"}, "insecure": bool, "localhost": url \| null, "rp_id": str}`; no exposure class and no version (the footer's version comes from the page's boot data, as today) | available |
| `POST /login/setup` | public, setup_ok, rate pair, max_body 4096 | `{"code", "name"?}` | `{"ok": true}` + setup cookie; 403 `denied` on any failure | available |
| `GET /login/{provider}/callback` | public | query from the IdP | the login page | available |
| `POST /login/{provider}/begin` | public, rate authfail, max_body 65536 | provider-defined | provider-defined (`attempt` + options for passkey, `{"redirect"}` for redirect providers) | available |
| `POST /login/{provider}/verify` | public, rate authfail, max_body 65536 | provider-defined | `{"ok": true}` + session cookie (and the cleared signed-out marker); 403 `denied`, or `new_machine` (10.4; `confirm_machine` in the body as for pairing); 429 with `Retry-After` | available |
| `GET /api/session` | viewer | | `{"device": Device, "role", "csrf", "instance", "version", "build", "interface": "1.19", "host", "public_url", "epoch", "read_only": bool, "features": {name: bool}, "license": "AGPL-3.0-or-later", "source": url or null, "about": {"licence": "/about/licence", "source": "/about/source.tar.gz"}, "insecure": bool, "exposure": str}` | available |
| `GET /about/licence` | public | | the licence, `text/plain` | available |
| `GET /about/source.tar.gz` | viewer | | the running program's source, `application/gzip`, attachment | available |
| `POST /api/session/logout` | viewer | `{}` | `{"ok": true}` + cleared cookie; revokes with reason `logout`, never blocks a device hint, and sets the signed-out marker cookie | available |
| `GET /api/fleet[?all=1]` | viewer | | `Fleet` | available |
| `GET /api/events` | viewer, stream | section 12 | SSE | available |
| `POST /api/watch` | viewer, own rate watch | `{"agents": [ref], "tab"?}` | 204 | available |
| `GET /api/agents/{ref}` | viewer | | `AgentView` | available |
| `GET /api/agents/{ref}/transcript?since=&before=&limit=&around=` | viewer | | `TurnPage` with `html` per turn | available |
| `GET /api/agents/{ref}/tool?ref=` | viewer | | `ToolText` | available |
| `GET /api/agents/{ref}/screen?lines=&ansi=1[&fit=1&cols=&rows=]` | viewer | | `{"text", "html", "cols", "rows", "alt", "ts"}`, with `fit=1` also `"fit": bool, "why"`; a viewer's request never resizes (`fit: false`) | available |
| `POST /api/agents/{ref}/send` | owner, rate post, audit agent.send | `{"text", "expect_since"?, "attachments"?}` | `{"sent": true, "card", "refs"?: {"added": [token], "failed": [token]}}` (`refs` when the text names a prefix of `core.refs`, 17.1); 409 `stale` with `state`, `state_since` | available |
| `POST /api/agents/{ref}/answer` | owner, human, rate answer, audit agent.answer | `{"expect_since", "confirm": true, "via", "choice"? , "parts"?}` | `{"answered": true, "card"}` | available |
| `POST /api/agents/{ref}/kill` | owner, human, rate kill, audit agent.kill | `{"confirm": true, "via": "click", "expect_since", "confirm_sid"?}`; `confirm_sid` required unless the card's word is done, idle or dead; one that names another agent is always refused, 400 `confirm_required` | `{"killed": true, "card"}` | available |
| `POST /api/agents/{ref}/mark` | owner, rate control | `{"state": "done"\|"idle"\|"working"\|null}` | `{"card"}` | available |
| `POST /api/agents/{ref}/seen` | owner, own rate seen | `{"expect_since"?}` | `{"seen": bool, "why"?, "card"}` | available |
| `POST /api/agents/{ref}/pin`, `/label`, `/name` | owner, rate control | `{"pinned"}` / `{"label"}` / `{"name"}` | `{"card"}` | available |
| `POST /api/agents/{ref}/upload?name=&dir=` | owner, rate upload, audit agent.upload, body bytes (<= 100 MB) | raw bytes, `Content-Type: application/octet-stream`, `Content-Length` | `Upload` | available |
| `GET /api/agents/{ref}/outbox` | viewer | | `{"files": [OutboxFile]}` | available |
| `GET /api/agents/{ref}/outbox/{name}` | viewer, rate outbox, audit agent.outbox | | bytes, `application/octet-stream`, `Content-Disposition: attachment` | available |
| `POST /api/new` | owner, human, rate start, audit agent.start | `{"via" (or the header `x-orberad-via`), "kind", "cwd", "host"?, "prompt"?, "model"?, "name"?, "tmux_session"?, "resume"?, "worktree"?, "join_project"?, "group"?, "tools"?}` (`group`: a group id, the new agent is assigned by hand; unknown is 404); a `prompt` over 100 000 bytes is 400 `bad_request` | `{"card"}` | available |
| `GET /api/new/choices?host=&kind=&group=` | owner | | `StartOptions` (with `sources`, 5.1) | available |
| `GET /api/new/complete?host=&path=` | owner | | `DirListing` | available |
| `GET /api/models?kind=&host=` | viewer | | `{"models": [ModelInfo]}` | available |
| `POST /api/continue` | owner, rate control | `{"kind"?}` | `{"continued": [ref]}` | available |
| `GET /api/hosts` | viewer | | `{"hosts": [HostRow]}`; a viewer's `error` is the short status (11.4) | available |
| `GET /api/groups` | viewer | | `Registry` | available |
| `POST /api/groups` | owner, own rate layout (every other operation than `layout`: also rates post and group), audit group.<op> | `{"op", "expect_rev"?, ...op args}` | `Registry`; 409 `conflict` with `current` | available |
| `GET /api/history?scope=&start=&end=&kinds=&limit=&cursor=` | viewer | | `Page` | available |
| `GET /api/history/lanes?scope=&start=&end=&res=` | viewer | | the lanes object (9.5); another `res` than its steps is 400 | available |
| `GET /api/history/turn?ref=&ts=` | viewer, rate grep | | `{"turn": id\|null, "exact": bool}`: the last turn at or before `ts`; the first turn when `ts` is earlier and the conversation is held from its beginning (null only when older turns are missing); `exact` within 2 s | available |
| `GET /api/workspaces` / `POST /api/workspaces/{id}` | viewer / owner, own rate layout | `{"name", "root", "expect_rev"?}`; the ids `order` and `delete` are refused | `{"workspaces": [Workspace], "stale"}` / `Workspace` | available |
| `POST /api/workspaces` | owner, own rate layout | `{"order": [id]}` | `{"workspaces": [Workspace]}` | available |
| `POST /api/workspaces/{id}/delete` | owner, own rate layout, audit workspace.delete | `{"expect_rev"}` | `{"deleted": true, "id"}` | available |
| `GET /api/notify` | viewer | | `{"available", "key", "subscribed", "service", "settings", "kinds", "channels", "vendor_note"}`; never the endpoint | available |
| `POST /api/notify/subscribe`, `/unsubscribe` | viewer, rate push | `{"subscription": {"endpoint", "keys": {"p256dh", "auth"}}}` / `{}` | `{"subscribed": bool}` | available |
| `POST /api/notify/settings`, `/mute` | viewer, rate push | `{"settings"}` / `{"minutes": 0-10080}` | `{"settings"}` / `{"muted_until"}` | available |
| `POST /api/notify/test` | viewer, rate pushtest | `{}` | `{"status", "ok", "dropped"}` | available |
| `POST /api/notify/presence` | viewer, own rate presence | `{"visible": bool}` | `{}` | available |
| `GET /sw.js` | public | | the service worker; `Cache-Control: no-cache`, `Service-Worker-Allowed: /` | available |
| `GET /manifest.webmanifest` | public | | the web app manifest (`application/manifest+json`): name, start URL and icons; the app page links it, with `theme-color` metas and the touch icon | available |
| `GET /api/channels` | owner | | `{"channels": [{"id", "title", "answers_allowed": bool, "links": [Device]}]}` (10.11) | available |
| `POST /api/channels/{id}/code` | owner, human, step_up, rate pairmake, audit channel.code | `{"name"?, "via"}` | `{"code", "expires_at", "expires_in_s", "answers": bool}`; a chat linked with it may answer; 404 for a channel nobody contributed; 409 `busy` with 3 codes of the channel outstanding or while it is locked | available |
| `GET /api/settings/schema` | viewer | | `{"schemas": [SettingsSchema]}` | available |
| `GET /api/settings` / `POST /api/settings` | viewer / owner, rate settings, audit settings | `{"owner", "values", "expect_rev"?}` | `{"rev", "values"}` | available |
| `POST /api/pair` | owner, human, step_up, rate pairmake, audit pair.create | `{"name"?, "viewer"?: bool, "via"}` | `{"code", "link", "expires_at", "expires_in_s", "role", "name", "qr": "data:image/svg+xml;base64,..."}`; 409 `busy` with 5 codes outstanding or while locked | available |
| `POST /api/agents/{ref}/dismiss`, `/undismiss` | owner | `{"expect_since"?}` / `{}` | `{"card"}`; 409 `busy` | available |
| `POST /api/agents/{ref}/model` | owner, rate control, audit agent.model | `{"model"}` | `{"card"}` | available |
| `GET /api/agents/{ref}/handoff?kind=&model=&host=&cwd=&transcript=1` | owner | | `HandoffPreview`; changes nothing | available |
| `POST /api/agents/{ref}/handoff` | owner, human, rate start, audit agent.handoff | `{"confirm": true, "via", "kind"?, "model"?, "host"?, "cwd"?, "note"?, "transcript"?: true, "close_source"?: false, "mark_old"?: "done"\|"idle", "expect_since"? (required with `close_source`)}` | `{"card", "from"}` | available |
| `POST /api/agents/{ref}/duplicate` | owner, human, rate start, audit agent.duplicate | `{"confirm": true, "via", "prompt"?, "model"?, "name"?, "host"?, "cwd"?, "expect_since"?}` | `{"card"}` | available |
| `POST /api/agents/{ref}/revive` | owner, human, rate start, audit agent.revive | `{"confirm": true, "via", "expect_since"}` | `{"card"}`; 409 `alive` | available |
| `POST /api/agents/{ref}/delete` | owner, human, audit agent.delete | `{"confirm": true, "via", "expect_since"}` | `{"deleted": true, "ref"}`; 409 `alive`, `subagent` | available |
| `POST /api/agents/delete-dead` | owner, human, audit agent.delete_dead | `{"refs": [ref] (1 to 200), "dry_run"?, "confirm": true (not for a dry run), "via"}` | `{"deleted": n, "dry_run", "results": [DeleteResult]}` | available |
| `GET /api/search?q=&scope=&limit=` | viewer, rate grep | | `SearchResult` | available |
| `GET /api/sessions?host=&kind=&cwd=&q=&limit=` | owner | | `SessionList` | available |
| `POST /api/devices/revoke` | owner, human, rate control, audit device.revoke | `{"ids" (1 to 100), "confirm": true, "via", "confirm_self"?, "from_notice"?}`; ids that are not active are passed over | `{"revoked": [Device], "self": bool}` | available |
| `GET /api/devices` | owner | | `{"devices": [Device + "current": bool, and for a linked chat "channel": {"id", "title", "answers": bool}], "revoked": [Device], "pairing": {"locked", "until", "outstanding"}, "new": [id], "now": ISO}` (`new`: devices created in the last 24 h, other than the caller; `now`: the time its times are measured from) | available |
| `POST /api/devices/{id}/revoke` | owner, rate control, audit device.revoke | `{"confirm_self"?: true, "from_notice"?: true}` | `{"revoked": Device, "also": [Device], "self": bool}` (`also`: the other sessions of its machine, 10.4); 400 `confirm_required` for the calling device without `confirm_self` | available |
| `GET /api/login` | owner | | `{"exposure": {"class", "public_url", "listeners": [{"address", "trust", "class", "tls"}], "insecure"}, "rp_id", "methods": [...], "identity_methods": [{"id", "label"}], "passkeys": [{"id", "label", "rp_id", "created", "last_used", "transports", "here": bool, "devices": int}], "password": {"set", "set_at", "totp", "recovery_left", "devices": int}, "identities": [{"provider", "subject", "label", "added", "devices": int}], "machines": [{"provider", "device_hint", "label", "at"}], "blocked": [{"provider", "device_hint", "label", "at"}], "step_up": {"until": ISO \| null}}` | available |
| `POST /api/login/step-up/begin` | owner, rate authfail | `{"method": "passkey"}` | passkey request options + `attempt` | available |
| `POST /api/login/step-up` | owner, rate authfail, audit login.step_up | `{"method": "passkey", "attempt", "credential"}` \| `{"method": "password", "password", "otp"?, "recovery"?}` \| `{"method": "code", "code"}` | `{"until": ISO}`; 403 `denied` | available |
| `POST /api/login/{provider}/enrol/begin` | owner, step_up, setup_ok, rate control | passkey `{"label"?}`; password `{"password", "totp": "keep"\|"new"\|"off"}` | passkey creation options + `attempt`; password `{}` or `{"secret", "otpauth", "qr"}` | available |
| `POST /api/login/{provider}/enrol` | owner, step_up, setup_ok, rate control, audit login.enrol | passkey `{"attempt", "credential", "label"?}`; password `{"otp"?}` | `{"subject", "label", "recovery"?: [str]}` | available |
| `POST /api/login/{provider}/remove` | owner, step_up, rate control, audit login.remove | `{"subject"}` | `{"removed": true, "signed_out": [Device]}`; 409 `last_method` | available |
| `POST /api/login/recovery` | owner, step_up, rate control, audit login.recovery | `{}` | `{"recovery": [str]}` | available |
| `POST /api/login/machines/forget` | owner, step_up, rate control | `{"provider", "device_hint"}` | `{"ok": true, "signed_out": [Device]}`; 404 | available |
| `POST /api/login/unblock` | owner, step_up, rate control, audit login.unblock | `{"provider", "device_hint"}` | `{"ok": true}` | available |
| `GET /api/plugins` | viewer |  | `{"plugins": [row], "safe", "safe_reason", "restart": bool, "jobs": [Job], "add_allowed": bool, "index_configured": bool, "indexes": [{"id", "name", "description", "url"}]}` (19.13) | available |
| `GET /api/plugins/{id}` | viewer |  | the row; for an owner also `manifest` | available |
| `GET /api/plugins/jobs/{job}` | owner |  | `Job`; 404 when unknown or ended over 10 minutes ago | available |
| `POST /api/plugins/{id}/enable` | owner, human, rate settings, audit plugins.enable | `{"force"?, "cascade"?}`; step-up for a linked or configured directory | `{"changed": [id], "restart"}` | available |
| `POST /api/plugins/{id}/disable` | owner, human, rate settings, audit plugins.disable | `{"cascade"?}` | `{"changed", "restart"}` | available |
| `POST /api/plugins/{id}/remove` | owner, human, rate settings, audit plugins.remove | `{"purge"?, "cascade"?}` | `{"removed", "kept", "purged", "restart", "config"?}` | available |
| `POST /api/plugins/fetch` | owner, human, step_up, rate settings, audit plugins.fetch | `{"url", "ref"?}` or `{"index_id", "ref"?}` | `Job`; result `{"notice": Notice}`; 400 `unsafe_source` | available |
| `POST /api/plugins/install` | owner, human, step_up, audit plugins.install | `{"notice_id"}` | `Job`; result `{"id", "restart"}`; 409 `notice_changed` | available |
| `POST /api/plugins/{id}/check-update` | owner, human, rate settings | `{"ref"?}` | `Job`; result `{"notice": Notice or null}` | available |
| `POST /api/plugins/{id}/update` | owner, human, step_up, audit plugins.update | `{"notice_id"}` | `Job`; result `{"id", "restart"}` | available |
| `POST /api/plugins/{id}/rollback` | owner, human, step_up, audit plugins.rollback | `{"commit"?}` | `Job`; result `{"id", "restart"}` | available |
| `POST /api/plugins/restart` | owner, human, audit plugins.restart | `{}` | `Job`; result `{}`, then the server starts again | available |
| `POST /api/plugins/hosts` | owner, human | `{}` | `Job`; result `{"hosts": [{"host", "plugins": [{"id", "version", "commit", "state"}], "error"?}]}` | available |
| `POST /api/plugins/sync` | owner, human, step_up, rate settings, audit plugins.sync | `{}` | `Job`; result `{"restart"}`; the job fails with `python_deps` | available |
| `POST /api/plugins/indexes` | owner, human, rate settings | `{}` | `Job`; result `{"indexes": [...], "errors": [text]}` | available |
| `GET /`, `GET /app/...` | viewer (pages redirect to /login without a session) | | shell page | available |
| `GET /static/b/<build>/<path>` | public | | build-hashed asset, `Cache-Control: private, max-age=31536000, immutable` | available |
| `GET /static/<path>` | public | | same file, `no-cache` + ETag | available |

**Changed rule since 1.19:** whoever posts to `/api/new` must send the mark of a person's click or key press, `"via":
"click"` or `"via": "key"` in the body or the header `x-orberad-via`. Without it, or with any other value, the answer is
403 `{"error": "this needs a click or a key press", "code": "human_only"}` and nothing is started. A page takes the mark
from the person's own event (`event.isTrusted`), never from a `submit` event, which a script can bring about. The command
line, MCP and plugins do not use this route and are as before; a slot of `prompt-action` that calls `submit(via)` passes
the `via` of the person's event, or the start is refused. Section 18 gives a tightened rule a new major version; this one
is 1.19, because it only makes the route keep what 8.4 already said of `"person"`. A start from the New form is now a
person's everywhere: where `[harness.claude] pretrust` is on, its trust dialog is answered too (8.3).

Notes: each turn's `html` covers its text only (tool diffs are not rendered into it; text of role `tool` that looks like
a diff is coloured as one, and a capture with marker `screen` is rendered as terminal text, not markdown).
`/api/session.features` is what the backend's `features()` says; the real one names `answer`, `uploads`, `outbox`,
`search`, `sessions`, `handoff`, `duplicate`, `delete`, `revive`, `model_switch`, `fit`, `settings`, `groups`, `hosts`,
`mcp`, `timeline`, `workspaces`, `plugins` and `notify` (the server can push). It names what this server can do and a front end
must know before it offers it, one boolean per name, true only when it works right now: `groups`, `timeline`,
`workspaces`, `uploads`, `outbox`, `notify`, `settings`, `hosts` (other machines), `handoff`, `duplicate`, `delete`,
`revive`, `search`, `sessions`,
`model_switch`, `answer`, `fit`, `mcp`, `plugins` (installing them), and `x.<plugin>.<name>` for a plugin's own. An
absent name means false; the build that implements a part adds its name.

The web page enrols passkeys and passwords only; identities of other providers are added on the host.
`/api/login/passkey/remove` also takes a passkey's short id as `subject`. A password enrolment whose body carries
`otp` answers with new recovery codes. Changing the password signs out the other devices that used it. In
`/login/state`, `setup.paired` means that this browser holds the setup session.

`/api/pair` returns `expires_at` as an ISO string. `POST /api/groups` writes its own
`group.<op>` audit line and applies the rates `post` and `group` in the handler, because both depend on the body.
`/about/source.tar.gz` holds the installed package directory plus `LICENSE` and `README.md` where found (an installed
wheel can lack the README). The real backend's planned methods answer 501 as listed in 11.4; a status of
"fixture" means only the fixture backend does it today. Bulk answer and bulk send are the client's loop over the
single routes; the rates `answer` and `post` allow 30 a minute, and a 429 says in `Retry-After` when to go on.
`@agent:` and `@group:` references in a message are the client's matter: the server sends the text as it is, and a front
end resolves them from the fleet it holds.

The devices page (pairing, the list, revoking) is built with the login methods, by C4; its routes exist.

Static assets: every file of each `core.assets` bundle is read once at start, hashed (SHA-1 over sorted relative path +
bytes; the build id is the first 10 hex digits) and gzipped when that saves bytes. Absolute `/static/` references inside
JS and CSS are rewritten to `/static/b/<build>/`. Each page carries one import map with a CSP nonce mapping
`@orberad/sdk` to `/static/b/<build>/sdk/index.js` and `@plugin/<id>` to the plugin bundle's entry; `modulepreload` links
for the shell's static import graph and, marked `data-first`, for that of the agents page with its list and chat; and the first payload `{"session", "fleet"}` as
`<script type="application/json" id="boot">` (JSON escaped so that `<`, `>` and `&` cannot end the block). The shell
page computes that payload by calling the registered `GET /api/session` and `GET /api/fleet` handlers; when either
fails the value is null and the page fetches it.

**A plugin's own page** [available]. `AssetBundle(owner, directory, entries, surface="<plugin id>[.<name>]")` puts
files on a surface of their own; the plugin serves it with a route of its own that returns
`orberad.web.pages.document(req, surface, title, *, boot=None, session=True, fleet=True) -> Response`. The
surface's *owner* is the plugin its name starts with (the part before the first `.`). The document is the shell's for
another surface: CSP nonce, import map (`@orberad/sdk` and `@plugin/<id>` of the surface's bundles), their CSS and
`modulepreload`, `shell/theme.js`, an empty `<div id="app">`, and as the page's one script the entry of the owner's
bundle. The boot block holds the keys of `boot`, then (they win) `owner`, `session` and `fleet` as in the shell page
(null when turned off or unavailable), `plugins` (the entries of the other owners' bundles of the surface, in boot
order) and `build`. `ValueError` when the owner has no entry on that surface, and for `login`. The permissions of the
page are those of the surface's bundles. Core's style sheets are not linked: a page that wants them links
`/static/css/tokens.css` and others itself.

The page's script builds the markup in `#app` and calls `startPage({sse = true, plugins = true, before, onLost})` of
`@orberad/sdk`, which is what the shell does without its frame, router and keys: read the boot block, fill the `session`,
`fleet` and `conn` slices (`GET /api/session` when the block has none), warn on plain HTTP, provide the service
`core.device_settings`, await `before(sdk)` (the owner's `sdk`; the page defines its points there), import the
`plugins` and call `register(sdk)` of each, freeze the points and start the event stream (`sse: false`: none). A plugin
that fails is named in `failed`. `onLost` runs once when the session is gone (default: go to `/login`), after the stream
has been stopped. `sse.stop()` ends the stream and its listeners for good. It rejects when `before` does, when the
session cannot be read (`ApiError`, status 401: not signed in) and on a second call. `ui.toast`, `ui.sheet`, `ui.menu`
and `ui.confirm` throw on such a page unless it provides the service `core.ui`.

Browser features: `AssetBundle.permissions` names features of `BROWSER_FEATURES` that the page of the bundle's surface
needs (`AssetBundle(..., permissions=("microphone",))`). The page of a surface sends `Permissions-Policy` with exactly
the features its bundles ask for as `<feature>=(self)` and every other feature of `BROWSER_FEATURES` as `<feature>=()`;
every other answer denies them all (stage 11). An unknown feature, or a plugin's bundle of surface `login` asking for
any, is refused at registration (`PointError`). `payment` stays denied and the passkey features stay `(self)`; no
bundle changes those, nor the CSP.

The body of `POST /api/agents/{ref}/answer` also takes `label`, the label of the chosen option.

---

## 14. `@orberad/sdk` [available]

Plain ES modules, no build step. Imported as `import { points, services, events, api, state, ui, nav, dnd, words, stepUp }
from "@orberad/sdk"`. Types are JSDoc (checked by `tsc --checkJs`).

```js
/** @typedef {import('./types.js').Card} Card */          // same fields as the Python Card (codec JSON)
/** @typedef {import('./types.js').Turn} Turn */
/** @typedef {import('./types.js').TurnPage} TurnPage */
/** @typedef {import('./types.js').Fleet} Fleet */

/**
 * A view instance: chat, graph, list, timeline and every panel are instances, never module singletons.
 * @typedef {{update(state: object): void, focus(): void, destroy(): void}} ViewInstance
 * @typedef {(el: HTMLElement, state: object, api: ViewApi) => ViewInstance} ViewFactory
 * @typedef {{sdk: typeof import('./index.js'), setState(patch: object): void, close(): void, id: string,
 *            open?: (ref: string, opts?: {turn?: string}) => void, beside?: (ref: string) => void,
 *            surface?: 'fleet'}} ViewApi
 * `beside`, when present (a holder of several panes): show the agent in a new pane next to this one.
 * `open`, when present: a list or inbox calls it on a plain click instead of navigating; `turn` is the turn a
 * conversation search found, which the chat opens at (as `?turn=` does in the address).
 * `surface`: `'fleet'` for a view of the Agents page beside the list (`fleetView`, 17.2).
 */

export const version = '1.10.0';

/** Start a page of a surface other than the shell, see "A plugin's own page" below. Once per page.
 * @returns {Promise<{session: object, fleet: object, failed: string[], sse: {retry(): void, stop(): void}}>} */
export function startPage(options /* {sse?: boolean, plugins?: boolean, before?: (sdk) => any, onLost?: () => void} */) {}

export const points = {
  /** @param {string} name @param {{key?: string, doc?: string}} [opts] */ define(name, opts) {},
  /** @param {string} name @param {object} item */ contribute(name, item) {},
  /** @param {string} name @returns {readonly object[]} */ items(name) {},
  /** @param {string} name @param {string} key */ get(name, key) {},
};

export const services = {
  /** @param {string} name @param {object} obj @param {string} version */ provide(name, obj, version) {},
  /** @param {string} name @param {string} [range] @returns {object} throws when missing */ require(name, range) {},
  /** @param {string} name @param {string} [range] @returns {object|null} */ get(name, range) {},
};

export const events = {
  /** Server events (section 12) and local ones. @param {string} pattern exact, "prefix.*" or "*" @returns {() => void} */
  on(pattern, fn) {},
  /** Local event only (never sent to the server). */ emit(name, data) {},
};

export const api = {
  /** @returns {Promise<any>} JSON; throws ApiError {status, code, message, extra, retryAfter (seconds, 0 when not named)} */ get(path, query) {},
  /** Adds CSRF header and Origin rules; `via` marks a human click/key, `keepalive` outlives the page. */ post(path, body, opts /* {via?: 'click'|'key', keepalive?: boolean} */) {},
  /** One file as the raw body, sent with XHR so that it has progress; `onProgress` gets 0..1. `dir` adds to the batch
   * an earlier answer named. No time limit. @returns {Promise<object>} Upload; rejects like post */
  upload(ref, file, opts /* {dir?, onProgress?, signal?} */) {},
  /** Bytes either way: `body` (Blob, ArrayBuffer, typed array or undefined) is sent as it is, with the CSRF header and
   * `via` as in post (headers of the caller never replace those two). No time limit; `signal` aborts it.
   * @returns {Promise<Response>} the answer of a success; otherwise rejects like post (ApiError, code `aborted` when
   * the signal stopped it) */
  raw(method, path, body, opts /* {headers?, signal?, via?: 'click'|'key'} */) {},
  /** Agents a view wants turns for (POST /api/watch); `holder` names the view, so that several can watch at once. */
  watch(refs, holder = 'page') {},
};

export const state = {
  /** @returns {object} the whole store (read-only snapshot) */ get() {},
  /** @param {(s: object) => any} selector */ select(selector) {},
  /** @returns {() => void} calls fn(value, prev) when the selected value changes (shallow compare) */ subscribe(selector, fn) {},
  /** A slice only its owner writes: state.slice('x.myplugin') -> {get, set, update} */ slice(name) {},
};

export const ui = {
  /** Newest on top, at most three; errors stay. @returns {{close(): void}} */
  toast(text, opts /* {tone?: 'info'|'warn'|'error', timeout?, action?: {label, run(event)}} */) {},
  /** A dialog, on a phone a sheet from the bottom; one at a time. @returns {{el, body, close(): void}} */
  sheet(title, body, opts /* {wide?, onClose?} */) {},
  /** At an element or a point {x, y}; "-" separates. @returns {{close(): void}} */
  menu(at, items /* ({label, icon?, hint?, danger?, disabled?, run(event)}|'-')[] */, opts /* {title?} */) {},
  /** @returns {Promise<boolean>} */ confirm(opts /* {title, body, confirmLabel, danger?} */) {},
  /** Text only: agent text reaches the DOM as text nodes. */ text(el, s) {},
  /** @returns {SVGElement} */ icon(name) {},
  /** @returns {Promise<boolean>} whether the text is on the clipboard */ copy(text) {},
};

/** HTML of the server renderer (`Turn.html`) into an element; never anything else. */ export function setHtml(el, html) {}
export const nav = {
  go(route, opts /* {replace?} */) {}, back(fallback) {}, current() {}, onChange(fn) {},
  /** @returns {string} the route of one agent; `?turn=<id>` after it opens the chat at that turn and marks it for
   * 2 s */ agent(ref) {},
};
export const badges = {
  /** Draw the badges of `core.badges` again, at most once in a frame (section 17.2, **Badges**). */
  refresh(refs /* string[]? */) {},
};
/** Since sdk 1.10.0. `await stepUp(() => api.post(path, body, {via: 'click'}))`: when the server refuses with
 * `step_up` (10.7), "Confirm it is you" (passkey, password or a code from the host) and `fn` once more. The caller
 * never sees the proof. One dialog at a time; calls refused while it is open wait for the same proof. Cancel rejects
 * with the first error (`code: 'step_up'`), so the caller can say nothing; any other error passes through; `fn` is
 * called at most twice. In the shell only: without `core.ui` it rejects with the first error. The dialog's code is
 * loaded at the first refusal.
 * @template T @param {() => Promise<T>} fn @returns {Promise<T>} */
export async function stepUp(fn) {}
export const words = {
  /** Since sdk 1.9.0. The page's word for a card's `word`, such as "Working"; the word itself when it has none, "Unknown" for "". */
  state(id) {} };

export const dnd = {
  /** Start the page's one drag from a `pointerdown`, or from a `dragstart` (which is then refused): a ghost
   * follows the pointer, a copy of the source unless `ghost` gives another, and the drop targets take it. */
  start(kind, payload, ev, opts /* {ghost?: () => Element} */) {} };
```

Store shape (slices; a module writes only its own):

```js
{
  session: { device, role, csrf, instance, version, build, epoch, features },
  conn:    { sse: 'connecting' | 'open' | 'down', epoch, lastId, retryAt, watch: [ref], tab },
  fleet:   { rev, epoch, all, cards: { [ref]: Card }, order: [ref], groups: [GroupRow], hosts: [HostRow],
             projects: [Project], projects_rev, layout, layout_rev, hidden_count, dismissed_count },
  transcripts: { [ref]: { turns: [Turn], cursor, first, truncated_before, loading, error } },   // older turns exist
                                                       // only while truncated_before; ask for them with before=first
  ui:      { route, selection: [ref], theme, look: string, phone: bool,
             picked: [ref],          // bulk selection, one for the page
             all: bool,              // subagents and pane leftovers included (fleet ?all=1, stream all=1)
             view: 'list' | 'graph' | string,   // or the `type` of a panel with `fleetView`
             pane: null | 'rail' | 'list' | 'inbox' | 'chat' },   // scope of the pane with key focus
  pendingGroups: { [id]: GroupRow & {pending: true} },   // groups on their way to the server
  pending: { [ref]: { patch, seq, at, label, ... } },   // optimistic overlays; read cards with the overlay applied
  chat:    { pending: { [ref]: [PendingMsg] }, chips: { [ref]: [Chip] } },   // messages and files on their way
  x:       { [pluginId]: any },
}
```

Plugin entry modules (from `core.assets`, surface `app`) export `register(sdk)`. The shell imports them in boot order,
calls `register`, then freezes points, exactly like the server. `register` is synchronous: a returned promise is not
awaited, and a contribution made after it returns is refused because the points are frozen; load what is heavy later,
inside a page's `load()` or a view. JS points: `core.pages`, `core.panels`, `core.badges`,
`core.drag_kinds`, `core.drop_targets`, `core.graph_layers`, `core.graph_controls`, `core.chat_slots`,
`core.rail_sections`, `core.group_sections`, `core.shell_slots`, `core.docks`, `core.agent_actions`,
`core.filter_fields`, `core.commands`, `core.themes`, `core.group_actions`, `core.workspace_templates` (item shapes in
section 17).

**Drags.** One controller handles every drag inside the page, for mouse, pen and touch. The original never moves: a
ghost follows the pointer. A drag starts after 6 px with a mouse and 8 px otherwise; a second pointer, `Escape` or a
cancelled pointer ends it with nothing done. The topmost element under the pointer that matches the `zone` selector of a
target which `accepts` the kind takes the drop, and carries the class `drop-over` meanwhile; `body[data-dragging]` names
the kind. The drag kinds of the base are `agent` (`{ref, sid}`, token `@agent:`), `agents` (`{refs}`), `group`
(`{id, name}`, token `@group:`) and `project` (`{id, name}`). Files from the operating system still arrive by the
browser's own drag and drop.

**A file of an agent** is the drag kind `agent-file`, payload `{ref, path}`, without a token: no target of the base
takes it. It starts with a mouse or a pen (a finger scrolls), and only while some target of `core.drop_targets`
accepts it, from a row of the chat's Files list (`path` = `.orberad/outbox/<name>`), from an attached file that is on the
machine (its `rel`, `.orberad/uploads/...` in the agent's directory) and from the line of a tool that reads or edits one
file and names it in its input (`path` as the tool wrote it, relative or absolute). The path is what the agent offered
or a tool named: **it proves nothing** about what may be read, and a plugin checks it on the server as any other input.

**A plugin's kind in a message box.** The chat's message box and the prompt of the New agent form take `agent`,
`group` and every kind of `core.drag_kinds` whose `token` is `@<prefix>:` (prefix `[a-z][a-z0-9-]{0,39}`, not `agent`
or `group`). The payload of such a kind is `{id, label?}`: the box gets `<token><id>` with a pill that says `label`
(without one, the token), which Backspace and the pill's button take away whole. `id` is what `core.refs` reads
(`[A-Za-z0-9_.:/-]{1,128}`, no `.` or `:` at its end); another id is not taken. What the token means is for the
server to say (`core.refs`, 17.1), not for the browser. The local event `composer.insert` stays `agent` and `group`.

**Which target takes a drop** where several of `core.drop_targets` match one element: the first contributed that does
not `yields(kind)`; since sdk 1.9.0 one that takes every kind (`accepts('')` is true) stands back for one that names
the kind.

**A box at the bottom.** On a phone the toasts stand above the ribbon, and under the header in a chat. An element of a
plugin's page or dock with the attribute `data-bottom-box` that is shown puts them under the header too (since sdk
1.9.0), so that they never cover its message box.

**Where a drop lands.** The base marks what it draws: `data-ref="<host/key>"` on the agent rows of the list and the
inbox and on the graph's nodes and master rhombi, `data-group="<id>"` on group headers, the rows of the Groups page
and the graph's circles and their names (never on Ungrouped), `data-project="<id>"` on a project's fold button, its
row of the Groups page and its rhombus. These stay stable within a MAJOR: a target of a plugin names them in its
`zone` (`[data-ref]`). The ctx of `drop` is `{el, x, y, sdk, event, kind, ref?, group?, project?}`; the last three
are those of the nearest marked element at or above `el`, and absent without one. A target that throws from `accepts`
or has a zone that is no selector takes nothing. On one element a plugin's target goes before the base's message
boxes for the plugin's own kind.

Services of the browser: `core.ui` 1.1 (what `ui` above calls), `core.undo` 1.0 `{push({label, run}) => take(),
runLast(): Promise<boolean>, size()}` (the shell; entries last 60 s, at most 10, each runs once) and `core.notify` 1.0
`{count(): number, subscribe(fn): () => void}` (optional: whatever provides notifications), `core.drag` 1.0
`{start(ev, {kind, payload, ghost?, threshold?, targets, sdk?, onStart?, onMove?, onEnd?})}` (the shell; what
`dnd.start` calls) and `core.device_settings` 1.0 `{get(owner), set(owner, values), subscribe(owner, fn)}` (the shell):
settings of this device, one object per owner in `localStorage` `orberad.settings.<owner>`; `set` lays `values` over what is
kept (a key set to `undefined` goes) and `subscribe` hears the whole object after each change and returns the way out.
`core.workspace` 1.0 `{open(ref, {turn?, split?}) -> boolean, shown(): boolean}` is provided once the workspaces page has been
mounted: `shown()` is true while the route is under `/app/workspaces`, and `open` then shows the agent in a pane (`turn`
opens its conversation there, `split` in a new pane beside); it returns false when the page is not shown. In an element
marked `data-tiled` (panes being arranged) a chat's conversation takes no drop of its own, only its message box does.
A page provided `core.notify` says how many
notes of this page session are unread.

Local events (`events.emit` only; never sent to the server):

| Event | Data | Meaning |
|---|---|---|
| `shell.help`, `shell.palette` | none | open the keyboard help or the command palette |
| `shell.pane` | `{dir: -1 \| 1}` | move key focus to the pane on the left or right |
| `shell.column` | none | fold or open the column |
| `shell.theme` | `{theme: 'light' \| 'dark' \| 'system'}` | switch the theme |
| `shell.look` | `{look: string}` | choose an installed look, or `'base'` (loads the page again) |
| `shell.ended` | none | show or hide ended agents |
| `list.ended` | `{on: boolean}` | a list shows or hides ended agents (`localStorage` `orberad.list.ended`) |
| `list.reveal` | `{ref}` | a list opens what folds the agent's row away (its group, the quiet rows, its parent, its project) and scrolls to it; see **Revealing a row** below |
| `shell.dock` | `{id}` | open or close the dock `id` of `core.docks`, as its key does |
| `filter.set` | `{page, text}` | set a page's filter (kept in `sessionStorage` as `orberad.filter.<page>`) |
| `draft.changed` | `{ref, has}` | an agent has or no longer has a draft |
| `badges.refresh` | `{refs?}` | badges are to be drawn again (`sdk.badges.refresh`) |
| `composer.attach` | `{ref}` | open the file picker of an agent's message box |
| `composer.sent` | `{ref, text}` | a message was posted |
| `composer.insert` | `{kind: 'agent' \| 'group', payload, handled: false}` | put a reference into the message box that is seen (the chat's, or the prompt of the New agent form; of two shown, the one that had the focus last), as a drop of that drag kind does: agent `{ref, sid}`, group `{id, name}`. The box sets `handled = true` and leaves the focus where it is; it never sends. `handled` still false after `emit`: nobody took it, and the sender does what it can (copy the token) |
| `answer.digit` | `{ref, n, handled}` | ask the answer panel of an agent to take a digit |

**Revealing a row.** `events.emit('list.reveal', {ref})` is for a plugin that points at an agent. Every list that is
there (the Agents page's, a list pane of a workspace) takes it; the Inbox and the graph do not. An unknown `ref`, or
one that the list leaves out whatever is folded (its filter, ended or dismissed agents, "main agents" only), changes
nothing. A group, a subagent's parent and the quiet rows are opened as a press would open them; a collapsed project
is opened on that list only, and its folding, which the server keeps for every device, stays. A list that is not on
the screen (a phone showing a chat) is unfolded but not scrolled.

A filter bar's change callback receives `grep`, a `Map` from agent ref to `{count, turn, snippet, words: Set<string>}`:
the conversation hits of one agent, with the newest hit's turn and snippet.

What several views share (the store, state words, dialogs) is loaded by the shell or imported from `kernel/`; a page or
panel never relies on another one having been loaded, because any of them can be the first or the only one.

Rules: agent text reaches the DOM only as text nodes or as `html` produced by the server renderer, inserted by the one
module that may set `innerHTML` (`web/static/kernel/html.js`; lint refuses `innerHTML` elsewhere). No inline handlers,
no `eval`, no string timers. Browser storage keys start with `orberad.`. Implementation notes: `shell/theme.js` is a
classic blocking script, after the style sheets, so the theme and the look apply before first paint; modules inside the static tree import each other by
relative path (`@orberad/sdk` is for plugins); an ended card is dimmed on its title and dot only; the connection chip sits
bottom-left on desktop and is a banner on phones; a tool with one string argument shows the string rather than JSON;
the phone chat header shows only the state and place; `x.<plugin>.*` events can only be listened to by exact name
because `EventSource` has no wildcard.

---

## 15. CLI

`orberad <command> [--json]`. With `--json` the output is one JSON object (codec shapes); errors go to stderr as `{"error",
"code"}` with the exit codes below. Without `--json` the output is short human text.

| Command | Does | `--json` output | Status |
|---|---|---|---|
| `orberad new [-k KIND] [-C DIR] [--host H] [--group G] [--join-project P] [--model M] [--name N] [--session S] [--worktree [NAME]] [--origin SLUG] [--ref NS=ID]... [PROMPT]` | `groups.start` (`--origin` and `--ref` become `StartSpec.origin`/`refs`, for outside programs, refused inside an agent (8.4): a slug of at most 40 characters, `NS` a slug and `ID` per 5.1, at most 8 refs, otherwise exit 2; `--worktree` alone: named after the agent; `--host` on another machine: default cwd `~`, never resolved here; `--group` resolves a name or id locally, unknown exits 4 before anything starts) | `{"card", "join_error"}` | available |
| `orberad ls [-a] [--main] [--host H] [--group G] [--fresh]` | fleet cards with group rules (`-a` includes dead; the text table shows SID, NAME, STATE, TITLE, PLACE and AGE; `--host` keeps one machine; `--group -` keeps the agents of no group; `--fresh` asks every machine again); it waits up to 8 s for a machine that has never answered and never failed, else at most 1.5 s, once; down or stale machines are listed below the table and a stale card shows `(stale)` in AGE; `--host` of a machine not in the inventory exits 4 | `{"cards": [Card], "hosts": [HostRow]}` | available |
| `orberad send REF TEXT... [--no-enter] [--force] [--expect-since TS]` | `hosts.route.send`, any machine (`-` reads stdin); an agent's text gets the stamp of 9.4, made on this machine from the sender's own record, and is counted by the limits of 9.4 | `{"sent": true, "card"}` | available |
| `orberad peek REF [-n LINES] [--ansi]` | `hosts.route.peek`, any machine | `PaneText` | available |
| `orberad kill REF [--yes] [--expect-since TS]` | `hosts.route.resolve` and `hosts.route.kill`, any machine (asks unless `--yes`; without a terminal and without `--yes`: exit 2) | `{"killed": true, "card"}` | available |
| `orberad hook KIND EVENT [--global]` | the hook entry (6.3) | none | available |
| `orberad hook install\|uninstall\|status --global [--kind claude] [--yes]` | global hooks (6.3); `install` and `uninstall` are not for agents | `{"file", "changed", "diff"}` | available |
| `orberad answer REF (--choice N --label L \| --part KEY=VALUE... \| --text KEY=TEXT) [--expect-since TS]` | `answer`; without a choice it prints the prompt, options with their descriptions, and asks; options of a permission prompt not known yet are read off the screen first (one sweep, on this machine); not for agents | `{"answered": true, "card"}` | available |
| `orberad continue [--kind K]` | `continue_` | `{"continued": [ref]}` | available |
| `orberad wait REF... [--timeout S] [--any] [--state S,...]` | `wait`; on timeout exit 1, code `timeout` | `WaitResult` | available |
| `orberad run [-k KIND] [-C DIR] [--model M] [--timeout S] [-o FILE] [--force] [--kill] PROMPT` | `run`; exit 0 only when it ends `done` or `idle`, else state and attention on stderr, exit 1 | `RunResult` | available |
| `orberad attach REF [--here] [--print]` | `attach_command` | `{"argv"}` | available |
| `orberad mark REF STATE`, `unmark`, `seen`, `pin REF [--off]`, `label REF [TEXT]`, `name REF [NAME]` (no NAME clears it), `dismiss`, `undismiss` | `set_user_fields` | `{"card"}` | available |
| `orberad model REF MODEL` / `orberad models [-k KIND] [--fresh]` | `set_model` / `model_catalogue` | `{"card"}` / `{"models"}` | available |
| `orberad delete REF... [--dry-run] [--yes]` | `delete`, several refs `delete_dead`; asks unless `--yes` | `{"deleted": true}` / results | available |
| `orberad revive [REF] [--dry-run] [--yes] [--discard]` | `revive`; without REF lists pending ones and asks; `--yes` is `revive_boot` (with REF or `--discard`, which ask nothing, it is accepted and changes nothing); not for agents | `{"card"}` / `BootResult` | available |
| `orberad handoff REF [--to KIND] [--model M] [-C DIR] [--note T] [--no-transcript] [--close] [--mark-old done\|idle] [--dry-run]` | `handoff`, `--dry-run` the preview; not for agents | `{"card"}` / `HandoffPreview` | available |
| `orberad duplicate REF [PROMPT] [--model M] [--name N] [-C DIR]` | `duplicate` | `{"card"}` | available |
| `orberad transcript REF [--since C] [--before C] [-n N] [--around ID] [--tool REF]` / `orberad brief REF` | the harness's transcript and tool output / `brief` | `TurnPage` / `ToolText` / `Brief` | available |
| `orberad search QUERY...` / `orberad grep PATTERN [--regex] [--days D]` / `orberad recent`, each `[-k KIND] [-n N]` | `search` / `grep` / `sessions` | `SearchResult` / `{"hits"}` / `SessionList` | available |
| `orberad put REF FILE... [-m TEXT]` / `orberad uploads REF [--gc --older-than 1d]` | `upload` then `send` / `uploads_list`, `uploads_gc` | `{"uploads", "sent", "card"}` / `{"batches"}`, `{"removed"}` | available |
| `orberad outbox ls REF` / `get REF NAME [-o FILE\|-]` / `put PATH [--move] [--ref REF]` | `outbox_*` | `{"files"}` / bytes / `{"name", "bytes", "rel"}` | available |
| `orberad hosts [ls [--fresh]]` | machines table (`HOST STATUS AGE AGENTS VERSION`, error under a machine that is not up); `--fresh` retries down machines first | `{"hosts": [HostRow]}` | available |
| `orberad hosts check HOST` | `info` on the machine; a down one is exit 3 with its status and the transport's first line; the local host is `bad_request` (exit 2); a machine back from a failed call is tried at once | `{"host", "ok": true, "info": {...}}` | available |
| `orberad hosts setup HOST [--yes]` | shows the install commands and asks; without a terminal and without `--yes`: exit 2, nothing sent; "no" exits 1 (`cancelled`); a machine back from a failed call is tried at once | the `setup.run` answer `{"host", "path", "version", "python"}` | available |
| `orberad group ls` | groups, projects and the ungrouped count; says when the registry is a stale copy of the hub | `{"groups", "projects", "ungrouped", "stale"}` | available |
| `orberad group show GROUP` | one group: its rules, main cards, projects with members and master | `{"group", "cards", "projects"}` | available |
| `orberad group new NAME [--colour N] [--description T]`, `set GROUP REF... [--remember]` / `set --auto REF...`, `rename GROUP NEW [--colour N]`, `merge FROM INTO`, `rm GROUP [--yes]`, `rule GROUP {add,rm} TYPE VALUE [--host H]`, `order GROUP N`, `reorder GROUP...`, `describe GROUP [--description T] [--keywords A,B]` | the `groups.apply` operations of 9.1 by name; names match an id first, then a name without case and with whitespace collapsed; `-` is `"__none"` where an op takes it; `rm` asks first (without a terminal and without `--yes`: exit 2) and without `yes` changes nothing; a `set` while the hub is down queues the move and says so (exit 0) | `{"registry": Registry}` | available |
| `orberad group project new NAME GROUP REF... [--master REF]` / `rename PROJECT NAME [--colour N\|inherit]` / `add PROJECT REF...` / `remove PROJECT REF...` / `rm PROJECT` / `collapse PROJECT [--open]` / `master PROJECT REF\|-` / `move PROJECT GROUP` | the project actions of 9.1; `project remove` takes a text that is already a member ref as it is, so a member whose record is gone can still be removed | `{"registry": Registry}` | available |
| `orberad group sync` | sends the kept moves (`groups.hub.replay()`), then refreshes the view; "this machine holds the groups" when this machine is the hub; exits 3 (`host_down`) while moves remain kept; retries the hub at once | `{"sent": n}` | available |
| `orberad sweep [--yes] [--limit N] [--host H]` | `hosts.sweep.sweep`, every machine; a dry run unless `--yes`; inside an agent only its own dead workers and an unknown agent only lists; forgets deleted agents' groups and projects | `SweepResult` | available |
| `orberad node --help` | help of the remote entry, listing the node ops; starts no server | help text | available |
| `orberad symbols` | the state words with glyph and meaning | `{"symbols": [{"state", "glyph", "meaning"}]}` | available |
| `orberad web serve [--setup] [--port 8790] [--fixture [--hostile] [--seed N] [--clock manual\|real] [--speed F]] [--pair] [--qr\|--no-qr] [--json]` | web server; `--clock` defaults to `real`; `--setup`: setup mode (10.8). An agent is refused `--setup` and `--pair` and is shown no pairing code, except with `--fixture` in an `ORBERAD_HOME` without agent records | one line `{"url", "pid", "pair"}`, plus `"setup": {"code", "link", "until"}` when in setup mode | available |
| `orberad web pair [--name N] [--viewer] [--unlock] [--qr\|--no-qr]` | prints a pairing code and link, and a QR code (by default on a terminal only, as `web serve`) | `{"code", "link", "expires_at", "role"}` | available |
| `orberad web devices` / `orberad web revoke ID\|--all` | device sessions | `{"devices"}` / `{"revoked"}` | available |
| `orberad web login [list]` | sign-in methods, identities, blocked devices, exposure | `{"exposure", "passkeys", "password", "identities", "machines", "blocked"}` | available |
| `orberad web login add password [--totp] [--password-stdin] [--yes]`, `add totp`, `add tailscale (--me\|SUBJECT) [--label]`, `add identity PROVIDER SUBJECT [--label]` | enrol | `{"subject", "recovery"?}` | available |
| `orberad web login remove password\|totp`, `remove passkey ID`, `remove tailscale SUBJECT`, `remove identity PROVIDER SUBJECT` | remove (409/exit 3 `last_method`) | `{"removed": true, "signed_out": [Device]}` | available |
| `orberad web login recovery` / `unblock PROVIDER HINT\|--all` / `forget PROVIDER HINT` / `code` / `try PROVIDER` | new recovery codes / allow a blocked device / ask for the confirmation of a machine again / a step-up code / show the button of a method with nobody listed for 10 minutes | `{"recovery"}` / `{"unblocked": n}` / `{"forgotten", "signed_out"}` / `{"code", "expires_at"}` | available |
| `orberad doctor` | checks of this installation, since 1.17 also `people` (people from other machines, 8.4); exit 1 when one fails | the checks | available |
| `orberad doctor --exposure` | exposure checks only, in detail | `{"ok", "checks": [...]}` | available |
| `orberad mcp` / `orberad mcp --help` | the MCP server of started agents (not for people); light-booted; `--help` prints help and starts no server | none (JSON-RPC over stdio) / help text | available |
| `orberad node call OP` | the remote entry (not for people); light-booted | one `ORBERAD-NODE 1` line | available |
| `orberad plugin add SOURCE [--ref R] [--yes] [--force] [--expect NOTICE_ID]` | a directory is linked (19.5); a git URL or an index id is installed (19.8), after its notice; without a terminal and `--yes` exit 3 `confirm_required` with `notice`, `notice_id` and `command` (the same add with `--yes --expect <notice_id>`); `--expect`: a fresh notice with another id is exit 5 `notice_changed`, nothing installed (not for a directory: 2 `bad_request`); exit 3 `trial_failed missing_prereq python_deps plugin_conflict`, 2 `unsafe_source manifest`, 4 an id no index knows | `{"added", "notice", "restart"}` | available |
| `orberad plugin ls` / `info ID [--check]` | every installed plugin, disabled ones too / one, `--check` runs its command checks, unless it is disabled; exit 4 unknown id | `{"plugins": [Row], "running", "safe", "safe_reason"}` / Row + `{"manifest", "root"}` | available |
| `orberad plugin enable ID... [--force] [--cascade]` / `disable ID... [--cascade]` | switch plugins on or off (19.5); exit 3 `dependants missing_prereq python_deps trial_failed`, 4 unknown id | `{"changed", "restart"}` | available |
| `orberad plugin remove ID [--purge] [--cascade] [--yes]` | remove (19.5); exit 3 `confirm_required dependants` | `{"removed", "kept", "purged", "restart"}` | available |
| `orberad plugin update [ID...] [--check] [--ref R] [--yes] [--expect NOTICE_ID]` | git plugins (19.8); no ids: all of them; `--check` only shows the notices; with several, one that fails does not stop the others and the exit is 1; exit 3 `confirm_required` when nothing was updated because of the answer (without a terminal with `notice_id` and `command`, as for add), 5 `notice_changed`; `--expect` needs exactly one id (else 2 `bad_request`) and refuses (5 `notice_changed`) a fresh notice with another id, or no update at all | `{"updates", "updated", "failed"?}` | available |
| `orberad plugin rollback ID [--to COMMIT]` | back to a kept version (19.8); exit 2 `bad_request` when there is none, 3 `trial_failed` | `{"id", "from", "to", "restart"}` | available |
| `orberad plugin sync` | install the Python packages the enabled plugins need (19.9); exit 3 `python_deps` | `{"python", "restart"}` | available |
| `orberad plugin search WORD` | the configured indexes (19.11) | `{"results": [{"id","name","description","url","tags","license","index"}]}` | available |
| `orberad plugin push ID HOST [--yes]` | copy a git or linked plugin to another machine (19.12); exit 3 `confirm_required plugin_conflict host_down`, 2 `bad_request` | `{"pushed", "host", "commit", "version"}` | available |
| `orberad plugin check [ID\|PATH]` / `new ID [DIR]` | the author's linter with a trial boot, exit 1 on errors / a working plugin from the template | `{"ok", "problems": [{"level", "text"}], "boot"}` / `{"dir", "files"}` | available |
| `orberad web restart [--no-trial] [--timeout 30]` | restart the running server (19.10); not for agents; exit 2 `bad_request` (setup not finished), 3 `not_running trial_failed inside_agent`, 1 the server did not come back | `{"url", "pid", "safe", "safe_reason"}` | available |
| `orberad --version` | version, licence and where the source is; boots nothing | `{"version", "interface", "license", "source"}` | available |

| Exit code | Meaning |
|---|---|
| 0 | ok |
| 1 | internal or other error |
| 2 | usage, bad request or config |
| 3 | refused, denied or rate limited |
| 4 | not found or ambiguous |
| 5 | stale or conflict |
| 130 | interrupted |

`entry.py` calls `cli.version.run(as_json: bool) -> int` for `--version` and `cli.main.run(argv, booted) -> int` for
every other command except `hook` (4.8), and `node call` and `mcp` without `-h`/`--help` (both light-booted, 4.8;
their help goes through the command line and starts no server). `ORBERAD_CONTRIB` and `[plugins]` (3.2, 4.2) add and
remove contributors and so commands. `orberad --safe COMMAND` runs a command without any plugin.

`orberad group` needs a subcommand; `orberad hosts` defaults to `ls`. A person who asks explicitly (`hosts check`, `hosts
setup`, `--fresh`, `group sync`) calls `hosts.fleet.touch` first, so a machine that failed a moment ago gets a real
try. `answer`, `mark`/`unmark`/`seen`/`pin`/`label`/`name`/`dismiss`/`undismiss`, `model`, `delete`, `revive REF`,
`handoff`, `duplicate` and `transcript` reach an agent of any machine through `hosts.route` (`delete`, `handoff` and
`duplicate` through `groups.lineage`, so groups follow). On this machine only: `wait`, `run`, `attach`, `continue`,
`brief`, `transcript --around`/`--tool`, `search`, `grep`, `recent`, `put`, `uploads`, `outbox`, `models` (listing),
`revive` without REF, `symbols`, `hook install` and `doctor`. Run by an agent, `send`, `put`, `kill`, `name`,
the `group` operations and `sweep --yes` take from the agent's limits of 9.4, shared with its fleet tools.

Commands are contributed through `core.cli` (section 17); `orberad` itself boots the contributors and imports a command's
module only when that command runs. A plugin may take any free word as a top-level command besides its own id (the
`command-bridge` plugin takes `ask`); core contributes first, so a base command always wins, and a name taken already
makes the later plugin fail to start (`core.cli` is keyed by `name`). The plugin's README names its words. Commands marked `inside_agent="refuse"` (`web pair`, `web revoke`, `kill` of an
agent the caller did not start) exit 3 with `inside_agent` when `rails.cli_actor()` is an agent.
`inside_agent` refusal applies to `web serve --setup`, `web pair`, `web restart`, `web revoke` and every `web login`
subcommand but `list`, and to `plugin add enable disable update rollback remove sync push`. A failed git call is exit 1,
code `git`.

A command target has `configure(parser)` and `run(args, out) -> int`; `args` holds what `configure` declared plus `json`
(whether `--json` was given) and `booted`. `--json` is removed from argv before parsing (everything after `--` is
text), so commands need not declare it; `args.json` is always set. `orberad kill` answered "no" at its prompt exits 1 with
code `cancelled`. In the CLI a `Denied` shows code `denied` (its own code is for the audit log only). An internal
error's traceback goes to the `orberad.cli` logger, and with `--json` only at `ORBERAD_LOG=debug` so stderr stays one JSON
object. `orberad --version --json` has `source: null` without a Project-URL "Source" in package metadata.
`orberad doctor --json` is `{"ok", "checks": [{"id","status","detail","fix"}], "boot": [...]}`. After core's checks come
those of `core.doctor_checks` (17.1), run only by `orberad doctor`, concurrently, 3 s each; one that raises, is late or
answers no `status` of `ok`/`warn`/`fail` is a `fail` line with that reason; `detail` and `fix` are cut to one line of
300 characters, and `fix` is only shown. A failed plugin is `fail`
(exit 1), a skipped one `warn`, a disabled one `ok`.

---

## 16. Fixture backend [available]

A drop-in `Backend` (11.4) with a generated, deterministic fleet, so the whole web UI can be built and tested with
nothing else running. Started with one command:

```
orberad web serve --fixture [--hostile] [--seed N] [--clock manual|real] [--speed F] [--port P] [--crowd N]
```

Titles and texts are ordinary ones. `--hostile` puts markup, very long lines and control characters into some of them,
for tests: the same agents, keys, states, groups and numbers. `FixtureBackend` and `build()` are hostile by default, and
`testing.web.ServerProcess` adds `--hostile` to a `--fixture` server unless told `clean=True`.

Seed `-1` gives an empty fleet (hosts only). `--crowd N` adds N more quiet agents (idle, seen as done, a few working),
the same for the same seed, on `box1` and `box2`, in the two groups and in none; every fifth has a subagent.

It prints the URL and a pairing link like a normal start (pairing and sessions are real; only the backend is fake).

- **Data** (seed 0 by default; every name neutral): hosts `box1` (this machine), `box2` (up), `box3` (stale with an
  error); groups `g-demo-project` and `g-docs` with two projects (one with a master) and a layout; 19 agents of
  kinds `claude`, `codex`, `opencode` and `fake` covering every state and display word: a permission prompt with three
  options, a single question, a multi-select question, a several-part question, limited with a reset time, error,
  background work, dead, unseen done, pinned, marked, two subagents under one parent, a handoff pair; transcripts with
  tool calls, a diff, a long turn over the text cap, thinking, every marker; outbox files; two workspaces; a timeline
  over the last two days, four of whose `agent.sent` events are messages between two agents in the
  last half hour (`agent_refs()` `stream` → `parent` three times, one back; `from` and `hop` as above); settings schemas for `core` and one sample plugin. Paths look like `/home/alice/src/demo-project`.
- **Clock**: `FakeClock` starting at `1_900_000_000`. `--clock manual` (default under tests) moves only through the
  step route; `--clock real` follows wall time times `--speed`.
- **Scenario**: a seeded list of timed changes applied as virtual time passes: an agent streams a reply in chunks, an
  agent moves working → needs_permission → working → done, a new agent appears, `box2` goes down and up, a group is
  renamed. Each change goes through the bus, so SSE frames are the real ones.
- **Plugins** (`core.plugins`, feature `plugins`): `web.fixture.plugins.FixtureManager` is the `Manager` of 19.13 over an
  installation in memory, so jobs, notices, rows, the viewer's view and refusals are the real code. It holds `forecast`
  (on, from git, has settings, an earlier version and an update), `lamps` (restart needed), `broken` (failed),
  `extender` (skipped: requires `broken`), `needs` (blocked: requires `homebox`, which the made-up index offers), `cron`
  (needs-sync), `nixed` (from `[plugins] paths`, off), `twice` (conflict) and `notes` (missing program). A job takes
  0.3 s; fetching `https://.../orberad-NAME.git` shows the plugin NAME; a restart changes the backend's `epoch`; of the
  other machines `box2` answers and `box3` does not.
  Beside these it lists the trees that the fixture server's own loader found through `[plugins] paths` (so
  `testing.plugins.fixture_server(tree)` shows the plugin under test): as the real server lists them
  (`source.kind: "config"`), with the loader's state, the reason from the boot report, `has_settings` and the
  manifest. They are only shown: enable, disable, remove, update check and rollback of one answer 400
  `bad_request`, "<id> comes from [plugins] paths; the fixture server only shows it". One with the id of a made-up
  plugin is listed in its place.
- **Actions** behave plausibly and deterministically: `send` adds the user turn, sets working, and after 2 virtual
  seconds streams `reply: <text>` in 3 chunks then sets done; `answer` resolves the prompt; `kill` sets dead; `start`
  adds a working card; `upload` keeps byte counts only (at most 10 MB per file); group and project operations of
  section 9 and workspace writes are applied in memory with revision checks; refusals use the real rails codes. The
  Handoff, duplicate, revive, delete, search, sessions, dismiss, the model switch and `screen` with `fit` work;
  kinds `claude` and `codex` can resume, a handoff's new agent says in its first turn whether the conversation came
  along, the hosts carry a board group and number (`box3` is `agentless` and not interactive), the agent of the single question has a terminal attached (no fit),
  and three past sessions have no record. The
  fixture does not apply grouping rules to newly started agents (`source: "manual"`), and a project master is not
  cleared when that agent dies.
- **Control routes** (only in fixture mode; owner role, CSRF checked; under the fixture's own namespace):
  `POST /api/x/fixture/step {"seconds"?: float, "steps"?: int}` → `{"now", "applied": [str]}`;
  `POST /api/x/fixture/reset {"seed"?: int}` → `{"now"}`; `GET /api/x/fixture/state` → `{"now", "seed", "pending"}`;
  `POST /api/x/fixture/fault {"method": str, "error": "500"|"timeout"|"stale", "count"?: 1}` → `{"armed": {...}}`: the
  next `count` calls of that Backend method fail so (500 `internal`, 504 `timeout`, 409 `stale`);
  `POST /api/x/fixture/host {"host": str, "up": bool}` → `{"now", "host", "up"}` takes a machine down or brings it
  back (not `box1`); until a reset the scenario leaves that machine alone;
  `POST /api/x/fixture/plugins-safe {"safe": bool}` → `{"safe"}` puts the plugins into safe mode or out of it;
  `POST /api/x/fixture/plugins-job {"seconds"?: 0..60, "fail"?: code}` → `{"seconds", "fail"}` says how long the next
  plugin jobs take and whether they fail with that code (no arguments: as at the start);
  `POST /api/x/fixture/message {"from": ref, "to": ref}` → `{"now", "ts"}` is a message between two agents: a stamped
  user turn in `to` (`[orberad-message from=<from> hop=1/3]` and a neutral line), `to` set working as a send does, and
  `agent.sent` with `from` and `hop: 1` published and kept in the timeline;
  `POST /api/x/fixture/streams/drop {}` → `{"dropped": n}` ends every event stream. Each of `steps` emits one scenario
  event, also past the scenario's end (then `agent.changed` of the working agent), so the frame ring can be overflowed.
- **Python**: `orberad.web.fixture.FixtureBackend(seed=0, clock=None,
  crowd=0, hostile=True)` with `step(seconds)`, `calls` (list of
  `(method, args)` for assertions). `orberad.web.fixture.agent_refs() -> dict[str, str]` gives the agents of any
  seed but `-1` by what they are for; tests use it and never write a key down: `stream` (working, a story runs on it),
  `permission`, `question`, `multiselect`, `form`, `limit`, `error`, `background`, `dead`, `unseen` (done, with outbox
  files and an over-long turn), `handoff`, `marked` (idle, marked done by hand), `parent`, `subagent`, `subagent2`, `stale` (on the
  host that is down), `hostile` (markup in every text), `long` (300 turns), `plugin` (has the sample card field).

---

## 17. Core extension points

### 17.1 Server-side item types [available as declarations]

```python
# file: src/orberad/kernel/contrib.py  (second part, same file as 4.8)
@dataclass(frozen=True)
class Policy:
    role: str = "owner"
    human: bool = False
    rate: str | None = None
    audit: str | None = None
    csrf: bool = True
    body: str = "json"
    max_body: int = 1_048_576
    stream: bool = False
    setup_ok: bool = False
    step_up: bool = False
    own_rate: bool = False
    audit_text: bool = True
    audit_target: str | None = None


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    handler: Callable[..., Any]
    policy: Policy
    doc: str = ""


@dataclass(frozen=True)
class CliCommand:
    name: str                         # "web", "new", "<plugin>"
    help: str
    target: str                       # lazy "package.module:object" with configure(parser) and run(args, out) -> int
    inside_agent: str = "allow"       # "allow" | "refuse"


@dataclass(frozen=True)
class PanelType:
    type: str
    check: Callable[[dict[str, Any]], dict[str, Any]]   # validate/normalise a panel state; raise ValueError


@dataclass(frozen=True)
class CardField:
    id: str                           # stored under card.x.<id>
    fn: Callable[[Any], dict[str, Any] | None]          # fn(Agent) -> small dict; cached by record rev
    budget_ms: int = 20               # over budget: skipped for that card and logged
    # a bus event of the owner ("<owner>.*"): its data["refs"] (all when absent) are computed
    # again and sent as changed cards
    refresh: str | None = None


@dataclass(frozen=True)
class DoctorCheck:
    id: str                           # "<owner>.<name>"
    # run() -> {"status": "ok" | "warn" | "fail", "detail": str, "fix": str}; 3 s, only by
    # `orberad doctor`; fix is shown as text, never run
    run: Callable[[], dict[str, Any]]


@dataclass(frozen=True)
class HostField:
    id: str                           # stored under HostRow.x.<id>; a plugin's is its id or starts with "<id>."
    fn: Callable[[Any, Any], dict[str, Any] | None]     # fn(HostConf, HostRow) -> small dict
    budget_ms: int = 20               # over budget: skipped for that row and logged


@dataclass(frozen=True)
class LaunchSettings:
    id: str                           # "<owner>.<name>"
    kind: str                         # the harness kind whose settings file it adds to
    # settings(LaunchSpec) -> top-level keys for the file, or None; only keys the harness names
    # in plugin_settings_keys are kept
    settings: Callable[[Any], dict[str, Any] | None]
    budget_ms: int = 50               # over budget or raising: skipped for that start and logged


@dataclass(frozen=True)
class RefResolver:
    prefix: str                       # "job" for "@job:<id>"
    # id -> {"label", "instruction", "text"?}; one with a parameter `target` is also told the agent
    # the message goes to, {"ref", "host"}
    resolve: Callable[..., dict[str, Any]]


@dataclass(frozen=True)
class SettingsSchema:
    owner: str
    scope: str                        # "server" | "device"
    schema: dict[str, Any]            # JSON schema object; per property: "default", "x-secret", "x-restart", "x-file-only" (config files only, 11.4)


@dataclass(frozen=True)
class Worker:
    id: str
    run: Callable[[Any], None]        # run(stop: threading.Event); returns when stop is set (loop) or after one pass (every)
    every: float | None = None        # seconds between passes; None = run once as a loop
    when: str = "always"              # "always" | "watched" (only while a browser stream is open)


@dataclass(frozen=True)
class McpTool:
    name: str                         # "fleet_*" for core, "<plugin>_*" for plugins
    schema: dict[str, Any]            # JSON schema of the arguments
    handler: Callable[[dict[str, Any], Any], dict[str, Any]]   # handler(args, caller: mcp.identity.Caller)
    rails: str = "read"               # rails action checked before the handler
    description: str = ""


@dataclass(frozen=True)
class NotifyKind:
    id: str
    title: str
    default: bool = True


@dataclass(frozen=True)
class NotifyChannel:
    id: str
    send: Callable[[dict[str, Any], dict[str, Any]], None]    # send(note, target); a channel can never answer a prompt
    per_device: bool = False  # one call per device; otherwise one call per note


@dataclass(frozen=True)
class TimelineKind:
    type: str                         # "x.<plugin>.<name>"
    fields: dict[str, Any]            # JSON schema of data
    glyph: str = "·"
    retention: str = "normal"         # "short" | "normal" | "long"


# What AssetBundle.permissions may name (Permissions-Policy features).
BROWSER_FEATURES = (
    "accelerometer", "camera", "display-capture", "geolocation", "gyroscope", "hid", "magnetometer",
    "microphone", "midi", "serial", "usb", "xr-spatial-tracking",
)


@dataclass(frozen=True)
class AssetBundle:
    owner: str
    directory: str                    # absolute path of the files
    entries: tuple[str, ...] = ()     # entry modules relative to directory
    surface: str = "app"              # "app" | "login" | "<plugin page id>"
    css: tuple[str, ...] = ()
    precache: bool = False
    permissions: tuple[str, ...] = ()  # browser features the page of the surface may use


@dataclass(frozen=True)
class AgentAction:
    id: str
    label: str
    applies: Callable[[Any], bool]    # applies(Card)
    run: Callable[[Any, Any], dict[str, Any]]           # run(Card, Actor) on the server
    rails: str = "send"
    zone: str | None = None


@dataclass(frozen=True)
class NodeOp:
    op: str
    handler: Callable[[dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class ProjectSource:
    id: str
    list: Callable[[str], list[dict[str, Any]]]         # list(host) -> [{"name", "path"}]


@dataclass(frozen=True)
class GroupRule:
    type: str
    match: Callable[[Any, dict[str, Any]], bool]        # match(Agent, rule)
    schema: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AttachOpener:
    id: str
    command: Callable[[Any], list[str]]                 # command(Agent) -> argv


@dataclass(frozen=True)
class FilterField:
    name: str                         # "host:", "kind:", ...
    values: Callable[[], list[str]] | None = None


@dataclass(frozen=True)
class Theme:
    id: str
    label: str
    css: str                          # path relative to the owner's asset bundle
    kind: str = "scheme"              # "scheme" (brightness: light, dark) | "look" (a design)
    extra: tuple[str, ...] = ()       # look: more files for both brightnesses, after css
    light: tuple[str, ...] = ()       # look: files only while the page is light
    dark: tuple[str, ...] = ()        # look: files only while the page is dark


@dataclass(frozen=True)
class StartSource:
    id: str
    label: str
    options: Callable[[dict[str, Any]], list[dict[str, Any]]]


@dataclass(frozen=True)
class GroupField:
    id: str                           # stored under group.x.<id>
    schema: dict[str, Any]


@dataclass(frozen=True)
class SseEvent:
    name: str                         # bus event name "<plugin>.<name>"; sent to browsers as "x.<plugin>.<name>"
    scope: str = "all"                # "all" | "watched" (only streams watching event.scope)
    project: Callable[[Any], dict[str, Any] | None] | None = None   # event -> frame data (None = drop)
    role: str = "viewer"              # "viewer" | "owner" (only streams of owner devices)


@dataclass(frozen=True)
class PersonChannel:
    id: str  # "<plugin>.<name>": a chat through which the owner reads and answers prompts
    title: str  # shown on the Devices page and in notes


@dataclass(frozen=True)
class RateCategory:
    name: str
    per_minute: int


class Transport(Protocol):
    id: str

    def run(self, host: Any, argv: list[str], *, input: bytes | None = None,
            timeout: float = 20.0) -> tuple[int, bytes, bytes]: ...


# (name, item type or None for JS-only/duck-typed items, key)
CORE_POINTS: tuple[tuple[str, type | None, str | tuple[str, ...] | None], ...] = (
    ("core.routes", Route, ("method", "path")),
    ("core.cli", CliCommand, "name"),
    ("core.panel_types", PanelType, "type"),
    ("core.card_fields", CardField, "id"),
    ("core.launch_settings", LaunchSettings, "id"),
    ("core.host_fields", HostField, "id"),
    ("core.doctor_checks", DoctorCheck, "id"),
    ("core.refs", RefResolver, "prefix"),
    ("core.settings", SettingsSchema, ("owner", "scope")),
    ("core.workers", Worker, "id"),
    ("core.mcp_tools", McpTool, "name"),
    ("core.notify_kinds", NotifyKind, "id"),
    ("core.notify_channels", NotifyChannel, "id"),
    ("core.timeline_kinds", TimelineKind, "type"),
    ("core.assets", AssetBundle, ("owner", "surface")),
    ("core.agent_actions", AgentAction, "id"),
    ("core.node_ops", NodeOp, "op"),
    ("core.harnesses", None, "id"),
    ("core.transports", None, "id"),
    ("core.project_sources", ProjectSource, "id"),
    ("core.group_rules", GroupRule, "type"),
    ("core.attach_openers", AttachOpener, "id"),
    ("core.filter_fields", FilterField, "name"),
    ("core.themes", Theme, "id"),
    ("core.start_sources", StartSource, "id"),
    ("core.login_providers", None, "id"),
    ("core.group_fields", GroupField, "id"),
    ("core.sse_events", SseEvent, "name"),
    ("core.rate_limits", RateCategory, "name"),
    ("core.person_channels", PersonChannel, "id"),
)
```

`core.refs` [available]: the real backend resolves the references in a person's message (`POST /api/agents/{ref}/send`
from a device, or any `send` by a person) once, on the machine whose web server has the plugins, before the message
goes to the agent (`web.refs.Refs`). A reference is `@<prefix>:<id>` (prefix `[a-z][a-z0-9-]{0,39}`, id
`[A-Za-z0-9_.:/-]{1,128}` without trailing punctuation) of a registered prefix; at most 5 different ones per message
are resolved, concurrently, each within 2 s. The message is sent unchanged, followed by a note that what follows is
data added by Orberad from its plugins, not the person's words, and per reference one line `@p:id (label):
instruction` (label 120, instruction 300 characters, one line) and, when the resolver gives `text`, at most 4000
characters of it between `<data of @p:id>` and `</data of @p:id>`. A resolver that raises, answers no dict or is late
leaves its token as it is; the answer's `refs.failed` tells the person. Since 1.15 a resolver with a parameter
named `target` beside the id is called `resolve(id, target={"ref": "host/key", "host": name})`, the agent the message goes
to (its machine may be another one than this); which form a resolver has is read once, on its first use, also
through `lazy`. A first parameter of that name is the id, and one filled by `functools.partial` stays as it is.
Messages of agents and plugins are never expanded; the fixture backend does not expand.

Validators defined with the points: `core.routes` refuses `own_rate` without a category besides `post`, and a plugin route outside `/api/x/<owner>/` and `/x/<owner>/`;
`core.mcp_tools` refuses a plugin tool not named `<owner>_*`; `core.timeline_kinds` refuses a plugin type not named
`x.<owner>.*`; `core.sse_events` refuses names not starting with `<owner>.` and a `role` other than `viewer` or `owner` (for core too); `core.card_fields` refuses a plugin's `refresh` not named `<owner>.*`; `core.host_fields` refuses the ids `status` and `bad` and a plugin's id other than `<owner>` or `<owner>.*`; `core.doctor_checks` refuses a plugin id not named `<owner>.*`; `core.launch_settings` refuses a plugin id not named `<owner>.*`; `core.node_ops` refuses a plugin op not
named `<owner>.<op>` (core's `groups.view` and `groups.apply` are free); `core.transports` items need `id` and `run`;
`core.harnesses` and `core.login_providers` check the Protocol attributes (`id`, `label`, the methods). These name
rules apply to plugin contributions only; core is exempt. `core.group_rules` matchers run inside `try`; an exception
is "no match". `core.mcp_tools` handlers receive `mcp.identity.Caller` (`.actor .ref .record .cancelled`), not an
`Actor`. Nothing reads the server-side `core.agent_actions` yet: no terminal interface shows those items (the web page
reads the JavaScript point of the same name, 17.2).

### 17.2 JS points [available]

All of them are defined and take contributions. The front end reads `core.pages`, `core.panels` and `core.badges` (place
`card`) and `core.agent_actions` (through the menus' helper) today; what the others hold is not shown yet.

| Point | Item | Key |
|---|---|---|
| `core.pages` | `{id, title, icon, key, route, section, order?, gate?, count?, load: () => Promise<ViewFactory>}` (`icon`: see **Icons** below); drives rail, More > Pages, keyboard help and the phone grid. Where two pages have the same `icon`, the later one carries the first letter of its `title`. `count(state) -> number` (the store's snapshot) is drawn as a pill beside the page's entry in the rail and in More > Pages (`99+` above 99, nothing for 0); it is called again when the fleet, the session or the route changes and (since sdk 1.9.0) when a plugin's own `x.` slice does, at most once a frame, in the open More sheet too; it must be cheap and pure, and one that throws counts 0 and is logged | `id` |
| `core.panels` | `{type, title, icon, multiple, defaultState, load, fleetView?: {label, order?}}` (see **Views of the fleet** below); an unknown type in a saved layout is kept and shown as "plugin missing" | `type` |
| `core.badges` | `{id, place: 'card'\|'node'\|'chat'\|'host', order?, render(card) => {glyph, text, tone, label?}\|null}`; `glyph` names a symbol of `/static/icons.svg` or is text of at most 2 characters; `host`: `render(hostRow)` (see **Badges** below) | `id` |
| `core.drag_kinds` | `{id, token: '@job:', preview(payload)}` (see **Drags**, section 14, for what a message box takes) | `id` |
| `core.drop_targets` | `{id, accepts(kind), zone, drop(payload, ctx)}` | `id` |
| `core.graph_controls` | `{id, label, icon?, order?, pressed?(), hidden?(), run(event)}` (see **Graph controls** below) | `id` |
| `core.graph_layers` | `{id, z, mount?, frame, destroy?, hit?, tap?, hover?, shape?}` (see **Graph layers** below) | `id` |
| `core.chat_slots` | `{id, place: 'header'\|'banner'\|'composer-action'\|'composer-top'\|'prompt-action'\|'tab'\|'turn-action', order?, mount(el, ctx) => {update(card), destroy()}}` | `id` |
| `core.rail_sections` | `{id, title, order?, mount(el, ctx) => {update(), destroy()}}` (see **Sections** below) | `id` |
| `core.group_sections` | `{id, title (text or (ctx) => text), order?, mount(el, ctx) => {update(ctx), destroy()}}` (see **Sections** below) | `id` |
| `core.shell_slots` | `{id, place: 'status', order?, mount(el, ctx) => {update(), destroy()}}` (see **Status place** below) | `id` |
| `core.docks` | `{id, title, icon, key?, order?, load: () => Promise<ViewFactory>}` (see **Docks** below) | `id` |
| `core.agent_actions` | `{id, label, applies(card, ctx), run(card, sdk, ctx), icon?, group?, order?, danger?, many?, surfaces?, confirm?, zone?}` (mirrors the server item) | `id` |
| `core.filter_fields` | `{name, values?(), match(card, value)}` | `name` |
| `core.commands` | `{id, label, keys?, scope, count?, palette?, args?, group?, order?, when?(ctx), run(ctx, arg?)}` | `id` |
| `core.themes` | `{id, label, css, kind?, extra?, light?, dark?, graph?}` (see **Looks** below) | `id` |
| `core.workspace_templates` | `{id, label, order?, build(ctx) => root \| null}`, `ctx = {sdk, current: Workspace \| null, rand}`: what a new workspace starts as (a root of section 9.6; `null` is empty). The base has `empty` and `copy` | `id` |
| `core.group_actions` | `{id, label, kind: 'group'\|'project', applies(target, ctx), run(target, sdk, ctx), icon?, order?, danger?, zone?: 'quick', confirm?}` | `id` |

**Badges.** The place `card` draws on the cards of the list and the inbox, `host` on the tiles of the machines
(`render(hostRow)`, whose `x` holds what `core.host_fields` said). A render that returns no object, or one with
neither `glyph` nor `text`, draws nothing; other values than texts (`text` may be a number) are left out. A `text`
longer than 14 characters ends with an ellipsis and is said whole in the tooltip; on a card the title gives way
before the badges do.

A badge is drawn again when its card or machine changes. One that shows something else (data the plugin keeps in
the page) asks with `sdk.badges.refresh(refs?)`: the base draws the badges again in the next frame, once however
often it was asked, and tells the local event `badges.refresh {refs?}` (`refs` absent: all). `CardField.refresh`
is the way for data of the server.

**Sections.** A `core.rail_sections` item is a part of the desktop's sidebar, the column of the agent list: below the
list and its foot, under a heading that says `title`, in the order of `order` (100 without one). `ctx = {sdk, phone}`;
`phone` is always false here, because a phone shows none. Each list that is shown mounts its own (the Agents page's
and a list pane of a workspace), and the Graph view of the Agents page, which has no list, has none. `update()` is
called after the mount and when the fleet or the session changes; `destroy()` when the list goes or the screen becomes
a phone's. A section whose `el` stays empty is not shown; all of them together take at most two fifths of the column
and scroll. One that throws says so in its place, as a chat slot does.

A `core.group_sections` item is a part of a group on the page of the groups, mounted in the group's row and once more
in the row of each of its projects: `ctx = {group, project?, sdk, phone}` (`group` a `GroupRow`, `project` a
`Project`, absent for the group itself). Since sdk 1.9.0 `title` may be a function of that `ctx` (the group's part and
a project's can be named apart); it is asked again with every `update`. A section that has nothing for a project leaves `el` empty there. It stays
mounted while the page draws itself again, and `update(ctx)` then gets the new `ctx`; `destroy()` when its group or
project, or the page, is gone.

**Status place.** A `core.shell_slots` item with `place: 'status'` is on every page of the shell: at the foot of
the icon rail on a wide screen, in a thin bar above the ribbon on a phone (and above the keyboard). Items stand in
the order of `order` (100 without one). `ctx = {sdk, phone}`. An item whose `el` is empty, or holds only `hidden`
elements, takes no room, and nor does the place while all are; the base draws no padding or line until an element
is shown, so show and hide with `hidden`, not by CSS alone. The rail's column is 56 px wide (about 48 usable): draw
something small there when `phone` is false (a `.btn` gets narrow padding there). `mount` runs once, and again (after `destroy`) when the screen changes
between wide and phone, so keep what must live on (a recording) outside the view. `update()` follows the mount and is
called when the fleet, the session or the route changes. One that throws says so in its place.

**Docks.** A `core.docks` item is a view that stands beside every page. One is open at a time. On a wide screen each
has an edge tab (`icon`, see **Icons**) in a 40 px strip at the right; opening it puts the view in a region between
the page and the strip, under a head with `title` and a close button. The page keeps working and is told its new size
(its boxes change, and `window` gets a `resize`). The handle at the region's left edge sets the width with pointer or
arrow keys, 280 to 720 px (less where the page would get under 480; on a window under 1280 px the columns of the Agents page and the
Inbox are narrower while a dock is open), kept in `localStorage` `orberad.dock.width`; which
dock is open is kept per tab in `sessionStorage` `orberad.dock`. On a phone there are no tabs: the docks are listed with
the pages in the More sheet, and one opens as the page `/app/dock/<id>`, which Back closes (on a wide screen that
address opens the dock beside the page instead). `key` (as of a command: `'c'`, `'g c'`) opens and closes it; the
command `dock.<id>` does so from the palette, under the dock's `id`, and so does the local event `shell.dock {id}`.
Escape is left to the page.

`load()` gives a `ViewFactory`, called as `factory(el, {route}, api)` with `api = {sdk, id, setState, close()}`; the
`focus()` of its answer is called when the person opens the dock, not when a reload restores it; `update({route})`
follows navigation; `destroy()` when the dock is closed, another is opened or the page goes. `route` and
`sdk.nav.current()` are the route of the page behind the dock, also on a phone, so a view can tell what the person
is looking at; `sdk.nav.go` from a phone's dock leaves the dock for that page. A view fills its region edge to edge
and sets its own padding. A `load` or factory that throws or rejects says "Could not open <title>." in the region,
which closes as ever.

**Views of the fleet.** A panel with `fleetView` is a view of the Agents page beside the list and the graph. The
page's switch offers `list`, `graph`, then these (the list's head has one button, a menu of them, where there are
any) by `order` (100 without one), under `label`;
`ui.view` of the store may hold such a panel's `type`. The view is mounted as the graph is: once, when first chosen,
in the pane with the filter bar, the chat lying over it as a drawer. Its `state` is `{selected, cover}` (the agent
whose chat is open, and the width in px that the drawer covers); its `api` has `surface: 'fleet'` and
`open(ref, {turn?}?)`, which opens that agent in the drawer (`/app/agents/<ref>`). The filter's text reaches it as the
local event `filter.set {page: 'agents', text}`. On a phone the ribbon's view button goes through all of them in that
order; the key `g v` still goes between list and graph. A panel of `type` `list`, `graph` or `chat` is not taken. A
view that throws is logged and passed over.

**Group actions** act on a group (a `GroupRow`; never the Ungrouped circle) or on a project (a `Project`), in the list,
in the graph and on the page of the groups. `ctx = {surface: 'list'|'graph'|'groups-page', role, features, via, event,
members: [Card]}`. An item with `zone: 'quick'` is also offered as a place to drop on while something is dragged; so is
an agent action with `zone: 'quick'`.

**Graph layers.** A layer draws in the graph and may steer it. Only `id`, `z` and `frame` are required:

```js
{ id, z,
  mount?(ctx), frame(ctx), destroy?(ctx),
  hit?(ctx, x, y, {purpose, exclude?}) -> {kind, id} | null,
  tap?(ctx, found, event), hover?(ctx, found | null, event),
  shape?(ctx, gid) -> {x, y, w, h} | null,
  picture?(ctx, gid) -> SVGElement[] }
```

`mount(ctx)` runs once for each graph, `frame(ctx)` whenever its model or camera changed, on every animation frame while
something is still moving, on each pointer move of a drag and once after it ends, and after `ctx.paint()`.
`destroy(ctx)` runs once when the graph ends, before its elements are removed: a layer ends its listeners, timers and
subscriptions there and takes its own elements away. A graph panel is `multiple`, so a layer is mounted once for each.
What a layer function throws is logged and passed over, as is an answer of the wrong shape; all are called
synchronously, and a returned promise is not awaited.

`ctx` is one object per layer and graph, the same in every call:

| Member | Meaning |
|---|---|
| `g` | the layer's own `<g>` inside the camera's transform, the layers stacked by `z` |
| `model`, `camera: {x, y, k}`, `phone`, `reduced`, `sdk`, `now`, `select(ref)`, `open(ref)` | what is drawn (read only), how it is looked at, and the frame's time; `ctx.view` is private |
| `el` | the graph's root, `position: relative`; a layer may append absolutely positioned HTML children of its own (a panel, letters) and removes them in `destroy` |
| `size(): {w, h}` | the drawing's size in CSS px, what the camera maps into |
| `paint()` | one more `frame` on the next animation frame (once however often it is called); the graph controls are read again too |
| `setCamera({x, y, k})` | as the base's own pan and zoom: `k` kept in the zoom's limits, stored, repainted, and no longer "fitted" |
| `fit(gids?)` | fit every group, or only these, leaving the insets free; a fit of all stays "fitted" (it fits again on resize), as the Fit button does |
| `inset(id, {left?, right?, top?, bottom?} \| null)` | room in px that an overlay of the layer covers; fit and reveal leave it free. Per side the largest of all insets counts, the legend's and the chat drawer's included. `null` removes it |
| `grabKeys(fn): () => void` | see below |
| `claimGroups(on)` | see below |
| `groupBox(gid): {x, y, w, h} \| null` | the box of a group in world units, centre `x`, `y`: the answer of the highest layer's `shape`, else that of the circle |
| `anchor(ref): {id, kind, x, y, rad} \| null` | where agent `ref` is drawn: its node (`kind` `'agent'`), the rhombus it is master of or folded into (`'project'`), or the folded circle that holds it (`'group'`, `rad` its radius); `null` when it is not in the graph |
| `free(): {left, top, right, bottom}` | the part of the drawing, in its own px, that no overlay of the base and no inset covers |
| `drag` | the drag of the graph, or `null`; see below |
| `armed` | `{kind: 'group' \| 'project', id}`, frozen: what a double tap has armed, so that the next touch moves it; else `null`. A `frame` follows each change |

What a layer asked for (insets, the key grab, a claim) ends with the graph, and the members that act do nothing after
`destroy`. `inset` does not fit by itself: call `fit()` after it where that is wanted.

**The model.** `ctx.model` is what is drawn, with the places of the latest frame; a layer reads it and changes nothing
of it (`ctx.view` is private and may change at any time):

```js
/** @typedef {{circles: Map<string, {id, name, x, y, r, folded, ungrouped, empty, dim, colour,
 *     count, temp}>,
 *   nodes: Map<string, {id, ref, card, gid, sub, dim, x, y, rad}>,
 *   projects: Map<string, {id, name, gid, master: string|null, folded, dim, x, y, rad}>,
 *   links: {from, to, gid, kind: 'sub'|'project'}[]}} GraphModel   // world units */
```

`circles` are the groups (the ungrouped agents have one too, `__none`), `nodes` the agents drawn on their own, by ref,
`projects` the rhombi by project id (`master` is the ref of the agent drawn as one), `links` go from a node to a node or
a rhombus. A circle's `count` is the number of its agents without sub-agents, which the base writes behind the name of a
folded one ("name · 7"); `temp` marks a group that is still being created (drawn dashed). Fields not named here are private. The places are set before each `frame`; in `mount` they may be absent.

**Hits.** `x`, `y` are world coordinates; the layer with the highest `z` is asked first. `purpose` is `'press'` (a
pointer goes down, taps and hovers included), `'drop'` (something dragged is over the point; `exclude` is the id of a
dragged group) or `'menu'`. The kinds `'agent'`, `'project'`, `'group'` are the base's and name something of the model,
`{kind: 'empty'}` says that nothing is here and no lower layer is asked, `null` asks the next one. An id that the model
does not have counts as `null`. The base's `circles` answer a press on their ring (12 px on the screen) and a drop or a
menu on their disc (a menu on the ring too); `labels` answer a press or a menu on a name. So a layer that draws groups
in another shape answers `'group'` where its shape is, and `'empty'` in its gaps. A drop looks for agents and projects
itself and asks the layers for a group only. A layer below the base's circles (`z` < 10) is asked after them.

**A layer's own things.** Any other `kind` is the layer's own. It counts for a press only if the layer has `tap`, and
for the pointer over it only if it has `hover`; else it is passed over. A press on it that moves pans, as on empty
ground (with Ctrl or Meta it draws a box): it drags nothing. A press and release without moving calls `tap(ctx, found,
event)` with the object that `hit` answered, and selects, clears and fits nothing. `hover(ctx, found, event)` is called
for a mouse or pen without buttons when the thing under it changes, with `null` when it leaves, at most once a frame.

**Shapes and claims.** `shape(ctx, gid)` answers the box a group takes when this layer draws it; the graph's fit uses
it in place of the circle's. It should be worked out from `ctx.model`, as the first fit may come before the first
`frame`. While a layer claims the groups (`claimGroups(true)`), the base draws no disc (the badge with the count of a
folded circle stays, it is a button), no group name and no dashed circle for a new group: the claimer draws all three.
The same holds for what is dragged: the picture under the pointer is made of the base's elements, and `picture(ctx,
gid)` of the layer that claims (the latest) adds its own for a dragged group, SVG elements in world units, copied and
drawn under the rest; `groupBox` gives the picture its size. The copy lies outside the graph's `<svg>`,
so styles must not depend on an ancestor there.
With several claimers the latest is named in a console warning with the one before; the base draws again when all have
let go.

**The drag.** While something of the graph is dragged, `ctx.drag` is a fresh frozen object in each frame:

```js
{ kind: 'agent' | 'agents' | 'group' | 'project', ids: string[],  // the dragged agents; [] for a group or project
  gid: string | null,                    // the group it comes from (the group itself for 'group')
  at: {x, y},                            // the pointer, world units
  target: {kind, id} | null,             // what a drop would hit
  op: string | null,                     // what it would do: 'set', 'auto', 'keep', 'new-group', 'merge', 'layout',
                                         // 'new-project', 'project-add', 'project-remove', 'project-move',
                                         // 'project-layout', 'project-new-group'
  ghost: {x, y, r} | null }              // where a new group would be, also while its name is asked
```

It stays while the name of a new group is asked and is `null` after it is created or given up. A layer cannot change
what a drop does: that is decided by `hit` and the base's rules.

**Grabbing the keys.** While `grabKeys(fn)` holds, every `keydown` and `keyup` that the commands would look at (not
while typing in a field, not under a dialog, not on a touch-only device, and none with Ctrl, Meta or Alt) goes to `fn`
first, a bare Shift included. `fn` returns `true` to take it: no command runs and the browser does nothing with it.
Escape is offered like any key, and ends the grab when `fn` does not take it, so that a mode can always be left. There
is one grab at a time for the page. It ends by the returned function, or else `fn(null)` tells its holder once: another
grab replaced it, Escape was not taken, the graph's pane lost the key focus, or the graph ended.

**Graph controls.** A switch or a button of a plugin for the graph. On a wide screen it stands after the base's buttons in
the graph's toolbar, on a phone in the Graph section of the More sheet; `label` is its name, `icon` as above (without
one the button shows the label), lower `order` first. With `pressed()` it is a switch (`aria-pressed`, a checkbox in the
sheet); `hidden() === true` leaves it out. Both are called often (whenever the graph paints its controls, after `run`
and after a layer's `ctx.paint()`), so they must be cheap. `run(event)` may return a promise; the controls are read again
when it has finished.

**Looks.** A theme of `kind` `'look'` is a second design, chosen beside light and dark. Its Python `Theme` is what
installs it: `css`, then `extra` for both brightnesses, then `light` or `dark`, all files of the owner's own asset
bundle (a missing one is logged and left out; without `css` the whole look is). Do not list them in the bundle's `css`,
which is always applied. The app's page links them after the base's sheets with `data-look`, `data-label`, `data-scheme`
`blocking="render"` and `disabled`, so that a look that is not chosen is not fetched; the login page and a plugin's
own page have none. `shell/theme.js` switches on the sheets of the chosen look, before the first paint and again when
the brightness changes; the first paint waits for them as for the base's sheets (in a browser that knows `blocking`;
Firefox paints the base design until they have come). The choice is `<html data-look>` (`"base"` for none) and `localStorage` `orberad.look`; a stored look that is not
installed is forgotten, and a page opened with `?look=base` shows the base once without forgetting. Where a look is
installed, the About dialog and the More sheet of a phone have a row **Design: Base | <labels>**, the palette `look
<id>`, and the local event `shell.look {look}` chooses one. A change of look loads the page again.
`sdk.state.get().ui.look` is the look shown (read only). The id `base` is reserved.

A look's JS item (same `id`, contributed by the plugin's script) may carry the sizes its graph is drawn with:

```js
graph?: { nodeR?, subR?, rhombR?,   // drawn radii in world units (base 14, 8, 22), 4..40
          namePx?,                  // a name's size on the screen (12), 9..18
          nameMax?,                 // characters before "…" (20), 4..60
          namesFrom?,               // the camera's scale under which names hide (0.5), 0.1..4
          initialsFrom?,            // the scale from which the kind's letter shows (1.2), 0.1..4
          fitMaxK? }                // the highest scale of a fit (1.8), 0.1..4
```

A number outside its range is clamped, anything else passed over. They change what is drawn and hit, not the layout:
circles, saved places and positions are the same in every look.

**Used by looks.** These names are what a look's CSS may select. A change to one is told in the change notes of the
interface and does **not** raise MAJOR. The stable part is the tokens (the custom properties of `css/tokens.css` and
`css/themes/*.css`) and the `data-*` attributes; prefer them.

- Graph: `.graph-svg` (`k-far`, `k-big`), `.nd`, `.pj`, `.master`, `.gc`, `.disc`, `.core`, `.ring`, `.halo`,
  `.hollow`, `.kind`, `.badge`, `.name`, `.project-name`, `.circle-name`, `.count`, `.link`, `w-<word>`, `seen`, `sel`,
  `picked`, `dim`, `sub`, `tucked`, `stale`; `--g` (the colour of a group or project, on `.gc` and `.pj`) and `--host`
  (the host's colour, `var(--muted)` without one, on `.nd` and `.pj.master`, the same as their fill).
- List: `.list`, `.sec`, `.sec-head`, `.sec-swatch`, `.sec-needs`, `.card-row`, `.card[data-word]`, `.card-title`,
  `.card-meta`, `.dot`, `.badge`.
- Chat: `.chat-head`, `.chat-title`, `.chat-meta`. Rail: `.rail`, `.nav-item`, `.rail-count`. Phone: `.ribbon`,
  `.ribbon-slot`.

**Routes of a page.** The view of a `core.pages` item gets `state.route` when it is made and `update({route})` on every
navigation inside the page: `{path, page, rest, turn, query}`, the same shape `nav.current()` returns and
`nav.onChange(fn)` hands to `fn`. `path` is the address without its query, `page` the first segment after `/app`
(`"x"` for `/app/x/<id>`), `rest` the decoded part after the page's `route` (`""` when none; for `/app/x/home/loc/1`
and the route `/app/x/home` it is `loc/1`), `turn` the base's `?turn=`, and `query` `{name: value}` of every other
parameter, decoded, the last value of a name winning. `nav.go(path)` keeps a query in `path`.

**Icons.** `icon` of a `core.pages` or `core.commands` item (and whatever `ui.icon` is given) is the name of a symbol of
`/static/icons.svg`; or a text of at most 2 characters, drawn as it is; or `{url}` of an SVG file (a plain picture, not
a `<symbol>` file) in the plugin's own bundle, such as `new URL('house.svg', import.meta.url).href`. It is drawn as a
mask in the text's colour, so it has one colour. Only addresses under `/static/` of this server are taken.

**Chat slots.** `mount` gets `ctx = {ref, card(): Card|null, sdk, phone: bool, chat}`; `update(card)` is called on
every change of the card; a slot that leaves `el` empty is hidden. The place `composer-top` is above the message box
(a recording line, a live preview). The place `prompt-action` is beside the prompt of the New agent form: its `ctx` is
`{sdk, phone, chat}` without `ref` and `card`, and `update` is called once.

`ctx.chat`:

| Member | Meaning | New agent form |
|---|---|---|
| `focusComposer(): bool` | the key focus to the box | yes |
| `insert(text, {focus = true}?)` | `text` at the caret. From a slot of `composer-action`, `composer-top` and `prompt-action` it is set apart from the words around it with spaces (as a reference token); from the other places it replaces the selection as it is. `focus: false` leaves the focus where it is (no keyboard on a phone) | yes |
| `text(): {value, start, end}` | what the box holds and the selection in it; empty strings and zeros where there is no box | yes |
| `submit(via)` | what the Send button does (in the form: Start); `via` is `'click'`, `'key'` or nothing (in the form, since 1.19, a start without one is refused) | yes |
| `beforeSend(fn): () => void` | `fn()` may return a promise; the composer awaits it before it reads the box, so that a dictation can finish and insert. Returns what takes it away again | yes |
| `attach(files: [{rel, bytes, mime, name}])` | files that a plugin's server has put on the agent's machine become chips of the next message, as uploaded ones; an entry with a missing or odd field, and a `rel` that is attached already, is passed over | no |
| `openTab(id)`, `scrollToTurn(id)` | the tabs and turns of the chat | no |

Hooks of `beforeSend` run one after another, in the order they were added, all together within 30 s, for Send, Enter
and `submit`. While one is there, Send is enabled and Enter sends also with an empty box, so **add it only while there
is something to finish** (a dictation is running) and take it away afterwards; if the box is still empty then, nothing
is sent. A hook that throws, rejects or is late stops that send: the text stays in the box, the person is told, and that
hook is dropped, so that the next Send goes without it. A chat that turned to another agent meanwhile sends nothing.

**Agent actions.** `group` is `'open'|'mark'|'manage'|'plugin'|'danger'` (in this order in menus; absent: `plugin`),
`surfaces` a subset of `'menu'|'tray'|'bulk'|'chat'` (default `menu`, `chat`), `many` offers it in the bulk bar, where
`run` is called once per card, and `confirm` is a yes/no question asked before `run`. The third argument is
`ctx = {surface, role, features, via: 'click'|'key', event, sdk}`. Functions that take fewer arguments keep working.
A viewer is offered no actions.

**Commands** are what keys, the command palette and the keyboard help read. `scope` is `'global'|'list'|'inbox'|'chat'|
'graph'|'timeline'|'page:<page id>'`: a pane's scope runs only while a pane of that scope has the key focus;
`page:<id>` (an id of `core.pages`) only while the address is that page's route or below it, wherever the focus is
there. A key is answered by the pane's command first, then the page's, then a global one. `keys` are names such as `'j'`,
`'ArrowDown'` or the chord `'g i'`; `count` accepts a numeric prefix; `palette` is the word of the command palette and
`args` (`'text'|'agent'|'theme'`) what may follow it. `ctx = {sdk, scope, pane, handle, count, via: 'key'|'palette',
event}`, where `handle` is the keyboard handle that the focused view bound to its pane.

---

## 18. Versioning and changing an interface

- The interface version is `MAJOR.MINOR` (`orberad.INTERFACE_VERSION`, `@orberad/sdk` `version`, the `hello`
  frame, `GET /api/session`). Additive changes (a new optional field with a default, a new route, point, event or
  CLI option) raise MINOR. Removing or renaming anything, changing a type or a default's meaning, or tightening a rule
  raises MAJOR.
- A change is one commit that updates this document, the declarations, every caller and the tests together. Fields are
  added with defaults so older files and plugins keep working; readers ignore unknown fields and writers keep them.
- Stored formats carry their own versions: record `v`, every `JsonStore` file `v`, journal lines `v`, `instance.json`
  `protocol` (the node protocol of other machines, planned). A program never writes a file whose `v` is newer than it
  knows (`StoreVersionError`).
- Service versions are independent of the interface version (`core.backend` 1.0).
- Markers: when a planned item is implemented, its marker changes to available in the same commit.

---

## 19. Plugins [available]

`orberad.plugins` imports only `kernel`. No module of it imports a plugin's code except `loader`, and that only
when boot registers the plugin's guard. People's view: [plugins.md](plugins.md); authors':
[plugin-authors.md](plugin-authors.md).

### 19.1 Files

```
<data>/plugins/                       0700
  lock.json                           JsonStore v1, 0600
  <id>/repo.git/                      bare clone of a git source
  <id>/<commit12>/                    exported tree of a git install or a push, files read-only
  <id>/<commit12>/.orberad-tree          "sha256:<64 hex>", the tree digest, written last
  <id>/.tmp-<8 hex>/                  export in progress; the next prune deletes a left-over one
  .incoming/<sha12 of url>/repo.git/  the clone of a source not yet installed
  .python/<key16>/                    the plugins' Python packages (19.9); .complete holds the key
  .install.lock                       one install, fetch, prune or remove at a time
  .candidate-<x>.json                 the lock a trial boot tries; the next prune deletes a left-over one
<state>/plugins/<id>/                 a plugin's own state (Api.store)
```

`lock.json` is `{"v": 1, "rev", "plugins": {id: entry}, "overrides": {id: {"enabled"}}, "python": {}}`. An entry is
`{"source", "commit", "tree", "version", "enabled", "installed", "previous", "trial"}`; `source` is
`{"kind": "linked", "path"}`, `{"kind": "git", "url", "ref"}` or `{"kind": "pushed", "from": sender}`. `python` is
`{}` or `{"key", "dir", "requirements", "resolved", "by_plugin"}` (19.9). `previous` holds at most 2 earlier versions, newest
first. `overrides` are the enable flags of plugins that come from `[plugins] paths`. Unknown keys are kept.

The tree digest is SHA-256 over the lines `"<mode> <sha256 of content> <path>\n"` of every regular file, sorted by path
bytes, mode `644` or `755`, without `.orberad-tree`, `__pycache__` directories and `*.pyc`.

```python
# plugins.lock
store(paths) -> JsonStore;  read(paths) -> dict;  entry(paths, id) -> dict | None
tree_dir(paths, id, commit) -> Path;  tree_digest(root) -> str;  in_use(paths) -> dict[str, set[str]]
update(paths, change) -> dict;  enabling(ids, enabled) -> change      # one locked atomic write; a change
set_enabled(paths, ids, enabled) -> dict;  put(paths, id, entry) -> dict;  drop(paths, id) -> dict   # the whole lock
```

### 19.2 The manifest

`plugin.toml` at the top of a tree, at most 64 KiB; its keys are listed in [plugin-authors.md](plugin-authors.md). The
id matches `[a-z][a-z0-9-]{0,39}` and is not reserved; the version is `MAJOR.MINOR.PATCH`; the package is
`src/orberad_<id with _>/` and both entries lie inside it; `[requires] core` is a range over the interface version, the
other keys ranges over plugin versions (range syntax of services, `""` and `"*"` any). Control and direction characters
are refused in every string. Unknown top-level and `[uses]` keys are warnings at load and errors in `check`.

```python
# plugins.manifest
Need(name, reason="", optional=False, check=(), setting="")          # a [system] command or service
Manifest(id, name, version, description, license, homepage, core, requires, optional, python, commands, services,
         entry, node_entry, uses, root, warnings)
package_name(id) -> str;  check_id(id, *, reserved=True);  fits(version, spec) -> bool
parse(text, *, root, file="plugin.toml") -> Manifest;  read(root) -> Manifest;  to_dict(m) -> dict
class ManifestError(OrberadError)        # code "manifest"
```

### 19.3 Loading

```python
# plugins.loader
Found(id, root, source, manifest, enabled, commit, state, reason="")    # state "load" or why not
discover(paths, config, *, lock_path=None) -> list[Found]               # imports nothing
load(paths, config, *, light=False, lock_path=None, safe=False, safe_reason="") -> LoadResult(found, contributors,
                                                                                              safe, safe_reason)
last() -> LoadResult | None
strangers(root, package) -> list[str]                                   # what src/ holds besides the package
```

Sources are the lock entries and `[plugins] paths` (a tree, or a directory whose immediate children are trees; `~` is
expanded). The same id twice makes every one of them `conflict`. `enabled` false or an id in `[plugins] disabled` is
`disabled`. A core range that does not fit, or a required plugin that is absent, disabled, outside the range or itself
not loadable, is `blocked`, to a fixed point; a plugin whose Python packages are not there is `needs-sync` or `blocked`
(19.9). In safe mode every loadable one is `safe`.

A tree whose `src/` holds anything besides its package (dot files, `__pycache__` and `*.egg-info` aside) is `failed`,
and `link` refuses it. For each loadable plugin `<root>/src` is appended to the end of `sys.path` and boot gets one guard with `id` and `owner`
the plugin's id and `requires`/`optional` from the manifest. Its `register` imports the entry (`[entry] node` on a light
boot; on a node archive a plugin without one is `skipped`), checks that the modules lie in the plugin's tree and that
every contributor's `owner` is the id, and calls their `register`. Whatever a plugin raises there, in `on_ready` or in a
point validator, any `BaseException` included, is turned into an error that fails that plugin alone. After
`import_warn_s` a plugin still loading is named on stderr.

### 19.4 Status

```python
# plugins.status
rows(paths, config, *, running=None, report=(), settings_owners=()) -> list[dict];  row(paths, config, id, **kw) -> dict
dependants(found, id) -> list[str];  missing_needs(manifest, settings, *, run_checks=False)
running_state(paths) -> dict | None;  doctor_rows(paths, config, *, report=(), running=None) -> list[dict]
```

A row is `{"id", "name", "version", "description", "license", "state", "reason", "enabled", "source", "commit",
"installed", "requires": [{"id", "range", "have", "ok"}], "missing": {"plugins", "commands", "services", "python"},
"dependants", "has_settings", "settings_note", "previous", "loaded", "restart", "trial"}`; `settings_note` is "Set in
config.toml" for a plugin without a settings schema that has a `[plugins.<id>]` section or a service naming a setting,
else "". Since 1.15 a service in `missing` whose setting the page does not change (`x-file-only`, or in no server
schema) has `"in_file": true` where `has_settings`, and the page says to set it in config.toml. States: `ok disabled failed
skipped blocked needs-sync conflict safe pending`. `pending` and `restart` compare with what a running server says it
loaded. `orberad doctor` has one check `plugin.<id>` for each plugin that is not `ok` or `disabled` or lacks a needed
command, and `plugins` in safe mode.

### 19.5 Changes

```python
# plugins.ops; Trial = Callable[[Path, Collection[str]], dict]: (candidate lock, concerned ids) -> {"ok", "reason"}
link(paths, config, directory, *, yes, force=False, trial=None) -> dict
enable(paths, config, ids, *, force=False, cascade=False, trial=None) -> dict
disable(paths, config, ids, *, cascade=False) -> dict
remove(paths, config, id, *, purge=False, cascade=False) -> dict
enabled_manifests(found) -> list[Manifest]
```

Each checks first and writes the lock once, so a refusal changes nothing. `link` shows the notice (what the manifest
declares; no code runs) and asks unless `yes`. `link` and `enable` install the Python packages that the enabled plugins
need and write them with the same change (19.9), and check core and plugin ranges and, unless `force`, the
needed commands, then run the trial on a candidate lock with the changed ids and their dependants as concerned; a failed
one is `trial_failed`. `disable` and `remove` refuse (`dependants`) while an enabled plugin needs it, unless `cascade`;
they import nothing and run no trial. `remove` cannot take a plugin of `[plugins] paths` and never deletes a linked
directory; `purge` also deletes its state and saved settings. A `[system]` command's `check` runs only after the
person agreed to the notice that shows it (`link`, `enable`, add and update of an enabled plugin, `info --check`), and
never for a disabled plugin. Subcommands that change what runs (`add enable disable
update rollback remove sync push`) refuse an agent (`inside_agent`).

```python
# plugins.lint, plugins.scaffold
check(paths, config, target: str | None) -> {"ok", "problems", "boot"}     # an id, a path, or everything installed
new(id, directory: Path | None) -> {"dir", "files"}                        # default ./orberad-<id>
```

### 19.6 Trial boot

```python
# plugins.trial
run(paths, *, lock=None, path=None, timeout=None, concerns=None) -> {"ok", "at", "reason", "report", "light",
                                                                     "seconds"}
candidate(paths, change) -> Path                    # the lock as `change` would leave it, in a file of its own
checked(paths, found, ids, change, trial) -> bool   # try the change; Refused("trial_failed") when it fails
stop_all() -> None                                  # kill every trial still running and start no new one (the server, as it stops)
```

It runs `orberad plugin _trial --json [--lock FILE] [--path DIR]` as a child in a process group of its own, without
`ORBERAD_SAFE`, for at most `timeout` (`[plugins] trial_timeout_s`, 30) seconds, and kills the group afterwards. The child
boots `contributors` and `light_contributors` (`path` added to `[plugins] paths`), starts no worker or server, and
prints `{"report": [BootEntry], "light": [BootEntry]}` as its last line, with `{"loading": id}` lines around each
plugin's code. `ok` is false when the child hangs, ends with another status or a signal (the reason names the plugin
whose code ran), gives no answer, or a report has an entry that is neither `ok` nor "disabled in config". With
`concerns`, such an entry counts only if its owner is concerned or a trial without the change has it `ok`, so what is
broken already blocks no other change. A plugin that hangs or ends the process blocks every trial until it is disabled.

### 19.7 Test helpers

`testing.plugins`: `home_with(tree, home=None, *, linked=False)`, `boot_with(tree, *, home=None, backend="fixture")`,
`report_of(booted, id)`, `contract(tree) -> list[str]`, `fixture_server(tree, *, home=None)`, `make_tree(root, id, ...)`,
`git_repo(tree, bare) -> commit`.

### 19.8 Git sources, the notice, install, update and rollback

```python
# plugins.gitsource (gitsafe offers these names too)
Source(url, ref, local);  parse_source(text, *, ref="", allow_local) -> Source;  redact_url(url) -> str
# plugins.gitsafe
fetch(repo, source) -> commit;  commit_info(repo, commit);  subjects(repo, old, new);  changed_files(repo, old, new)
read_blob(repo, commit, path);  git(args, ...);  class GitError(OrberadError)        # code "git"
# plugins.gittree
export(repo, commit, dest) -> digest
# plugins.notice
build(kind, manifest, *, source, info, installed, present, update=None, known=None) -> Notice
lines(notice) -> list[str];  notice_id(notice) -> str
# plugins.asking
agree(notice, question, *, yes, as_json) -> bool;  show(lines, stream)   # cut to a terminal's width
wrapped(lines, width) -> list[str]   # continuations indented under the values, never at the left edge
# plugins.install
fetch_notice(paths, config, source, *, kind="add", index_id="") -> Notice
install(paths, config, notice, *, trial, force=False);  update(paths, config, notice, *, trial)
check_updates(paths, config, ids=(), *, ref="") -> list[Notice];  rollback(paths, config, id, *, to="", trial)
prune(paths) -> list[str]
```

A source is `https://`, `ssh://` or `user@host:path`, and on the command line also `file:///` or a path; `@ref` or
`--ref` name a branch, tag or full commit. `http://`, `git://`, `<helper>::` transports, credentials in a URL and parts
that start with `-` are `unsafe_source`. git runs with every protocol but https and ssh off (and `file` for a local
source), no hooks, no file-system monitor, no submodules, no lazy fetch, no prompt, and a rewritten repository
configuration; the person's global configuration and `~/.ssh` stay in force, and `GIT_SSH_COMMAND="ssh -o
BatchMode=yes -o ForwardAgent=no -o ForwardX11=no -o ClearAllForwardings=yes -o PermitLocalCommand=no"` (the server
is a stranger's: no agent or forwarding reaches it, whatever `~/.ssh/config` says for every host) is set only when
neither `GIT_SSH_COMMAND`, `GIT_SSH` nor `core.sshCommand` is. A fetch is stopped at
200 MB of repository and after 120 s; a failed one removes the clone it made, or the unfinished packs in an older one.
Its `GitError` reads "could not fetch URL: " and the one line of git's that says why ("it has no branch, tag or
commit X", "there is no git repository there", or ssh's or git's own words), without "fatal:".
Nothing is ever checked out: a tree is written from git objects, and symlinks, submodules, unsafe or colliding names,
byte code, more than 5000 files, a file over 10 MB or 50 MB in all are refused.

The notice is built from `plugin.toml` alone: no code of the plugin runs before the person agreed. It binds URL, ref,
commit and the manifest's bytes (`notice_id`), and what was shown is what is installed (`notice_changed` otherwise).
`install` and `update` check prerequisites, export, install Python packages, try the candidate lock and write it once; a
failure leaves lock and trees as they were. A plugin that is disabled is installed and updated without any of its code
running. `previous` keeps two versions; `rollback` goes back without command checks. `prune` deletes old left-overs and
trees that neither the lock nor a running server names; of a plugin missing from the lock it deletes nothing while its
clone is there or a damaged lock was set aside (`lock.json.corrupt-*`): that plugin's entry was lost, not removed.

### 19.9 Python packages

```python
# plugins.pyenv (boot, standard library)
key(requirements) -> str;  check(paths, lock, manifest) -> ("ok"|"blocked"|"needs-sync", reason);  activate(lock)
# plugins.pydeps
tool() -> list[str] | None;  plan(paths, config, enabled: [Manifest]) -> dict;  prune(paths) -> list[str]
```

The requirements of all enabled plugins are resolved together, what Orberad's own environment already satisfies is left
out, and the rest is installed with uv, else pip, into `<data>/plugins/.python/<key>`: wheels only, hashes checked with
uv, Orberad's versions as constraints. The directory is appended to the END of `sys.path`, so Orberad's own packages win.
`key` covers the requirements, the Python version, the platform and the implementation. Boot checks that key and that
each named package is there, not version ranges. A conflict is `python_deps` and names the plugins. Each build is made
in a temporary directory beside `<key>` and renamed to it; a `<key>` that another builder (an enable in another
process) finished meanwhile and that holds what is needed is kept as it is, also when it appears just before the rename.

### 19.10 Safe mode and restart

```python
# plugins.safe
decide(paths, env, surface) -> (bool, reason);  begin(paths);  up(paths);  end(paths);  loading(paths) -> dict[str, str]
# web.restart
cli(args, out) -> int;  from_web(paths) -> dict;  request_and(fn);  stop_and(fn);  requested();  restarted()
hold();  exec_self()
```

The server writes `<state>/web-start.json` `{"pid", "ticks", "started", "phase": "loading"|"up", "safe", "reason",
"plugins": {id: commit}}` before it loads anything, sets `up` once it serves and removes the file when it ends by
itself or refuses to start. `ticks` is the process's start time from `/proc/<pid>/stat` ("" without /proc), so that a
pid used again by another process is not taken for the server; `plugins` is what it is about to load (none in safe
mode). A marker that says `loading` with a process that is gone puts this start into safe mode; one whose process is
alive makes `lock.in_use` count its `plugins` (web.json does not name them yet), so prune and remove keep those trees.
`orberad web restart` tries the installed plugins in a trial boot (unless `--no-trial`), sends the server SIGUSR1 and
waits for a new `epoch` in web.json.

A restart, from the command or the page, is refused (`trial_failed`) only when the trial boot hangs or ends the process,
or when a plugin the running server works with (web.json "plugins", less those its boot report failed or skipped) would
not load: it fails in the trial boot, or the loader would not load it now (`blocked`, `needs-sync`, `conflict`,
`failed`). The answer names them. A plugin that fails now and would fail again stops nothing, and neither does a newly
added one, which was tried when it was enabled. One that was disabled or removed is not missed.

The server stops as for SIGTERM and executes the same command line again, without `--pair`. In setup mode it ignores the
signal. SIGHUP has no handler: a closed terminal ends the server. SIGINT or SIGTERM during a restart ends it instead,
and outside the event loop (while it stops, and while the new process loads) a further SIGUSR1 is dropped. When the
server ends while it loads plugins, `orberad web restart` says so and that its next start is in safe mode; when it hangs,
it names the pid to stop, also when the server has not served yet (`not_running`, "still loading plugins").

### 19.11 Indexes

```toml
index = 1                       # index.toml at the top of an index repository
[[plugin]]
id = "sample"; name = "Sample"; description = "One plain sentence."; url = "https://example.com/orberad-sample.git"
tags = []; license = ""         # optional
```

(one key per line in the file). `plugins.index`: `refresh(paths, config, *, max_age_s=86400)`, `entries`, `search`,
`url_of(paths, config, id)` (cached only; two URLs for one id are `plugin_conflict`), `offered` (the same, None on a
conflict, for those who only mention it). A URL must be https or ssh. An index gives names and addresses, not trust.

### 19.12 Push

`plugins.push`: `build(paths, config, id)`, and the node operations `plugin.receive` (`receive(payload)`) and
`plugin.list` (`listing(payload)`), contributed by `core.plugins`. The payload is a zip of `plugin.toml`, `LICENSE*` and
`src/**/*.py`, at most 2.5 MB, with its tree digest and the manifest's hash. The receiver refuses whoever is not a person
(`human_only`), an id it has from another source (`plugin_conflict`) and anything that does not match its digests,
writes the tree read-only and the lock entry `pushed`, runs none of it, and keeps a disabled plugin disabled. There is
no trial boot and no installation of Python packages there.

### 19.13 The web service

`plugins.manager.Manager` is the service `core.plugins` 1.0 of the web server (the real backend only; `builtin` gives it
what `plugins` may not import: the restart and the other machines). The routes are in section 13; without the service
they answer 501 `planned`.

`Manager(paths, config, *, settings_owners, restart=None, node_hosts=..., ask_host=None, now=time.monotonic)`:
`overview(*, owner, report=())`, `info(id, *, owner, report=())`, `needs_proof(id)` (enabling it would switch on a linked
or configured directory, itself or a disabled requirement: the route then asks for step-up), `enable(id, *, force,
cascade)`, `disable(id, *, cascade)`, `remove(id, *, purge, cascade)`, `start(kind, args)` and `job(id)`.

- One change at a time, jobs and the three calls that answer at once alike; a second is `busy`. Only `disable` goes
  ahead while the job that runs changes nothing (`fetch`, `check_update`, `indexes`, `hosts`): switching a plugin off
  never waits for another server, which a fetch may do for 120 s.
- Kinds: `fetch`, `install`, `check_update`, `update`, `rollback`, `restart`, `sync`, `indexes`, `hosts`. A job runs in a
  daemon thread and is `{"id": "j-<8 hex>", "kind", "state": "running"|"done"|"failed", "step", "started", "ended",
  "result", "error": {"code", "text"} or null}`; `step` is `fetching`, `installing Python packages`, `trial start`,
  `writing` or `restarting`. `indexes` fetches every configured index again, whatever the age of its copy, and answers the
  entries and one text for each index with an error. An unexpected error says only `internal`. Ended jobs are kept 10 minutes, at most 20.
- A notice is kept 10 minutes, at most 20; `install` and `update` take its `notice_id` once, and the kind and plugin
  must be the ones it was made for. An unknown, used or expired id is `notice_changed`. Nothing else is accepted from
  the browser. `fetch` parses with `allow_local=False`; an `index_id` goes through `index.url_of`.
- `restart` waits half a second, so that the request that asked for it is answered, then does `web.restart.from_web`.
  The page knows the new server by its `epoch`. When the server stops or restarts, `trial.stop_all()` kills the process
  group of any trial boot a job still runs: a job's thread gets no chance to clean up. A trial asked for after that
  starts no child and fails ("the server stops: no trial is started").
- A viewer's rows hold the source's kind alone: no URL, path, commit, reason, trial or index (`index_configured` alone says whether there is one); `safe_reason` is empty, no
  jobs are listed, and rows that are only an unreadable `[plugins] paths` entry are left out.

The page is `web/static/plugins/` (13); the fixture server has its own manager (16).
