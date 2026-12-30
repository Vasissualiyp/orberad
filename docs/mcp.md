# The fleet tools agents get

Each agent that `orberad` starts gets an MCP server, `orberad mcp`, with tools to see, start and message other agents. It is
given to that agent at launch: nothing is written into the harness's global configuration. `mcp = false` under
`[agents]` in the config switches it off. The tools work across machines (see [hosts.md](hosts.md)).

| Tool | What it does | Who may |
|---|---|---|
| `fleet_resolve` | find agents by ref or name | any agent |
| `fleet_list` | list agents, by group or machine | any agent |
| `fleet_context` | read an agent's recent conversation | any agent |
| `fleet_history` | search the conversations of every machine | any agent |
| `fleet_sessions` | list past sessions of this machine | any agent |
| `fleet_groups` | show groups and projects | any agent |
| `fleet_group` | change them; `merge` and `rm` need `confirm` | any agent |
| `fleet_send` | message another agent | any agent |
| `fleet_wait` | wait until agents stop, need attention, end or change | any agent |
| `fleet_spawn` | start a worker, which then belongs to the caller | any agent |
| `fleet_duplicate` | start an agent like another one | any agent |
| `fleet_handoff` | hand an agent's work to a new agent | any agent |
| `fleet_mark` | mark done, idle or working | itself and its workers |
| `fleet_rename` | rename | itself and its workers |
| `fleet_kill` | end an agent | its workers only |
| `fleet_cleanup` | delete dead records; a dry run unless confirmed | its workers only |
| `fleet_publish_file` | put a file into the caller's own outbox | itself |

A server that cannot tell which agent called it can read, but cannot end, rename or delete anything.

## Messages between agents

A message from an agent starts with a line such as `[orberad-message from=box1/fake-000000000001 hop=1/3]`. A chain of
agents answering each other stops after 3 hops; a person typing into an agent starts the count again. Nobody can
message themselves, a subagent, or an agent that is waiting on a permission prompt.

## Limits

| What | Limit |
|---|---|
| messages from one agent to another | 6 per 10 minutes |
| messages from one agent | 40 per hour |
| agents ended, renames | 10 per hour each |
| group changes | 40 per hour |
| clean-ups | 3 per hour |
| agents started | 3 per minute; a daily cap with `starts_per_day` under `[mcp]` |

The same counts hold for what an agent runs on the command line: `orberad send` and `orberad put`, `kill`, `name`,
`group` and `sweep --yes` take from them. A person is never limited.

Text an agent reads through these tools is marked as data, not instructions, and secrets that look like tokens are
removed from it.

`fleet_publish_file` takes a path, relative to the agent's working directory. The file then shows with the agent's
files in the web page and in `orberad outbox`.

## What agents never get

- answering permission prompts or questions;
- sending with force;
- ending or deleting agents they did not start.
