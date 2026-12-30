"""The `actl web` command: serve, pair, devices, revoke."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import TYPE_CHECKING, Any, TextIO

from agentctl_core.agents import rails
from agentctl_core.auth import CHANNEL, clean_name, exposure
from agentctl_core.auth.audit import Audit
from agentctl_core.auth.channels import answers_allowed
from agentctl_core.auth.identities import Identities
from agentctl_core.auth.login import LoginService
from agentctl_core.auth.pairing import Pairing, link
from agentctl_core.auth.sessions import SessionStore
from agentctl_core.kernel import config
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import ActlError, Refused
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.codec import to_dict
from agentctl_core.web import logincmd, restart
from agentctl_core.web.persons import title_of

if TYPE_CHECKING:
    from agentctl_core.auth.setup import SetupState
    from agentctl_core.auth.types import Device
    from agentctl_core.web.context import AppContext


def new_pairing(pairing: Pairing, base: str, *, name: str, role: str) -> dict[str, Any]:
    """A new code and its link, both written XXXX-XXXX."""
    code = pairing.create(name=name, role=role)
    shown = f"{code.code[:4]}-{code.code[4:]}"
    return {
        "code": shown,
        "link": link(base, shown),
        "expires_at": code.expires_at,
        "role": code.role,
    }


def show_qr(text: str, out: TextIO, wanted: bool | None) -> None:
    """The text as a QR code; by default (None) only on a terminal."""
    if not (out.isatty() if wanted is None else wanted):
        return
    import segno

    segno.make(text, error="l").terminal(out=out, compact=True)


def _json_flag(parser: argparse.ArgumentParser) -> None:
    # SUPPRESS: a --json given before the subcommand is not overwritten.
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS)


def may_pair(args: Any) -> bool:
    """Whether this process may show a pairing code: an agent may not, except of a fixture server
    in a scratch ACTL_HOME that holds no agents, where a code opens nothing of the person's."""
    if rails.cli_actor().agent is None:
        return True
    paths = Paths.from_env()
    scratch = paths.home is not None and not any(paths.records_dir.glob("*.json"))
    return bool(args.fixture) and scratch


def banner(args: Any, out: TextIO, context: AppContext, urls: list[str]) -> None:
    """The first line is for scripts; a pairing link follows when one is useful."""
    base = context.public_url or next((u for u in urls if u.startswith("http")), None)
    setup = context.auth.setup if context.auth else None
    again = restart.restarted()  # a restarted server shows no new code
    needed = not again and (args.pair or args.fixture)
    if not needed and not again:
        needed = not any(
            d.role == "owner" and not getattr(d, "method", "").startswith(CHANNEL)
            for d in context.sessions.devices()
        )
    pair, note = None, ""
    if needed and not may_pair(args):
        note = "An agent started this server, so it shows no pairing code; run: actl web pair"
    elif needed and base and setup is None:  # in setup mode pairing is closed
        try:
            pair = new_pairing(context.pairing, base, name="device", role="owner")
        except ActlError as error:
            note = f"No pairing code: {error} (see: actl web pair --unlock)"
    link = f"{base.rstrip('/')}/login#setup={setup.code}" if setup and base else None
    if args.json:
        line = {"url": urls[0], "pid": os.getpid(), "pair": None}
        if pair:
            line["pair"] = {k: pair[k] for k in ("code", "link", "expires_at")}
        if setup:
            line["setup"] = {"code": setup.code, "link": link, "until": iso(setup.until)}
        print(json.dumps(line), file=out, flush=True)
        return
    print(f"actl web: serving {urls[0]} (pid {os.getpid()})", file=out)
    if setup:
        _setup_lines(args, out, setup, link)
    elif pair:
        print(f"Pair a browser: {pair['link']}   (expires in 5 min, works once)", file=out)
        show_qr(pair["link"], out, args.qr)
    else:
        print(note or "Pair another browser: actl web pair", file=out)
    print(f"exposure {context.auth.plan.cls if context.auth else 'local'}", file=out)
    if args.fixture:
        print(
            f"Fixture backend, seed {args.seed}, clock {args.clock} x{args.speed:g}. Ctrl-C stops.",
            file=out,
        )
    out.flush()


def _setup_lines(args: Any, out: TextIO, setup: SetupState, link: str | None) -> None:
    how = f"open {link} within 15 minutes (or enter the code {setup.code})."
    if link is None:
        how = f"enter the code {setup.code} on the login page within 15 minutes."
    print(f"Setup mode: {how}", file=out)
    if link:
        show_qr(link, out, args.qr)


class WebCommand:
    def configure(self, parser: argparse.ArgumentParser) -> None:
        commands = parser.add_subparsers(dest="web_command", required=True, metavar="COMMAND")

        serve = commands.add_parser("serve", help="run the web server until stopped")
        serve.add_argument("--port", type=int, help="port of the first listener (default 8790)")
        serve.add_argument("--fixture", action="store_true", help="generated data, no agents")
        serve.add_argument("--seed", type=int, default=0)
        serve.add_argument(
            "--hostile",
            action="store_true",
            help="with --fixture: titles and texts that try to break a page, for tests",
        )
        serve.add_argument(
            "--crowd", type=int, default=0, help="with --fixture: this many more quiet agents"
        )
        serve.add_argument("--clock", choices=("manual", "real"), default="real")
        serve.add_argument("--speed", type=float, default=1.0)
        serve.add_argument("--pair", action="store_true", help="print a pairing link")
        serve.add_argument(
            "--setup", action="store_true", help="add the first sign-in method from one browser"
        )

        pair = commands.add_parser("pair", help="a one-time code to pair a browser")
        pair.add_argument("--name", default="device", help="name of the device to be paired")
        pair.add_argument("--viewer", action="store_true", help="the device can only look")
        pair.add_argument("--unlock", action="store_true", help="end a lock after wrong codes")

        for command in (serve, pair):
            command.add_argument(
                "--qr",
                action=argparse.BooleanOptionalAction,
                help="show the link as a QR code (default: on a terminal)",
            )

        again = commands.add_parser("restart", help="restart the running server")
        again.add_argument("--no-trial", action="store_true", help="skip the trial start")
        again.add_argument("--timeout", type=float, default=30.0, help="seconds to wait")

        devices = commands.add_parser("devices", help="paired devices")
        revoke = commands.add_parser("revoke", help="sign a device out")
        which = revoke.add_mutually_exclusive_group(required=True)
        which.add_argument("id", nargs="?")
        which.add_argument("--all", action="store_true")

        for command in (serve, pair, again, devices, revoke):
            _json_flag(command)
        logincmd.configure(commands)

    def run(self, args: argparse.Namespace, out: TextIO | None = None) -> int:
        out = out or sys.stdout
        args.json = getattr(args, "json", False)
        if args.web_command == "login":
            return logincmd.run(args, out)  # refuses agents itself: `list` is open to them
        guarded = args.web_command in ("pair", "restart", "revoke") or getattr(args, "setup", False)
        if getattr(args, "pair", False) and not may_pair(args):
            raise Refused("inside_agent", "an agent cannot do this; ask the person")
        if guarded and rails.cli_actor().agent:
            raise Refused("inside_agent", "an agent cannot do this; ask the person")
        if args.web_command == "serve":
            from agentctl_core.web.serve import serve

            return serve(args, out)
        if args.web_command == "restart":
            return restart.cli(args, out)
        return {"pair": _pair, "devices": _devices, "revoke": _revoke}[args.web_command](args, out)


def _base(paths: Paths, settings: config.Config) -> str:
    """Where a browser finds this server: the public address, the running server, the config."""
    public = settings.get("web.public_url")
    if public:
        return public
    urls = JsonStore(paths.state_dir / "web.json").read().get("urls") or []
    for url in urls:
        if url.startswith("http"):
            return url
    for spec in exposure.classify(settings, own_uid=os.getuid()).listeners:
        if spec.kind == "tcp":
            # "Every address" is no address to open; this machine answers on its own too.
            host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(spec.host, spec.host)  # noqa: S104
            host = f"[{host}]" if ":" in host else host
            return f"{'https' if spec.tls_cert else 'http'}://{host}:{spec.port}/"
    raise Refused("unsupported", "there is no address for a browser; set web.public_url")


def _sessions(paths: Paths, settings: config.Config) -> SessionStore:
    return SessionStore(paths, config=settings, journal=Journal(paths.journal_dir))


def _pair(args: argparse.Namespace, out: TextIO) -> int:
    paths = Paths.from_env()
    settings = config.load(paths)
    base = _base(paths, settings)
    pairing = Pairing(paths)
    if args.unlock:
        pairing.unlock()
    role = "viewer" if args.viewer else "owner"
    found = new_pairing(pairing, base, name=args.name, role=role)
    Audit(paths).write("pair.create", result="ok", actor=rails.cli_actor(), args={"role": role})
    if args.json:
        print(json.dumps(found), file=out)
        return 0
    print(f"Code: {found['code']}   ({role}, expires in 5 min, works once)", file=out)
    print(f"Link: {found['link']}", file=out)
    show_qr(found["link"], out, args.qr)
    return 0


def _devices(args: argparse.Namespace, out: TextIO) -> int:
    paths = Paths.from_env()
    sessions = _sessions(paths, config.load(paths))
    sessions.sweep()
    devices = sessions.devices()
    if args.json:
        print(json.dumps({"devices": to_dict(devices)}), file=out)
        return 0
    if not devices:
        print("No paired devices. Pair one with: actl web pair", file=out)
    for device in devices:
        seen = device.last_seen[:16].replace("T", " ")
        what = _chat_of(args, device) if device.method.startswith(CHANNEL) else ""
        print(f"{device.id}  {device.role:<6}  last seen {seen} UTC  {device.name}{what}", file=out)
    return 0


def _chat_of(args: argparse.Namespace, device: Device) -> str:
    """ "  <title> (chat, ...)" of a linked chat, as the config says it now."""
    channel = device.method.removeprefix(CHANNEL)
    booted = getattr(args, "booted", None)
    title = (title_of(booted, channel) if booted else None) or channel
    allowed = booted is not None and answers_allowed(booted.config, channel)
    can = "can" if allowed and device.x.get("answers") is True else "cannot"
    return f"  {title} (chat, {can} answer prompts)"


def _revoke(args: argparse.Namespace, out: TextIO) -> int:
    paths = Paths.from_env()
    identities = Identities(paths)
    sessions = _sessions(paths, config.load(paths))
    service = LoginService(sessions, Pairing(paths), identities, Audit(paths))
    active = args.all or bool(service.ended_with(args.id))
    gone = service.revoke_all() if args.all else service.revoke(args.id)
    for device in gone:
        Audit(paths).write("device.revoke", result="ok", actor=rails.cli_actor(), target=device.id)
    if args.json:
        print(json.dumps({"revoked": to_dict(gone)}), file=out)
        return 0
    for device in gone:
        done = "signed out" if active else "was already signed out"
        print(f"{done} {device.id}  {clean_name(device.name)}", file=out)
    blocked = {(e["provider"], e["device_hint"]) for e in identities.list()["blocked"]}
    for method, hint in dict.fromkeys((d.method, d.device_hint) for d in gone):
        if (method, hint) not in blocked:
            continue
        shown = clean_name(f"{method} {hint}", 300)
        print(f"  blocked from signing in until: actl web login unblock {shown}", file=out)
    if any(d.method in ("passkey", "password") for d in gone):
        print("  the passkey or password still works; see: actl web login list", file=out)
    if not gone:
        print("No paired devices.", file=out)
    return 0


command = WebCommand()
