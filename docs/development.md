# Development

## Set-up

With Nix, `nix develop` gives a shell with Python, uv, Node, tmux and the browsers. Without Nix, install Python 3.11 or
newer, tmux 3.2 or newer and Node, and let Playwright fetch its browsers (`.venv/bin/playwright install`).

```
uv venv && uv pip install -e ".[dev]"
npm ci
```

## Checks

`scripts/check MODE` runs the checks; `PYTHON` picks another interpreter.

| Mode | Runs |
|---|---|
| `lint` | ruff format and check, size limits, and for JavaScript eslint, prettier and `tsc` |
| `unit` | the tests that need neither a real tmux nor a browser |
| `integration` | the tests with the real tmux and real processes |
| `js` | `node --test` on the pure JavaScript modules |
| `e2e` | the browser tests |
| `size` | the size limits alone |
| `fast` | `lint` and `unit`; run it before every commit |
| `full` | everything |

Each run keeps its temporary files, those of failed tests included, in one directory under `/tmp` and removes it with
the run; to keep a failed test's files, run `pytest` directly (it keeps them for the last run in `$TMPDIR/pytest-of-$USER`).

## Test isolation

Every test gets its own `ORBERAD_HOME`, `HOME` and XDG directories, the host name `box1`, and no `ORBERAD_*` or tmux
variables from outside. Failing stubs of `ssh`, `tmux`, the harnesses and the like come first on `PATH`, and only
loopback connections are allowed. No test may wait by sleeping a fixed time: poll with a deadline, or use `FakeClock`.

All of this is the pytest plugin `orberad.testing.isolation` (contract, section 2.1); `tests/conftest.py` loads
it, and a plugin's tests get the same with `pytest_plugins = ["orberad.testing.isolation"]` in their conftest.
Tests that need the real tmux opt in through its `real_tmux_bin`, `tmux_socket` or `tmux_server` fixtures, which use
a socket of their own and clean it up. Shared helpers live in `orberad.testing`;
those that start the program or open its stores refuse to run unless `ORBERAD_HOME` is set, so that a script
outside pytest cannot write into your own directories.

Browser tests share a pool of slots, one by default, so that several checkouts on one machine do not run browsers all at
once; `ORBERAD_E2E_SLOTS` sets the number.

When you try the program by hand, give it a home of its own: `export ORBERAD_HOME=$(mktemp -d)`.

## Size limits

The whole program has at most 41,400 lines of Python and 29,900 of JavaScript, counted as the lines of `src/` that are
neither blank nor a comment (docstrings count), without `testing/`, `fixture/` and `vendor/` (`scripts/check size`).
A change that needs more says why, and raises the number in `scripts/size_check.py` and here in its own commit.

A Python module has at most 400 lines and a function at most 80; past 600 and 120 the check fails. JavaScript modules
follow the module limits, test modules have at most 800 lines. `scripts/size-allow.txt` can grant an exception, and is
meant to stay empty: split the module instead.

## The fixture server and screenshots

`orberad web serve --fixture` serves the web page over a generated, deterministic fleet. `--seed` picks another one (`-1`
is empty), `--clock` and `--speed` control its time. Its titles and texts are ordinary ones, to be looked at;
`--hostile` gives the set that tries to break a page (markup, very long lines, control characters). Tests always get
that set: the helpers in `orberad.testing` add `--hostile` themselves (`ServerProcess(..., clean=True)` does not),
and `FixtureBackend()` is hostile by default.

`scripts/shots OUTDIR` saves screenshots of the main views, desktop and phone, light and dark.

`scripts/demo-skeleton` runs the whole chain with real processes and a real browser. It needs `ORBERAD_HOME` set to an
empty directory:

```
ORBERAD_HOME=$(mktemp -d) scripts/demo-skeleton
```

`scripts/demo-plugins` is the same for plugins: one is written, installed from git, used (command, fleet tool, page),
updated, rolled back, switched off and removed; then plugins that are broken, hang, lack another, extend another, need
a Python package and end the server (safe mode). It needs `ORBERAD_HOME` empty or unset, and the `orberad` to test in
`ORBERAD` (default: the one on `PATH`); it prints one line per step and `demo-plugins: OK`:

```
ORBERAD_HOME=$(mktemp -d) scripts/demo-plugins
```

## Exit codes of `orberad`

| Code | Meaning |
|---|---|
| 0 | ok |
| 1 | internal or other error |
| 2 | usage, bad request or config |
| 3 | refused, denied or rate limited |
| 4 | not found or ambiguous |
| 5 | stale or conflict |
| 130 | interrupted |

With `--json`, a command prints one JSON object; an error is `{"error", "code"}` on standard error. A traceback of an
internal error is logged; with `--json` set `ORBERAD_LOG=debug` to see it.

## Commits

Write the subject in plain English saying what the change does, and put no secrets, personal data, host names or home
paths in code, tests or messages. Examples use `alice`, `box1`, `192.0.2.x` and `example.com`; a test checks some of this.
