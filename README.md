# Orberad

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo/logo-dark.svg">
  <img src="docs/logo/logo-light.svg" width="360" alt="Orberad: a hand-drawn circle with a smaller circle and a green orb inside">
</picture>

Run your coding agents (Claude Code, Codex, opencode) in one place. Start them, see what each one is
doing, answer and message them, from the command line, a web page or your phone.

The base controls agents and nothing else. Everything beyond that is a [plugin](#plugins) that you choose.

![The list of agents with one chat open: the agent asks for permission to run the tests](docs/screenshots/list.png)

## What it does

- Starts agents in terminals of its own (tmux), so they go on when you close your window.
- Shows every agent's state: working, needs permission, waiting for you, limit reached, done.
- Lets you answer permission prompts and questions, send messages, end and resume agents.
- Draws your groups and agents as a graph, keeps a timeline, and saves screens of panes side by side.
- Joins other machines over ssh, and works from a phone.
- Gives the agents it starts tools to see, message and start each other ([docs/mcp.md](docs/mcp.md)).

| Chat | Graph |
|---|---|
| ![A chat: the task, the tool calls and a message being typed](docs/screenshots/chat.png) | ![The graph: groups as circles, agents inside, their state as a ring](docs/screenshots/graph.png) |
| **Workspace** | **Timeline** |
| ![A workspace: the list, two chats and the graph side by side](docs/screenshots/workspace.png) | ![The timeline of one day, one lane per agent](docs/screenshots/timeline.png) |

<img src="docs/screenshots/phone-list.png" width="260" alt="The list of agents on a phone"> <img src="docs/screenshots/phone-chat.png" width="260" alt="Answering a permission prompt on a phone">

The pictures show made-up data.

## What you need

- Linux or macOS.
- Python 3.11 or newer and tmux 3.2 or newer.
- At least one of Claude Code, Codex or opencode, installed and logged in. A stand-in agent is included to
  try the program without any of them.
- Node only for development.

## Install

```
git clone https://github.com/Vasissualiyp/orberad
cd orberad
uv venv && uv pip install -e .
. .venv/bin/activate
orberad doctor
```

Without uv: `python3 -m venv .venv && .venv/bin/pip install -e .`. `orberad doctor` says what is found and
what is missing. To update, `git pull` in the clone and install again.

## Quick start

Try it with the stand-in agent, which repeats what you say:

```
mkdir -p /tmp/demo
orberad new -k fake -C /tmp/demo "hello"
orberad ls
```

```
SID     NAME   STATE  TITLE  PLACE  AGE
3bd942  otter  done   hello  demo   3s
```

`new` prints the agent's short id. Read its screen, send it a message and end it (your id differs):

```
orberad peek 3bd942
orberad send 3bd942 "what did you change?"
orberad kill 3bd942
```

Then open the web page:

```
orberad web serve
```

It prints an address and a pairing link. Open the link in a browser on the same computer. Later browsers
are paired with `orberad web pair`. To look around with a made-up fleet and no agent at all, run
`orberad web serve --fixture`. (`--hostile` adds the awkward texts that the tests use.)

## Connect your agents

Install the program as its maker describes and log in once. Then start agents through `orberad`, or with
**New** (the plus sign) in the web page:

```
orberad new -k claude -C ~/src/demo "Add tests for the upload form"
orberad new -k codex -C ~/src/demo "Find why the build is slow"
orberad new -k opencode -C ~/src/demo "Write the install page"
```

Nothing has to be set up in the harness: each agent gets its hooks and the fleet tools at launch, and
your own settings files are not changed. A first-run dialog (folder trust, login) shows as a question;
answer it in the web page or with `orberad answer`.

```toml
# ~/.config/orberad/config.toml (all optional)
[agents]
default_kind = "claude"          # what `orberad new` starts without -k

[harness.codex]
command = ["codex"]              # also [harness.claude] and [harness.opencode]
```

Claude Code 2.1 and opencode 2.5 were tried in real runs. Codex was not. What each supports, and what is
unchecked, is in [docs/harnesses.md](docs/harnesses.md).

## Phone and other devices

The web server listens on this computer only until you say otherwise. [docs/deploy/README.md](docs/deploy/README.md)
has a recipe for SSH forwarding, Tailscale, a home network, a reverse proxy and Cloudflare Tunnel.
`orberad doctor --exposure` says whether your setup may start.

Other machines that run agents join over ssh: [docs/hosts.md](docs/hosts.md).

## Plugins

A plugin is code that runs as you, with all your rights. Add only what you trust.

```
orberad plugin add https://github.com/Vasissualiyp/orberad-limits     # shows what it declares, then asks
orberad web restart                                                # if the web server runs
orberad plugin ls
```

The **Plugins** page of the web app does the same. From a checkout, name the directory in the config file:

```toml
[plugins]
paths = ["~/src/orberad-limits"]
```

Where a plugin needs another, add that one first. Update, go back, switch off and remove:
[docs/plugins.md](docs/plugins.md).

| Plugin | What it does | Repository |
|---|---|---|
| Triage | Flags agents that need a look by your rules, finds agents sharing a checkout, and sums up what the fleet does. | [orberad-triage](https://github.com/Vasissualiyp/orberad-triage) |
| Supervisor | Starts one agent that watches the others and answers their questions as your written policy allows. Needs triage. | [orberad-supervisor](https://github.com/Vasissualiyp/orberad-supervisor) |
| Runner | Runs the tasks of a file as agents, a few at a time, and holds while a usage limit is reached. | [orberad-runner](https://github.com/Vasissualiyp/orberad-runner) |
| Limits | Usage windows of your coding harnesses, with gauges, a warning in chats, and cost and throughput. | [orberad-limits](https://github.com/Vasissualiyp/orberad-limits) |
| Notification hooks | Desktop, webhook and ntfy notifications, and a reminder when an agent waits too long. | [orberad-notify-hooks](https://github.com/Vasissualiyp/orberad-notify-hooks) |
| Templates | Start agents from templates mined from what you started before. | [orberad-templates](https://github.com/Vasissualiyp/orberad-templates) |
| Quickchat | One message picks the group, the machine and the directory, and starts an agent there after you confirm. | [orberad-quickchat](https://github.com/Vasissualiyp/orberad-quickchat) |
| Schedules | See your assistant's scheduled jobs, their runs and switches, and turn switches on or off. Needs command-bridge. | [orberad-schedules](https://github.com/Vasissualiyp/orberad-schedules) |
| Concierge | A chat about your whole fleet that answers with links and proposes plans, which run only after you confirm them. | [orberad-concierge](https://github.com/Vasissualiyp/orberad-concierge) |
| Concierge escalate | Hand what the concierge could not do to a coding agent, after you confirm it. Needs concierge. | [orberad-concierge-escalate](https://github.com/Vasissualiyp/orberad-concierge-escalate) |
| Concierge voice | Talk to the concierge and hear its answers. Needs concierge, voice. | [orberad-concierge-voice](https://github.com/Vasissualiyp/orberad-concierge-voice) |
| Assistant chat | Talk with your assistant in Orberad and see one feed of what happened outside your agents. Conversations need command-bridge. | [orberad-assistant-chat](https://github.com/Vasissualiyp/orberad-assistant-chat) |
| Voice | Dictate into message boxes and let other plugins turn speech into text and text into speech. | [orberad-voice](https://github.com/Vasissualiyp/orberad-voice) |
| Voice notes | Record dictations and lectures in the browser; they are transcribed in the background into notes you can read, edit and export. Needs voice. | [orberad-voice-notes](https://github.com/Vasissualiyp/orberad-voice-notes) |
| New look | A second design for the web app: calmer colours, larger agents, readable names. | [orberad-look-new](https://github.com/Vasissualiyp/orberad-look-new) |
| Graph cells | Draws the groups of the graph as a map of cells instead of circles. | [orberad-graph-cells](https://github.com/Vasissualiyp/orberad-graph-cells) |
| Graph clues | Hint letters on the graph: pick a group, then an agent, from the keyboard. | [orberad-graph-clues](https://github.com/Vasissualiyp/orberad-graph-clues) |
| Talk links | Shows messages between agents as links in the graph. | [orberad-talk-links](https://github.com/Vasissualiyp/orberad-talk-links) |
| Name topics | A topic of two or three words, or a short summary, beside each agent's name. | [orberad-name-topics](https://github.com/Vasissualiyp/orberad-name-topics) |
| Auto group | A model suggests the group of agents that no rule places. | [orberad-auto-group](https://github.com/Vasissualiyp/orberad-auto-group) |
| Skills | Browse the skills of your coding agents and edit their settings. | [orberad-skills](https://github.com/Vasissualiyp/orberad-skills) |
| Command bridge | Reach an external assistant program through a documented JSON contract. | [orberad-command-bridge](https://github.com/Vasissualiyp/orberad-command-bridge) |
| Planner | Your agenda, calendar and tasks beside your agents, with items pinned to groups. Its built-in source needs command-bridge. | [orberad-planner](https://github.com/Vasissualiyp/orberad-planner) |
| Documents | Find documents of your archive, give them to agents, and file what agents made. Its built-in source needs command-bridge. | [orberad-documents](https://github.com/Vasissualiyp/orberad-documents) |
| Job applications | A tracker for job applications: stages, materials, charts and next steps. | [orberad-job-applications](https://github.com/Vasissualiyp/orberad-job-applications) |
| Browser fill | A visible browser fills in application forms from your own profile. You submit. Needs job-applications. | [orberad-browser-fill](https://github.com/Vasissualiyp/orberad-browser-fill) |
| Home | Lights, switches, scenes and scripts of your Home Assistant, as a page and a command. | [orberad-home](https://github.com/Vasissualiyp/orberad-home) |
| Homebox | Read and search your Homebox inventory: locations, items and photos, as a page and a command. | [orberad-homebox](https://github.com/Vasissualiyp/orberad-homebox) |
| Homebox packing | Pack boxes by photo: a plan you check, written to Homebox only after you confirm, with undo. Needs homebox. | [orberad-homebox-pack](https://github.com/Vasissualiyp/orberad-homebox-pack) |
| SSH gateways | Machines that can only be reached through another machine that already holds a login. | [orberad-ssh-gateways](https://github.com/Vasissualiyp/orberad-ssh-gateways) |
| Cluster jobs | Your Slurm, PBS and tagged-process jobs in one list, with the agent that submitted each. | [orberad-cluster-jobs](https://github.com/Vasissualiyp/orberad-cluster-jobs) |
| tmux launcher | Pick any tmux session or agent in the terminal, and open it or go to its window. | [orberad-tmux-launcher](https://github.com/Vasissualiyp/orberad-tmux-launcher) |
| OpenID Connect sign-in | Sign in with your own OpenID Connect provider. | [orberad-login-oidc](https://github.com/Vasissualiyp/orberad-login-oidc) |
| Proxy sign-in | Sign in as the user that a trusted reverse proxy names. | [orberad-login-proxy](https://github.com/Vasissualiyp/orberad-login-proxy) |
| Cloudflare Access sign-in | Sign in with the Cloudflare Access login in front of the server. Needs login-oidc. | [orberad-login-cloudflare](https://github.com/Vasissualiyp/orberad-login-cloudflare) |
| Headset (coming) | The fleet as a WebXR space: groups, agents, chats and rooms in a headset. | [orberad-xr](https://github.com/Vasissualiyp/orberad-xr) |
| Telegram (coming) | See, read and answer your agents from a private Telegram chat with your own bot. | [orberad-telegram](https://github.com/Vasissualiyp/orberad-telegram) |
| City (coming) | A calm office building in which your agents work, live and as a replay of the day. | [orberad-city](https://github.com/Vasissualiyp/orberad-city) |

## Security

The web server listens on this machine only unless you configure otherwise, and every browser signs in (a
one-time pairing code, a passkey or another method) to get a device session, which you can revoke. It does
not defend against processes running as your own user, agents included: they can read its files and pair a
browser. Read [SECURITY.md](SECURITY.md) before you rely on it.

## Limits and what is not verified

- This is an early version.
- Agents are managed when `orberad` started them. A session you start yourself does not appear in the list,
  unless it is on a tmux server you name under `[discover] extra_sockets`, and then it can only be read.
- Codex was never run against this program. Parts of the opencode support are unchecked.
- The pictures of the phone come from a browser at phone size, not from a phone.

## For plugin authors

[docs/plugin-authors.md](docs/plugin-authors.md), [docs/extending.md](docs/extending.md) and the contract,
[docs/interfaces.md](docs/interfaces.md), which marks what is available and what is planned.

## Development

`nix develop` gives a shell with everything; `scripts/check fast` runs lint and unit tests. See
[docs/development.md](docs/development.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

## Documentation

- [docs/workspaces.md](docs/workspaces.md): panes side by side
- [docs/timeline.md](docs/timeline.md): what each agent did and when
- [docs/notifications.md](docs/notifications.md): push and in-page notes
- [docs/groups.md](docs/groups.md): groups, rules and projects
- [docs/hosts.md](docs/hosts.md): other machines over ssh
- [docs/mcp.md](docs/mcp.md): the fleet tools agents get

## Licence

GNU Affero General Public License, version 3 or later (AGPL-3.0-or-later), see [LICENSE](LICENSE). If you
change the program and let others use it over a network, the licence asks you to offer them your source. The
server does this itself: every signed-in browser can download the running program's source from
`/about/source.tar.gz`, and `orberad --version` says where the source is.
