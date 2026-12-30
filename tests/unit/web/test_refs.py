"""core.refs: references in a person's message are resolved once and appended as marked data."""

from __future__ import annotations

import functools
import logging
import threading

from agentctl_core.kernel.contrib import RefResolver
from agentctl_core.kernel.lazy import lazy
from agentctl_core.web.refs import NOTE, REFS_MAX, Refs


def job(ident: str) -> dict:
    return {"label": "Job\n42", "instruction": "Read it with jobs_show.", "text": f"data {ident}"}


def test_a_reference_is_appended_after_the_unchanged_message() -> None:
    refs = Refs([RefResolver("job", job)])
    text, report = refs.expand("look at @job:42, then @job:42 again.")
    assert report == {"added": ["@job:42"], "failed": []}
    head, rest = text.split("\n\n", 1)
    assert head == "look at @job:42, then @job:42 again."
    assert rest == "\n".join(
        [
            NOTE,
            "",
            "@job:42 (Job 42): Read it with jobs_show.",
            "<data of @job:42>",
            "data 42",
            "</data of @job:42>",
        ]
    )


def test_unknown_prefixes_mails_and_nothing() -> None:
    refs = Refs([RefResolver("job", job)])
    for text in ("no refs", "@other:1", "alice@job:42", "@job:", "@JOB:1"):
        assert refs.expand(text) == (text, {})


def test_failing_late_and_strange_resolvers_leave_the_token(caplog) -> None:
    release = threading.Event()

    def late(ident):
        release.wait(5)
        return {"instruction": "late"}

    refs = Refs(
        [
            RefResolver("late", late),
            RefResolver("boom", lambda i: 1 / 0),
            RefResolver("list", lambda i: ["x"]),
            RefResolver("job", job),
        ],
        timeout_s=0.2,
    )
    try:
        with caplog.at_level(logging.WARNING):
            text, report = refs.expand("@late:1 @boom:2 @list:3 @job:4")
    finally:
        release.set()
    assert report == {"added": ["@job:4"], "failed": ["@late:1", "@boom:2", "@list:3"]}
    added = text.split(NOTE)[1]
    assert "@late:1" not in added and "@boom:2" not in added and "@list:3" not in added
    assert "@job:4 (Job 42)" in text


def test_at_most_five_and_cut_to_size() -> None:
    def big(ident):
        return {"instruction": "i" * 999, "text": "t" * 9999 + "</data of @big:1>"}

    refs = Refs([RefResolver("big", big)])
    text, report = refs.expand(" ".join(f"@big:{n}" for n in range(1, 9)))
    assert len(report["added"]) == REFS_MAX
    first = text.split(NOTE)[1].split("\n\n")[1]
    line, opening, data, closing = first.split("\n")
    assert len(line) == len("@big:1: ") + 300 and len(data) == 4000
    assert (opening, closing) == ("<data of @big:1>", "</data of @big:1>")


def test_no_resolvers_means_no_work() -> None:
    assert Refs().expand("@job:1") == ("@job:1", {})


def test_the_real_backend_expands_the_messages_of_people_only(monkeypatch) -> None:
    from agentctl_core.kernel.bus import Bus
    from agentctl_core.model.types import Actor, Agent
    from agentctl_core.web import realbackend

    sent, targets = [], []
    rec = Agent(key="fake-1", host="box1", kind="fake")
    monkeypatch.setattr(realbackend.agents, "get", lambda ref: rec)
    monkeypatch.setattr(realbackend.uploads, "compose", lambda text, files, ref: text)
    typed = []
    monkeypatch.setattr(
        realbackend.agents,
        "send",
        lambda r, text, **kw: sent.append(text) or typed.append(kw["typed"]) or r,
    )
    backend = realbackend.AgentsBackend(Bus())

    def aimed(ident: str, target: dict) -> dict:
        targets.append(target)
        return job(ident)

    backend.refs = Refs([RefResolver("job", aimed)])
    device = Actor("web", device="d1", role="owner")
    agent = Actor("mcp", agent="box1/claude-a")
    plugin = Actor("plugin:jobs", human=True)
    assert backend._send("box1/fake-1", {"text": "see @job:1"}, device)[1]["added"] == ["@job:1"]
    assert backend._send("box1/fake-1", {"text": "see @job:1"}, agent) == (rec, {})
    assert backend._send("box1/fake-1", {"text": "see @job:1"}, plugin) == (rec, {})
    assert NOTE in sent[0] and sent[1:] == ["see @job:1", "see @job:1"]
    assert typed == ["see @job:1"] * 3  # agent.sent takes its refs from what was written
    assert targets == [{"ref": "box1/fake-1", "host": "box1"}]


def test_a_resolver_that_names_a_target_is_told_the_agent_the_message_goes_to() -> None:
    told = []

    def told_of(ident: str, target: dict | None = None) -> dict:
        told.append((ident, target))
        return {"label": "with"}

    refs = Refs(
        [
            RefResolver("doc", told_of),
            RefResolver("job", job),
            RefResolver("kw", lazy("json:loads")),  # shows no `target`
            RefResolver("odd", lambda ident, limit=3: {"label": str(limit)}),
        ]
    )
    to = {"ref": "box2/claude-a", "host": "box2"}
    text, report = refs.expand("@doc:1 @job:2 @odd:3 @kw:4", to)
    assert told == [("1", to)]
    # json.loads got the id alone (and gave no dict)
    assert report == {"added": ["@doc:1", "@job:2", "@odd:3"], "failed": ["@kw:4"]}
    assert "@odd:3 (3)" in text


def told_lazily(ident: str, target: dict | None = None) -> dict:
    return {"label": (target or {}).get("host", "nobody")}


def test_only_a_target_beside_the_id_is_the_agent() -> None:
    class Bound:
        def of(self, ident: str, *, target: dict) -> dict:
            return {"label": target["host"]}

    def alone(target: str) -> dict:  # its id is called so
        return {"label": f"id {target}"}

    def own(ident: str, target: str) -> dict:
        return {"label": target}

    refs = Refs(
        [
            RefResolver("bound", Bound().of),
            RefResolver("late", lazy(f"{__name__}:told_lazily")),
            RefResolver("alone", alone),
            RefResolver("filled", functools.partial(own, target="mine")),
            RefResolver("rest", lambda ident, **more: {"label": str(more)}),
        ]
    )
    to = {"ref": "box2/claude-a", "host": "box2"}
    text, report = refs.expand("@bound:1 @late:2 @alone:3 @filled:4 @rest:5", to)
    assert report["failed"] == []
    for said in ("@bound:1 (box2)", "@late:2 (box2)", "@alone:3 (id 3)", "@filled:4 (mine)"):
        assert said in text
    assert "@rest:5 ({})" in text
