import argparse
import asyncio
import io
import json
import os
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core import entry
from agentctl_core.agents import attach
from agentctl_core.auth import pairing, runtime
from agentctl_core.auth.exposure import Enrolled
from agentctl_core.auth.setup import SetupState
from agentctl_core.kernel import config
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.contrib import RateCategory
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Actor
from agentctl_core.testing.plugins import home_with, make_tree
from agentctl_core.testing.web import InProcessServer, fake_context
from agentctl_core.web import cmd, listeners, serve
from agentctl_core.web.statefile import StateFile


class _Category:
    id = "test.rates"
    owner = "core"

    def register(self, api):
        api.points.contribute("core.rate_limits", RateCategory("mine", 2))


def test_the_context_of_a_booted_process() -> None:
    with InProcessServer([_Category()], settings={"web": {"public_url": ""}}) as server:
        context = server.context
        assert context.public_url is None
        assert context.epoch == "0a0a0a" and context.build == "" and context.hub is None
        assert len(context.instance) == 12
        assert context.limiter.allow("k", ["mine", "post"])[0]
        assert context.limiter.allow("k", ["mine"])[0]
        assert not context.limiter.allow("k", ["mine"])[0]


def test_web_json_is_written_and_removed() -> None:
    paths = Paths.from_env()
    paths.ensure()
    state = StateFile(paths)
    state.update(workers=[])  # nothing to update yet
    assert not (paths.state_dir / "web.json").exists()
    state.write(pid=1, urls=["http://127.0.0.1:1/"])
    state.update(workers=[{"id": "w"}])
    data = json.loads((paths.state_dir / "web.json").read_text())
    assert data["pid"] == 1 and data["workers"] == [{"id": "w"}] and data["v"] == 1
    assert (paths.state_dir / "web.json").stat().st_mode & 0o777 == 0o600
    state.remove()
    state.update(workers=[])
    assert not (paths.state_dir / "web.json").exists()


def test_only_one_server_holds_the_lock(capsys) -> None:
    paths = Paths.from_env()
    paths.ensure()
    with serve._only_server(paths) as first:
        with serve._only_server(paths) as second:
            assert first and not second
        StateFile(paths).write(pid=42, urls=["http://127.0.0.1:1/"])
        assert serve._already_running(paths) == 1
    assert capsys.readouterr().err == (
        "actl: a server for this home is already running at http://127.0.0.1:1/ (pid 42)\n"
    )
    with serve._only_server(paths) as again:
        assert again


def _args(**over):
    fields = {"pair": False, "fixture": False, "json": False, "qr": None, "seed": 0, "setup": False}
    fields["port"] = None
    return argparse.Namespace(**{**fields, "clock": "real", "speed": 1.0, **over})


def _banner(args, *, devices=(), public_url=None, urls=("http://127.0.0.1:8790/",)) -> str:
    from agentctl_core.auth.pairing import Pairing

    context = fake_context(
        public_url=public_url,
        pairing=Pairing(Paths.from_env()),
        sessions=SimpleNamespace(devices=lambda: list(devices)),
        auth=None,
    )
    out = io.StringIO()
    cmd.banner(args, out, context, list(urls))
    return out.getvalue()


OWNER = SimpleNamespace(role="owner")


@pytest.fixture(autouse=True)
def person(monkeypatch):
    """The tests may themselves run inside an agent."""
    monkeypatch.setattr(cmd.rails, "cli_actor", lambda: Actor("cli", human=True))


@pytest.fixture(autouse=True)
def trials_go_on(monkeypatch):
    """A server that ends lets this process start no trial any more; the next tests do."""
    monkeypatch.setattr(serve.trial, "_stopping", threading.Event())


def test_the_banner_shows_an_agent_no_code(monkeypatch) -> None:
    monkeypatch.setattr(cmd.rails, "cli_actor", lambda: Actor("cli", agent="unknown"))
    text = _banner(_args())
    assert "#pair=" not in text and "run: actl web pair" in text
    assert json.loads(_banner(_args(json=True)))["pair"] is None


def test_the_banner_offers_a_link_when_nobody_is_paired() -> None:
    lines = _banner(_args()).splitlines()
    assert lines[0] == f"actl web: serving http://127.0.0.1:8790/ (pid {os.getpid()})"
    assert lines[1].startswith("Pair a browser: http://127.0.0.1:8790/login#pair=")
    assert lines[1].endswith("(expires in 5 min, works once)")
    assert lines[2:] == ["exposure local"]  # no QR: not a terminal


def test_the_banner_with_a_paired_owner() -> None:
    assert "Pair another browser: actl web pair" in _banner(_args(), devices=[OWNER])
    assert "#pair=" in _banner(_args(pair=True), devices=[OWNER])
    assert "#pair=" in _banner(_args(), devices=[SimpleNamespace(role="viewer")])


def test_qr_fixture_and_public_url() -> None:
    text = _banner(_args(qr=True, fixture=True, clock="manual", speed=2.0), devices=[OWNER])
    assert (
        "█" in text
        and "exposure local" in text
        and text.endswith("Fixture backend, seed 0, clock manual x2. Ctrl-C stops.\n")
    )
    assert "█" not in _banner(_args(qr=False))
    found = _banner(_args(), public_url="https://agents.example.com")
    assert "https://agents.example.com/login#pair=" in found


def test_the_json_line() -> None:
    line = json.loads(_banner(_args(json=True)))
    assert set(line) == {"url", "pid", "pair"}
    assert set(line["pair"]) == {"code", "link", "expires_at"}
    assert line["pair"]["link"].endswith("#pair=" + line["pair"]["code"])
    assert json.loads(_banner(_args(json=True), devices=[OWNER]))["pair"] is None


def test_a_bad_number_falls_back_to_the_default() -> None:
    config = Config({"web": {"threads": "many", "body_timeout_s": -1}})
    assert serve._number(config, "web.threads", 16) == 16
    assert serve._number(config, "web.body_timeout_s", 30.0) == 30.0


def _configure(text: str) -> Paths:
    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.config_file.write_text(text)
    return paths


@pytest.mark.parametrize(
    ("config", "said"),
    [
        ('address = "192.0.2.10:8790"', "your local network"),
        ('address = "0.0.0.0:8790"', "actl web login add password --totp"),
        ('address = "example.com:8790"', "a name cannot be listened on"),
    ],
)
def test_serving_elsewhere_is_refused_before_anything_binds(
    config: str, said: str, capsys, monkeypatch
) -> None:
    paths = _configure(f"[[web.listen]]\n{config}\n")
    monkeypatch.setattr(listeners, "bind", lambda *a, **k: pytest.fail("something was bound"))
    assert serve.serve(_args()) == 2
    err = capsys.readouterr().err
    assert "actl: refusing to start" in err and said in err
    assert not (paths.state_dir / "web.json").exists()


@pytest.mark.parametrize("error", [OSError("the socket broke"), None], ids=["raises", "returns"])
def test_a_listener_that_dies_stops_the_others_and_exits_1(error, monkeypatch, capsys) -> None:
    with tempfile.TemporaryDirectory(prefix="actl-s-") as short:
        paths = _configure(
            '[[web.listen]]\naddress = "127.0.0.1:8790"\n'
            f'[[web.listen]]\naddress = "unix:{short}/s"\n'
        )
        running: list[listeners.Server] = []
        normal = listeners.Server.main_loop

        async def main_loop(server) -> None:
            running.append(server)
            if len(running) == 1:
                return await normal(server)  # this one has to be stopped by the program
            if error:
                raise error

        monkeypatch.setattr(listeners.Server, "main_loop", main_loop)
        args = _args(port=0, fixture=True, clock="manual", json=True)
        assert serve.serve(args, io.StringIO()) == 1
        assert len(running) == 2 and running[0].should_exit
        said = [line for line in capsys.readouterr().err.splitlines() if line.startswith("actl: ")]
        assert len(said) == 1 and "stopped unexpectedly" in said[0]
        assert not (paths.state_dir / "web.json").exists()


def test_the_step_up_window_has_a_floor() -> None:
    with InProcessServer(settings={"web": {"session": {"step_up_s": 1}}}) as server:
        auth = server.context.auth
        assert auth.stepup._window == 60 and auth.setup is None and auth.plan.cls == "local"
        assert server.context.login._stepup is auth.stepup


def _setup_context(clock, **web) -> runtime.AuthRuntime:
    settings = Config({"web": {"public_url": "https://agents.example.com", **web}})
    plan = runtime.plan_for(settings)
    setup = SetupState(clock=clock, allowed=serve.SETUP_METHODS, totp_required=True)
    auth = runtime.AuthRuntime(plan, stepup=None, setup=setup)  # type: ignore[arg-type]
    return auth


def _follow(auth, enrolled: Enrolled, step) -> tuple[list, list]:
    ended: list = []
    noted: list = []
    audit = SimpleNamespace(write=lambda action, **kw: noted.append((action, kw["args"])))

    async def main() -> None:
        task = asyncio.create_task(
            runtime.watch_setup(
                auth, lambda: enrolled, audit, lambda *end: ended.append(end), every=0.001
            )
        )
        await asyncio.sleep(0.01)
        assert not task.done()
        step()
        await asyncio.wait_for(task, 2)

    asyncio.run(main())
    return ended, noted


def test_setup_that_runs_out_stops_the_server() -> None:
    clock = FakeClock()
    auth = _setup_context(clock)
    ended, noted = _follow(auth, Enrolled(), lambda: clock.advance(901))
    assert ended == [(3, "setup mode ended after 15 minutes without a sign-in method")]
    assert noted == [("setup.end", {"reason": "expired"})]


def test_too_many_wrong_codes_stop_the_server() -> None:
    auth = _setup_context(FakeClock())
    ended, noted = _follow(
        auth, Enrolled(), lambda: [auth.setup.redeem("x") for _ in range(pairing.MAX_FAILS)]
    )
    assert ended[0][0] == 3 and "wrong setup codes" in ended[0][1]
    assert noted == [("setup.end", {"reason": "aborted"})]


def _enrol(auth) -> None:
    assert auth.setup.redeem(auth.setup.code)
    auth.setup.finish()


def test_setup_ends_in_a_normal_server() -> None:
    auth = _setup_context(FakeClock())
    found = Enrolled(password=True, totp=True)
    ended, noted = _follow(auth, found, lambda: _enrol(auth))
    assert ended == [] and auth.setup is None and noted == []  # the enrolment writes the line


def test_setup_that_added_nothing_that_counts_stops_the_server() -> None:
    auth = _setup_context(FakeClock())
    ended, _ = _follow(auth, Enrolled(password=True), lambda: _enrol(auth))
    assert ended[0][0] == 3 and "counts" in ended[0][1] and auth.setup is not None


def test_bad_hosts_are_written_at_most_once_a_minute() -> None:
    clock = FakeClock()
    auth = _setup_context(clock)
    written: list = []

    async def main() -> None:
        task = asyncio.create_task(
            runtime.watch_bad_hosts(auth, written.append, clock, every=0.001)
        )
        await asyncio.sleep(0.01)
        assert written == []
        auth.note_bad_host("evil.example.com", clock.now())
        await asyncio.sleep(0.01)
        auth.note_bad_host("other.example.com", clock.now())
        await asyncio.sleep(0.01)
        assert len(written) == 1
        clock.advance(61)
        await asyncio.sleep(0.01)
        task.cancel()

    asyncio.run(main())
    assert [row["host"] for row in written[-1]] == ["evil.example.com", "other.example.com"]
    assert len(written) == 2 and written[0][0]["at"].startswith("2030-")


def test_the_setup_banner(capsys) -> None:
    auth = _setup_context(FakeClock())
    context = fake_context(
        public_url="https://agents.example.com",
        sessions=SimpleNamespace(devices=lambda: []),
        auth=auth,
    )
    urls = ["http://127.0.0.1:8790/"]
    out = io.StringIO()
    cmd.banner(_args(qr=False), out, context, urls)
    code = auth.setup.code
    lines = out.getvalue().splitlines()
    assert lines[1] == (
        f"Setup mode: open https://agents.example.com/login#setup={code} within 15 minutes "
        f"(or enter the code {code})."
    )
    assert lines[2] == "exposure public" and "#pair=" not in out.getvalue()
    out = io.StringIO()
    cmd.banner(_args(json=True), out, context, urls)
    line = json.loads(out.getvalue())
    assert line["pair"] is None and line["setup"]["code"] == code
    assert line["setup"]["link"] == f"https://agents.example.com/login#setup={code}"
    assert line["setup"]["until"].startswith("2030-")
    out = io.StringIO()
    context.public_url = None
    cmd.banner(_args(qr=True), out, context, ["unix:/s"])
    assert f"enter the code {code} on the login page" in out.getvalue()


def test_a_stopping_server_ends_the_trials_of_its_jobs(monkeypatch) -> None:
    stopped: list[bool] = []
    monkeypatch.setattr(serve, "_serve", lambda *args: 0)
    monkeypatch.setattr(serve.trial, "stop_all", lambda: stopped.append(True))
    assert serve.serve(_args(port=0, fixture=True), io.StringIO()) == 0
    assert stopped == [True]


@pytest.mark.parametrize(
    ("argv", "loads"),
    [
        (["web", "serve"], False),
        (["--json", "web", "serve", "--port", "0"], False),
        (["web", "--json", "serve"], False),
        (["plugin", "ls"], False),
        (["web", "pair"], True),
        (["web", "restart"], False),  # its trial names a plugin that would end it
        (["web", "restart", "--no-trial"], False),
        (["ls"], True),
    ],
)
def test_the_server_alone_loads_plugins_for_web_serve(argv: list[str], loads: bool) -> None:
    assert entry._loads_plugins(argv) is loads


def test_the_server_installs_the_openers_of_plugins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = (
        "from agentctl_core.kernel.contrib import AttachOpener\n\n"
        "class Plugin:\n    id = owner = 'opens'\n\n"
        "    def register(self, api):\n"
        "        item = AttachOpener('opens-term', lambda agent: ['true'])\n"
        "        api.points.contribute('core.attach_openers', item)\n"
    )
    home_with(make_tree(tmp_path / "opens", "opens", body=body), Paths.from_env().home)
    monkeypatch.setattr(attach, "_openers", {})
    paths = Paths.from_env()
    args = SimpleNamespace(fixture=True, seed=0, clock="manual", speed=1.0)
    booted, _ = serve._boot(args, paths, config.load(paths))
    booted.bus.close()
    assert "opens-term" in attach._openers
