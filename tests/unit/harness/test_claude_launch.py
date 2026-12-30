from __future__ import annotations

import json
import shlex

import pytest

from orberad.harness.claude import HARNESS
from orberad.kernel.errors import HarnessError
from orberad.model.types import LaunchSpec

HOOK = ("/opt/my tools/python", "-m", "orberad.hook")
RUN = "/srv/run/claude-0123456789ab"
SETTINGS = f"{RUN}/claude-settings.json"


def spec(**changes: object) -> LaunchSpec:
    values = {
        "key": "claude-0123456789ab",
        "ref": "box1/claude-0123456789ab",
        "kind": "claude",
        "cwd": "/home/alice/demo-project",
        "run_dir": RUN,
        "hook_argv": HOOK,
    }
    return LaunchSpec(**{**values, **changes})


def test_plain_argv() -> None:
    launch = HARNESS.launch(spec())
    assert launch.argv == ("claude", "--settings", SETTINGS)
    assert launch.window_name == "claude:demo-project"
    assert launch.prompt_in_argv
    assert launch.env == {}
    assert list(launch.files) == ["claude-settings.json"]


def test_full_argv_order() -> None:
    launch = HARNESS.launch(
        spec(
            model="m1",
            resume="sess-1",
            args=("--verbose",),
            prompt="-rf is a flag",
            settings={"command": ["wrap", "claude"], "args": ["--x"]},
        )
    )
    assert launch.argv == (
        "wrap", "claude", "--x", "--settings", SETTINGS, "--model", "m1",
        "--resume", "sess-1", "--verbose", "--", "-rf is a flag",
    )  # fmt: skip


def test_command_as_one_string() -> None:
    launch = HARNESS.launch(spec(settings={"command": "env 'A=b c' claude", "args": "--y 'z w'"}))
    assert launch.argv[:5] == ("env", "A=b c", "claude", "--y", "z w")


@pytest.mark.parametrize(
    "settings",
    [{"command": []}, {"command": ""}, {"command": 3}, {"args": [1]}, {"command": "'open"}],
)
def test_bad_settings(settings: dict) -> None:
    with pytest.raises(HarnessError):
        HARNESS.launch(spec(settings=settings))


def test_settings_file() -> None:
    hooks = json.loads(HARNESS.launch(spec()).files["claude-settings.json"])["hooks"]
    events = [
        "SessionStart", "UserPromptSubmit", "Notification", "Stop", "StopFailure",
        "SessionEnd", "PreToolUse", "PostToolUse", "PermissionRequest",
    ]  # fmt: skip
    assert sorted(hooks) == sorted(events)
    for event in events:
        [entry] = hooks[event]
        [hook] = entry["hooks"]
        assert hook == {
            "type": "command",
            "command": shlex.join((*HOOK, "claude", event)),
            "timeout": 4,
            "async": True,
        }
        assert shlex.split(hook["command"]) == [*HOOK, "claude", event]
        assert entry.get("matcher") == ("AskUserQuestion" if event == "PostToolUse" else None)


def test_settings_file_keeps_unicode() -> None:
    launch = HARNESS.launch(spec(hook_argv=("/opt/ünï/python",)))
    content = launch.files["claude-settings.json"]
    assert "ünï" in content
    assert content.startswith('{\n  "hooks"')


def test_mcp_server_file() -> None:
    mcp = {"name": "orberad", "command": ["/opt/py", "-m", "orberad", "mcp"], "env": {"A": "b"}}
    env = {"ORBERAD_HOME": "/srv/orberad", "XDG_STATE_HOME": "/srv/state", "TOKEN": "no"}
    launch = HARNESS.launch(spec(mcp=mcp, env=env, model="m1"))
    path = f"{RUN}/claude-mcp.json"
    assert launch.argv == ("claude", "--settings", SETTINGS, "--mcp-config", path, "--model", "m1")
    assert json.loads(launch.files["claude-mcp.json"]) == {
        "mcpServers": {
            "orberad": {
                "type": "stdio",
                "command": "/opt/py",
                "args": ["-m", "orberad", "mcp"],
                "env": {"A": "b", "ORBERAD_HOME": "/srv/orberad", "XDG_STATE_HOME": "/srv/state"},
            }
        }
    }
