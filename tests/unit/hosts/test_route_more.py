"""Routing what the web page and the tools need: files, search, deleting many, and the answers a
node may give."""

import base64
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.hosts import agentless, fleet, inventory, node, route, webops
from agentctl_core.hosts.inventory import HostConf
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import (
    Actor,
    Agent,
    DeleteResult,
    DirListing,
    HostRef,
    ModelInfo,
    OutboxFile,
    PaneText,
    SearchHit,
    SearchResult,
    Session,
    SessionList,
    StartOptions,
    TurnPage,
    Upload,
)
from agentctl_core.testing.agents import FakeTmux, InMemoryHarness, install_harness, make_context

PERSON = Actor("web", human=True)
FAR = "box2/memory-far"
UPLOAD = Upload("20260101-000000-abcdef", "a.txt", "r", "/p", 3, "text/plain", True)


def agent(host: str, ident: str, **fields) -> Agent:
    return Agent(key=f"memory-{ident}", host=host, kind="memory", **fields)


def down(host: str) -> Refused:
    return Refused("host_down", f"{host} cannot be reached", host=host, status="unreachable")


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ctx = make_context(tmp_path, tmux=FakeTmux(), clock=FakeClock())
    restores = [records.use(ctx), install_harness(InMemoryHarness())]
    confs = [HostConf("box1", local=True), HostConf("box2", "box2"), HostConf("box3", "box3")]
    far = {"box2": [agent("box2", "far")], "box3": [agent("box3", "other")]}
    calls: list[tuple[str, str, dict]] = []
    replies: dict[tuple[str, str], object] = {}
    broken: set[str] = set()

    def call(host, op, payload, timeout=20.0):
        if host in broken:
            raise down(host)
        if op == "dump":
            return {"records": to_dict(far[host])}
        calls.append((host, op, payload))
        reply = replies.get((host, op), replies.get(("any", op)))
        if isinstance(reply, Exception):
            raise reply
        return reply(payload) if callable(reply) else reply

    def get(name, config=None):
        found = next((c for c in confs if c.name == name), None)
        if found is None:
            raise NotFound(f"no host {name!r}")
        return found

    monkeypatch.setattr(inventory, "hosts", lambda config=None: tuple(confs))
    monkeypatch.setattr(inventory, "get", get)
    monkeypatch.setattr(node, "call", call)
    fleet.forget()
    ctx.store.create(agent("box1", "here"))
    yield SimpleNamespace(
        ctx=ctx, confs=confs, far=far, calls=calls, replies=replies, broken=broken
    )
    fleet.forget()
    for restore in reversed(restores):
        restore()


def refused(function, *args, **kwargs) -> Refused:
    with pytest.raises(Refused) as caught:
        function(*args, **kwargs)
    return caught.value


def deleted(payload) -> dict:
    return {"results": to_dict([DeleteResult(ref, True, deleted=True) for ref in payload["refs"]])}


def test_delete_dead_keeps_order_and_marks_down_hosts(env, monkeypatch) -> None:
    def local(refs, *, actor, dry_run):
        return tuple(DeleteResult(ref, True, deleted=not dry_run) for ref in refs)

    monkeypatch.setattr(agents, "delete_dead", local)
    env.replies["box2", "delete_dead"] = deleted
    env.replies["box3", "delete_dead"] = down("box3")
    asked = ["box3/memory-other", "nobody", "memory-here", FAR]
    results = route.delete_dead(asked, actor=PERSON)
    assert [(r.ref, r.deleted, r.code) for r in results] == [
        ("box3/memory-other", False, "host_down"),
        ("nobody", False, "not_found"),
        ("box1/memory-here", True, ""),
        (FAR, True, ""),
    ]
    assert results[0].why == "box3 cannot be reached" and not results[0].eligible


def test_delete_dead_splits_long_lists(env, monkeypatch) -> None:
    monkeypatch.setattr(webops, "REFS_MAX", 2)
    env.far["box2"] = [agent("box2", f"a{i}") for i in range(5)]
    env.replies["box2", "delete_dead"] = deleted
    refs = [f"box2/memory-a{i}" for i in range(5)]
    assert [r.ref for r in route.delete_dead(refs, actor=PERSON, dry_run=True)] == refs
    assert [len(c[2]["refs"]) for c in env.calls] == [2, 2, 1]
    assert all(c[2]["dry_run"] is True for c in env.calls)


@pytest.mark.parametrize(
    "reply",
    [
        {},
        {"results": "all"},
        {"results": []},
        {"results": to_dict([DeleteResult("box1/memory-here", True, deleted=True)])},
    ],
)
def test_delete_dead_trusts_no_other_answer(env, reply) -> None:
    env.replies["box2", "delete_dead"] = reply
    (result,) = route.delete_dead([FAR], actor=PERSON)
    assert (result.ref, result.deleted, result.code) == (FAR, False, "host_down")


def test_agentless_has_no_records_or_files(env, monkeypatch) -> None:
    env.confs[1] = HostConf("box2", "box2", mode="agentless")
    pane = Agent(key="tmux-1", host="box2", kind="tmux", x={"agentless": True, "pane": "%1"})
    monkeypatch.setattr(agentless, "panes", lambda conf, **kw: [pane])
    ref = "box2/tmux-1"
    assert route.delete_dead([ref], actor=PERSON)[0].code == "unsupported"
    for attempt in (
        lambda: route.upload(ref, "a", b"", batch=None, actor=PERSON),
        lambda: route.outbox_list(ref),
        lambda: route.outbox_open(ref, "a"),
        lambda: route.tool_output(ref, "t", actor=PERSON),
        lambda: route.continue_one(ref, actor=PERSON),
        lambda: route.send(ref, "x", actor=PERSON, attachments=[{}]),
        lambda: route.complete_dir("box2", "~"),
        lambda: route.sessions(host="box2"),
        lambda: route.search("word", refs=[ref]),
    ):
        assert refused(attempt).code == "unsupported"
    assert env.calls == []


def hit(ref: str, ts: str) -> SearchHit:
    return SearchHit(ref, "t1", "…word…", ts, ("word",))


def found(*hits: SearchHit, partial: bool = False) -> dict:
    return {"result": to_dict(SearchResult(hits, partial))}


def local_search(monkeypatch, *hits: SearchHit) -> list:
    asked = []

    def search(query, *, refs=None, limit=50):
        asked.append((query, refs, limit))
        return SearchResult(hits if refs is None or refs else ())

    monkeypatch.setattr(agents, "search", search)
    return asked


def test_search_merges_newest_first_and_marks_partial(env, monkeypatch) -> None:
    asked = local_search(monkeypatch, hit("box1/memory-here", "2026-01-02T00:00:00Z"))
    env.replies["box2", "search"] = found(hit(FAR, "2026-01-03T00:00:00Z"))
    env.replies["box3", "search"] = found(hit("box3/memory-other", "2026-01-01T00:00:00Z"))
    result = route.search("word")
    assert [h.ref for h in result.hits] == [FAR, "box1/memory-here", "box3/memory-other"]
    assert not result.partial and asked == [("word", None, 50)]
    assert route.search("word", limit=2).partial
    env.replies["box3", "search"] = down("box3")
    result = route.search("word")
    assert result.partial and len(result.hits) == 2


def test_search_leaves_out_a_machine_known_to_be_down(env, monkeypatch) -> None:
    local_search(monkeypatch)
    env.broken.add("box3")
    env.replies["box2", "search"] = found()
    assert route.search("word").partial
    assert [c[0] for c in env.calls] == ["box2"]


def test_search_of_one_machine(env, monkeypatch) -> None:
    asked = local_search(monkeypatch, hit("box1/memory-here", ""))
    env.replies["box2", "search"] = found(hit(FAR, ""))
    assert [h.ref for h in route.search("word", hosts=["box2"]).hits] == [FAR]
    assert asked == [("word", [], 50)]  # the query is still checked here
    assert env.calls[0][2]["refs"] is None
    assert [h.ref for h in route.search("word", hosts=["box1"]).hits] == ["box1/memory-here"]
    assert len(env.calls) == 1
    with pytest.raises(NotFound):
        route.search("word", hosts=["box9"])


def test_search_of_refs_asks_each_machine_for_its_own(env, monkeypatch) -> None:
    asked = local_search(monkeypatch)
    env.replies["any", "search"] = found()
    result = route.search("word", refs=["memory-here", FAR, "box3/memory-other", "box2/memory-no"])
    assert result.partial  # one of them is gone
    assert asked == [("word", ["box1/memory-here"], 50)]
    assert sorted((c[0], c[2]["refs"]) for c in env.calls) == [
        ("box2", [FAR]),
        ("box3", ["box3/memory-other"]),
    ]
    with pytest.raises(NotFound):
        route.search("word", refs=["box2/memory-no"])


def test_search_takes_no_hits_of_other_machines(env, monkeypatch) -> None:
    local_search(monkeypatch)
    env.replies["box2", "search"] = found(hit("box1/memory-here", ""), hit(FAR, ""))
    result = route.search("word", hosts=["box2"])
    assert [h.ref for h in result.hits] == [FAR] and result.partial
    env.replies["box2", "search"] = {"result": {"hits": 3}}
    assert route.search("word", hosts=["box2"]) == SearchResult(partial=True)


def test_search_bad_query_refused_before_any_host(env) -> None:
    for query in ("a", "x" * 201):
        assert refused(route.search, query).code == "bad_request"
        assert refused(route.search, query, hosts=["box2"]).code == "bad_request"
    assert env.calls == []


def test_old_node_says_update(env, monkeypatch) -> None:
    local_search(monkeypatch)
    for reply in (
        Refused("unsupported", "no node op 'upload'"),
        Refused("planned", "node op upload comes later"),
    ):
        env.replies["box2", "upload"] = reply
        error = refused(route.upload, FAR, "a", b"x", batch=None, actor=PERSON)
        assert error.code == "unsupported"
        assert str(error) == "box2 runs an older actl without upload: update actl on box2"
    env.replies["box2", "act"] = Refused("bad_request", "unknown action 'continue'")
    assert "update actl on box2" in str(refused(route.continue_one, FAR, actor=PERSON))
    env.replies["box2", "search"] = Refused("unsupported", "no node op 'search'")
    assert "update actl" in str(refused(route.search, "word", hosts=["box2"]))
    env.replies["box3", "search"] = found()
    assert route.search("word").partial  # among others, the old one is only left out


def test_other_refusals_stay_as_they_are(env) -> None:
    env.replies["box2", "tool"] = Refused("unsupported", "its tool output cannot be read")
    error = refused(route.tool_output, FAR, "t", actor=PERSON)
    assert str(error) == "its tool output cannot be read"


@pytest.mark.parametrize(
    ("op", "reply", "call"),
    [
        ("tool", {"output": {"text": "x"}}, lambda: route.tool_output(FAR, "t", actor=PERSON)),
        ("complete-dir", {"listing": []}, lambda: route.complete_dir("box2", "~")),
        ("models", {"models": {}}, lambda: route.models("memory", host="box2")),
        ("choices", {}, lambda: route.start_options("box2")),
        ("sessions", {"sessions": 1}, lambda: route.sessions(host="box2")),
        ("upload", {"upload": None}, lambda: route.upload(FAR, "a", b"", batch=None, actor=PERSON)),
        ("outbox", {"files": [{}]}, lambda: route.outbox_list(FAR)),
        ("outbox", {"data": 5}, lambda: route.outbox_open(FAR, "a")),
        ("outbox", {"data": "@@"}, lambda: route.outbox_open(FAR, "a")),
        (
            "complete-dir",
            {"listing": to_dict(DirListing("\udcff", "", (), True))},
            lambda: route.complete_dir("box2", "~"),
        ),
    ],
)
def test_garbled_answer(env, op: str, reply, call) -> None:
    env.replies["box2", op] = reply
    error = refused(call)
    assert (error.code, error.extra["status"]) == ("host_down", "garbled")


def test_sessions_of_another_machine_name_only_its_agents(env) -> None:
    good = Session("memory", "box2", "s", "/srv", ref=FAR)
    env.replies["box2", "sessions"] = {"sessions": to_dict(SessionList((good,)))}
    assert route.sessions(host="box2", query="q").sessions == (good,)
    assert env.calls[0][2]["query"] == "q" and env.calls[0][2]["limit"] == 50
    for bad in (Session("memory", "box1", "s", "/"), Session("memory", "box2", "s", "/", ref="x")):
        env.replies["box2", "sessions"] = {"sessions": to_dict(SessionList((bad,)))}
        assert refused(route.sessions, host="box2").extra["status"] == "garbled"


def test_machine_reads_come_back_typed_and_as_the_owner(env) -> None:
    options = StartOptions((HostRef("box2", local=True),), ())
    listing = DirListing("~/", "", ("app",), True)
    env.replies["box2", "complete-dir"] = {"listing": to_dict(listing)}
    env.replies["box2", "models"] = {"models": to_dict([ModelInfo("small")])}
    env.replies["box2", "choices"] = {"options": to_dict(options)}
    assert route.complete_dir("box2", "~/") == listing
    assert route.models("memory", host="box2") == (ModelInfo("small"),)
    assert route.start_options("box2", kind="memory") == options
    roles = {c[1]: (c[2]["actor"] or {}).get("role") for c in env.calls}
    assert roles == {"complete-dir": "owner", "models": None, "choices": "owner"}


def test_machine_reads_here_call_agents(env, monkeypatch) -> None:
    asked = []
    for name in ("complete_dir", "model_catalogue", "start_options", "sessions"):
        monkeypatch.setattr(agents, name, lambda *a, _n=name, **k: asked.append((_n, a, k)) or _n)
    route.complete_dir(None, "~")
    route.models("memory", host="box1")
    route.start_options("box1", kind="memory")
    route.sessions(limit=3)
    assert asked == [
        ("complete_dir", ("~",), {}),
        ("model_catalogue", ("memory",), {}),
        ("start_options", (), {"kind": "memory"}),
        ("sessions", (), {"host": None, "kind": None, "cwd": None, "query": None, "limit": 3}),
    ]
    assert env.calls == []


def test_upload_refused_before_sending(env, monkeypatch) -> None:
    monkeypatch.setattr(webops, "REMOTE_UPLOAD_MAX", 3)
    error = refused(route.upload, FAR, "a", b"four", batch=None, actor=PERSON)
    assert (error.code, str(error)) == ("bad_request", webops.UPLOAD_TOO_BIG)
    assert env.calls == []
    env.replies["box2", "upload"] = {"upload": to_dict(UPLOAD)}
    assert route.upload(FAR, "a.txt", b"abc", batch=None, actor=PERSON) == UPLOAD
    assert env.calls[0][2]["data"] == base64.b64encode(b"abc").decode()


def test_outbox_of_another_machine(env, monkeypatch) -> None:
    files = (OutboxFile("a", 3, 1.0),)
    env.replies["box2", "outbox"] = lambda payload: (
        {"name": "a", "size": 3, "data": "YWJj"} if "name" in payload else {"files": to_dict(files)}
    )
    assert route.outbox_list(FAR) == files
    assert route.outbox_open(FAR, "a") == b"abc"
    monkeypatch.setattr(webops, "REMOTE_OUTBOX_MAX", 2)
    assert refused(route.outbox_open, FAR, "a").extra["status"] == "garbled"


def test_peek_fit_and_send_attachments_pass_through(env) -> None:
    env.replies["box2", "peek"] = {"pane": to_dict(PaneText("seen"))}
    env.replies["box2", "transcript"] = {"page": to_dict(TurnPage((), cursor=""))}
    env.replies["box2", "act"] = {"agent": to_dict(agent("box2", "far"))}
    route.peek(FAR, actor=PERSON, fit=(80, 24))
    route.transcript(FAR, actor=PERSON, around="t4")
    route.send(FAR, "look", actor=PERSON, attachments=[{"rel": "r"}])
    route.delete(FAR, actor=PERSON, expect_since="s9")
    peeked, read, sent, removed = (c[2] for c in env.calls)
    assert peeked["fit"] == [80, 24] and read["around"] == "t4"
    assert sent["args"]["attachments"] == [{"rel": "r"}] and sent["args"]["text"] == "look"
    assert removed["args"] == {"expect_since": "s9"}


def test_send_attachments_here_are_composed_first(env, monkeypatch) -> None:
    composed, sent = [], []
    monkeypatch.setattr(
        route.uploads,
        "compose",
        lambda text, items, *, ref: composed.append((text, items, ref)) or "with files",
    )
    monkeypatch.setattr(agents, "send", lambda ref, text, **kw: sent.append(text))
    route.send("memory-here", "look", actor=PERSON, attachments=[{"rel": "r"}])
    assert composed == [("look", [{"rel": "r"}], "box1/memory-here")] and sent == ["with files"]


def test_delete_returns_full_ref(env, monkeypatch) -> None:
    asked = []
    monkeypatch.setattr(agents, "delete", lambda ref, **kw: asked.append((ref, kw)))
    env.replies["box2", "act"] = {"agent": None}
    assert route.delete("memory-here", actor=PERSON, expect_since="s") == "box1/memory-here"
    assert route.delete("memory-far", actor=PERSON) == FAR
    assert asked == [("box1/memory-here", {"actor": PERSON, "expect_since": "s"})]


def test_continue_one(env, monkeypatch) -> None:
    monkeypatch.setattr(route, "continue_here", lambda ref, *, actor: ref)
    assert route.continue_one("memory-here", actor=PERSON) == "box1/memory-here"
    env.replies["box2", "act"] = {"agent": to_dict(agent("box2", "far", state="working"))}
    assert route.continue_one(FAR, actor=PERSON).state == "working"
    assert env.calls[0][2]["action"] == "continue"
