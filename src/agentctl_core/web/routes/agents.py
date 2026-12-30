"""One agent: what it shows, and what can be done to it."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from agentctl_core.model.codec import to_dict
from agentctl_core.web import render
from agentctl_core.web.http import Request, Response
from agentctl_core.web.routes.session import bad, confirmed, field, number
from agentctl_core.web.sse import frames


def view(req: Request) -> Response:
    return Response.json(req.app.backend.agent(req.params["ref"]))


def transcript(req: Request) -> Response:
    page = req.app.backend.transcript(
        req.params["ref"],
        since=req.arg("since") or None,
        before=req.arg("before") or None,
        limit=number(req, "limit", 40, 1, 200),
        around=req.arg("around") or None,
    )
    turns = [frames.turn_dict(t) for t in page.turns]
    return Response.json(to_dict(replace(page, turns=())) | {"turns": turns})


def tool(req: Request) -> Response:
    ref = req.arg("ref")
    if not ref:
        raise bad("ref is missing")
    return Response.json(req.app.backend.tool_output(req.params["ref"], ref))


def screen(req: Request) -> Response:
    wanted = req.arg("fit") == "1"
    size = (number(req, "cols", 80, 20, 400), number(req, "rows", 24, 6, 200))
    viewer = req.actor.role != "owner"  # fitting resizes the agent's window
    pane = req.app.backend.screen(
        req.params["ref"],
        lines=number(req, "lines", 200, 1, 5000),
        ansi=req.arg("ansi", "1") != "0",
        **({"fit": size} if wanted and not viewer else {}),
    )
    data = {"text": pane.text, "html": render.screen(pane.text), "cols": pane.cols}
    data |= {"rows": pane.rows, "alt": pane.alt, "ts": pane.ts}
    if wanted:
        data |= {"fit": pane.fit, "why": "a viewer cannot resize" if viewer else pane.fit_why}
    return Response.json(data)


def _act(req: Request, action: str, args: Mapping[str, Any]) -> Response:
    return Response.json(req.app.backend.act(req.params["ref"], action, args, req.actor))


def _given(req: Request, *names: str) -> dict[str, Any]:
    body = req.json if isinstance(req.json, Mapping) else {}
    return {name: body[name] for name in names if body.get(name) is not None}


def send(req: Request) -> Response:
    field(req, "text")
    field(req, "expect_since", required=False)
    attachments = field(req, "attachments", list, required=False)
    for item in attachments or ():
        if not isinstance(item, Mapping) or not isinstance(item.get("rel"), str):
            raise bad("attachments must be objects with rel, mime and bytes")
    return _act(req, "send", _given(req, "text", "expect_since", "attachments"))


def answer(req: Request) -> Response:
    field(req, "expect_since")
    field(req, "choice", object, required=False)
    field(req, "label", required=False)
    field(req, "parts", list, required=False)
    confirmed(req)
    return _act(req, "answer", _given(req, "expect_since", "choice", "label", "parts"))


def kill(req: Request) -> Response:
    field(req, "expect_since")
    field(req, "confirm_sid", required=False)  # the backend says whether it is needed
    confirmed(req)
    return _act(req, "kill", _given(req, "expect_since", "confirm_sid"))


def _nullable(req: Request, name: str, action: str) -> Response:
    """A field that must be there and may be null, which clears it."""
    if not isinstance(req.json, Mapping) or name not in req.json:
        raise bad(f"{name} is missing")
    field(req, name, required=False)
    return _act(req, action, {name: req.json[name]})


def dismiss(req: Request) -> Response:
    field(req, "expect_since", required=False)
    return _act(req, "dismiss", _given(req, "expect_since"))


def undismiss(req: Request) -> Response:
    return _act(req, "undismiss", {})


def model(req: Request) -> Response:
    return _act(req, "model", {"model": field(req, "model")})


def mark(req: Request) -> Response:
    return _nullable(req, "state", "mark")


def seen(req: Request) -> Response:
    field(req, "expect_since", required=False)
    return _act(req, "seen", _given(req, "expect_since"))


def pin(req: Request) -> Response:
    return _act(req, "pin", {"pinned": field(req, "pinned", bool)})


def label(req: Request) -> Response:
    return _nullable(req, "label", "label")


def name(req: Request) -> Response:
    return _nullable(req, "name", "name")


def _file_name(value: str | None) -> str:
    """One path component: nothing that could leave the directory."""
    if not value or value.startswith(".") or len(value) > 255:
        raise bad("not a file name")
    if any(c in value for c in "/\\\x00") or not value.isprintable():
        raise bad("not a file name")
    return value


def upload(req: Request) -> Response:
    if req.headers.get("content-type", "").split(";")[0].strip() != "application/octet-stream":
        raise bad("an upload is application/octet-stream")
    length = req.headers.get("content-length", "")
    if not (length.isascii() and length.isdigit()):
        raise bad("Content-Length is missing")
    return Response.json(
        req.app.backend.upload(
            req.params["ref"],
            _file_name(req.arg("name")),
            req.chunks(),
            int(length),
            req.arg("dir") or None,
            req.actor,
        )
    )


def outbox(req: Request) -> Response:
    return Response.json({"files": req.app.backend.outbox(req.params["ref"])})


def outbox_file(req: Request) -> Response:
    name = _file_name(req.params["name"])
    chunks, size = req.app.backend.outbox_open(req.params["ref"], name)
    return Response.stream(
        chunks, content_type="application/octet-stream", size=size, filename=name
    )
