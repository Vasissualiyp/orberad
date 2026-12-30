"""Response.inline: documents a browser shows itself, under core's fixed policy."""

from __future__ import annotations

import pytest

from agentctl_core.testing.web import exchange
from agentctl_core.web.http import Response
from agentctl_core.web.pipeline import headers


def _apply(response: Response) -> dict[str, str]:
    headers.stage(exchange(path="/api/x/docs/file"), response)
    return response.headers


@pytest.mark.parametrize(
    "kind", ["application/pdf", "image/png", "image/jpeg", "text/plain; charset=utf-8"]
)
def test_allowed_types_are_shown_inline_under_the_document_policy(kind) -> None:
    found = _apply(Response(200, b"x", kind, inline=True))
    assert found["content-security-policy"] == headers.DOCUMENT_POLICY
    assert found["content-disposition"] == "inline"
    assert "script-src" not in found["content-security-policy"]
    assert found["x-content-type-options"] == "nosniff"
    assert found["x-frame-options"] == "DENY"


def test_a_download_name_is_kept() -> None:
    answer = Response.stream(iter([b"%PDF"]), content_type="application/pdf", filename="cv.pdf")
    answer.inline = True
    assert _apply(answer)["content-disposition"].startswith('inline; filename="cv.pdf"')


@pytest.mark.parametrize(
    ("kind", "status"),
    [
        ("image/svg+xml", 200),
        ("text/html", 200),
        ("application/json", 200),
        ("application/xhtml+xml", 200),
        ("application/pdf", 404),
    ],
)
def test_other_types_and_errors_keep_the_page_policy(kind, status) -> None:
    found = _apply(Response(status, b"x", kind, inline=True))
    assert found["content-security-policy"].startswith("default-src 'none'; script-src 'self'")
    assert "content-disposition" not in found


def test_without_inline_nothing_changes() -> None:
    found = _apply(Response(200, b"%PDF", "application/pdf"))
    assert "content-disposition" not in found
    assert "object-src" not in found["content-security-policy"]
