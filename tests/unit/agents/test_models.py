import json
from dataclasses import replace

import pytest

from agentctl_core import agents
from agentctl_core.agents import models, records
from agentctl_core.kernel import config as configuration
from agentctl_core.kernel.errors import HarnessError, Refused
from agentctl_core.model.types import Actor, ModelInfo

PERSON = Actor("cli", human=True)
ROWS = (ModelInfo("m-small", "Small"), ModelInfo("m-large", "Huge One"))


@pytest.fixture
def world(env):
    env.listings, env.switched, env.rows = [], [], ROWS

    def listing(settings):
        env.listings.append(settings)
        return env.rows

    env.harness.caps = env.harness.caps | {"models"}
    env.harness.models = listing
    env.harness.switch_model = lambda rec, model: env.switched.append((rec.key, model))
    restores = []

    def configure(**data):
        config = configuration.Config({"models": data})
        restores.append(records.use(replace(env.ctx, config=config)))

    env.configure = configure
    yield env
    for restore in reversed(restores):
        restore()


def events(env, name):
    return [e["data"] for e in map(json.loads, env.journal()) if e["name"] == name]


def test_deny_matches_id_and_label_in_any_case(world) -> None:
    world.configure(deny=["*SMALL", "huge*"])
    assert [m.denied for m in agents.model_catalogue("memory")] == [True, True]
    assert models.denied("M-Small") and not models.denied("m-large")
    for model in ("m-small", "m-large"):  # the second only by its label
        with pytest.raises(Refused) as caught:
            models.resolve("memory", model)
        assert caught.value.code == "denied_model"
    assert models.resolve("memory", "m-other") == "m-other"
    assert models.resolve("memory", None) is None


def test_a_listing_that_failed_once_does_not_open_a_denied_label(world) -> None:
    world.configure(deny=["huge*"])
    listed = world.harness.models

    def broken(settings):
        raise HarnessError("no")

    world.harness.models = broken
    assert models.catalogue("memory") == ()
    world.harness.models = listed
    with pytest.raises(Refused):
        models.resolve("memory", "m-large")


def test_an_alias_is_resolved_before_the_deny_check(world) -> None:
    world.configure(alias={"big": "m-large", "ok": "m-small"}, deny=["m-large"])
    assert models.resolve("memory", "ok") == "m-small"
    with pytest.raises(Refused, match="m-large"):
        models.resolve("memory", "big")


def test_the_list_is_kept_and_survives_a_failing_listing(world) -> None:
    assert [m.id for m in models.catalogue("memory")] == ["m-small", "m-large"]
    models.catalogue("memory")
    assert len(world.listings) == 1
    models.catalogue("memory", fresh=True)
    world.clock.advance(301)
    world.rows = ()
    assert len(models.catalogue("memory")) == 2  # stale beats nothing
    assert len(world.listings) == 3

    def broken(settings):
        raise HarnessError("no")

    world.harness.models = broken
    assert len(models.catalogue("memory")) == 2
    assert models.catalogue("fake") == ()


def test_a_failed_or_empty_listing_is_not_asked_again_for_a_minute(world) -> None:
    def broken(settings):
        world.listings.append(settings)
        raise HarnessError("no")

    world.harness.models = broken
    assert models.catalogue("memory") == () == models.catalogue("memory")
    assert len(world.listings) == 1
    models.catalogue("memory", fresh=True)
    assert len(world.listings) == 2
    world.clock.advance(59)
    models.catalogue("memory")
    assert len(world.listings) == 2
    world.clock.advance(1)
    world.harness.models = lambda settings: world.listings.append(settings) or world.rows
    assert len(models.catalogue("memory")) == 2 and len(world.listings) == 3
    world.clock.advance(301)  # an old list is kept, and a harness that fails now is left alone
    world.rows = ()
    assert len(models.catalogue("memory")) == 2 == len(models.catalogue("memory"))
    assert len(world.listings) == 4


def test_switch(world) -> None:
    rec = world.start()
    out = agents.set_model(rec.key, "m-small", actor=PERSON)
    assert out.model == "m-small" and world.switched == [(rec.key, "m-small")]
    assert events(world, "agent.model_switched") == [{"key": rec.key, "model": "m-small"}]


@pytest.mark.parametrize(
    ("state", "code"),
    [
        ("working", "busy"),
        ("needs_permission", "busy"),
        ("waiting_input", "busy"),
        ("dead", "dead"),
    ],
)
def test_switch_refused_by_state(world, state, code) -> None:
    rec = world.start()
    world.ctx.store.set_state(rec.key, state, source="t", event="t")
    with pytest.raises(Refused) as caught:
        models.set_model(rec.key, "m-small", actor=PERSON)
    assert caught.value.code == code and not world.switched


def test_switch_refuses_a_non_id_and_a_harness_without_models(world) -> None:
    rec = world.start()
    with pytest.raises(Refused) as caught:
        models.set_model(rec.key, "m\n/quit", actor=PERSON)
    assert caught.value.code == "bad_request"
    world.harness.caps = world.harness.caps - {"models"}
    with pytest.raises(Refused) as caught:
        models.set_model(rec.key, "m-small", actor=PERSON)
    assert caught.value.code == "unsupported" and not world.switched


def test_police_warns_once_per_model(world) -> None:
    world.configure(deny=["m-large"])
    rec = world.ctx.store.set_fields(world.start().key, {"model": "m-large"}, source="t")
    seen: dict[str, str] = {}
    models.police(rec, seen)
    models.police(rec, seen)
    assert events(world, "agent.model_denied") == [{"key": rec.key, "model": "m-large"}]
    models.police(replace(rec, model="m-small"), seen)
    assert not world.switched and len(events(world, "agent.model_denied")) == 1


def test_police_switches_an_idle_agent_to_the_fallback(world) -> None:
    world.configure(deny=["m-large"], on_denied="switch", fallback={"memory": "m-small"})
    rec = world.ctx.store.set_fields(world.start().key, {"model": "m-large"}, source="t")
    seen: dict[str, str] = {}
    models.police(replace(rec, state="working"), seen)
    assert not world.switched and not seen
    models.police(rec, seen)
    models.police(rec, seen)
    assert world.switched == [(rec.key, "m-small")]
    assert world.ctx.store.get(rec.key).model == "m-small"


def test_police_only_warns_without_a_fallback_or_when_the_switch_fails(world) -> None:
    world.configure(deny=["m-large"], on_denied="switch")
    rec = world.ctx.store.set_fields(world.start().key, {"model": "m-large"}, source="t")
    models.police(rec, {})
    world.configure(deny=["m-*"], on_denied="switch", fallback={"memory": "m-small"})
    seen: dict[str, str] = {}
    models.police(rec, seen)
    models.police(rec, seen)
    assert not world.switched and len(events(world, "agent.model_denied")) == 2
