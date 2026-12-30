"""Starting an agent, and what a form for it needs."""

from __future__ import annotations

from dataclasses import replace

from agentctl_core.model.types import StartSpec
from agentctl_core.web import startsources
from agentctl_core.web.http import Request, Response
from agentctl_core.web.routes.session import bad, field

PROMPT_MAX_BYTES = 100_000  # the limit of agents.start
OPTIONAL = (
    "host",
    "prompt",
    "model",
    "name",
    "tmux_session",
    "resume",
    "worktree",
    "join_project",
    "group",
    "tools",
)


def start(req: Request) -> Response:
    kind, cwd = field(req, "kind"), field(req, "cwd")
    given = {name: field(req, name, required=False) for name in OPTIONAL}
    given = {name: value for name, value in given.items() if value is not None}
    prompt = given.get("prompt", "")
    if len(prompt.encode("utf-8", "replace")) > PROMPT_MAX_BYTES:
        raise bad(f"prompt is longer than {PROMPT_MAX_BYTES} bytes")
    spec = StartSpec(kind=kind, cwd=cwd, actor=req.actor, **given)
    return Response.json({"card": req.app.backend.start(spec)})


def choices(req: Request) -> Response:
    options = req.app.backend.start_options(host=req.arg("host"), kind=req.arg("kind"))
    asked = {name: req.arg(name) for name in ("group", "host", "kind")}
    found = startsources.collect(
        req.app.points.items("core.start_sources"), {**asked, "actor": req.actor}
    )
    return Response.json(replace(options, sources=found) if found else options)


def complete(req: Request) -> Response:
    path = req.arg("path", "")
    return Response.json(req.app.backend.complete_dir(host=req.arg("host"), path=path))


def models(req: Request) -> Response:
    kind = req.arg("kind")
    if not kind:
        raise bad("kind is missing")
    return Response.json({"models": req.app.backend.models(kind=kind, host=req.arg("host"))})
