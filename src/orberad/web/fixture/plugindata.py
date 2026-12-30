"""The made-up installation of the fixture's plugins: manifests, addresses and the notices."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from orberad.plugins import manifest, notice

MISSING = "rclone"  # the program `notes` asks for and this made-up machine lacks
# what the made-up index offers: id -> (name, description)
OFFERED = {
    "homebox": ("Homebox", "Keeps track of what is in which box."),
    "weather": ("Weather", "Shows the forecast beside the agents."),
}


def url_of(plugin_id: str) -> str:
    return f"https://example.com/orberad-{plugin_id}.git"


def made(plugin_id: str, version: str = "0.1.0", description: str = "", **how: Any) -> Any:
    """A manifest as an author would write it; `how`: requires, python, commands, name."""
    name = how.get("name") or plugin_id.capitalize()
    lines = [
        "manifest = 1",
        f'id = "{plugin_id}"',
        f'name = "{name}"',
        f'version = "{version}"',
        f'description = "{description or f"The {plugin_id} plugin of the made-up fleet."}"',
        'license = "AGPL-3.0"',
        "[requires]",
        'core = ">=1,<2"',
        *(f'{other} = ""' for other in how.get("requires", ())),
        "[entry]",
        f'python = "orberad_{plugin_id}:plugin"',
    ]
    if how.get("python"):
        lines += ["[python]", f"dependencies = {list(how['python'])}"]
    if how.get("commands"):
        lines += ["[system]", "commands = ["]
        lines += [f'{{name = "{c}", reason = "to sync files"}},' for c in how["commands"]]
        lines += ["]"]
    return manifest.parse("\n".join(lines), root=Path("/fixture") / plugin_id)


@dataclass
class Item:
    """One installed plugin. `running` is what the made-up server loaded of it, or None."""

    manifest: Any
    commit: str | None
    kind: str = "git"
    enabled: bool = True
    running: dict | None = None
    previous: list[dict] = field(default_factory=list)
    broken: str = ""  # why it does not start
    double: bool = False  # installed twice
    synced: bool = False  # its Python packages are there
    update: str = ""  # the version an update would bring

    @property
    def now(self) -> dict:
        return {"commit": self.commit, "version": self.manifest.version}

    def source(self, plugin_id: str) -> dict:
        if self.kind == "git":
            return {"kind": "git", "url": url_of(plugin_id), "ref": ""}
        return {"kind": self.kind, "path": f"/home/alice/src/orberad-{plugin_id}"}


def commit_of(seed: int, plugin_id: str, version: str) -> str:
    text = f"{seed} {plugin_id} {version}"
    return hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()


def notice_of(
    kind: str,
    m: Any,
    *,
    seed: int,
    ref: str,
    installed: Mapping[str, str],
    update: dict | None = None,
) -> dict:
    """The real notice of a made-up commit."""
    commit = commit_of(seed, m.id, m.version)
    info = {"commit": commit, "date": "2030-03-16T09:30:00+00:00", "subject": "Release"}
    info["manifest_sha"] = hashlib.sha256(commit.encode()).hexdigest()
    return notice.build(
        kind,
        m,
        source={"kind": "git", "url": url_of(m.id), "ref": ref},
        info=info,
        installed=installed,
        present=lambda name: name != MISSING,
        update=update,
        known=lambda other: other in OFFERED,
    )


def installation(seed: int) -> dict[str, Item]:
    """Every state the page can show, by id."""

    def item(plugin_id: str, version: str = "0.1.0", **how: Any) -> Item:
        state = {k: how.pop(k) for k in list(how) if k in Item.__dataclass_fields__}
        kind = state.get("kind", "git")
        commit = commit_of(seed, plugin_id, version) if kind == "git" else None
        return Item(made(plugin_id, version, **how), commit, **state)

    old = {"commit": commit_of(seed, "forecast", "0.0.9"), "version": "0.0.9"}
    return {
        "forecast": item(
            "forecast", description="Shows the weather forecast.", previous=[old], update="0.2.0"
        ),
        "lamps": item("lamps", description="Switches the lamps."),
        "broken": item("broken", broken="ImportError: no module named lamps_api"),
        "needs": item("needs", requires=["homebox"]),
        "extender": item("extender", requires=["broken"]),
        "cron": item("cron", python=["croniter>=2"]),
        "nixed": item("nixed", kind="config", enabled=False),
        "twice": item("twice", double=True),
        "notes": item("notes", commands=[MISSING]),
    }
