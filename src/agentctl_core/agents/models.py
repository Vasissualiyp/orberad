"""Which models there are, which are allowed, and switching."""

from __future__ import annotations

import re
from dataclasses import replace
from fnmatch import fnmatchcase

from agentctl_core.agents import rails, records
from agentctl_core.harness import registry
from agentctl_core.kernel import log
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import ActlError, Refused
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model import ids
from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.model.types import Actor, Agent, Event, ModelInfo

# a model id is typed into a terminal: nothing that could end the line
MODEL_RE = re.compile(r"[A-Za-z0-9][\w.:/@\[\]-]{0,199}")
BUSY = frozenset({"working", "waiting_input", "needs_permission"})
RETRY_S = 60.0  # a listing that failed or was empty is not asked again for this long
WATCH = Actor("watch", human=False)


def catalogue(kind: str, *, fresh: bool = False) -> tuple[ModelInfo, ...]:
    """The harness's models, kept for [models] cache_s; the kept list when listing fails, and for
    RETRY_S after that: a slow or broken program must not hold up every page."""
    harness = registry.get(kind)
    if "models" not in harness.caps:
        return ()
    ctx = records.context()
    cache = JsonStore(ctx.paths.cache_dir / f"models-{kind}.json", clock=ctx.clock)
    stored, found = cache.read(), ()
    try:
        kept = tuple(from_dict(ModelInfo, row) for row in stored.get("models", ()))
    except ValueError:
        kept = ()
    age = ctx.clock.now() - stored.get("at", 0)
    waits = 0 <= ctx.clock.now() - stored.get("failed", -RETRY_S) < RETRY_S
    if not fresh and (waits or (kept and age < ctx.config.get("models.cache_s"))):
        found = kept
    else:
        try:
            found = harness.models(dict(ctx.config.section(f"harness.{kind}")))
        except Exception as error:  # a listing is never worth a failure
            log.get("models").warning("cannot list the models of %s: %s", kind, error)
        if found:
            rows = [to_dict(m) for m in found]
            cache.update(lambda _: {"at": ctx.clock.now(), "models": rows})
        else:
            cache.update(lambda data: {**data, "failed": ctx.clock.now()})
        found = found or kept
    return tuple(replace(m, denied=denied(m.id) or denied(m.label)) for m in found)


def denied(model: str) -> bool:
    """Whether a glob of [models] deny matches, whatever the case."""
    globs = records.context().config.get("models.deny", [])
    return any(fnmatchcase(model.lower(), glob.lower()) for glob in globs)


def _forbidden(kind: str, model: str, *, sure: bool = False) -> bool:
    """The id, or the label the harness lists it under, is denied. `sure` asks a harness that has
    no list yet even when it failed a moment ago: the label is known from nowhere else."""
    if denied(model):
        return True
    if not records.context().config.get("models.deny"):
        return False  # do not ask a harness for its list without a reason
    found = catalogue(kind) or (catalogue(kind, fresh=True) if sure else ())
    return any(m.denied for m in found if m.id.lower() == model.lower())


def resolve(kind: str, model: str | None) -> str | None:
    """The model an alias stands for; Refused("denied_model") when it is not allowed."""
    if model is None:
        return None
    model = records.context().config.section("models.alias").get(model, model)
    if _forbidden(kind, model, sure=True):
        raise Refused("denied_model", f"{model} is denied by [models] deny")
    return model


def set_model(ref: str | Agent, model: str, *, actor: Actor) -> Agent:
    ctx = records.context()
    rec = records.fetch(ref)
    rails.check(actor, "model", rec)
    if rec.state in BUSY:
        raise Refused("busy", "switch the model when the agent is not working or asking")
    if not MODEL_RE.fullmatch(model):
        raise Refused("bad_request", "not a model id")
    model = resolve(rec.kind, model) or model
    harness = registry.get(rec.kind)
    if "models" not in harness.caps:
        raise Refused("unsupported", f"{harness.label} cannot switch models")
    harness.switch_model(rec, model)
    out = ctx.store.set_fields(rec.key, {"model": model}, source=actor.surface)
    _journal("agent.model_switched", rec, model, actor.surface)
    return out


def police(rec: Agent, seen: dict[str, str]) -> None:
    """For the watcher: an agent that moved itself to a denied model is reported once per model,
    or with on_denied = "switch" moved to the kind's fallback when it is idle or done."""
    if rec.parent or rec.state == "dead" or not rec.model or seen.get(rec.key) == rec.model:
        return
    try:
        if not _forbidden(rec.kind, rec.model):
            return
        config = records.context().config
        fallback = config.section("models.fallback").get(rec.kind)
        if config.get("models.on_denied") == "switch" and fallback:
            if rec.state not in ("idle", "done"):
                return
            seen[rec.key] = rec.model  # set first: a switch that fails is not tried again
            set_model(rec.key, fallback, actor=WATCH)
            return
        seen[rec.key] = rec.model
    except (ActlError, OSError) as error:
        log.get("models").warning("cannot move %s off %s: %s", rec.key, rec.model, error)
    _journal("agent.model_denied", rec, rec.model, WATCH.surface)


def _journal(name: str, rec: Agent, model: str, origin: str) -> None:
    ctx = records.context()
    scope = ids.ref(rec.host, rec.key)
    data = {"key": rec.key, "model": model}
    ctx.journal.append(Event(name, data, scope=scope, origin=origin, ts=iso(clock=ctx.clock)))
