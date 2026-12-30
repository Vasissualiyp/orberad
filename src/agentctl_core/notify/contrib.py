"""Notifications as a contributor: the built-in kinds, the Web Push channel and the command."""

from __future__ import annotations

from typing import Any

from agentctl_core.kernel.contrib import CliCommand, NotifyChannel, Worker
from agentctl_core.notify import kinds, send, webpush
from agentctl_core.notify.store import PushStore


class Notify:
    id = "core.notify"
    owner = "core"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        webpush.subject = webpush.subject_of(
            api.settings.get("notify.subject"), api.settings.get("web.public_url")
        )
        hosts = api.settings.get("notify.push_hosts") or []
        send.allowed_hosts = tuple(map(str, hosts if isinstance(hosts, list) else [hosts]))
        if send.loopback_allowed():
            # A worker, so that the server says it once and the commands stay quiet.
            def warn(_stop: Any) -> None:
                api.log.warning("%s is set: push to this machine is allowed", send.LOOPBACK_ENV)

            api.points.contribute("core.workers", Worker("notify-loopback", warn))
        for kind in kinds.KINDS:
            api.points.contribute("core.notify_kinds", kind)
        store = PushStore(api.paths, clock=api.clock)

        def push(note: dict[str, Any], target: dict[str, Any]) -> None:
            ttl, urgency = kinds.delivery(note["kind"])
            webpush.push(
                store, target["device"], note, ttl=ttl, urgency=urgency, topic=note.get("tag", "")
            )

        api.points.contribute("core.notify_channels", NotifyChannel("webpush", push, True))
        command = CliCommand(
            "notify",
            "notification devices and a test",
            "agentctl_core.cli.notify:Command",
        )
        api.points.contribute("core.cli", command)
