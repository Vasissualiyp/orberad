"""The node operations for what the web page and the tools need of another machine."""

import base64
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core import agents
from agentctl_core.agents import records, uploads
from agentctl_core.hosts import node, webops
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import (
    Agent,
    DeleteResult,
    DirListing,
    HostRef,
    ModelInfo,
    OutboxFile,
    PaneText,
    SearchResult,
    StartOptions,
    Turn,
    TurnPage,
    Upload,
)
from agentctl_core.testing.agents import FakeTmux, InMemoryHarness, install_harness, make_context

PERSON = {"surface": "web", "human": True, "agent": None, "role": "owner"}
VIEWER = {**PERSON, "human": False, "role": "viewer"}
KEY = "memory-aaaa"
REF = f"box1/{KEY}"
UPLOAD = Upload("20260101-000000-abcdef", "a.txt", "r", "/p", 3, "text/plain", True)


class Harness(InMemoryHarness):
    def __init__(self) -> None:
        super().__init__()
        self.caps |= {"around", "tool_output"}
        self.asked: list[tuple] = []

    def transcript(self, rec, cursor=None, limit=40, *, before=None, around=None):
        self.asked.append((cursor, limit, before, around))
        return TurnPage((Turn("t1", text="hello"),), cursor="c1")

    def tool_output(self, rec, ref):
        return {"text": f"out of {ref}", "bytes": 9, "truncated": False}


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    harness, tmux = Harness(), FakeTmux()
    ctx = make_context(tmp_path, tmux=tmux, clock=FakeClock())
    restores = [records.use(ctx), install_harness(harness)]
    ctx.store.create(Agent(key=KEY, host="box1", kind="memory", cwd=str(tmp_path)))
    asked: list[tuple] = []

    def stand_in(name: str, result):
        def function(*args, **kwargs):
            asked.append((name, args, kwargs))
            return result

        monkeypatch.setattr(agents, name, function)

    yield SimpleNamespace(harness=harness, asked=asked, stand_in=stand_in, cwd=tmp_path)
    for restore in reversed(restores):
        restore()


def ask(op: str, actor=PERSON, **payload):
    return node.dispatch(op, {**payload, "actor": actor, "from": "box2"})


def refusal(op: str, actor=PERSON, **payload) -> tuple[str, str]:
    with pytest.raises(Refused) as caught:
        ask(op, actor, **payload)
    return caught.value.code, str(caught.value)


def test_every_new_op_is_a_built_in() -> None:
    assert set(webops.OPS) <= set(node.ops())


def test_tool(world) -> None:
    answer = ask("tool", VIEWER, ref=REF, tool_ref="t9")
    assert answer == {"output": {"text": "out of t9", "bytes": 9, "truncated": False}}
    world.harness.caps -= {"tool_output"}
    assert refusal("tool", ref=REF, tool_ref="t9")[0] == "unsupported"


def test_complete_dir(world) -> None:
    listing = DirListing("~/", "a", ("app",), True)
    world.stand_in("complete_dir", listing)
    assert ask("complete-dir", path="~/a") == {"listing": to_dict(listing)}
    ask("complete-dir", path="")
    assert [a[1] for a in world.asked] == [("~/a",), ("",)]


def test_models(world) -> None:
    world.stand_in("model_catalogue", (ModelInfo("small"),))
    assert ask("models", VIEWER, kind="memory") == {"models": [to_dict(ModelInfo("small"))]}
    assert world.asked == [("model_catalogue", ("memory",), {})]


def test_choices(world) -> None:
    options = StartOptions((HostRef("box1", local=True),), ())
    world.stand_in("start_options", options)
    assert ask("choices", kind="memory") == {"options": to_dict(options)}
    ask("choices", kind=None)
    assert [a[2] for a in world.asked] == [{"kind": "memory"}, {"kind": None}]


def test_search(world) -> None:
    world.stand_in("search", SearchResult(partial=True))
    assert ask("search", VIEWER, query="word", refs=[REF], limit=7)["result"]["partial"] is True
    ask("search", query="word", refs=None)
    ask("search", query="word", refs=[])
    assert [a[2] for a in world.asked] == [
        {"refs": [REF], "limit": 7},
        {"refs": None, "limit": 50},
        {"refs": [], "limit": 50},
    ]


def test_delete_dead(world) -> None:
    world.stand_in("delete_dead", (DeleteResult(REF, True),))
    answer = ask("delete_dead", refs=[KEY], dry_run=True)
    assert answer == {"results": [to_dict(DeleteResult(REF, True))]}
    ask("delete_dead", refs=[REF])
    assert [(a[1], a[2]["dry_run"]) for a in world.asked] == [(([REF],), True), (([REF],), True)]
    assert world.asked[0][2]["actor"].via == "node:box2"


def test_upload(world) -> None:
    world.stand_in("upload", UPLOAD)
    data = base64.b64encode(b"abc").decode()
    answer = ask("upload", ref=REF, name="a.txt", batch=None, data=data)
    assert answer == {"upload": to_dict(UPLOAD)}
    ((_, (ref, name, chunks), more),) = world.asked
    assert (ref, name, list(chunks)) == (REF, "a.txt", [b"abc"])
    assert (more["length"], more["batch"], more["actor"].role) == (3, None, "owner")


def test_upload_really_writes(world) -> None:
    data = base64.b64encode(b"abc").decode()
    done = ask("upload", ref=REF, name="../n.txt", data=data)["upload"]
    assert (world.cwd / done["rel"]).read_bytes() == b"abc"
    assert "/" not in done["name"]


def test_outbox_lists_and_fetches(world) -> None:
    folder = world.cwd / ".actl" / "outbox"
    folder.mkdir(parents=True)
    (folder / "a.txt").write_bytes(b"abc")
    assert [f["name"] for f in ask("outbox", VIEWER, ref=REF)["files"]] == ["a.txt"]
    answer = ask("outbox", ref=REF, name="a.txt")
    assert answer == {"name": "a.txt", "size": 3, "data": base64.b64encode(b"abc").decode()}


def test_outbox_over_limit(world, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(webops, "REMOTE_OUTBOX_MAX", 2)
    folder = world.cwd / ".actl" / "outbox"
    folder.mkdir(parents=True)
    (folder / "a.txt").write_bytes(b"abc")
    code, text = refusal("outbox", ref=REF, name="a.txt")
    assert code == "bad_request" and "at most" in text


def test_outbox_types_are_those_of_the_agents(world) -> None:
    world.stand_in("outbox_list", (OutboxFile("a", 1, 2.0),))
    assert ask("outbox", ref=REF) == {"files": [{"name": "a", "size": 1, "mtime": 2.0}]}


@pytest.mark.parametrize("op", ["complete-dir", "choices", "upload"])
def test_viewer_refused_for_owner_ops(world, op: str) -> None:
    assert refusal(op, VIEWER, path="/", ref=REF, name="a", data="")[0] == "viewer"


def test_bad_base64_and_oversize_upload(world, monkeypatch: pytest.MonkeyPatch) -> None:
    world.stand_in("upload", UPLOAD)
    for data in ("@@@", "YWJj\n", "é"):
        assert refusal("upload", ref=REF, name="a", data=data)[0] == "bad_request", data
    monkeypatch.setattr(webops, "REMOTE_UPLOAD_MAX", 8)
    for size in (9, 30):  # one passes the length estimate and is refused after decoding
        data = base64.b64encode(b"x" * size).decode()
        assert refusal("upload", ref=REF, name="a", data=data) == (
            "bad_request",
            webops.UPLOAD_TOO_BIG,
        )
    assert world.asked == []
    ask("upload", ref=REF, name="a", data=base64.b64encode(b"x" * 8).decode())


def test_refs_and_query_limits(world) -> None:
    world.stand_in("search", SearchResult())
    world.stand_in("delete_dead", ())
    bad = [
        ("search", {"query": "x" * 201}),
        ("search", {"query": "word", "refs": [REF] * 201}),
        ("search", {"query": "word", "refs": "all"}),
        ("search", {"query": "word", "refs": [7]}),
        ("search", {"query": "word", "refs": ["box3/memory-aaaa"]}),
        ("search", {"query": "word", "refs": ["box1/../x"]}),
        ("search", {"query": "word", "limit": "5"}),
        ("delete_dead", {}),
        ("delete_dead", {"refs": []}),
        ("delete_dead", {"refs": [REF], "dry_run": "no"}),
        ("delete_dead", {"refs": [f"box1/{'k' * 200}"]}),
        ("complete-dir", {"path": "/" * 4097}),
        ("models", {}),
        ("models", {"kind": "k" * 41}),
        ("choices", {"kind": ""}),
        ("upload", {"ref": REF, "name": "n" * 256}),
        ("upload", {"ref": REF, "name": ""}),
        ("upload", {"ref": "box3/memory-aaaa", "name": "a"}),
        ("outbox", {"ref": REF, "name": "n" * 256}),
        ("tool", {"ref": REF, "tool_ref": ""}),
    ]
    for op, payload in bad:
        assert refusal(op, **payload)[0] == "bad_request", (op, payload)
    assert world.asked == []


def test_transcript_around(world) -> None:
    assert ask("transcript", ref=REF, around="t1")["page"]["cursor"] == "c1"
    assert world.harness.asked == [(None, 40, None, "t1")]
    world.harness.caps -= {"around"}
    assert refusal("transcript", ref=REF, around="t1")[0] == "unsupported"


def act(action: str, **args):
    return ask("act", action=action, ref=REF, args=args)


def test_peek_fit(world) -> None:
    world.stand_in("peek", PaneText("seen"))
    for fit in ([10, 30], [80], [80, 301], [80, True], ["80", 30], "80x30"):
        assert refusal("peek", ref=REF, fit=fit)[0] == "bad_request", fit
    assert world.asked == []
    ask("peek", ref=REF, fit=[80, 24])
    ask("peek", ref=REF)
    assert world.asked[0][2]["fit"] == (80, 24) and "fit" not in world.asked[1][2]


def test_send_attachments_are_composed_for_that_agent(world) -> None:
    world.stand_in("send", records.context().store.get(KEY))
    done = ask("upload", ref=REF, name="a.txt", data=base64.b64encode(b"abc").decode())["upload"]
    item = {"rel": done["rel"], "mime": done["mime"], "bytes": done["bytes"]}
    act("send", text="look", attachments=[item])

    def sent() -> list[str]:
        return [args[1] for name, args, _ in world.asked if name == "send"]

    assert sent()[0].startswith("look\n\n") and done["rel"] in sent()[0]
    other = {**item, "rel": done["rel"].replace("a.txt", "b.txt")}
    for attachments in ([other], ["a"], [item] * 21, "a"):
        with pytest.raises(Refused) as caught:
            act("send", text="look", attachments=attachments)
        assert caught.value.code == "bad_request"
    assert len(sent()) == 1 and uploads.MAX_ATTACHMENTS == 20


def test_delete_passes_expect_since(world) -> None:
    world.stand_in("delete", REF)
    assert act("delete", expect_since="s1") == {"agent": None}
    act("delete")
    assert [a[2].get("expect_since") for a in world.asked] == ["s1", None]


def test_continue_action(world, monkeypatch: pytest.MonkeyPatch) -> None:
    from agentctl_core.hosts import ops

    asked = []

    def continued(ref, *, actor):
        asked.append((ref, actor.via))
        return records.context().store.get(KEY)

    monkeypatch.setattr(ops, "continue_one", continued)
    assert act("continue")["agent"]["key"] == KEY
    assert asked == [(REF, "node:box2")]
