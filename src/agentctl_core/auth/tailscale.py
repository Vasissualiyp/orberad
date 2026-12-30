"""Tailscale identity: the command line client of the local daemon, and the login provider.

A header is never enough: the identity is what `tailscale whois` says about the peer's address.
"""

from __future__ import annotations

import json
import math
import os
import re
import selectors
import subprocess
import time
from collections.abc import Callable, Mapping
from email.header import decode_header, make_header
from typing import Any

from agentctl_core.auth import clean_name
from agentctl_core.auth.types import Availability, Identity, LoginContext, Subject
from agentctl_core.kernel.errors import ActlError, Denied, Refused

MAX_OUTPUT = 262_144
LABEL_MAX = 80
TARGET = re.compile(r"[0-9a-fA-F.:\[\]]{2,47}")  # an address, so never an option
TIMEOUT_S = 3.0


class TailscaleError(ActlError):
    """The client failed; `code` says how ("not_found" for an unknown address)."""

    def __init__(self, code: str) -> None:
        super().__init__(f"tailscale: {code}")
        self.code = code


def _read(process: subprocess.Popen[bytes], deadline: float) -> bytes:
    """All of the output, at most MAX_OUTPUT bytes and no later than `deadline`."""
    assert process.stdout is not None
    found = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            left = deadline - time.monotonic()
            if left <= 0 or not selector.select(left):
                raise TailscaleError("timeout")
            part = os.read(process.stdout.fileno(), 65536)
            if not part:
                return bytes(found)
            found += part
            if len(found) > MAX_OUTPUT:
                raise TailscaleError("too_large")


class Tailscale:
    """`config` answers get("web.tailscale.bin") and get("web.tailscale.timeout_s")."""

    def __init__(self, config: Any) -> None:
        self._bin: str = config.get("web.tailscale.bin", "tailscale") or "tailscale"
        timeout = config.get("web.tailscale.timeout_s", TIMEOUT_S)
        self._timeout_s: float = timeout if 0 < timeout < math.inf else TIMEOUT_S

    def status(self) -> dict[str, Any]:
        """`tailscale status --json`; raises TailscaleError."""
        return self._run("status", "--json")

    def whois(self, target: str) -> dict[str, Any]:
        """`tailscale whois --json TARGET`, TARGET an address; raises TailscaleError."""
        if not TARGET.fullmatch(target):
            raise TailscaleError("bad_target")
        return self._run("whois", "--json", target)

    def _run(self, *args: str) -> dict[str, Any]:
        deadline = time.monotonic() + self._timeout_s
        try:
            process = subprocess.Popen(
                [self._bin, *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except (OSError, ValueError) as error:
            raise TailscaleError("unavailable") from error
        with process:
            try:
                output = _read(process, deadline)
                status = process.wait(max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired as error:
                raise TailscaleError("timeout") from error
            finally:
                if process.poll() is None:
                    process.kill()
        if status != 0:
            raise TailscaleError("not_found" if status == 1 else "failed")
        try:
            found = json.loads(output)
        except (ValueError, RecursionError) as error:
            raise TailscaleError("bad_output") from error
        if not isinstance(found, dict):
            raise TailscaleError("bad_output")
        return found


def _table(data: Any, key: str) -> dict[str, Any]:
    found = data.get(key) if isinstance(data, dict) else None
    return found if isinstance(found, dict) else {}


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _user_id(value: Any) -> str:
    """The stable id of a user as text; "" when there is none."""
    return str(value) if type(value) is int and value > 0 else ""


def _decoded(value: str) -> str:
    """A header of `tailscale serve`, which Q-encodes what is not ASCII (RFC 2047)."""
    try:
        return str(make_header(decode_header(value)))
    except Exception as error:
        raise Denied("header") from error


class TailscaleProvider:
    id = "tailscale"
    label = "Tailscale"
    kind = "ambient"
    needs = frozenset({"listener:tailscale"})
    settings: Mapping[str, Any] = {"type": "object", "properties": {}}

    def __init__(self, client: Callable[[], Tailscale]) -> None:
        self._client = client

    def available(self, ctx: LoginContext) -> Availability:
        if ctx.trust != "tailscale":
            return Availability(False, "Only for requests that come through Tailscale.")
        return Availability(True)

    def begin(self, ctx: LoginContext, body: Mapping[str, Any]) -> dict[str, Any]:
        return {}

    def verify(self, ctx: LoginContext, body: Mapping[str, Any]) -> Identity:
        # Being on the tailnet proves a device, not a person at it: never a step-up proof.
        if body.get("purpose") != "login":
            raise Denied("ambient")
        if ctx.trust != "tailscale":
            raise Denied("unavailable")
        claimed = None
        if ctx.client_port:  # the direct path: no header is read
            host = f"[{ctx.client}]" if ":" in ctx.client else ctx.client
            target = f"{host}:{ctx.client_port}"
        else:  # behind `tailscale serve`
            if "tailscale-user-login" not in ctx.headers:
                raise Denied("header")
            claimed = _decoded(ctx.headers["tailscale-user-login"])
            target = ctx.client
        try:
            found = self._client().whois(target)
        except TailscaleError as error:
            raise Denied("whois") from error
        node, user = _table(found, "Node"), _table(found, "UserProfile")
        if node.get("Tags"):
            raise Denied("tagged")
        subject, login = _user_id(user.get("ID")), _text(user.get("LoginName"))
        if not subject:
            raise Denied("no_user")
        if claimed is not None and (not login or claimed != login):
            raise Denied("mismatch")
        hint = _text(node.get("StableID"))
        if not hint:
            raise Denied("no_node")
        if self._is_this_machine(hint, ctx.client):
            raise Denied("this_machine")
        machine = _text(node.get("ComputedName")) or _text(_table(node, "Hostinfo").get("Hostname"))
        label = clean_name(f"{login} on {machine}", LABEL_MAX)
        return Identity(self.id, subject, amr=("tailscale",), device_hint=hint, label=label)

    def _is_this_machine(self, node: str, address: str) -> bool:
        """Whether the peer is the machine we run on. Any process here, an agent or another user's,
        can connect to the machine's own tailnet name, so that says nothing about who it is."""
        try:
            own = _table(self._client().status(), "Self")
        except TailscaleError as error:
            raise Denied("status") from error
        if not _text(own.get("ID")):
            raise Denied("status")
        addresses = own.get("TailscaleIPs")
        return node == own["ID"] or (isinstance(addresses, list) and address in addresses)

    def enrol(self, ctx: LoginContext, body: Mapping[str, Any]) -> Subject:
        """List a user id; only the command line offers this."""
        subject = body.get("subject")
        if not (isinstance(subject, str) and subject.isascii() and subject.isdigit()):
            raise Refused("bad_request", "a Tailscale user id is a number")
        return Subject(self.id, subject, clean_name(_text(body.get("label")), LABEL_MAX))

    def forget(self, subject: Subject) -> None:
        """Nothing is kept here: the list of identities is core's."""

    def me(self) -> Subject:
        """This machine's own Tailscale user."""
        status = self._client().status()
        own = _table(status, "Self")
        if own.get("Tags"):
            raise TailscaleError("tagged")
        subject = _user_id(own.get("UserID"))
        login = _text(_table(_table(status, "User"), subject).get("LoginName"))
        if not subject or not login:
            raise TailscaleError("bad_output")
        return Subject(self.id, subject, clean_name(login, LABEL_MAX))
