# Other machines

`orberad` shows and controls the agents of other machines over SSH. You list the machines in the config; nothing listens
on the network, and no daemon runs on the other side.

## Listing machines

```toml
[[hosts]]
name = "box2"
```

| Key | Default | Meaning |
|---|---|---|
| `name` | required | the machine's name, **the same one it calls itself** |
| `ssh` | `name` | the SSH destination, such as `alice@192.0.2.7` or an alias of your SSH config |
| `mode` | `node` | `node`, `agentless` (tmux panes only) or `off` |
| `timeout` | `20` | seconds a call may take, 1-120 |
| `node` | (built in) | how to run `orberad` there, as a list of words |
| `tmux_socket` | none | for `agentless`: the tmux socket to look at |
| `colour`, `group`, `number`, `kind` | none | how the machine is shown |
| `interactive`, `tmux` | `true` | `tmux = false` means the machine is listed but never asked |
| `transport` | `ssh` | how to reach it; plugins can add others |

A machine calls itself by `ORBERAD_HOST_NAME`, else by `host_name` under `[instance]` in its own config, else by the
first part of its host name. If `name` differs from that, `orberad hosts` shows it as `garbled` and says which name to
set there.

## Setting one up

The other machine needs Python 3.11 or newer and tmux 3.2 or newer. If `orberad` is installed there, nothing more is
needed. Otherwise `setup` copies the part of `orberad` that a node needs into `.local/share/orberad/` of its home. It shows
the commands first and asks; `--yes` answers for you.

```sh
orberad hosts setup box2
orberad hosts check box2
orberad hosts
```

```text
This installs the node program on box2 (282 KB) and runs:
  ssh box2 -- sh -c '...' < node.pyz
  ssh box2 -- python3 .local/share/orberad/node.pyz node call info
Go on with box2? [y/N] y
box2: node 0.1.0 installed at .local/share/orberad/node.pyz (Python 3.11.2)
```

Run `setup` again after updating `orberad`: a machine with an older version refuses what it does not know and says so.

## Status of a machine

`orberad hosts` shows one word per machine.

| Status | What it means and what to do |
|---|---|
| `local` | this machine |
| `ok` | it answers |
| `unreachable` | SSH failed: try `ssh box2` yourself |
| `timeout` | no answer in time, or it has not answered yet: try again, or raise `timeout` |
| `missing` | `orberad` is not there: `orberad hosts setup box2` |
| `version` | the two sides speak different versions, or its Python is too old: update |
| `garbled` | something answered that is not `orberad` (look at what `ssh` prints on login), or the machine calls itself by another name |
| `config` | the `[[hosts]]` entry is wrong; the line under the machine says why |
| `off`, `unpolled` | switched off, or `tmux = false` |

A machine that does not answer is not asked again for 10 to 60 seconds, so commands stay quick. Its agents are still
listed, marked `(stale)` (`offline` in the web page). `orberad hosts --fresh`, `orberad ls --fresh`, `check` and `setup`
try at once.

## SSH

`orberad` runs `ssh` in batch mode, so it never asks for a password: use keys. Put users, ports, keys and jump hosts into
your SSH config, and let connections be reused, or every call costs a handshake:

```text
Host box2
  ControlMaster auto
  ControlPath ~/.ssh/cm-%r@%h:%p
  ControlPersist 10m
```

## Who may answer from another machine

Some things only a person may do: answer a prompt, send by force, end or delete an agent, push a plugin. What your page
or command line asks of another machine arrives there as the command `orberad node call OP`, which any program of the account
can run. So the other machine believes that a person sent it only when the request came over SSH: a root-owned `sshd` is
above it, and no coding agent is between them. The same holds for an agent of another machine that ends, deletes or
renames an agent it started. Everything else goes on working either way (reading, starting, sending, marking); without
SSH the machine then notes an unknown agent as the sender or starter. `orberad doctor` on that machine says what it sees;
run it over SSH: `ssh box2 orberad doctor`. (A machine that got its `orberad` from `orberad hosts setup box2` has no `doctor`; there
the refusal itself names the state.)

| State | What happens to such a request | Way out |
|---|---|---|
| over a root-owned `sshd` | believed | |
| no `sshd` above | refused | reach the machine by SSH, or accept (below) |
| `sshd` does not run as root | refused | run the system's `sshd`, or accept |
| Tailscale SSH | refused | reach the machine's own `sshd` (plain `ssh`, over the tailnet too), or accept |
| the request runs in a user namespace (some containers and sandboxes) | refused | run `sshd` and `orberad` outside it, or accept |
| no readable `/proc` | refused | accept |
| a coding agent is above the request, below any `sshd` | refused | use a login that no agent runs; no setting changes this |

To accept, put this into the `config.toml` of the machine that is **asked**:

```toml
[fleet]
accept_relayed_people = true
```

It gives up this: every program that runs as you on this machine can then act as you here: answer prompts, kill and
delete agents. It also lets the taps of the chats listed in `[agents] answer_from` count. Only the config files set it,
not the web page.

The check stops a request that only *states* a person. It does not hold a program of the same user that changes core's
files or this machine's config, runs core's code changed (the tests of `orberad` do so to stand in for SSH), gives `orberad`
an environment of its own making (other config files, a false `/proc`, another agent's `ORBERAD_AGENT`), or uses the
command line where no agent is seen. A program that can ssh into this machine as you passes the check, also an agent on
another machine that has your key. Signing a device or chat out does not stop a request to another machine that is
already on its way.

Update `orberad` on every machine: an older one still believes every request.

## Agentless machines

With `mode = "agentless"` the machine needs no Python and no `orberad`: its tmux panes are listed, can be read, and a
person can send text to them. Agents cannot send there, and nothing can be started, ended or grouped by state.

## On every machine, and on this machine only

- `orberad ls`, `new --host`, `send`, `peek`, `kill`, `answer`, `mark`, `name` and the other marks, `model`, `transcript`,
  `delete`, `revive REF`, `handoff`, `duplicate`, `group`, `sweep` and `hosts` reach every machine, as do the web page
  and the [fleet tools](mcp.md) that agents get.
- `wait`, `run`, `attach`, `continue`, `brief`, `transcript --around`/`--tool`, `search`, `grep`, `recent`, `put`,
  `uploads`, `outbox` and `models` work on this machine only; run them there.
- The limits of files over SSH: 2.5 MB for a file sent to an agent, 5 MB for a file fetched from its outbox.
- A handoff or duplicate stays on the machine of its source.

## What polling costs

Only while a web page is open:

- per machine, one SSH call every 5 seconds, with a short answer when nothing changed;
- per remote conversation being watched, one call every 3 seconds while that agent works, else only after it changed;
- per open screen view of a remote agent, one call per refresh.

With no page open there are no polls. Commands ask when you run them and reuse an answer for a few seconds.
