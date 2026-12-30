from __future__ import annotations

import hashlib
import itertools
import json
import shlex
import tomllib

from orberad.harness.codex import HARNESS, launch
from orberad.model.types import LaunchSpec

HOOK = ("/opt/some place/python", "-m", "marker.hook")
SESSION = "11111111-2222-4333-8444-555555555555"


def spec(**changes: object) -> LaunchSpec:
    values: dict = {
        "key": "codex-0123456789ab",
        "ref": "box1/codex-0123456789ab",
        "kind": "codex",
        "cwd": "/home/alice/src/demo-project",
        "run_dir": "/home/alice/run",
        "hook_argv": HOOK,
    }
    return LaunchSpec(**{**values, **changes})


def options(argv: tuple[str, ...]) -> dict:
    """Every -c value, parsed as TOML."""
    found: dict = {}
    for flag, value in itertools.pairwise(argv):
        if flag != "-c":
            continue
        name, _, body = value.partition("=")
        found[name] = tomllib.loads(f"k = {body}")["k"]
    return found


def expected_hash(snake: str, command: str, timeout: int) -> str:
    hook = {"type": "command", "command": command, "timeout": timeout, "async": False}
    data = {"event_name": snake, "hooks": [hook]}
    packed = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(packed.encode()).hexdigest()


def test_one_option_per_event_and_their_trust() -> None:
    found = options(HARNESS.launch(spec()).argv)
    state = found.pop("hooks.state")
    assert sorted(found) == sorted(f"hooks.{event}" for event in launch.EVENTS)
    assert len(state) == len(launch.EVENTS) == 8
    for event in launch.EVENTS:
        hook = found[f"hooks.{event}"][0]["hooks"][0]
        assert shlex.split(hook["command"]) == [*HOOK, "codex", event]
        assert hook["timeout"] == (3 if event in ("SessionEnd", "Interrupt") else 4)
        snake = launch.snake(event)
        key = f"/<session-flags>/config.toml:{snake}:0:0"
        assert state[key]["trusted_hash"] == expected_hash(snake, hook["command"], hook["timeout"])
    assert launch.snake("UserPromptSubmit") == "user_prompt_submit"


def test_order_model_and_prompt() -> None:
    built = HARNESS.launch(spec(prompt="-v; $(true)", model="m-1", args=("--flag",)))
    assert built.argv[:2] == ("codex", "-c")
    assert built.argv[-5:] == ("-m", "m-1", "--flag", "--", "-v; $(true)")
    assert built.window_name == "codex:demo-project" and built.prompt_in_argv
    assert not any("dangerously" in word for word in built.argv)
    assert "--" not in HARNESS.launch(spec()).argv


def test_resume_comes_first_and_the_id_last() -> None:
    built = HARNESS.launch(spec(resume=SESSION, prompt="go on"))
    assert built.argv[:2] == ("codex", "resume")
    assert built.argv[-3:] == ("--", SESSION, "go on")
    assert HARNESS.launch(spec(resume=SESSION)).argv[-2:] == ("--", SESSION)


def test_configured_command() -> None:
    built = HARNESS.launch(spec(settings={"command": "env X=1 codex", "args": ["-s"]}))
    assert built.argv[:4] == ("env", "X=1", "codex", "-s")


def test_mcp_server_gets_only_our_variables() -> None:
    mcp = {"name": "orberad", "command": ["/usr/bin/python3", "-m", "x"], "env": {"ORBERAD_A": "1"}}
    env = {
        "ORBERAD_HOME": "/home/alice/a 😀",
        "XDG_DATA_HOME": "/d",
        "TOKEN": "no",
        "ORBERAD_B-D": "x",
    }
    server = options(HARNESS.launch(spec(mcp=mcp, env=env)).argv)["mcp_servers.orberad"]
    assert server["command"] == "/usr/bin/python3" and server["args"] == ["-m", "x"]
    assert server["env"] == {
        "ORBERAD_A": "1",
        "ORBERAD_HOME": "/home/alice/a 😀",
        "XDG_DATA_HOME": "/d",
    }
