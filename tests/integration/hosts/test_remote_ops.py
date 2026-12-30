"""What the web page and the tools do on another machine, against a real node and real tmux."""

import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core.agents import records
from agentctl_core.hosts import fleet, node, route, setup
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.mcp import server, tools
from agentctl_core.mcp.identity import Caller
from agentctl_core.model.types import Actor, StartSpec
from agentctl_core.testing import fakessh
from agentctl_core.testing.agents import make_context

PERSON = Actor("web", human=True)


@pytest.fixture
def two(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tmux_server):
    config = tmp_path / "actl" / "config"
    config.mkdir(parents=True)
    (config / "config.toml").write_text('[[hosts]]\nname = "box2"\n')
    context = make_context(tmp_path)
    restore = records.use(context)
    home = tmp_path / "home2"
    remote_config = home / "actl" / "config"
    remote_config.mkdir(parents=True)
    socket = json.dumps(str(tmux_server.socket))
    (remote_config / "config.toml").write_text(
        f"[tmux]\nsocket = {socket}\n[harness.fake]\nwork_s = 0.05\n"
    )
    fakessh.install(tmp_path, monkeypatch, {"box2": home})
    setup.run(setup.plan("box2", work=tmp_path), yes=True)
    fleet.forget()
    project = home / "app"
    project.mkdir()

    def start(actor: Actor = PERSON, **more) -> str:
        spec = StartSpec(kind="fake", cwd=str(project), actor=actor, host="box2", **more)
        rec = route.start(spec)
        return f"box2/{rec.key}"

    yield SimpleNamespace(home=home, project=project, start=start, context=context)
    fleet.forget()
    restore()


def wait_for(state: str, ref: str) -> None:
    deadline = time.monotonic() + 30
    while (now := route.get(ref, max_age=0).state) != state:
        assert time.monotonic() < deadline, f"{ref} is {now}, not {state}"
        time.sleep(0.05)


def said(ref: str, text: str) -> str:
    """Send `text` to an idle agent and wait for its answer; returns the pane."""
    route.send(ref, text, actor=PERSON)
    wait_for("done", ref)
    return route.peek(ref, actor=PERSON).text


def test_transcript_around_and_tool_on_box2(two) -> None:
    ref = two.start()
    wait_for("idle", ref)
    said(ref, "hello there")
    turns = route.transcript(ref, actor=PERSON).turns
    mine = next(t for t in turns if "hello there" in t.text)
    for attempt in (
        lambda: route.transcript(ref, actor=PERSON, around=mine.id),
        lambda: route.tool_output(ref, "t1", actor=PERSON),
    ):  # the fake harness can do neither: box2 says so, as this machine would
        with pytest.raises(Refused) as caught:
            attempt()
        assert caught.value.code == "unsupported"
    assert route.peek(ref, actor=PERSON, fit=(90, 30)).text


def test_search_on_box2(two) -> None:
    ref = two.start()
    wait_for("idle", ref)
    said(ref, "a remarkable word")
    for found in (route.search("remarkable"), route.search("remarkable", refs=[ref])):
        assert {hit.ref for hit in found.hits} == {ref} and not found.partial
    assert route.search("remarkable", hosts=["box1"]).hits == ()


def test_files_on_box2(two) -> None:
    ref = two.start()
    wait_for("idle", ref)
    done = route.upload(ref, "note.txt", b"some text", batch=None, actor=PERSON)
    assert (two.project / done.rel).read_bytes() == b"some text"
    item = {"rel": done.rel, "mime": done.mime, "bytes": done.bytes}
    route.send(ref, "read it", actor=PERSON, attachments=[item])
    wait_for("done", ref)
    assert done.rel in route.peek(ref, actor=PERSON).text
    outbox = two.project / ".actl" / "outbox"
    outbox.mkdir(parents=True)
    (outbox / "out.bin").write_bytes(bytes(range(256)) * 4)
    assert [(f.name, f.size) for f in route.outbox_list(ref)] == [("out.bin", 1024)]
    assert route.outbox_open(ref, "out.bin") == bytes(range(256)) * 4
    largest = b"x" * 2_500_000  # the whole request still fits
    assert route.upload(ref, "big", largest, batch=None, actor=PERSON).bytes == len(largest)


def test_choices_models_and_sessions_on_box2(two) -> None:
    listing = route.complete_dir("box2", f"{two.home}/ap")
    assert (listing.entries, listing.exists) == (("app",), True)
    options = route.start_options("box2", kind="fake")
    assert [h.name for h in options.hosts] == ["box2"] and options.defaults["kind"] == "fake"
    assert route.models("fake", host="box2") == ()
    ref = two.start()
    wait_for("idle", ref)
    assert ref in {s.ref for s in route.sessions(host="box2").sessions}


def test_delete_dead_on_box2(two) -> None:
    first, second = two.start(), two.start()
    wait_for("idle", first)
    route.kill(first, actor=PERSON)
    results = route.delete_dead([first, second], actor=PERSON, dry_run=True)
    assert [(r.ref, r.eligible, r.deleted) for r in results] == [
        (first, True, False),
        (second, False, False),
    ]
    results = route.delete_dead([first, second], actor=PERSON)
    assert [(r.deleted, r.code) for r in results] == [(True, ""), (False, "alive")]
    assert [r["key"] for r in node.call("box2", "dump", {})["records"]] == [second.split("/")[1]]


def test_cleanup_by_spawner_across_hosts(two, monkeypatch: pytest.MonkeyPatch) -> None:
    me = "box1/fake-lead"
    actor = Actor("mcp", agent=me)
    worker = two.start(actor)
    wait_for("idle", worker)
    route.kill(worker, actor=actor)
    node.call("box2", "info", {})
    caller = Caller(actor, me, None)
    one = server.Server(tools.CORE, lambda: caller)
    args = {"dry_run": False, "confirm": True}
    message = {"jsonrpc": "2.0", "id": 1, "method": "tools/call"}
    params = {"name": "fleet_cleanup", "arguments": args}
    # a record changed a moment ago is kept by the sweep: ten minutes pass on box2
    state = two.home / "actl"
    stored = next(state.rglob(f"{worker.split('/')[1]}.json"))
    data = json.loads(stored.read_text())
    data["state_since"] = data["last_event_at"] = "2000-01-01T00:00:00Z"
    stored.write_text(json.dumps(data))
    result = one.handle({**message, "params": params})["result"]
    body = json.loads(result["content"][0]["text"])
    assert not result["isError"], body
    assert [(i["ref"], i.get("deleted")) for i in body["items"]] == [(worker, True)], body
    assert node.call("box2", "dump", {})["records"] == []


def test_the_agent_commands_reach_box2(two, monkeypatch) -> None:
    import io

    from agentctl_core.agents import rails
    from agentctl_core.cli import main
    from agentctl_core.cli.contrib import Commands
    from agentctl_core.harness.contrib import Harnesses
    from agentctl_core.kernel.boot import boot
    from agentctl_core.kernel.corepoints import CorePoints

    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)  # a person types
    monkeypatch.delenv("ACTL_AGENT", raising=False)
    context = two.context
    booted = boot(
        [CorePoints(), Harnesses(), Commands()], paths=context.paths, config=context.config
    )

    def actl(*argv: str) -> str:
        out, err = io.StringIO(), io.StringIO()
        status = main.run(list(argv), booted, out, err)
        assert status == 0, err.getvalue()
        return out.getvalue()

    ref = two.start()
    wait_for("idle", ref)
    said(ref, "hello there")
    actl("mark", ref, "done")
    assert route.get(ref, max_age=0).mark.state == "done"
    assert "hello there" in actl("transcript", ref)
    actl("name", ref, "far-one")
    assert route.get(ref, max_age=0).name == "far-one"
    actl("kill", ref, "--yes")
    wait_for("dead", ref)
    assert "deleted box2/" in actl("delete", ref, "--yes")
    with pytest.raises(NotFound):
        route.get(ref, max_age=0)


def test_an_agents_message_to_box2_carries_one_stamp_and_hop_four_is_refused_here(
    two, monkeypatch
) -> None:
    import dataclasses
    import io

    from agentctl_core.cli import main
    from agentctl_core.cli.contrib import Commands
    from agentctl_core.harness.contrib import Harnesses
    from agentctl_core.kernel.boot import boot
    from agentctl_core.kernel.corepoints import CorePoints

    context = two.context
    booted = boot(
        [CorePoints(), Harnesses(), Commands()], paths=context.paths, config=context.config
    )
    target = two.start()
    wait_for("idle", target)
    # the sender is an agent of box1, working on a message from another agent (hop 1)
    sender = dataclasses.replace(
        route.get(target, max_age=0),
        host="box1",
        key="fake-sender",
        last_prompt="[actl-message from=box1/fake-other hop=1/3]\nplease ask box2",
    )
    context.store.create(sender)
    monkeypatch.setenv("ACTL_AGENT", "fake-sender")
    log = two.home.parent / "ssh.log"
    monkeypatch.setenv(fakessh.LOG_ENV, str(log))

    def actl(*argv: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        return main.run(list(argv), booted, out, err), err.getvalue()

    assert actl("send", target, "hello far") == (0, "")
    wait_for("done", target)
    got = route.get(target, max_age=0).last_prompt
    assert got == "[actl-message from=box1/fake-sender hop=2/3]\nhello far"

    context.store.set_fields(
        "fake-sender", {"last_prompt": "[actl-message from=box1/x hop=3/3]\nmore"}, source="t"
    )
    calls = log.read_text().count("\n")
    status, err = actl("send", target, "one hop too many")
    assert status == 3 and "too many hops" in err
    assert log.read_text().count("\n") == calls  # nothing went to box2, not even a lookup
    assert route.get(target, max_age=0).last_prompt == got
