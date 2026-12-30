"""Real tmux: an extra socket of the test's own, the environment of a started agent, and the
resize before a capture."""

import shutil
import sys
import time
from pathlib import Path

import pytest

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.kernel import config
from agentctl_core.model.types import Actor, Launch, StartSpec
from agentctl_core.testing.agents import InMemoryHarness, install_harness, make_context
from agentctl_core.tmux.server import TmuxServer

PERSON = Actor("cli", human=True)


def until(check) -> None:
    deadline = time.monotonic() + 10
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.05)


def test_a_pane_of_an_extra_socket_is_found(tmp_path: Path, tmux_server, monkeypatch) -> None:
    own = TmuxServer(tmux_server.socket.with_suffix(".own"), tmux_bin=tmux_server.tmux_bin)
    program = tmp_path / "claude"
    shutil.copy(shutil.which("bash"), program)
    tmux_server.new_window(
        "s", str(tmp_path), [str(program), "-c", "sleep 60; :"], env={}, name="w"
    )
    ctx = make_context(tmp_path, tmux=own)
    ctx.paths.config_file.parent.mkdir(parents=True, exist_ok=True)
    ctx.paths.config_file.write_text(f'[discover]\nextra_sockets = ["{tmux_server.socket}"]\n')
    ctx.config = config.load(ctx.paths)
    restore = records.use(ctx)
    try:
        from agentctl_core.agents.discover import sweep_extra

        def found() -> bool:
            sweep_extra(None)
            return bool(ctx.store.all())

        until(found)
        [rec] = ctx.store.all()
        assert (rec.kind, rec.origin) == ("claude", "discovered")
    finally:
        restore()


class Printer(InMemoryHarness):
    def __init__(self, out: Path) -> None:
        super().__init__()
        self.out = out

    def launch(self, spec):
        code = (
            "import os,sys,time; open(sys.argv[1],'w').write(os.environ['TOKEN']); time.sleep(60)"
        )
        return Launch((sys.executable, "-c", code, str(self.out)))


@pytest.fixture
def started(tmp_path: Path, tmux_server):
    ctx = make_context(tmp_path, tmux=tmux_server)
    harness = Printer(tmp_path / "out")
    restore_ctx, restore_harness = records.use(ctx), install_harness(harness)
    secret = "value-that-must-not-show-4711"
    rec = agents.start(StartSpec("memory", str(tmp_path), PERSON, env={"TOKEN": secret}))
    yield rec, secret, harness.out
    restore_harness()
    restore_ctx()


def test_the_environment_arrives_and_no_command_line_holds_it(started) -> None:
    _, secret, out = started
    until(lambda: out.exists() and out.read_text() == secret)
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            assert secret.encode() not in cmdline.read_bytes()
        except OSError:
            continue


def test_a_window_is_resized_unless_the_server_is_not_ours(started, tmux_server) -> None:
    rec, _, _ = started
    text = agents.peek(rec, actor=PERSON, fit=(100, 30))
    assert (text.fit, text.fit_why, text.cols, text.rows) == (True, "", 100, 30)
    text = agents.peek(rec, actor=PERSON, fit=(1, 9999))
    assert (text.cols, text.rows) == (20, 300)
    viewer = agents.peek(rec, actor=Actor("web", role="viewer"), fit=(80, 24))
    assert not viewer.fit and "viewer" in viewer.fit_why and viewer.cols == 20
    assert "window-size" not in tmux_server.run("show-options", "-w", "-t", rec.tmux.pane_id)
