"""What the program says of itself: its licence and where its source is."""

from __future__ import annotations

from importlib import metadata

LICENSE = "AGPL-3.0-or-later"


def source_url() -> str | None:
    """Project-URL "Source" of the installed package, if it names one."""
    try:
        entries = metadata.metadata("agentctl-core").get_all("Project-URL") or []
    except metadata.PackageNotFoundError:
        return None
    for entry in entries:
        label, _, url = entry.partition(",")
        if label.strip().lower() == "source" and url.strip():
            return url.strip()
    return None
