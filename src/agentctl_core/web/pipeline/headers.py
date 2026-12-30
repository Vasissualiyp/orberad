"""Stage 11: the security headers, on every answer, refusals and errors included."""

from __future__ import annotations

import secrets
from collections.abc import Iterable
from typing import TYPE_CHECKING

from agentctl_core.kernel.contrib import BROWSER_FEATURES

if TYPE_CHECKING:
    from agentctl_core.web.http import Response
    from agentctl_core.web.pipeline.run import Exchange

NONCE = "x-actl-nonce"  # set by a page handler for the scripts of that page
SURFACE = "x-actl-surface"  # set by a page handler: whose bundles' permissions the page gets
# The body of these was not read: the connection cannot carry another request.
CLOSE = (408, 411, 413)
# No Strict-Transport-Security: it would hold for every port of the host name for its whole
# max-age. Secure cookies keep sessions off plain HTTP; a reverse proxy may add it.
# Each feature of BROWSER_FEATURES is denied unless a bundle of the page's surface asks for it, and
# then allowed for the page's own origin only.
FEATURES = BROWSER_FEATURES
ALWAYS = "payment=(), publickey-credentials-get=(self), publickey-credentials-create=(self)"


def permissions(allowed: Iterable[str] = ()) -> str:
    """The Permissions-Policy of an answer; `allowed` names features of FEATURES, others are
    ignored."""
    wanted = set(allowed)
    parts = [f"{name}=(self)" if name in wanted else f"{name}=()" for name in FEATURES]
    return ", ".join((*parts, ALWAYS))


PERMISSIONS = permissions()


def policy(nonce: str) -> str:
    return (
        f"default-src 'none'; script-src 'self' 'nonce-{nonce}'; "
        f"style-src 'self' 'nonce-{nonce}'; img-src 'self' data: blob:; "
        "media-src 'self' blob:; connect-src 'self'; "
        "font-src 'self'; manifest-src 'self'; worker-src 'self'; base-uri 'none'; "
        "form-action 'self'; frame-ancestors 'none'"
    )


# The policy of a document shown inline (Response.inline): a browser's own viewer may draw it,
# nothing of it may run, fetch, submit or be framed.
DOCUMENT_POLICY = (
    "default-src 'none'; object-src 'self'; img-src 'self' data: blob:; "
    "style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def inline_ok(content_type: str) -> bool:
    kind = content_type.split(";", 1)[0].strip().lower()
    if kind in ("application/pdf", "text/plain"):
        return True
    return kind.startswith("image/") and kind != "image/svg+xml"


def _inline(response: Response) -> None:
    headers = response.headers
    headers["content-security-policy"] = DOCUMENT_POLICY
    disposition = headers.get("content-disposition", "")
    if disposition.lower().startswith("attachment"):
        headers["content-disposition"] = "inline" + disposition[len("attachment") :]
    elif not disposition.lower().startswith("inline"):
        headers["content-disposition"] = "inline"


def stage(ex: Exchange, response: Response) -> None:
    headers = response.headers
    nonce = headers.pop(NONCE, "") or secrets.token_urlsafe(16)
    headers["content-security-policy"] = policy(nonce)
    headers["x-content-type-options"] = "nosniff"
    headers["referrer-policy"] = "no-referrer"
    headers["cross-origin-opener-policy"] = "same-origin"
    headers["x-frame-options"] = "DENY"
    surface = headers.pop(SURFACE, "")
    assets = getattr(ex.app, "assets", None) if surface else None
    allowed = assets.permissions(surface) if assets is not None else ()
    headers["permissions-policy"] = permissions(allowed)
    if response.inline and inline_ok(response.content_type) and response.status < 300:
        _inline(response)
    if ex.scope.path.startswith("/api/") or ex.scope.path == "":
        headers["cache-control"] = "no-store"
    elif response.status >= 400:
        headers.setdefault("cache-control", "no-store")
    if response.status in CLOSE:
        headers["connection"] = "close"
