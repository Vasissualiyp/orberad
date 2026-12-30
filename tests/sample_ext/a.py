"""`sample-a`: a point, a service, a route and a page."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentctl_core.kernel.contrib import AssetBundle, Policy, Route

STATIC = Path(__file__).resolve().parent / "static" / "a"
# one red pixel, shown inline (Response.inline)
PIXEL = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg=="
)


@dataclass(frozen=True)
class Greeting:
    id: str
    text: str


class Greeter:
    """Joins the greetings of `sample-a.greetings` in the order of their ids."""

    def __init__(self) -> None:
        self.greetings: tuple[Greeting, ...] = ()

    def greet(self, name: str) -> str:
        ordered = sorted(self.greetings, key=lambda g: g.id)
        return f"{', '.join(g.text for g in ordered)}, {name}"


class Extension:
    id = "sample-a"
    owner = "sample-a"

    def register(self, api: Any) -> None:
        greeter = Greeter()

        def read(booted: Any) -> None:
            greeter.greetings = booted.points.items("sample-a.greetings")

        def hello(request: Any) -> dict[str, str]:
            return {"text": greeter.greet(request.arg("name", "you"))}

        def pixel(request: Any) -> Any:
            from agentctl_core.web.http import Response

            return Response(200, PIXEL, "image/png", inline=True)

        api.points.define("sample-a.greetings", Greeting, key="id")
        api.points.contribute("sample-a.greetings", Greeting("a", "hello from a"))
        api.services.provide("sample-a.greeter", greeter, version="1.0")
        api.on_ready(read)
        route = Route("GET", "/api/x/sample-a/hello", hello, Policy(role="viewer"))
        api.points.contribute("core.routes", route)
        shown = Route("GET", "/api/x/sample-a/pixel.png", pixel, Policy(role="viewer"))
        api.points.contribute("core.routes", shown)
        bundle = AssetBundle(
            self.owner,
            str(STATIC),
            entries=("page.js",),
            surface="app",
            permissions=("microphone",),
        )
        api.points.contribute("core.assets", bundle)


CONTRIBUTOR = Extension()
