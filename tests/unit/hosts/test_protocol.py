import json

import pytest

from orberad.hosts import protocol
from orberad.kernel.errors import (
    REFUSED_CODES,
    Ambiguous,
    Conflict,
    HarnessError,
    NotFound,
    OrberadError,
    RateLimited,
    Refused,
    TmuxError,
)
from orberad.model.types import Actor


def answer(body: object, number: str = "1") -> bytes:
    return f"ORBERAD-NODE {number} {json.dumps(body)}\n".encode()


def decode(out: bytes):
    return protocol.parse_answer(out, host="box2")


def test_request_round_trip() -> None:
    data = protocol.request("dump", {"dead": True}, sender="box1")
    assert protocol.read_request(data, "dump") == {"dead": True, "from": "box1"}


def test_banner_before_answer_ignored() -> None:
    line = protocol.answer_ok({"n": 1}, host="box2", version="1")
    assert line.endswith(b"\n") and line.count(b"\n") == 1
    assert decode(b"Welcome\x1b[1m to box2\nORBERAD-NODE is great\n" + line) == {"n": 1}


def test_last_answer_line_wins() -> None:
    lines = [protocol.answer_ok({"n": n}, host="box2", version="1") for n in (1, 2)]
    assert decode(b"".join(lines)) == {"n": 2}


def test_no_answer_line_is_garbled_and_redacted() -> None:
    secret = "ghp_" + "a1B2" * 9
    with pytest.raises(protocol.Garbled) as error:
        decode(f"token {secret}\n{'x' * 900}".encode())
    assert secret not in str(error.value)
    assert str(error.value).startswith("box2 gave no answer: ")
    assert len(str(error.value)) < 300


@pytest.mark.parametrize(
    "out",
    [
        b"ORBERAD-NODE 1 {not json",
        answer([]),
        answer({"ok": 1}),
        answer({"ok": True}),
        answer({"ok": True, "result": []}),
        b"ORBERAD-NODE 1 " + b"[" * 100_000,
    ],
)
def test_unreadable_answers_are_garbled(out: bytes) -> None:
    with pytest.raises(protocol.Garbled):
        decode(out)


@pytest.mark.parametrize("number", ["2", "0", "one", ""])
def test_other_protocol_is_wrong_version_with_update_text(number: str) -> None:
    with pytest.raises(protocol.WrongVersion, match="update orberad on box2"):
        decode(answer({"ok": True, "result": {}}, number))


ERRORS = [
    NotFound("no agent 'k'"),
    Ambiguous("two", ("box1/a", "box2/a")),
    Conflict(7, "changed"),
    Conflict({"id": "w-one", "rev": 3, "root": {"type": "panel"}}, "changed"),  # the value itself
    Conflict(None, "gone"),
    RateLimited(30),
    TmuxError("tmux broke"),
    HarnessError("harness broke"),
    protocol.WrongVersion("old"),
    *(Refused(code, "no", state="done", n=1) for code in REFUSED_CODES),
]


@pytest.mark.parametrize(
    "error", ERRORS, ids=lambda e: f"{e.code}-{type(getattr(e, 'current', 0)).__name__}"
)
def test_error_codes_decode_to_the_same_classes(error: OrberadError) -> None:
    line = protocol.answer_error(error, host="box2", version="1")
    with pytest.raises(type(error)) as found:
        decode(line)
    assert found.value.code == error.code
    assert str(found.value) == str(error)
    for name in ("candidates", "current", "retry_after", "extra"):
        assert getattr(found.value, name, None) == getattr(error, name, None)


def test_other_exceptions_name_only_their_type() -> None:
    line = protocol.answer_error(KeyError("/secret/path"), host="box2", version="1")
    assert b"secret" not in line
    assert b"internal error on box2: KeyError" in line


def test_unknown_code_is_plain_orberad_error_with_host() -> None:
    error = protocol.error_from({"code": "melted", "text": "oops"}, host="box2")
    assert type(error) is OrberadError and str(error) == "box2: oops"
    for hostile in (None, [], {"code": "rate"}, {"code": "conflict", "extra": {"current": "x"}}):
        assert type(protocol.error_from(hostile, host="box2")) is OrberadError


def test_extra_keys_filtered_and_capped() -> None:
    extra = {
        "Bad": 1,
        "a-b": 1,
        "code": "dead",
        "text": "x",
        "nested": {"a": 1},
        "long": "y" * 900,
        **{f"k_{chr(97 + n)}": n for n in range(20)},
    }
    error = protocol.error_from({"code": "stale", "text": "t", "extra": extra}, host="box2")
    assert isinstance(error, Refused) and error.code == "stale"
    assert len(error.extra) == 10
    assert error.extra["long"] == "y" * 200
    assert not {"Bad", "a-b", "code", "text", "nested"} & set(error.extra)


def test_long_texts_capped() -> None:
    error = protocol.error_from({"code": "not_found", "text": "a\n" * 4000}, host="box2")
    assert len(str(error)) == protocol.TEXT_MAX
    assert "\n" not in str(error)
    many = {"code": "ambiguous", "text": "t", "extra": {"candidates": ["box1/a"] * 500}}
    assert len(protocol.error_from(many, host="box2").candidates) == 20


def test_actor_round_trip_sets_via() -> None:
    actor = Actor("mcp", human=False, agent="box1/memory-1", device="d", via="click")
    sent = protocol.actor_to(actor)
    assert set(sent) == {"surface", "human", "agent", "role"}
    got = protocol.actor_from({"actor": sent, "from": "box1"})
    assert got == Actor("mcp", human=False, agent="box1/memory-1", via="node:box1")
    plugin = protocol.actor_from({"actor": {**sent, "surface": "plugin:x", "agent": "unknown"}})
    assert (plugin.surface, plugin.agent) == ("plugin:x", "unknown")
    assert protocol.actor_to(None) is None


GOOD = {"surface": "cli", "human": True, "agent": None, "role": "owner"}


@pytest.mark.parametrize("agent", ["box1/memory-1", "unknown"])
def test_an_agent_is_never_a_person(agent: str) -> None:
    got = protocol.actor_from({"actor": {**GOOD, "agent": agent}, "from": "box1"})
    assert (got.human, got.agent) == (False, agent)


@pytest.mark.parametrize(
    "actor",
    [
        None,
        "owner",
        {},
        {**GOOD, "surface": "root"},
        {**GOOD, "surface": ["cli"]},
        {**GOOD, "human": "yes"},
        {**GOOD, "agent": "nohost"},
        {**GOOD, "agent": "bad host/memory-1"},
        {**GOOD, "agent": 4},
    ],
)
def test_bad_actor_becomes_viewer(actor: object) -> None:
    got = protocol.actor_from({"actor": actor, "from": "box1"})
    assert got == Actor("core", human=False, via="node:box1", role="viewer")


def test_unknown_role_can_only_look() -> None:
    assert protocol.actor_from({"actor": {**GOOD, "role": "admin"}}).role == "viewer"


@pytest.mark.parametrize(
    "data",
    [
        b"x" * (protocol.REQUEST_MAX + 1),
        b"[]",
        b"garbage",
        b"\xff",
        b'{"v":1,"op":"dump","from":"box1","payload":{}}',  # another op
        b'{"v":1,"op":"info","from":"box1","payload":[]}',
        b'{"v":1,"op":"info","from":"a b","payload":{}}',
        b'{"v":1,"op":"info","payload":{}}',
    ],
)
def test_request_too_big_or_not_object_is_bad_request(data: bytes) -> None:
    with pytest.raises(Refused) as refused:
        protocol.read_request(data, "info")
    assert refused.value.code == "bad_request"


def test_request_of_another_protocol() -> None:
    with pytest.raises(protocol.WrongVersion, match="protocol 1"):
        protocol.read_request(b'{"v":2,"op":"info","from":"box1","payload":{}}', "info")


def test_a_wait_another_machine_asks_for_is_bounded() -> None:
    for asked, kept in ((-5, 1), (10**12, 86400)):
        error = protocol.error_from({"code": "rate", "extra": {"retry_after": asked}}, host="box2")
        assert error.retry_after == kept


def test_a_senders_hop_travels_only_with_an_agent() -> None:
    sent = protocol.actor_to(Actor("mcp", agent="box1/memory-1", hop=2))
    assert sent["hop"] == 2
    assert protocol.actor_from({"actor": sent, "from": "box1"}).hop == 2
    for bad in (4, 0, -1, "2", True):
        assert protocol.actor_from({"actor": {**sent, "hop": bad}}).hop == 0
    assert protocol.actor_from({"actor": {**GOOD, "hop": 2}}).hop == 0
