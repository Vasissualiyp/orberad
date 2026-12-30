"""A plugin's chat answers a real agent through a real server; the other ways to do it do not."""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agentctl_core.agents import records
from agentctl_core.agents.shown import digest
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import end_tmux, plugins, web

pytestmark = pytest.mark.integration

CHANNEL = "sample-chat.owner"
SUBJECT = "chat-alice"

MANIFEST = """manifest = 1
id = "sample-chat"
name = "Sample chat"
version = "0.1.0"
description = "A chat that shows prompts and takes taps, for the tests of person channels."
license = "AGPL-3.0-or-later"

[requires]
core = ">=1.16,<2"

[entry]
python = "actl_sample_chat:contributor"
"""

PLUGIN = '''"""Its page is the chat: each route does what a bot would do with a message."""

from agentctl_core.kernel.contrib import PersonChannel, Policy, Route
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.codec import to_dict

CHANNEL = "sample-chat.owner"


class Plugin:
    id = owner = "sample-chat"

    def register(self, api):
        api.points.contribute("core.person_channels", PersonChannel(CHANNEL, "Sample chat"))
        chat = {}
        api.on_ready(lambda booted: chat.update(it=api.person_channel(CHANNEL)))

        def turn(request):
            from agentctl_core.web.http import Response

            given = dict(request.json)
            what = given.pop("do")
            try:
                found = getattr(chat["it"], what)(**given)
            except Refused as error:
                return Response.json({"refused": error.code, "why": str(error)})
            plain = found if isinstance(found, str | bool) or found is None else to_dict(found)
            return Response.json({"result": plain})

        api.points.contribute(
            "core.routes", Route("POST", "/api/x/sample-chat/turn", turn, Policy(role="owner"))
        )


def contributor():
    return Plugin()
'''


def tree(tmp_path: Path) -> Path:
    root = tmp_path / "sample-chat"
    package = root / "src" / "actl_sample_chat"
    package.mkdir(parents=True)
    (root / "plugin.toml").write_text(MANIFEST)
    (package / "__init__.py").write_text(PLUGIN)
    return root


def until(found, what: str):
    deadline = time.monotonic() + 20
    while not (value := found()):
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.05)
    return value


@pytest.fixture
def server(tmp_path: Path, tmux_socket: Path, real_tmux_bin: str):
    home = plugins.home_with(tree(tmp_path), tmp_path / "home")
    paths = Paths.from_env({"ACTL_HOME": str(home)})
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.config_file.write_text(f'[agents]\nanswer_from = ["{CHANNEL}"]\n')
    env = {"ACTL_HOME": str(home)}
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("ACTL_HOME", str(home))
        try:
            with web.ServerProcess(env=env) as process:
                yield process
        finally:  # here: pytest deletes the folder of a passed test, and with it the server's name
            end_tmux(home, real_tmux_bin)


class Chat:
    def __init__(self, server, tmp_path: Path) -> None:
        self.http = web.pair(server.url, server.pair_link)
        self.project = tmp_path / "demo-project"
        self.project.mkdir()

    def post(self, path: str, body: dict) -> dict:
        reply = self.http.post(path, body)
        assert reply.status == 200, reply.body
        return reply.json()

    def turn(self, do: str, **given) -> dict:
        return self.post("/api/x/sample-chat/turn", {"do": do, **given})

    def link(self) -> str:
        code = self.post(f"/api/channels/{CHANNEL}/code", {"via": "click"})["code"]
        return self.turn("redeem", code=code, subject=SUBJECT, name="my chat")["result"]["id"]

    def agent(self, command: str) -> str:
        """An agent that waits at a permission prompt for `command`; returns its ref."""
        body = {"kind": "fake", "cwd": str(self.project), "via": "click"}
        ref = self.post("/api/new", body)["card"]["ref"]
        until(lambda: records.get(ref).state == "idle", "the agent")
        text = "/perm Bash " + json.dumps({"command": command})
        self.post(f"/api/agents/{ref}/send", {"text": text, "via": "click"})
        until(lambda: records.get(ref).state == "needs_permission", "the prompt")
        return ref


@pytest.fixture
def chat(server, tmp_path: Path) -> Chat:
    return Chat(server, tmp_path)


def shown(chat: Chat, ref: str) -> dict:
    prompt = chat.turn("prompt", ref=ref)["result"]
    return {
        "ref": ref,
        "shown": prompt["digest"],
        "expect_since": prompt["since"],
        "choice": "1",
        "label": "Yes",
    }


def still_asks(ref: str) -> None:
    time.sleep(0.5)
    assert records.get(ref).state == "needs_permission"


def test_a_tap_in_the_chat_answers_the_agent(chat: Chat) -> None:
    device = chat.link()
    command = "echo " + "x" * 700
    ref = chat.agent(command)
    prompt = chat.turn("prompt", ref=ref)["result"]
    assert prompt["whole"] and command in prompt["text"] + prompt["input"]
    assert "input" not in json.dumps(chat.http.get("/api/agents").json())
    assert chat.turn("may_answer", device_id=device)["result"] == ""
    found = chat.turn("answer", device_id=device, subject=SUBJECT, **shown(chat, ref))
    assert "result" in found, found
    until(lambda: records.get(ref).state in ("done", "idle"), "the reply")
    journal = Journal(Paths.from_env().journal_dir)
    (event,) = [e for _, e in journal.read(journal.days()[-1]) if e.name == "agent.answered"]
    assert event.data["device"] == device and event.data["surface"] == "plugin:sample-chat"


def test_what_does_not_answer(chat: Chat) -> None:
    device = chat.link()
    ref = chat.agent("echo " + "x" * 7000)
    found = chat.turn("answer", device_id=device, subject=SUBJECT, **shown(chat, ref))
    assert found["refused"] == "unsupported", found
    other = chat.turn("answer", device_id="00000000", subject=SUBJECT, **shown(chat, ref))
    assert other["refused"] == "human_only"
    assert chat.turn("code")["refused"] == "human_only"
    still_asks(ref)

    # A chat code pairs no browser.
    code = chat.post(f"/api/channels/{CHANNEL}/code", {"via": "click"})["code"]
    stranger = web.HttpSession(chat.http.origin)
    assert stranger.post("/login/pair", {"code": code, "name": "x"}).status == 403


def actl(*args: str, stdin: bytes = b"", env: dict | None = None) -> str:
    """A process of its own that no terminal or server is above: it is started by a shell that
    ends at once, so no sshd is among its ancestors."""
    command = shlex.join([sys.executable, "-P", "-m", "agentctl_core", *args])
    out = Path(Paths.from_env().state_dir) / f"out-{time.monotonic_ns()}"
    Path(f"{out}.in").write_bytes(stdin)
    set_env = "".join(f"export {k}={shlex.quote(v)}; " for k, v in (env or {}).items())
    script = f"{set_env}({command} <{out}.in >{out}.tmp 2>&1; mv {out}.tmp {out}) &"
    subprocess.run(["sh", "-c", script], check=True)
    until(out.exists, "the command")
    return out.read_text()


def test_no_process_passes_itself_off_as_the_chat(chat: Chat) -> None:
    chat.link()
    ref = chat.agent("ls")
    rec = records.get(ref)
    args = {
        "answer": {"choice": "1", "label": "Yes"},
        "expect_since": rec.state_since,
        "shown": digest(rec),
        "channel": CHANNEL,
    }
    actor = {"surface": "plugin:sample-chat", "human": False, "agent": None, "role": "owner"}
    payload = {"action": "answer", "ref": ref, "args": args, "actor": actor}
    body = protocol_request("act", payload)
    inside = {"ACTL_AGENT": "fake-000000000abc"}
    for env in (None, inside):
        said = actl("node", "call", "act", stdin=body, env=env)
        assert '"ok":false' in said.replace(" ", ""), said
        assert "human_only" in said or "inside_agent" in said, said
    said = actl("answer", ref, "--choice", "1", env=inside)
    assert "person" in said or "agent" in said, said
    still_asks(ref)


def protocol_request(op: str, payload: dict) -> bytes:
    from agentctl_core.hosts import protocol

    return protocol.request(op, payload, sender="box2")
