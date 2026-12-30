"""The fixture's messages between agents (T2)."""

from agentctl_core.kernel.clock import parse
from agentctl_core.web.fixture import FixtureBackend, agent_refs

REFS = agent_refs()
ONE, OTHER = REFS["stream"], REFS["parent"]


def sent(backend, ref: str) -> list:
    page = backend.timeline(ref, "", "", ["agent.sent"], 200)
    return [e for e in page.events if "from" in e.data]


def test_the_seed_holds_messages_between_two_agents_in_the_last_half_hour() -> None:
    backend = FixtureBackend(0)
    there, back = sent(backend, OTHER), sent(backend, ONE)
    assert [e.data["from"] for e in there] == [ONE] * 3 and [e.data["from"] for e in back] == [
        OTHER
    ]
    assert all(backend.now() - 1800 < parse(e.ts) <= backend.now() for e in there + back)
    assert not FixtureBackend(-1).world.timeline


def test_a_message_arrives_as_a_send_does() -> None:
    backend, seen = FixtureBackend(0), []
    backend.subscribe(seen.append)
    ts = backend.message(OTHER, ONE)
    newest = sent(backend, ONE)[0]
    assert (newest.ts, newest.data["from"], newest.data["hop"]) == (ts, OTHER, 1)
    (event,) = [e for e in seen if e.name == "agent.sent"]
    assert (event.scope, event.data["from"], event.data["hop"]) == (ONE, OTHER, 1)
    rec = backend.find(ONE)
    assert rec.state == "working"
    assert rec.last_prompt.startswith(f"[actl-message from={OTHER} hop=1/3]\n")
