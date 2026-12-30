"""The two HTML pages, the static files, and the front end's contributions to the core points."""

from __future__ import annotations

import json
import secrets
from collections.abc import Mapping
from dataclasses import replace
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentctl_core.kernel.contrib import AssetBundle, PanelType, Policy, Route, Theme

if TYPE_CHECKING:
    from agentctl_core.web.http import Request, Response

STATIC = Path(__file__).parent / "static"
THEMES = {"light": "Light", "dark": "Dark"}
APP_CSS = (
    *("tokens", "base", "form", "sheets", "shell", "overlays", "ribbon", "palette", "list"),
    *("cards", "filter", "inbox", "answer", "chat", "turns", "screen", "composer", "ansi"),
)
LOGIN_CSS = ("tokens", "base", "form", "login")
IMMUTABLE = "private, max-age=31536000, immutable"


def boot_json(data: Any) -> str:
    """JSON that cannot end, or open a comment inside, the script element that holds it."""
    text = json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


# the modules of the agents page with its list and chat, which most loads show first
FIRST_SCREEN = ("agents/page.js", "agents/list/index.js", "chat/view.js")


def surface_owner(surface: str) -> str:
    """Whose script starts a surface's page: core's, or that of the plugin it is named for."""
    return "core" if surface in ("app", "login") else surface.partition(".")[0]


def _look_links(req: Request) -> str:
    """The style sheets of the installed looks, all switched off; shell/theme.js switches on those
    of the chosen one, so that another look's files are not even fetched. `blocking="render"`:
    a sheet switched on by a script holds the first paint only so (in Chromium; Firefox has it
    not and paints the base design until the look's files have come)."""
    assets = req.app.assets
    links = []
    for theme in req.app.points.items("core.themes"):
        if theme.kind != "look" or theme.id == "base":
            continue
        owner = req.app.points.owner_of("core.themes", theme.id) or "core"
        files = [(path, "") for path in (theme.css, *(theme.extra or ()))]
        files += [(path, "light") for path in theme.light or ()]
        files += [(path, "dark") for path in theme.dark or ()]
        # a path that is no text is one the bundle does not have; the page is served all the same
        files = [(str(path), scheme) for path, scheme in files]
        missing = {path for path, _ in files if not assets.has(path, owner)}
        if missing:
            names = ", ".join(sorted(missing))
            req.app.log.warning("look %s: %s has no file %s", theme.id, owner, names)
        if str(theme.css) in missing:
            continue
        for path, scheme in files:
            if path in missing:
                continue
            attrs = {"href": assets.url(path, owner), "data-look": theme.id}
            attrs["data-label"] = str(theme.label)
            if scheme:
                attrs["data-scheme"] = scheme
            said = " ".join(f'{name}="{escape(value)}"' for name, value in attrs.items())
            links.append(f'<link rel="stylesheet" {said} blocking="render" disabled>\n')
    return "".join(links)


def _document(req: Request, surface: str, title: str, boot: Mapping[str, Any]) -> Response:
    from agentctl_core.web.http import Response

    assets = req.app.assets
    nonce = secrets.token_urlsafe(16)
    themes = [f"css/themes/{name}.css" for name in THEMES]
    styles = assets.css(surface)
    if surface == "app":
        for theme in req.app.points.items("core.themes"):
            owner = req.app.points.owner_of("core.themes", theme.id) or "core"
            if theme.kind != "look" and theme.css not in themes:
                styles.append(assets.url(theme.css, owner))
    imports = boot_json(assets.import_map(surface))
    shell = assets.preload(surface)
    first = assets.preload(surface, FIRST_SCREEN) if surface == "app" else shell
    # the first screen's modules load beside the shell's, not one import after another
    preload = "".join(
        f'<link rel="modulepreload" href="{escape(url)}"{"" if url in shell else " data-first"}>\n'
        for url in first
    )
    links = "".join(f'<link rel="stylesheet" href="{escape(url)}">\n' for url in styles)
    looks = _look_links(req) if surface == "app" else ""
    # only a page that carries the looks says which is chosen
    chosen = ' data-look="base"' if surface == "app" else ""
    scripts = "".join(
        f'<script type="module" src="{escape(url)}"></script>\n'
        for url in assets.entries(surface, owner=surface_owner(surface))
    )
    # what an installed app is made from; only the app itself can be installed
    install = ""
    if surface == "app":
        touch = escape(assets.url("icons/apple-touch-icon.png"))
        install = (
            '<meta name="theme-color" media="(prefers-color-scheme: light)" content="#f6f7f9">\n'
            '<meta name="theme-color" media="(prefers-color-scheme: dark)" content="#0f1216">\n'
            f'<link rel="apple-touch-icon" href="{touch}">\n'
            '<link rel="manifest" href="/manifest.webmanifest" crossorigin="use-credentials">\n'
        )
    page = f"""<!doctype html>
<html lang="en" data-theme="light"{chosen}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<title>{escape(title)}</title>
<link rel="icon" href="{escape(assets.url("favicon.svg"))}" type="image/svg+xml">
{install}{links}{looks}<script src="{escape(assets.url("shell/theme.js"))}"></script>
<script type="importmap" nonce="{nonce}">{imports}</script>
{preload}<script type="application/json" id="boot" nonce="{nonce}">{boot_json(boot)}</script>
{scripts}</head>
<body>
<div id="app"></div>
<noscript><p>agentctl-core needs JavaScript.</p></noscript>
</body>
</html>
"""
    return Response(
        200,
        page.encode("utf-8"),
        "text/html; charset=utf-8",
        {"x-actl-nonce": nonce, "x-actl-surface": surface, "cache-control": "no-store"},
    )


def _through_route(req: Request, path: str) -> Any:
    """What the API route `GET path` would answer, so the first paint needs no request.
    None when it cannot say; the page then asks itself."""
    from agentctl_core.model.codec import to_dict
    from agentctl_core.web.http import Response

    route = req.app.points.get("core.routes", f"GET {path}")
    if route is None:
        return None
    try:
        answer = route.handler(replace(req, path=path, params={}, query={}))
        if isinstance(answer, Response):
            return json.loads(answer.body) if answer.status == 200 else None
        return to_dict(answer)
    except Exception:
        req.app.log.warning("cannot prepare %s for the page", path, exc_info=True)
        return None


def document(
    req: Request,
    surface: str,
    title: str,
    *,
    boot: Mapping[str, Any] | None = None,
    session: bool = True,
    fleet: bool = True,
) -> Response:
    """The HTML page of a surface: `app` (the shell) or a plugin's page id (`<plugin>[.<name>]`).

    It carries the CSP nonce, the import map, the styles of the surface's bundles, the entry of
    the surface's owner as the page's script and, in the boot block, what `startPage` of
    `@actl/sdk` reads: `boot`, then `owner`, `session`, `fleet`, `plugins` (the other owners'
    entries, in boot order) and `build`. The page builds its own markup in `#app`.
    """
    owner = surface_owner(surface)
    if surface == "login" or (
        surface != "app" and not req.app.assets.entries(surface, owner=owner)
    ):
        raise ValueError(f"{owner} has no page script for the surface {surface!r}")
    data = dict(boot or {})
    data |= {
        "owner": owner,
        "session": _through_route(req, "/api/session") if session else None,
        "fleet": _through_route(req, "/api/fleet") if fleet else None,
        "plugins": req.app.assets.plugin_entries(surface, owner),
        "build": req.app.assets.build,
    }
    return _document(req, surface, title, data)


def shell_page(req: Request) -> Response:
    return document(req, "app", "Agents · agentctl-core")


def login_page(req: Request) -> Response:
    boot = {"version": req.app.version, "build": req.app.assets.build}
    return _document(req, "login", "Sign in · agentctl-core", boot)


def home(req: Request) -> Response:
    from agentctl_core.web.http import Response

    return Response(302, content_type="text/plain", headers={"location": "/app/agents"})


def _serve(req: Request, path: str, *, immutable: bool) -> Response:
    from agentctl_core.web.http import Response

    asset = req.app.assets.get(path)
    if asset is None:
        return Response.error(404, "no such file", "not_found")
    packed = asset.gzipped is not None and _accepts_gzip(req.headers.get("accept-encoding", ""))
    # the compressed bytes are another representation, so they have another validator
    etag = f'{asset.etag[:-1]}-gz"' if packed else asset.etag
    headers = {"cache-control": IMMUTABLE if immutable else "no-cache", "etag": etag}
    if asset.gzipped is not None:
        headers["vary"] = "Accept-Encoding"
    wanted = req.headers.get("if-none-match", "")
    if etag in (tag.strip().removeprefix("W/") for tag in wanted.split(",")):
        return Response(304, content_type=asset.content_type, headers=headers)
    body = asset.body
    if packed:
        headers["content-encoding"] = "gzip"
        body = asset.gzipped
    return Response(200, body, asset.content_type, headers)


def _accepts_gzip(header: str) -> bool:
    for part in header.split(","):
        name, _, params = part.partition(";")
        if name.strip().lower() == "gzip":
            return params.replace(" ", "") not in ("q=0", "q=0.0", "q=0.00", "q=0.000")
    return False


def versioned_file(req: Request) -> Response:
    """A file of this build, cacheable for good; a page of another build gets the current file
    and must ask again next time."""
    current = req.params["build"] == req.app.assets.build
    return _serve(req, req.params["path"], immutable=current)


def plain_file(req: Request) -> Response:
    return _serve(req, req.params["path"], immutable=False)


def plugin_file(req: Request) -> Response:
    return _serve(req, f"x/{req.params['owner']}/{req.params['path']}", immutable=False)


def _list_state(state: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(state, dict):
        raise ValueError("the state of a list panel is an object")
    return state


def _chat_state(state: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(state, dict) or "ref" not in state:
        raise ValueError("the state of a chat panel is an object with ref")
    if state["ref"] is not None and not isinstance(state["ref"], str):
        raise ValueError("ref must be a string or null")
    return state


def _routes() -> list[Route]:
    public = Policy(role="public", body="none")
    viewer = Policy(role="viewer", body="none")
    open_in_setup = Policy(role="public", body="none", setup_ok=True)
    table = [
        ("/", home, viewer),
        ("/app/{path...}", shell_page, viewer),
        ("/login", login_page, open_in_setup),
        ("/static/b/{build}/{path...}", versioned_file, open_in_setup),
        ("/static/x/{owner}/{path...}", plugin_file, public),
        ("/static/{path...}", plain_file, open_in_setup),
    ]
    return [Route("GET", path, handler, policy) for path, handler, policy in table]


class Pages:
    id = "core.pages"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        for route in _routes():
            api.points.contribute("core.routes", route)
        directory = str(STATIC)
        css = tuple(f"css/{name}.css" for name in APP_CSS)
        css += tuple(f"css/themes/{name}.css" for name in THEMES)
        css += ("login/devices.css",)
        app = AssetBundle("core", directory, ("shell/main.js",), "app", css)
        login_css = tuple(f"css/{name}.css" for name in LOGIN_CSS)
        login_css += tuple(f"css/themes/{name}.css" for name in THEMES)
        login = AssetBundle("core", directory, ("login/main.js",), "login", login_css)
        for bundle in (app, login):
            api.points.contribute("core.assets", bundle)
        api.points.contribute("core.panel_types", PanelType("list", _list_state))
        api.points.contribute("core.panel_types", PanelType("chat", _chat_state))
        for name, label in THEMES.items():
            api.points.contribute("core.themes", Theme(name, label, f"css/themes/{name}.css"))
