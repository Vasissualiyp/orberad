# Plugins

The base controls agents. Everything else is a plugin that you choose to add. To write one, see
[plugin-authors.md](plugin-authors.md).

**A plugin is code that runs as you, with all your rights:** it can read and change your files, run programs and use
the network. Nothing sandboxes it. Add only plugins whose authors you trust.

## What is and is not protected

Before you agree, none of a plugin's code runs: the notice you are shown is read from its manifest alone, and what is
installed is the commit that was shown. After that nothing is held back. A plugin that is loaded runs inside the program
as you: it can read your files and the program's state (paired devices included), run any program, reach the network,
and change `orberad` itself if you may write it. What the manifest says it `uses` is the author's word and is not checked.
An update is new code: read its notice. The checks on git addresses, file names and sizes protect the installation
step only, not against a plugin you installed.

## Add from git

```
orberad plugin add https://example.com/orberad-demo.git
orberad plugin add https://example.com/orberad-demo.git@v0.1.0
orberad plugin add demo                       # from an index
```

An address is `https://`, `ssh://` or `user@host:path`, and on your own machine also `file:///...`. `@v0.1.0` or
`--ref` names a tag, branch or full commit (use `--ref` for a branch with `/` in its name). Plain `http://` and
`git://` are refused, and so are credentials inside the address: use a git credential helper or your ssh configuration.
The notice shows where it comes from, the commit, what it requires, its Python packages, commands (with the check each
runs) and services; then it asks. `--yes` answers yes, and without a terminal you must give it. Without a terminal
and without `--yes` you get the notice, its id and the command to run once you agree:
`orberad plugin add URL --yes --expect n-...`. Use that one rather than `--yes` alone: the source may change between your
look and the install (a branch moves, a tag is moved), and `--expect` then installs nothing and says so. `update`
takes `--expect` too, for one plugin at a time.

The plugin is then tried in a child process before anything is switched on. If it fails, hangs or ends the process,
nothing changes.

## Update, go back, tidy up

```
orberad plugin update demo --check            # only show what would change
orberad plugin update demo                    # or without an id: every plugin from git
orberad plugin rollback demo                  # to the version before; --to COMMIT for another kept one
```

An update shows the new commits and what changed in the manifest (marked `!` when it matters) and asks again. The two
versions before the current one are kept. A version that does not start is refused and the old one keeps working.
`--ref` moves a plugin to another branch or tag.

## In the web page

**Settings**, then **Plugins** (or `/app/plugins`) lists every plugin with its version, its state and what it lacks. The
owner can do there what is described here: **Add plugin** (by git address, or from your indexes) shows the same notice
before **Install**; each plugin can be turned on or off, checked for an update, rolled back and removed, and **Restart**
applies the changes. **Ask other machines** shows what the machines over SSH have. Installing, updating, rolling back and
installing Python packages ask you to prove again that it is you; so does turning on a linked directory or a plugin
named in the config file. The page takes only `https` and `ssh` addresses; a local repository or directory is added from
the command line, and so is copying a plugin to another machine. A device that can only look sees the list, without
addresses or buttons.

## Indexes

An index is a git repository with a list of plugins. It gives names and addresses, not trust.

```toml
[plugins]
indexes = ["https://example.com/orberad-index.git"]
```

```
orberad plugin search lamp
orberad plugin add demo
```

When two indexes give different addresses for one name, `add demo` refuses and shows both: add it by its address.

## Python packages

A plugin may ask for Python packages. `add`, `enable` and `update` install them for all enabled plugins together into a
directory of their own, never into the environment of `orberad`, with `uv` or else `pip`, ready-made wheels only. Your
tool's own environment variables apply (`PIP_INDEX_URL`, `PIP_FIND_LINKS`, `UV_INDEX_URL`, `UV_FIND_LINKS`, proxies).
The versions `orberad` itself has always win. The notice shows the requirements as the plugin states them; which
versions are installed is decided at that moment by your package index, not by the plugin's commit. After an upgrade of Python, or when a plugin shows `needs-sync`, run:

```
orberad plugin sync
```

If `orberad` comes from Nix, give it the packages in its own Python environment instead, and the plugin as a path:

```nix
# home-manager
xdg.configFile."orberad/config.d/20-plugins.toml".text = ''
  [plugins]
  paths = [ "${pkgs.fetchgit { url = "https://example.com/orberad-sample.git"; rev = "v0.1.0"; hash = "sha256-..."; }}" ]
'';
# Python packages of plugins: build orberad with them, e.g. python3.withPackages (ps: [ orberad ps.httpx ])
```

## Add a directory

```
orberad plugin add ./orberad-demo
```

A path starts with `/`, `./`, `../` or `~`, or is a directory that exists. The plugin is **linked**: it is loaded from
where it is, so whatever is in that directory is what runs. The program shows what the manifest declares and asks
before it adds anything; `--yes` answers yes, and without a terminal you must give it. A plugin that needs a command
you lack is refused unless you add `--force`.

`add` and `enable` first try the result in a child process that loads the program and does nothing else. If the plugin
fails there, hangs for longer than `trial_timeout_s` or ends the process, nothing is changed and the reason is shown.
What was broken before does not block the change, except a plugin that hangs or ends the process: the message names it,
and you switch it off first.

## Or name directories in the config file

```toml
[plugins]
paths = ["~/src/orberad-demo", "/opt/orberad-plugins"]
disabled = []
import_warn_s = 10
trial_timeout_s = 30
```

Each entry of `paths` is a plugin, or a directory whose immediate children are plugins. Use absolute paths, or ones
that start with `~`. These are managed by the config file: you can enable and disable them, but `remove` refuses, so
take them out of the file instead. `disabled` turns ids off whatever else says, and `import_warn_s` is after how long a
plugin that is still loading is named.

## Look

```
orberad plugin ls
orberad plugin info demo
orberad plugin info demo --check
orberad doctor
```

`ls` shows id, version, state, source and a note; `--json` gives everything. `info --check` also runs the check that
the plugin declares for each command it needs.

| State | Meaning |
|---|---|
| `ok` | loaded |
| `pending` | the running web server has not loaded it, or has another version: restart it |
| `disabled` | turned off, by you or by the config file |
| `blocked` | something it requires is missing, disabled, too old or not loaded |
| `needs-sync` | its Python packages are not installed |
| `failed` | it raised while loading; the reason is shown |
| `skipped` | something it requires failed |
| `conflict` | two plugins have the same id: remove one |
| `safe` | safe mode: not loaded |

## Turn on, off, remove

```
orberad plugin disable demo
orberad plugin enable demo
orberad plugin remove demo
orberad web restart
```

`disable` and `remove` refuse while another enabled plugin needs this one; `--cascade` takes those along.
`enable --cascade` also enables what the plugin requires. `remove` asks first (`--yes` answers) and keeps the plugin's
state and settings; `--purge` deletes them too. Your directory is never deleted, and a `[plugins.<id>]` section in your
config files stays.

A command uses the change at once. A running web server has to be restarted. `orberad web restart` tries the plugins in a
child process first. It leaves the server running, and says which plugin is at fault, if that process hangs or dies, or
if a plugin the server works with now would no longer load. A plugin that is broken already stops nothing: the server
goes on without it. `--no-trial` skips the check. Agents cannot restart the server. Like `orberad plugin`, the command
loads no plugin itself, so a plugin that would end or hang it is named, not obeyed.

Only you can change plugins: an agent may list and check them, but `add`, `enable`, `disable`, `update`, `rollback`,
`remove`, `sync` and `push` refuse it. This guards against an agent that tries by mistake or because a text told it
to, not against one set on getting round it: an agent runs as you, so it can also edit `lock.json`, or start the
command so that it no longer looks like the agent's. Do not let an agent run what you would not run yourself.

## When the server does not start: safe mode

If a plugin ends or hangs the web server while it loads, the next start is in **safe mode**: no plugin is loaded, and
`orberad plugin ls` and `orberad doctor` say why. Then:

```
orberad plugin disable demo
orberad web restart           # or start the server again: the start is normal
```

If the server hangs while it starts, stop it and start it again. `orberad --safe doctor` (or `--safe` before any command) or `ORBERAD_SAFE=1` leaves out
every plugin, and `orberad plugin` never loads one. A plugin that ends the process later, from a request, cannot be
contained: the server is gone and the next start is normal, so run it under a supervisor and disable the plugin.

## Other machines

A plugin works on another machine only when that machine has it. To copy one you have installed from git or linked:

```
orberad plugin push demo box2
```

It sends the manifest, the licence and the Python files (no web files, no tests), over your own ssh login. An agent
is refused on both sides, with the limit above: the other machine believes what the sender says of who asked, as an
ssh login there can do anything you can anyway. On the other machine:

- **the plugin gets no trial there**: it is loaded as it is, and if it does not load `orberad plugin ls` there says why;
- if it needs Python packages, run `orberad plugin sync` there (a machine that runs `orberad` from an archive cannot load
  such a plugin at all);
- to switch it off, run `orberad plugin disable demo` there; a later push keeps it off;
- restart its web server to apply.

## When a plugin breaks

A plugin that raises is marked `failed` and the rest starts. If one stops the program or hangs it, these never import
plugins or skip them; `check` tries them in a child process and names the one at fault:

```
orberad plugin check
orberad plugin disable demo
orberad --safe doctor
```

`ORBERAD_SAFE=1` in the environment does what `--safe` does: every plugin is left out, and so are the entries of
`[plugins] extra` and `ORBERAD_CONTRIB`, for that command or for the server started with it. `orberad plugin` never imports a
plugin, so it needs neither.

A plugin runs inside the program. If one of its routes hangs, it holds one of the server's threads until a restart. If
one ends the whole process, the server is gone: run it under a supervisor such as systemd, and disable the plugin;
`doctor` cannot tell you which it was.

## Where things are

Plugins and the list of them, `lock.json`, are under `plugins/` in the data directory, never inside the program's own
files. What a plugin stores is under `plugins/<id>/` in the state directory. With `ORBERAD_HOME` set, those are `data/` and
`state/` inside it.
