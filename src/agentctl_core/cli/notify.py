"""`actl notify`: the devices that get notifications, and a test push. Needs no server."""

from __future__ import annotations

import argparse
from typing import Any, TextIO

from agentctl_core.auth import CHANNEL
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.cli import output
from agentctl_core.kernel.errors import NotFound, Refused

COLUMNS = ("device", "name", "service", "last_ok", "fails", "kinds-on")


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        sub = parser.add_subparsers(dest="action", required=True)
        sub.add_parser("devices", help="the paired devices and their notifications")
        test = sub.add_parser("test", help="send a test push")
        test.add_argument("device", nargs="?", help="a device id; all subscribed ones without")

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        from agentctl_core.notify.store import PushStore

        booted = args.booted
        sessions = SessionStore(booted.paths, config=booted.config, clock=booted.clock)
        store = PushStore(booted.paths)
        # a linked chat is no browser: it gets no notification
        devices = [d for d in sessions.devices() if not d.method.startswith(CHANNEL)]
        if args.action == "devices":
            return _devices(args, out, devices, store)
        return _test(args, out, devices, store)


def _devices(args: Any, out: TextIO, devices: list, store: Any) -> int:
    from agentctl_core.notify.policy import kind_on

    kinds = args.booted.points.items("core.notify_kinds")
    rows = []
    for device in devices:
        found = store.subscription(device.id) or {}
        settings = store.settings(device.id)
        fails = {k: n for k, n in (found.get("fails") or {}).items() if n}
        rows.append(
            {
                "device": device.id,
                "name": device.name,
                "service": found.get("service"),
                "last_ok": found.get("ok_at"),
                "fails": fails,
                "kinds_on": [k.id for k in kinds if kind_on(settings, k.id, k.default)],
            }
        )
    if args.json:
        output.emit_json(out, {"devices": rows})
        return output.EXIT_OK
    table = [COLUMNS] + [
        (
            r["device"],
            output.clean(r["name"]),
            r["service"] or "-",
            str(r["last_ok"] or "-"),
            ",".join(f"{k}={n}" for k, n in r["fails"].items()) or "0",
            ",".join(r["kinds_on"]) or "-",
        )
        for r in rows
    ]
    widths = [max(output.width(line[i]) for line in table) for i in range(len(COLUMNS))]
    for line in table:
        cells = (output.pad(cell, widths[i]) for i, cell in enumerate(line))
        print("  ".join(cells).rstrip(), file=out)
    return output.EXIT_OK


def _test(args: Any, out: TextIO, devices: list, store: Any) -> int:
    from agentctl_core.notify import kinds, transitions, webpush

    if args.device and args.device not in {d.id for d in devices}:
        raise NotFound(f"no device {args.device!r}")
    if not webpush.available():
        raise Refused("unsupported", "push needs the cryptography package")
    targets = [args.device] if args.device else [d.id for d in devices]
    if not args.device:
        targets = [d for d in targets if store.subscription(d)]
    data = {"kind": "test", "title": "Test notification", "text": "Notifications work."}
    note = transitions.request_note(data, args.booted.clock.now())
    ttl, urgency = kinds.delivery("test")
    how = {"ttl": ttl, "urgency": urgency, "topic": note.get("tag", "test")}
    results = [_push(store, device, note, how) for device in targets]
    if args.json:
        output.emit_json(out, {"results": results})
    elif not results:
        print("no device has push notifications on", file=out)
    else:
        for result in results:
            print(_line(result), file=out)
    ok = bool(results) and all(r["ok"] for r in results)
    return output.EXIT_OK if ok else output.EXIT_ERROR


def _push(store: Any, device: str, note: dict, how: dict) -> dict[str, Any]:
    from agentctl_core.notify import webpush

    subscribed = store.subscription(device) is not None
    status = webpush.push(store, device, note, **how) if subscribed else None
    ok = status is not None and 200 <= status < 300
    dropped = subscribed and store.subscription(device) is None
    return {"device": device, "status": status, "ok": ok, "dropped": dropped}


def _line(result: dict[str, Any]) -> str:
    if result["ok"]:
        return f"{result['device']}  sent"
    why = f"status {result['status']}" if result["status"] else "not subscribed or no answer"
    gone = "; the subscription was removed" if result["dropped"] else ""
    return f"{result['device']}  failed ({why}){gone}"
