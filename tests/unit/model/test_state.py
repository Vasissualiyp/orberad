from __future__ import annotations

from dataclasses import replace

import pytest

from agentctl_core.kernel.clock import FakeClock, iso
from agentctl_core.model import state
from agentctl_core.model.types import (
    STATES,
    Agent,
    Card,
    Limit,
    Mark,
    Patch,
    Permission,
    Question,
    Usage,
)

clock = FakeClock()
THEN = iso(clock=clock)
clock.advance(30)
NOW = iso(clock=clock)


def agent(**fields) -> Agent:
    base = {"key": "fake-1", "host": "box1", "kind": "fake", "state_since": THEN}
    return Agent(**{**base, **fields})


def apply(old: Agent | None, patch: Patch) -> Agent | None:
    return state.apply(old, patch, now=NOW, source="hook")


def test_a_patch_never_creates_an_agent() -> None:
    assert apply(None, Patch("Stop", state="done", reviving=True)) is None


def test_dead_records_ignore_patches_unless_reviving() -> None:
    dead = agent(state="dead")
    assert apply(dead, Patch("Stop", state="done")) is None
    revived = apply(dead, Patch("SessionStart", state="idle", reviving=True))
    assert revived.state == "idle"


def test_skip_if_working() -> None:
    patch = Patch("PreToolUse", state="working", skip_if_working=True)
    assert apply(agent(state="working"), patch) is None
    assert apply(agent(state="done"), patch).state == "working"


def test_protected_fields_are_dropped_and_unknown_ones_kept_in_extra() -> None:
    old = agent(pinned=True, label="mine", extra={"old": 1})
    patch = Patch(
        "Stop",
        fields={
            "pinned": False,
            "label": "theirs",
            "name": "n",
            "x": {"a": 1},
            "key": "fake-2",
            "host": "box2",
            "rev": 99,
            "state_since": "never",
            "state": "dead",
            "usage": Usage(1, 1),
            "extra": {},
            "surprise": 2,
        },
    )
    new = apply(old, patch)
    assert (new.pinned, new.label, new.name, new.x) == (True, "mine", None, {})
    assert (new.key, new.host, new.rev, new.state) == ("fake-1", "box1", 0, "idle")
    assert new.state_since == THEN
    assert new.usage == Usage()
    assert new.extra == {"old": 1, "surprise": 2}


def test_an_unchanged_state_keeps_state_since_but_moves_the_age() -> None:
    new = apply(agent(state="working", summary="s"), Patch("x", state="working"))
    assert (new.state_since, new.summary) == (THEN, "s")
    assert (new.last_event_at, new.source) == (NOW, "hook")


def test_a_transition_moves_state_since_and_clears_the_summary() -> None:
    new = apply(agent(state="idle", summary="s"), Patch("x", state="working"))
    assert (new.state_since, new.summary) == (NOW, "")


def test_an_unknown_state_is_refused() -> None:
    with pytest.raises(ValueError, match="state"):
        apply(agent(), Patch("x", state="sleeping"))


def test_text_is_capped() -> None:
    patch = Patch(
        "x",
        fields={
            "attention": "a" * 600,
            "last_prompt": "p" * 600,
            "last_output": "o" * 900,
            "task": "two\nlines " + "t" * 100,
        },
    )
    new = apply(agent(), patch)
    assert (len(new.attention), len(new.last_prompt), len(new.last_output)) == (500, 500, 800)
    assert new.task.startswith("two lines ttt") and len(new.task) == 80


def test_the_first_prompt_becomes_the_task() -> None:
    first = apply(agent(), Patch("x", fields={"last_prompt": "fix\nthe   bug"}))
    assert first.task == "fix the bug"
    second = apply(first, Patch("x", fields={"last_prompt": "and more"}))
    assert second.task == "fix the bug"


def test_leaving_working_counts_time_and_turns() -> None:
    old = agent(state="working", usage=Usage(10.0, 2))
    new = apply(old, Patch("Stop", state="done"))
    assert new.usage == Usage(40.0, 3)
    assert apply(agent(state="done"), Patch("x", state="working")).usage == Usage()


def test_time_is_not_counted_without_a_start() -> None:
    old = agent(state="working", state_since="")
    assert apply(old, Patch("Stop", state="done")).usage == Usage(0.0, 1)


WAITING = {
    "attention": "why",
    "question": Question("fake", ()),
    "permission": Permission("may I"),
    "limit": Limit("later"),
    "error_kind": "auth",
    "background": "1 shell",
    "startup_idle": True,
}


@pytest.mark.parametrize(
    ("to", "kept"),
    [
        ("working", set()),
        ("idle", set()),
        ("dead", set()),
        ("done", {"background"}),
        ("waiting_input", {"attention", "question"}),
        ("needs_permission", {"attention", "permission"}),
        ("limited", {"attention", "limit"}),
        ("error", {"attention", "error_kind"}),
    ],
)
def test_a_transition_clears_what_belongs_to_other_states(to: str, kept: set[str]) -> None:
    before = "working" if to != "working" else "idle"
    new = apply(agent(state=before, **WAITING), Patch("x", state=to))
    for name, value in WAITING.items():
        assert bool(getattr(new, name)) is (name in kept), name
        if name in kept:
            assert getattr(new, name) == value


def test_startup_idle_stays_when_the_patch_sets_it() -> None:
    new = apply(agent(state="working"), Patch("x", state="idle", fields={"startup_idle": True}))
    assert new.startup_idle


def mark(value: str, rec_state: str, since: str = THEN) -> Mark:
    return Mark(value, THEN, rec_state, since)


def test_a_mark_is_dropped_when_it_no_longer_holds() -> None:
    old = agent(state="waiting_input", mark=mark("done", "waiting_input"))
    assert apply(old, Patch("x")).mark == old.mark
    assert apply(old, Patch("x", state="working")).mark is None
    stale = agent(state="waiting_input", mark=mark("done", "waiting_input", "earlier"))
    assert apply(stale, Patch("x")).mark is None


@pytest.mark.parametrize(
    ("fields", "shown"),
    [
        *(({"state": s}, s) for s in STATES),
        ({"state": "done", "background": "1 monitor"}, "background"),
        ({"state": "done", "seen_at": NOW}, "idle"),
        ({"state": "done", "seen_at": THEN}, "idle"),
        ({"state": "done", "seen_at": "2001-01-01T00:00:00+00:00"}, "done"),
        ({"state": "done", "seen_at": NOW, "background": "1 shell"}, "background"),
        ({"state": "error", "mark": mark("done", "error")}, "done"),
        ({"state": "error", "mark": mark("done", "working")}, "error"),
    ],
)
def test_display_word(fields: dict, shown: str) -> None:
    assert state.word(agent(**fields)) == shown


def card(ref: str, word: str, **fields) -> Card:
    values = {
        "ref": ref,
        "host": "box1",
        "key": ref,
        "sid": "",
        "kind": "fake",
        "state": word,
        "word": word,
        "state_since": THEN,
        "last_event_at": THEN,
    }
    return Card(**{**values, **fields})


def test_ranking_order() -> None:
    ordered = [
        card("pinned-dead", "dead", pinned=True),
        card("permission", "needs_permission"),
        card("question", "waiting_input"),
        card("error", "error"),
        card("limited", "limited"),
        card("done", "done", unseen=True),
        card("background", "background", state="done"),
        card("working", "working"),
        card("idle", "idle"),
        card("seen", "idle", state="done"),
        card("dead", "dead"),
    ]
    assert sorted(reversed(ordered), key=state.rank_key) == ordered


def test_ranking_breaks_ties_by_recency_then_ref() -> None:
    old = card("a", "working")
    new = replace(card("z", "working"), last_event_at=NOW)
    other = card("b", "working")
    assert sorted([other, old, new], key=state.rank_key) == [new, old, other]


BOOT = "boot-1"


def hooked(old: Agent, event: str, at: float, state_: str | None = None, **kw) -> Agent | None:
    return apply(old, Patch(event, state=state_, order=(BOOT, at), **kw))


def test_a_tool_hook_applied_after_stop_changes_nothing() -> None:
    done = hooked(agent(state="working"), "Stop", 100.0, "done", fields={"last_output": "ok"})
    late = Patch("PreToolUse", state="working", skip_if_working=True, order=(BOOT, 99.5))
    assert apply(done, late) is None
    assert done.extra[state.ORDER_KEY] == [BOOT, 100.0]


def test_hooks_in_order_and_a_new_prompt_after_stop() -> None:
    done = hooked(agent(state="working"), "Stop", 100.0, "done")
    prompt = hooked(done, "UserPromptSubmit", 101.0, "working", fields={"last_prompt": "go"})
    assert (prompt.state, prompt.last_prompt) == ("working", "go")
    # the same two applied the other way round: the older prompt does not undo the Stop
    stop_first = hooked(agent(state="working"), "Stop", 102.0, "done")
    assert hooked(stop_first, "UserPromptSubmit", 101.0, "working") is None


def test_a_late_tool_event_after_a_permission_prompt() -> None:
    asking = hooked(
        agent(state="working"), "PermissionRequest", 50.0, "needs_permission",
        fields={"attention": "Bash: ls", "permission": Permission(text="Bash: ls")},
    )  # fmt: skip
    assert hooked(asking, "PreToolUse", 49.9, "working", skip_if_working=True) is None


def test_an_older_hook_still_fills_identity_fields() -> None:
    done = hooked(agent(state="working"), "Stop", 100.0, "done", fields={"last_output": "ok"})
    fields = {
        "session_id": "s1",
        "transcript_path": "/t.jsonl",
        "attention": "x",
        "last_output": "",
    }
    late = hooked(done, "SessionStart", 90.0, "idle", fields=fields)
    assert (late.state, late.session_id, late.transcript_path) == ("done", "s1", "/t.jsonl")
    assert late.last_output == "ok" and late.attention == ""
    assert late.extra[state.ORDER_KEY] == [BOOT, 100.0]


def test_equal_ticks() -> None:
    for old_state in ("done", "idle"):
        rec = hooked(agent(state="working"), "Stop", 100.0, old_state)
        assert hooked(rec, "PreToolUse", 100.0, "working", skip_if_working=True) is None
        assert hooked(rec, "PostToolUse", 100.0, "working") is None
        assert hooked(rec, "UserPromptSubmit", 100.0, "working").state == "working"
    asking = hooked(agent(state="working"), "PermissionRequest", 7.0, "needs_permission")
    assert hooked(asking, "Stop", 7.0, "done").state == "done"


def test_a_new_boot_or_a_restarted_clock_never_blocks() -> None:
    done = hooked(agent(state="working"), "Stop", 9000.0, "done")
    rebooted = apply(done, Patch("UserPromptSubmit", state="working", order=("boot-2", 3.0)))
    assert rebooted.state == "working" and rebooted.extra[state.ORDER_KEY] == ["boot-2", 3.0]
    restarted = hooked(done, "UserPromptSubmit", 9000.0 - state.ORDER_WINDOW_S - 1, "working")
    assert restarted.state == "working"


def test_patches_without_order_are_not_ordered() -> None:
    done = hooked(agent(state="working"), "Stop", 100.0, "done")
    assert apply(done, Patch("scrape", state="idle")).state == "idle"


def test_secrets_in_what_the_agent_asks_are_redacted_and_labels_kept() -> None:
    from agentctl_core.model.types import Option

    options = (Option(1, "Yes, API_KEY=abc123"), Option(2, "No"))
    asked = Permission(text="Bash: export API_KEY=abc123", options=options, id="h1")
    patch = Patch("PermissionRequest", "needs_permission", {"attention": "API_KEY=abc123"})
    rec = apply(
        agent(state="working"), replace(patch, fields={**patch.fields, "permission": asked})
    )
    assert rec.attention == "API_KEY=‹redacted:secret›"
    assert rec.permission.text == "Bash: export API_KEY=‹redacted:secret›"
    assert rec.permission.options == options and rec.permission.id == "h1"
    scraped = apply(
        agent(state="working"), Patch("scrape", "error", {"attention": "password=x1y2"})
    )
    assert scraped.attention == "password=‹redacted:secret›"
