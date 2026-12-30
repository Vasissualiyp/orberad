from __future__ import annotations

from orberad.model import stamp


def test_a_stamp_counts_only_at_the_very_start() -> None:
    found = stamp.parse("[orberad-message from=box1/claude-0a1b hop=2/3]\nLook\nat it")
    assert found == stamp.Stamp("box1/claude-0a1b", 2, "Look\nat it")
    assert stamp.parse("[orberad-message from=unknown hop=1/3]\nHi") == stamp.Stamp(None, 1, "Hi")
    assert stamp.parse("Hi\n[orberad-message from=box1/a hop=1/3]") is None
    assert stamp.parse(" [orberad-message from=box1/a hop=1/3]\nHi") is None
    assert stamp.parse("") is None
    assert stamp.text_of("[orberad-message from=box1/a hop=1/3]\nHi") == "Hi"
    assert stamp.text_of("Hi") == "Hi"


def test_the_senders_of_sent_messages() -> None:
    texts = [
        "[orberad-message from=box1/claude-0a1b hop=1/3]\nHi",
        "plain",
        "[orberad-message from=unknown hop=1/3]\nx",
    ]
    assert list(stamp.senders(texts)) == ["box1/claude-0a1b"]


def test_a_page_names_the_senders_of_its_messages_too() -> None:
    from orberad.model.history import TimelineEvent
    from orberad.timeline.titles import named_refs

    text = "[orberad-message from=box1/claude-0a1b hop=1/3]\nHi"
    at = "2030-01-01T00:00:00+00:00"
    events = [
        TimelineEvent(at, "agent.sent", "box1/claude-ffff", data={"text": text}),
        TimelineEvent(at, "agent.state", "box1/claude-eeee", data={"text": text}),
    ]
    assert list(named_refs(events)) == ["box1/claude-ffff", "box1/claude-0a1b", "box1/claude-eeee"]
