# orberad

A small program that controls coding agents; everything else is a plugin. The contract is
[docs/interfaces.md](docs/interfaces.md): read the sections for what you touch.

## Layout (`src/orberad/`)

- `kernel/`: config, stores, journal, bus, extension points, start-up, errors
- `model/`: the types of agents, turns and the fleet; the record store
- `tmux/`: the program's own tmux server
- `harness/`: the harness interface, Claude Code and a fake agent
- `agents/`: start, send, peek, kill and the rails
- `auth/`: pairing, device sessions, CSRF, rate limits, audit
- `web/`: the server, the request pipeline, routes, the fixture backend, the static front end
- `cli/`: one module per command
- `plugins/`: manifest, lock, loader and the author tools of installable plugins (imports only `kernel`)
- `testing/`: shared test helpers
- `builtin.py`, `entry.py`, `hook.py`: the contributor list, the `orberad` program, the hook harnesses call

## Rules

- Imports follow the order in section 2 of the contract; `tests/test_imports.py` enforces it.
- Modules up to 400 lines, functions up to 80 (hard limits 600 and 120).
- Neutral names only (`alice`, `box1`, `192.0.2.x`, `example.com`); no home paths, hosts or real data.
- No network in tests beyond loopback. tmux only on the program's own socket, or a test's.
- When trying things by hand, set `ORBERAD_HOME` to a temporary directory.
- A change to an interface updates the contract, declarations, callers and tests in one commit.

## Commands

```
scripts/check fast                    # lint and unit tests, before every commit
scripts/check full                    # also real tmux, JavaScript and browsers
scripts/check e2e                     # browser tests only
scripts/check size                    # size limits
orberad web serve --fixture              # the web page over a made-up fleet
ORBERAD_HOME=$(mktemp -d) scripts/demo-skeleton    # the whole chain, end to end
```

More in [docs/development.md](docs/development.md) and [docs/extending.md](docs/extending.md).
