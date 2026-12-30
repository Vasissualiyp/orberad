"""Plugin indexes: git repositories whose `index.toml` gives names and URLs of plugins.

An index is someone else's file. It names a URL and nothing more: no local path, no trust. What
is installed from it goes through the same notice as a URL typed by hand.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
import time
import tomllib
from pathlib import Path
from typing import TextIO

from orberad.kernel.config import Config
from orberad.kernel.errors import OrberadError, Refused
from orberad.kernel.paths import Paths
from orberad.kernel.store import JsonStore, ensure_dir
from orberad.plugins import gitsafe, manifest

FILE = "index.toml"
MAX_BYTES = 1024 * 1024
MAX_PLUGINS = 5000
MAX_AGE_S = 86400.0
_LIMITS = {"name": 60, "description": 200, "license": 80, "url": gitsafe.MAX_URL}


def refresh(paths: Paths, config: Config, *, max_age_s: float = MAX_AGE_S) -> list[dict]:
    """Fetch the indexes whose copy is older than `max_age_s`; one that fails keeps its copy.

    One {"url", "fetched", "error"} for each configured index.
    """
    out = []
    for url in _configured(config):
        result = {"url": gitsafe.redact_url(url), "fetched": False, "error": ""}
        try:
            result["fetched"], skipped = _fetch(paths, url, max_age_s)
            result["error"] = "; ".join(skipped)
        except (OrberadError, OSError) as error:
            result["error"] = str(error)
        if result["error"]:
            logging.getLogger(__name__).warning("index %s: %s", result["url"], result["error"])
        out.append(result)
    return out


def entries(paths: Paths, config: Config) -> list[dict]:
    """What the cached indexes list; never fetches."""
    out = []
    for url in _configured(config):
        try:
            found, _ = _parse(_read(_directory(paths, url) / FILE))
        except (OrberadError, OSError):
            continue
        out += [{**entry, "index": gitsafe.redact_url(url)} for entry in found]
    return out


def search(paths: Paths, config: Config, word: str) -> list[dict]:
    wanted = word.casefold()
    return [
        e
        for e in entries(paths, config)
        if any(wanted in t.casefold() for t in (e["id"], e["name"], e["description"], *e["tags"]))
    ]


def url_of(paths: Paths, config: Config, plugin_id: str) -> str | None:
    """The URL the cached indexes give for an id; Refused when they give different ones."""
    urls = list(dict.fromkeys(e["url"] for e in entries(paths, config) if e["id"] == plugin_id))
    if len(urls) > 1:
        named = " and ".join(map(gitsafe.redact_url, urls))
        text = f"the indexes give different URLs for {plugin_id}: {named}; add it by its URL"
        raise Refused("plugin_conflict", text)
    return urls[0] if urls else None


def offered(paths: Paths, config: Config, plugin_id: str) -> str | None:
    """`url_of` for those who only mention it: indexes that give different URLs give none, and
    only `add ID` says so."""
    try:
        return url_of(paths, config, plugin_id)
    except Refused:
        return None


def cmd_search(args: argparse.Namespace, out: TextIO) -> int:
    paths, config = args.booted.paths, args.booted.config
    refresh(paths, config)
    found = search(paths, config, args.word)
    if args.json:
        print(json.dumps({"results": found}), file=out)
        return 0
    if not _configured(config):
        print("no indexes configured: set [plugins] indexes", file=sys.stderr)
    for entry in found:
        print(f"{entry['id']}  {entry['name']}: {entry['description']}", file=out)
        print(f"    {gitsafe.redact_url(entry['url'])}", file=out)
    if not found:
        print("nothing found", file=out)
    return 0


def _configured(config: Config) -> list[str]:
    return list(dict.fromkeys(config.get("plugins.indexes", [])))


def _directory(paths: Paths, url: str) -> Path:
    name = hashlib.sha256(url.encode()).hexdigest()[:12]
    return paths.cache_dir / "plugins" / "index" / name


def _fresh(file: Path, max_age_s: float) -> bool:
    try:
        return time.time() - file.stat().st_mtime < max_age_s
    except FileNotFoundError:
        return False


def _fetch(paths: Paths, url: str, max_age_s: float) -> tuple[bool, list[str]]:
    """(whether it was fetched, the entries left out)."""
    directory = _directory(paths, url)
    file = directory / FILE
    if _fresh(file, max_age_s):
        return False, []
    # The URL of the index is the person's own configuration, so a local one is fine.
    source = gitsafe.parse_source(url, allow_local=True)
    ensure_dir(directory)
    with JsonStore(directory / "fetch").lock():
        commit = gitsafe.fetch(directory / "repo.git", source)
        data = gitsafe.read_blob(directory / "repo.git", commit, FILE, limit=MAX_BYTES)
        _, skipped = _parse(data)  # before it replaces the copy that worked
        new = directory / f"{FILE}.new"
        new.write_bytes(data)
        os.replace(new, file)
    return True, skipped


def _read(file: Path) -> bytes:
    with file.open("rb") as handle:
        return handle.read(MAX_BYTES + 1)


def _parse(data: bytes) -> tuple[list[dict], list[str]]:
    """(the usable entries, why the others are left out); OrberadError when it is no index."""
    try:
        table = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, RecursionError) as error:
        raise OrberadError(f"{FILE} is not valid TOML: {gitsafe.shown(str(error))}") from None
    listed = table.get("plugin", [])
    if type(table.get("index")) is not int or table["index"] != 1:
        raise OrberadError(f"{FILE}: index must be 1")
    if not isinstance(listed, list) or len(listed) > MAX_PLUGINS:
        raise OrberadError(f"{FILE}: plugin must be at most {MAX_PLUGINS} [[plugin]] tables")
    found, skipped = [], []
    for number, item in enumerate(listed, 1):
        try:
            found.append(_entry(item))
        except OrberadError as error:
            skipped.append(f"entry {number} left out: {error}")
    return found, skipped


def _plain(value: object, limit: int, *, empty: bool = False) -> str:
    """A string of an index that can go to a terminal as it is."""
    if not isinstance(value, str) or not value.isprintable() or len(value) > limit:
        raise OrberadError(f"not a printable string of at most {limit} characters")
    if not value and not empty:
        raise OrberadError("a needed string is empty or missing")
    return value


def _entry(item: object) -> dict:
    if not isinstance(item, dict):
        raise OrberadError("not a table")
    ident = item.get("id")
    manifest.check_id(ident)
    out = {key: _plain(item.get(key), _LIMITS[key]) for key in ("name", "description", "url")}
    # Never a path on this machine, whoever wrote the index.
    gitsafe.parse_source(out["url"], allow_local=False)
    tags = item.get("tags", [])
    if not isinstance(tags, list) or len(tags) > 10:
        raise OrberadError("tags must be at most 10 strings")
    license_text = _plain(item.get("license", ""), _LIMITS["license"], empty=True)
    return {"id": ident, **out, "tags": [_plain(t, 40) for t in tags], "license": license_text}
