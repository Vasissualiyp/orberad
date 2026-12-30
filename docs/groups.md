# Groups and projects

A group collects agents that belong together, across machines. A project is a named set of agents inside a group,
with an optional master.

## Which group an agent is in

In this order:

1. what you set by hand;
2. the first rule that matches, in the order of the groups (of two path rules, the longer path wins);
3. the group of the agent that started it;
4. the group of the agents working in the same repository or directory.

A subagent is always shown with its parent.

| Rule type | Matches |
|---|---|
| `cwd_prefix` | the working directory or one below it; `~` is the home of the agent's machine |
| `git_common` | the repository, and with it all its worktrees |
| `project` | the project name from `[[projects]]` in the config, or one of its aliases |

A rule holds on every machine unless `--host` names one.

An agent started in a git repository that no rule and no starter places joins the group named like the repository,
which is made if needed. `auto = false` under `[groups]` in the config switches this off.

## Where groups are kept

One machine, the hub, holds them; by default each machine is its own. To share them, name the same hub on every
machine, and list it under `[[hosts]]` (see [hosts.md](hosts.md)):

```toml
[fleet]
hub = "box1"
```

While the hub does not answer, other machines show the copy they last saw. Moving agents (`set`) is kept and sent when
the hub is back; `orberad group sync` sends it at once. Everything else is refused until then.

## Commands

Groups and projects are named by id or by name (case does not matter); agents by `host/key`, short id or name.

| Command | Does |
|---|---|
| `orberad group ls` | list the groups |
| `orberad group show GROUP` | rules, agents and projects of one group |
| `orberad group new NAME` | make a group (`--colour`, `--description`) |
| `orberad group set GROUP REF...` | move agents (`--remember` adds rules for them) |
| `orberad group set --auto REF...` | forget what was set by hand |
| `orberad group rename GROUP NEW` | rename |
| `orberad group merge FROM INTO` | move everything of one group into another |
| `orberad group rm GROUP` | remove, after asking |
| `orberad group rule GROUP add TYPE VALUE` | add a rule; `rm` instead of `add` removes it |
| `orberad group order GROUP 1` | set a group's place |
| `orberad group reorder GROUP...` | put these first, in this order |
| `orberad group describe GROUP` | set `--description` and `--keywords` |
| `orberad group project new NAME GROUP REF...` | make a project (`--master REF`; `-` as GROUP: none) |
| `orberad group project add PROJECT REF...` | add agents; `remove` takes them out |
| `orberad group project master PROJECT REF` | name the master; `-` for none |
| `orberad group project move PROJECT GROUP` | move it to another group |
| `orberad group project rename PROJECT NAME` | rename; `rm` removes, `collapse` folds |
| `orberad group sync` | send the moves kept while the hub was away |

A move with `--auto` lets the rules and the neighbours decide again, so the agent may land in a group again.

## Examples

```sh
orberad group new web --colour 39
orberad group rule web add cwd_prefix '~/code/shop'
orberad group set web box2/fake-000000000001
```

`orberad new` takes `--group` and `--join-project` to place an agent as it starts.
