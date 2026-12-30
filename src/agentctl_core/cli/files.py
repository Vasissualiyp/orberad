"""`actl put|uploads|outbox`: files sent to an agent and files it published."""

from __future__ import annotations

import argparse
import contextlib
import os
import re
from collections.abc import Iterator
from dataclasses import replace
from typing import BinaryIO, TextIO

from agentctl_core import agents
from agentctl_core.agents import rails, rates
from agentctl_core.cli import fields
from agentctl_core.cli.fields import REF, opt
from agentctl_core.kernel.errors import Refused
from agentctl_core.model import ids
from agentctl_core.model.codec import to_dict

CHUNK = 1 << 20
SECONDS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}


def _chunks(handle: BinaryIO) -> Iterator[bytes]:
    return iter(lambda: handle.read(CHUNK), b"")


def _put(args: argparse.Namespace, out: TextIO) -> int:
    from agentctl_core.agents.stamp import from_actor
    from agentctl_core.agents.uploads import compose

    if missing := [path for path in args.files if not os.path.isfile(path)]:
        raise Refused("bad_request", f"not a file: {missing[0]}")  # before anything is uploaded
    actor = rails.cli_actor()
    rec = agents.get(args.ref)
    rates.take_message(actor, f"{rec.host}/{rec.key}")
    done = []
    for path in args.files:
        with open(path, "rb") as handle:
            name, data = os.path.basename(path), _chunks(handle)
            size, batch = os.fstat(handle.fileno()).st_size, done[0].dir if done else None
            upload = agents.upload(rec, name, data, length=size, batch=batch, actor=actor)
        done.append(upload)
    text = compose(args.message, [to_dict(upload) for upload in done])
    rec = agents.send(rec, from_actor(actor, text), actor=actor)
    verb = f"sent {len(done)} file(s) to"
    return fields.emit_card(args, out, rec, verb, uploads=done, sent=True)


def _uploads(args: argparse.Namespace, out: TextIO) -> int:
    if not args.gc:
        batches = agents.uploads_list(args.ref)
        lines = [f"{b['dir']}/{f['name']}  {f['bytes']}" for b in batches for f in b["files"]]
        return fields.emit(args, out, {"batches": batches}, lines)
    age = re.fullmatch(r"(\d+)([smhd]?)", args.older_than)
    if not age:
        raise Refused("bad_request", "--older-than takes a number and s, m, h or d")
    seconds = float(int(age[1]) * SECONDS[age[2]])
    gone = agents.uploads_gc(args.ref, older_than_s=seconds, actor=rails.cli_actor())
    return fields.emit(args, out, {"removed": gone}, [f"removed {len(gone)}"])


def _outbox(args: argparse.Namespace, out: TextIO) -> int:
    return {"ls": _ls, "get": _get, "put": _publish}[args.action](args, out)


def _ls(args: argparse.Namespace, out: TextIO) -> int:
    files = agents.outbox_list(args.ref)
    lines = [f"{item.name}  {item.size}" for item in files]
    return fields.emit(args, out, {"files": files}, lines)


def _get(args: argparse.Namespace, out: TextIO) -> int:
    chunks, size = agents.outbox_open(args.ref, args.name)
    if args.out == "-":  # the bytes and nothing else
        out.flush()
        out.buffer.writelines(chunks)
        out.buffer.flush()
        return 0
    path = args.out or os.path.basename(args.name)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    except OSError as error:  # never over an existing file or through a symlink
        raise Refused("bad_request", f"cannot create {path}: {error.strerror}") from None
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.writelines(chunks)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(path)
        raise
    report = {"name": args.name, "bytes": size, "path": path}
    return fields.emit(args, out, report, [f"wrote {path}"])


def _publish(args: argparse.Namespace, out: TextIO) -> int:
    actor = rails.cli_actor()
    if args.ref:  # the record to publish into travels as the actor's agent
        rec = agents.get(args.ref)
        ref = ids.ref(rec.host, rec.key)
        if actor.agent not in (None, ref):
            raise Refused("inside_agent", "an agent can publish into its own outbox only")
        actor = replace(actor, agent=ref)
    elif actor.agent is None:
        raise Refused("bad_request", "name the agent with --ref")
    done = agents.outbox_publish(os.path.abspath(args.path), actor=actor, move=args.move)
    return fields.emit(args, out, done, [f"published {done['name']}"])


class _Outbox:
    """`outbox ls|get|put`: a command with actions of its own."""

    run = staticmethod(_outbox)

    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        actions = parser.add_subparsers(dest="action", required=True, parser_class=type(parser))
        for name, options in (
            ("ls", (REF,)),
            ("get", (REF, opt("name"), opt("-o", "--out", help='default: NAME; "-" is stdout'))),
            (
                "put",
                (
                    opt("path"),
                    opt("--move", action="store_true", help="take the file away"),
                    opt("--ref", help="whose outbox (inside an agent: its own)"),
                ),
            ),
        ):
            fields.Command(_outbox, *options).configure(actions.add_parser(name))


Put = fields.Command(
    _put,
    REF,
    opt("files", nargs="+", metavar="FILE"),
    opt("-m", "--message", default="", metavar="TEXT", help="say with them"),
)
Uploads = fields.Command(
    _uploads,
    REF,
    opt("--gc", action="store_true", help="remove old batches"),
    opt("--older-than", default="14d", metavar="AGE", help="e.g. 12h, 1d"),
)
Outbox = _Outbox()
