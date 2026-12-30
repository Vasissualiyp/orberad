"""What a plugin's source text names: an https or ssh URL or a local path, and a ref.

Pure text: no git runs here (that is gitsafe.py, which also offers these names).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import expand_user

MAX_URL = 400

_HOST = r"[A-Za-z0-9][A-Za-z0-9.-]*"
_USER = r"[A-Za-z0-9_][A-Za-z0-9_.-]*"
_HTTPS = re.compile(rf"https://{_HOST}(?::\d{{1,5}})?/.+")
_SSH = re.compile(rf"ssh://(?:{_USER}@)?{_HOST}(?::\d{{1,5}})?/.+")
_SCP = re.compile(rf"(?:{_USER}@)?{_HOST}:(?P<path>[^:].*)")
_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*)://")
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}")

_ONLY = "only https, ssh and local paths"
_CREDENTIALS = "credentials inside a URL are refused; use a git credential helper"


@dataclass(frozen=True)
class Source:
    url: str  # as given, without the @ref suffix; local paths made absolute
    ref: str  # "" = the remote HEAD
    local: bool  # a file:// URL or a local path (command line only)


def _refuse(text: str) -> Refused:
    return Refused("unsafe_source", text)


def parse_source(text: str, *, ref: str = "", allow_local: bool) -> Source:
    """What `text` names, or Refused. No message repeats the text: it may hold a password."""
    if len(text) > MAX_URL or any(c.isspace() or not c.isprintable() for c in text):
        raise _refuse(f"a source has no spaces or control characters and at most {MAX_URL}")
    if text.startswith("-"):
        raise _refuse("a source may not start with '-'")
    if re.match(r"[A-Za-z][A-Za-z0-9+.-]*::", text):
        raise _refuse(_ONLY)
    found = _SCHEME.match(text)
    scheme = found[1] if found else ""
    if scheme == "http":
        raise _refuse("plain http is not accepted; use https")
    if scheme not in ("", "https", "ssh", "file"):
        raise _refuse(_ONLY)
    if scheme in ("https", "ssh"):
        netloc = text[len(scheme) + 3 :].split("/", 1)[0]
        user = netloc.rpartition("@")[0]
        if (scheme == "https" and "@" in netloc) or ":" in user:
            raise _refuse(_CREDENTIALS)
    url, suffix = _split_ref(text)
    if suffix is not None and ref:
        raise Refused("bad_request", "give the ref once: as @ref or with --ref")
    if suffix is not None:
        ref = suffix
    if (ref or suffix == "") and not _valid_ref(ref):
        raise _refuse("that is not a branch, tag or commit name")
    if any(part.startswith("-") for part in re.split(r"[/:@]", url)):
        raise _refuse("no part of a source may start with '-'")
    if scheme == "file" or url.startswith(("/", "./", "../", "~/")):
        return Source(_local_url(url, scheme, allow_local), ref, True)
    _check_remote(url, scheme)
    return Source(url, ref, False)


def _split_ref(text: str) -> tuple[str, str | None]:
    """At the last @, only when it follows the last / and the last : (and the host of a URL)."""
    start = 0
    found = _SCHEME.match(text)
    if found:
        slash = text.find("/", found.end())
        start = slash if slash >= 0 else len(text)
    at = text.rfind("@")
    if at >= start and at > max(text.rfind("/"), text.rfind(":")):
        return text[:at], text[at + 1 :]
    return text, None


def _valid_ref(ref: str) -> bool:
    return bool(
        _REF.fullmatch(ref)
        and ".." not in ref
        and "//" not in ref
        and not ref.endswith((".lock", "/"))
    )


def _local_url(url: str, scheme: str, allow_local: bool) -> str:
    if not allow_local:
        raise _refuse("local paths are accepted only on the command line")
    if scheme != "file":
        return os.path.abspath(expand_user(url))
    if not url.startswith("file:///"):
        raise _refuse("a file URL is file:///an/absolute/path")
    return url


def _check_remote(url: str, scheme: str) -> None:
    if scheme:
        if not {"https": _HTTPS, "ssh": _SSH}[scheme].fullmatch(url):
            raise _refuse(f"not a valid {scheme} URL: {scheme}://host[:port]/path")
        return
    found = _SCP.fullmatch(url)
    if not found:
        raise _refuse(_ONLY)
    if "@" in found["path"].split("/", 1)[0]:
        raise _refuse(_CREDENTIALS)


def redact_url(url: str) -> str:
    """For messages: without the user part of http(s) and without any password."""
    url = re.sub(r"(?i)\b(https?://)[^/\s]*@", r"\1", url)
    return re.sub(r"(?i)\b(ssh://[^/\s:@]*):[^/\s]*@", r"\1@", url)
