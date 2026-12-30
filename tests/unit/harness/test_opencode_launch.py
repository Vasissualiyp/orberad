from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from agentctl_core.harness.opencode import HARNESS, launch
from agentctl_core.kernel.errors import HarnessError
from agentctl_core.model.types import LaunchSpec


def spec(tmp_path: Path, **changes) -> LaunchSpec:
    values = {
        "key": "opencode-0123456789ab",
        "ref": "box1/opencode-0123456789ab",
        "kind": "opencode",
        "cwd": "/home/alice/src/demo-project",
        "run_dir": str(tmp_path),
        "hook_argv": ("python", "-m", "agentctl_core.hook"),
    }
    return LaunchSpec(**{**values, **changes})


def config_of(result) -> dict:
    return json.loads(result.env["OPENCODE_CONFIG_CONTENT"])


def test_plain_launch(tmp_path: Path) -> None:
    result = HARNESS.launch(spec(tmp_path))
    assert result.argv == ("opencode", "--standalone")
    assert config_of(result) == {"plugins": [str(launch.PLUGIN_DIR)]}
    assert (launch.PLUGIN_DIR / "index.js").is_file()
    assert result.env["ACTL_OC_INBOX"] == str(tmp_path / "oc-inbox")
    assert result.env["ACTL_OC_REPLIES"] == str(tmp_path / "oc-replies")
    assert result.env["ACTL_OC_SESSION"] == ""
    assert set(result.files) == {"oc-inbox/.keep", "oc-replies/.keep"}
    assert result.window_name == "opencode:demo-project"
    assert all(re.fullmatch(r"[A-Z_]+", name) for name in result.env)


def test_resume_model_mcp_and_a_prompt_with_a_dash(tmp_path: Path) -> None:
    mcp = {"name": "actl", "command": ["python", "-m", "agentctl_core", "mcp"], "env": {}}
    result = HARNESS.launch(
        spec(
            tmp_path,
            resume="ses_0000demo",
            model="provider/model",
            mcp=mcp,
            args=("--x",),
            prompt="-v now",
            settings={"command": "nix run opencode", "args": ["--quiet"]},
        )
    )
    assert result.argv == (
        *("nix", "run", "opencode", "--quiet", "--standalone", "--session", "ses_0000demo"),
        *("--x", "--prompt=-v now"),
    )
    content = config_of(result)
    assert content["model"] == "provider/model"
    assert content["mcp"] == {"servers": {"actl": {"type": "local", "command": mcp["command"]}}}
    assert result.env["ACTL_OC_SESSION"] == "ses_0000demo"


@pytest.mark.parametrize("settings", [{"command": []}, {"args": 7}, {"command": "'"}])
def test_bad_settings(tmp_path: Path, settings: dict) -> None:
    with pytest.raises(HarnessError):
        HARNESS.launch(spec(tmp_path, settings=settings))


def test_missing_plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(launch, "PLUGIN_DIR", tmp_path)
    with pytest.raises(HarnessError):
        HARNESS.launch(spec(tmp_path))
