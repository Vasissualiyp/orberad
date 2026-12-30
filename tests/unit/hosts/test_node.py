import io
import json
import shlex
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core.agents import records
from agentctl_core.hosts import node, protocol
from agentctl_core.kernel.contrib import NodeOp
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.testing import fakessh
from agentctl_core.testing.agents import make_context

# Serves like `actl node call OP`, with two ops more. What it is given is "node call OP".
SHIM = """\
import sys
from agentctl_core.hosts import node
from agentctl_core.kernel.contrib import NodeOp
from agentctl_core.kernel.errors import Refused

def chatty(payload):
    print("noise")
    return {"from": payload["from"], "actor": payload.get("actor")}

def refuse(payload):
    raise Refused("busy", "not now", n=1)

node.register([NodeOp("x.chatty", chatty), NodeOp("x.refuse", refuse)])
sys.exit(node.serve(sys.argv[3:], sys.stdin.buffer, sys.stdout.buffer))
"""


def quoted(value: object) -> str:
    return json.dumps(value)  # a JSON string or array of strings is valid TOML


def shell(script: str) -> list[str]:
    return ["sh", "-c", script]


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    shim = tmp_path / "shim.py"
    shim.write_text(SHIM)
    remote = tmp_path / "box2"
    remote.mkdir()
    ssh_log = tmp_path / "ssh.log"
    monkeypatch.setenv(fakessh.LOG_ENV, str(ssh_log))
    fakessh.install(tmp_path, monkeypatch, {"box2": remote})

    def configure(**box2):
        lines = ["[[hosts]]", 'name = "box2"']
        lines += [f"{key} = {quoted(value)}" for key, value in box2.items()]
        config = tmp_path / "actl" / "config"
        config.mkdir(parents=True, exist_ok=True)
        (config / "config.toml").write_text("\n".join(lines) + "\n")
        ctx = make_context(tmp_path)
        records.use(ctx)
        return ctx

    restore = records.use(make_context(tmp_path))
    yield SimpleNamespace(
        configure=configure,
        shim=["python3", str(shim)],
        remote=remote,
        ssh_log=ssh_log,
    )
    node.register([])
    restore()


def refusal(host: str, op: str = "info", **kwargs) -> Refused:
    with pytest.raises(Refused) as refused:
        node.call(host, op, {}, **kwargs)
    return refused.value


def test_local_call_in_process_round_trips_json(world) -> None:
    node.register([NodeOp("x.echo", lambda p: {"t": (1, 2), "from": p["from"]})])
    assert node.call("box1", "x.echo", {"a": (1,)}) == {"t": [1, 2], "from": "box1"}
    assert not world.ssh_log.exists()


def test_local_call_raises_native_errors(world) -> None:
    with pytest.raises(NotFound):
        node.call("box1", "peek", {"ref": "box1/memory-1"})
    with pytest.raises(Refused, match="no node op"):
        node.call("box1", "x.none", {})
    node.register([NodeOp("x.list", lambda p: [])])
    with pytest.raises(Refused, match="must answer an object"):
        node.call("box1", "x.list", {})
    with pytest.raises(NotFound):
        node.call("box9", "info", {})


def test_remote_call_through_fake_ssh(world, monkeypatch) -> None:
    world.configure(node=world.shim)
    monkeypatch.setenv(fakessh.BANNER_ENV, "Welcome to box2")
    info = node.call("box2", "info", {})
    assert (info["host"], info["protocol"]) == ("box2", 1)
    logged = json.loads(world.ssh_log.read_text().splitlines()[0])
    assert logged[-2] == "box2"
    assert shlex.split(logged[-1]) == [*world.shim, "node", "call", "info"]


def test_behind_fake_ssh_a_person_stays_a_person(world, monkeypatch) -> None:
    # the tests may themselves run inside a coding agent; sshd's children never do
    monkeypatch.setenv("ACTL_AGENT", "memory-000000000000")
    world.configure(node=world.shim)
    actor = {"surface": "cli", "human": True, "agent": None, "role": "owner"}
    answer = node.call("box2", "x.chatty", {"actor": actor})
    assert answer == {"from": "box1", "actor": actor}


def test_remote_errors_come_back_and_the_host_is_up(world) -> None:
    world.configure(node=world.shim)
    error = refusal("box2", "x.refuse")
    assert (error.code, error.extra) == ("busy", {"n": 1})


def test_the_default_node_prefers_an_installed_actl(world) -> None:
    world.configure()
    program = world.remote / ".local" / "bin" / "actl"
    program.parent.mkdir(parents=True)
    line = protocol.answer_ok({"args": "seen"}, host="box2", version="1").decode().strip()
    program.write_text(f'#!/bin/sh\n[ "$*" = "node call info" ] && echo {shlex.quote(line)}\n')
    program.chmod(0o755)
    assert node.call("box2", "info", {}) == {"args": "seen"}


def test_unreachable_state_and_text(world) -> None:
    world.configure(ssh="nowhere")
    error = refusal("box2")
    assert error.extra == {"host": "box2", "status": "unreachable"}
    assert str(error) == "box2 cannot be reached: ssh: Could not resolve hostname nowhere"


def test_timeout_state(world) -> None:
    world.configure(node=shell("sleep 30"))
    error = refusal("box2", timeout=0.5)
    assert error.extra["status"] == "timeout"
    assert str(error) == "box2 did not answer within 0.5 s"


@pytest.mark.parametrize("command", [None, shell("exit 127"), ["actl-no-such-program"]])
def test_missing_state_names_setup(world, command) -> None:
    world.configure(**({} if command is None else {"node": command}))
    error = refusal("box2")
    assert error.extra["status"] == "missing"
    assert "actl hosts setup box2" in str(error)


def test_garbled_state(world) -> None:
    world.configure(node=shell("echo hello"))
    error = refusal("box2")
    assert error.extra["status"] == "garbled"
    assert str(error) == "box2 gave no answer: hello"
    world.configure(node=shell("echo 'ACTL-NODE 1 nonsense'"))
    assert refusal("box2").extra["status"] == "garbled"


def test_version_state(world) -> None:
    world.configure(node=shell("echo 'ACTL-NODE 2 {}'"))
    error = refusal("box2")
    assert error.extra["status"] == "version"
    assert "update actl on box2" in str(error)
    old = protocol.answer_error(protocol.WrongVersion("Python is old"), host="", version="")
    world.configure(node=shell(f"echo {shlex.quote(old.decode().strip())}"))
    assert str(refusal("box2")) == "box2: Python is old"


def test_config_and_off_states_never_run_ssh(world) -> None:
    for extra, status in [({"ssh": "-x"}, "config"), ({"mode": "off"}, "off")]:
        world.configure(**extra)
        assert refusal("box2").extra["status"] == status
    world.configure(transport="pigeon")
    assert refusal("box2").extra["status"] == "config"
    assert not world.ssh_log.exists()


def test_agentless_host_refuses_node_ops(world) -> None:
    world.configure(mode="agentless")
    assert refusal("box2").code == "unsupported"
    assert not world.ssh_log.exists()


def served(op: str, payload: dict, **kwargs) -> tuple[int, bytes]:
    out = io.BytesIO()
    kwargs.setdefault("inside", lambda: None)
    kwargs.setdefault("relay", lambda: "ssh")  # these requests stand for ones from sshd
    data = protocol.request(op, payload, sender="box2")
    code = node.serve([op], io.BytesIO(data), out, **kwargs)
    return code, out.getvalue()


def result(out: bytes) -> dict:
    return protocol.parse_answer(out, host="box1")


def test_serve_writes_exactly_one_line(world) -> None:
    code, out = served("info", {})
    assert code == 0
    assert out.count(b"\n") == 1 and out.startswith(b"ACTL-NODE 1 ")
    assert result(out)["host"] == "box1"


def test_serve_keeps_stray_prints_off_stdout(world, capsys) -> None:
    node.register([NodeOp("x.print", lambda p: print("noise") or {"n": 1})])
    _, out = served("x.print", {})
    assert out.count(b"\n") == 1 and result(out) == {"n": 1}
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "noise\n")


def test_serve_unknown_op_unsupported(world) -> None:
    code, out = served("x.none", {})
    with pytest.raises(Refused) as refused:
        result(out)
    assert code == 0 and refused.value.code == "unsupported"


def test_serve_bad_requests_are_answered(world) -> None:
    for argv, data in [([], b""), (["info", "x"], b""), (["info"], b"garbage")]:
        out = io.BytesIO()
        assert node.serve(argv, io.BytesIO(data), out, inside=lambda: None) == 0
        with pytest.raises(Refused) as refused:
            result(out.getvalue())
        assert refused.value.code == "bad_request"


def test_serve_handler_crash_is_error_answer_without_traceback(world, capsys) -> None:
    def crash(payload):
        raise RuntimeError("boom")

    node.register([NodeOp("x.crash", crash), NodeOp("x.set", lambda p: {"s": {1}})])
    for op, name in [("x.crash", "RuntimeError"), ("x.set", "TypeError")]:
        code, out = served(op, {})
        assert code == 0 and b"Traceback" not in out and b"boom" not in out
        assert f"internal error on box1: {name}".encode() in out
    assert "Traceback" not in capsys.readouterr().err


@pytest.mark.parametrize("claimed", [{"human": True, "agent": None}, {"human": True}])
def test_serve_inside_an_agent_stays_that_agent(world, claimed) -> None:
    node.register([NodeOp("x.who", lambda p: protocol.actor_to(protocol.actor_from(p)))])
    actor = {"surface": "cli", "role": "owner", "agent": None, **claimed}
    _, out = served("x.who", {"actor": actor}, inside=lambda: "box1/memory-1")
    assert (result(out)["human"], result(out)["agent"]) == (False, "box1/memory-1")
    _, out = served("x.who", {"actor": actor})
    assert (result(out)["human"], result(out)["agent"]) == (True, None)
    _, out = served("x.who", {}, inside=lambda: "box1/memory-1")
    assert result(out)["role"] == "viewer"


def test_register_skips_builtin_names(world) -> None:
    node.register([NodeOp("info", lambda p: {"mine": True}), NodeOp("x.one", lambda p: {})])
    assert node.call("box1", "info", {})["host"] == "box1"
    assert "x.one" in node.ops() and list(node.ops()) == sorted(node.ops())
    journal = records.context().paths.journal_dir
    assert "hosts.node_op" in "".join(p.read_text() for p in journal.glob("*.jsonl"))


def test_contributor_installs_what_is_contributed() -> None:
    from agentctl_core.hosts import contrib, transport

    given, ready = [], []
    api = SimpleNamespace(
        points=SimpleNamespace(contribute=lambda name, item: given.append((name, item))),
        on_ready=ready.append,
    )
    contrib.Hosts().register(api)
    assert given[0] == ("core.transports", transport.SSH)
    assert given[1:] == []
    extra = NodeOp("x.one", lambda p: {})
    items = {"core.node_ops": (extra,), "core.transports": (transport.SSH,)}
    ready[0](SimpleNamespace(points=SimpleNamespace(items=lambda n: items.get(n, ()))))
    assert "x.one" in node.ops()
    node.register([])
    transport.install([])
