"""Groups, projects and the graph layout."""

from __future__ import annotations

import re
from collections.abc import Mapping

from agentctl_core.web.http import Request, Response
from agentctl_core.web.routes.session import bad, field

_OP = re.compile(r"[a-z][a-z_]{0,31}\Z")


def get(req: Request) -> Response:
    return Response.json(req.app.backend.groups())


def change(req: Request) -> Response:
    op = field(req, "op")
    if not _OP.match(op):
        raise bad("not an operation")
    expect = field(req, "expect_rev", int, required=False)
    body: Mapping = req.json
    args = {k: v for k, v in body.items() if k not in ("op", "expect_rev")}
    key = req.device.id if req.device else req.client
    if op != "layout":  # the page saves the layout by itself; the rest is what a person does
        req.app.limiter.check(key, ("post", "group"))

    def note(result: str, code: str | None = None) -> None:
        req.app.audit.write(
            f"group.{op}",
            result=result,
            actor=req.actor,
            device_name=req.device.name if req.device else None,
            address=req.client,
            args=args,
            code=code,
        )

    try:
        registry = req.app.backend.group_op(op, args, req.actor, expect)
    except Exception as error:
        note("error", getattr(error, "code", None))
        raise
    note("ok")
    return Response.json(registry)
