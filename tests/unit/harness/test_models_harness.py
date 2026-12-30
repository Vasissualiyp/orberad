import sys
from dataclasses import replace

import pytest

from agentctl_core.harness import registry
from agentctl_core.harness.claude import models as claude
from agentctl_core.harness.claude import submit
from agentctl_core.harness.codex import models as codex
from agentctl_core.harness.opencode import inbox
from agentctl_core.harness.opencode import models as opencode
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Agent, TmuxLoc
from agentctl_core.testing.agents import FakeTmux
from agentctl_core.tmux import server as tmux

REC = Agent(
    key="claude-demo",
    host="box1",
    kind="claude",
    session_id="ses_0000demo",
    tmux=TmuxLoc(socket="actl-fake.sock", pane_id="%0"),
)


def stub(tmp_path, body: str) -> dict:
    path = tmp_path / "stub.py"
    path.write_text(body)
    return {"command": [sys.executable, str(path)]}


@pytest.fixture
def pane(monkeypatch) -> FakeTmux:
    fake = FakeTmux()
    monkeypatch.setattr(tmux, "server_for", lambda rec: fake)
    monkeypatch.setattr(submit, "clock", FakeClock())
    monkeypatch.setattr(claude, "clock", FakeClock())
    return fake


def test_claude_lists_its_aliases_and_the_configured_ids() -> None:
    harness = registry.get("claude")
    listed = harness.models({"models": ["claude-demo-1"]})
    assert [m.id for m in listed] == ["default", "opus", "sonnet", "haiku", "claude-demo-1"]
    assert [m.default for m in listed] == [True, False, False, False, False]


def test_claude_types_nothing_into_a_menu(pane) -> None:
    pane.screen = "Do you want to proceed?\n❯ 1. Yes\n  2. No\nEsc to cancel"
    with pytest.raises(Refused) as caught:
        registry.get("claude").switch_model(REC, "opus")
    assert caught.value.code == "permission_pending" and not pane.sent


def test_opencode_lists_one_model_per_line(tmp_path) -> None:
    body = "import sys\nassert sys.argv[1:] == ['models']\n"
    body += "print('acme/small-1\\nacme/group/large\\nnot a model\\n')\n"
    listed = registry.get("opencode").models(stub(tmp_path, body))
    assert [(m.id, m.label, m.provider) for m in listed] == [
        ("acme/small-1", "small-1", "acme"),
        ("acme/group/large", "group/large", "acme"),
    ]


def test_opencode_asks_the_plugin_to_switch(monkeypatch) -> None:
    asked = []
    monkeypatch.setattr(inbox, "request", lambda rec, op, args: asked.append((op, args)))
    opencode.switch_model(REC, "acme/group/large")
    model = {"providerID": "acme", "id": "group/large"}
    assert asked == [("session.switchModel", {"sessionID": "ses_0000demo", "model": model})]
    for rec, name, code in (
        (REC, "large", "bad_request"),
        (replace(REC, session_id=None), "acme/large", "unsupported"),
    ):
        with pytest.raises(Refused) as caught:
            opencode.switch_model(rec, name)
        assert caught.value.code == code
    assert len(asked) == 1


@pytest.mark.parametrize("wrapped", [False, True])
def test_codex_reads_both_shapes(tmp_path, monkeypatch, wrapped) -> None:
    rows = "[{'slug': 'demo-1', 'display_name': 'Demo One', 'visibility': 'list'},"
    rows += " {'id': 'demo-2'}, {'slug': 'secret', 'visibility': 'hide'}, 'junk', {}]"
    body = f"import json, sys\nassert sys.argv[1:] == ['debug', 'models']\nrows = {rows}\n"
    body += f"print(json.dumps({{'models': rows}} if {wrapped} else rows))\n"
    path = tmp_path / "codex"  # found on PATH, ahead of the failing stub
    path.write_text(f"#!{sys.executable}\n{body}")
    path.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")
    listed = registry.get("codex").models({})
    assert [(m.id, m.label) for m in listed] == [("demo-1", "Demo One"), ("demo-2", "demo-2")]


@pytest.mark.parametrize("module", [codex, opencode])
def test_a_listing_that_hangs_or_fails_gives_nothing(tmp_path, monkeypatch, module) -> None:
    assert module.models(stub(tmp_path, "raise SystemExit(1)\n")) == ()
    monkeypatch.setattr(module, "TIMEOUT_S", 0.2)
    assert module.models(stub(tmp_path, "import time\ntime.sleep(20)\n")) == ()
    assert module.models({"command": [str(tmp_path / "absent")]}) == ()


def test_codex_cannot_switch() -> None:
    with pytest.raises(Refused) as caught:
        registry.get("codex").switch_model(REC, "demo-1")
    assert caught.value.code == "unsupported"
