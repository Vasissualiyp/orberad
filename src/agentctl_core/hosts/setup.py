"""Install the node archive, a zip of the standard-library part of actl, on another machine."""

from __future__ import annotations

import io
import shlex
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import agentctl_core
from agentctl_core.hosts import inventory, node, transport
from agentctl_core.hosts.inventory import DEFAULT_NODE, NODE_PATH
from agentctl_core.kernel.errors import Refused

EXCLUDE = ("web", "auth", "tui", "testing", "cli")  # subpackages left out of the archive
ARCHIVE_MAX = 4 * 1024 * 1024
INSTALL = (
    "umask 077 && mkdir -p .local/share/actl && cat > .local/share/actl/node.pyz.tmp"
    f" && mv -f .local/share/actl/node.pyz.tmp {NODE_PATH}"
)
# Also read by an old Python, which is told what is missing instead of failing on syntax.
MAIN = """\
import sys

if sys.version_info < (3, 11):
    if sys.argv[1:3] == ["node", "call"]:
        sys.stdout.write(
            'ACTL-NODE 1 {"ok": false, "host": "", "version": "", "error": {"code": "version", '
            '"text": "Python 3.11 or newer is needed", "extra": {}}}\\n'
        )
        sys.exit(0)
    sys.stderr.write("actl: Python 3.11 or newer is needed\\n")
    sys.exit(1)

from agentctl_core.entry import main

sys.exit(main(sys.argv[1:]))
"""


@dataclass(frozen=True)
class SetupPlan:
    host: str
    archive: str  # local path of the built archive
    commands: tuple[str, ...]  # shown to the person before anything runs


def build(dest_dir: Path) -> Path:
    """Write `dest_dir`/node.pyz; the same source gives the same bytes."""
    root = Path(agentctl_core.__file__).parent
    sources = {"__main__.py": MAIN.encode()}
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        wanted = path.suffix == ".py" or relative.parent.parts == ("agents", "wordlists")
        if wanted and relative.parts[0] not in EXCLUDE and "__pycache__" not in relative.parts:
            sources[f"agentctl_core/{relative.as_posix()}"] = path.read_bytes()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in sorted(sources):
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(entry, sources[name])
    data = buffer.getvalue()
    if len(data) > ARCHIVE_MAX:
        raise Refused("bad_request", "the node archive is too big")
    target = Path(dest_dir) / "node.pyz"
    target.write_bytes(data)
    return target


def _conf(host: str) -> inventory.HostConf:
    conf = inventory.get(host)
    usable = not conf.local and not conf.error and conf.mode == "node"
    if not usable or conf.transport != "ssh" or conf.node != DEFAULT_NODE:
        raise Refused("unsupported", "setup installs only the default node over ssh; " + host)
    return conf


def plan(host: str, *, work: Path) -> SetupPlan:
    conf = _conf(host)
    ssh = f"ssh {shlex.quote(conf.ssh)} --"
    commands = (
        f"{ssh} sh -c {shlex.quote(INSTALL)} < node.pyz",
        f"{ssh} python3 {NODE_PATH} node call info",
    )
    return SetupPlan(host, str(build(work)), commands)


def run(plan: SetupPlan, *, yes: bool) -> dict[str, Any]:
    """Copy the archive over, put it in place at once, and ask the node what it is."""
    if not yes:
        raise Refused("confirm_required", "this will run:\n" + "\n".join(plan.commands))
    conf = _conf(plan.host)
    archive = Path(plan.archive).read_bytes()
    argv = ["sh", "-c", INSTALL]
    code, _, err = transport.get(conf).run(conf, argv, input=archive, timeout=60)
    if code != 0:
        reason = err.decode(errors="replace").strip().split("\n")[0][:200]
        status = "unreachable" if code == 255 else "missing"
        message = f"installing on {plan.host} failed: {reason}"
        raise Refused("host_down", message, host=plan.host, status=status)
    info = node.call(plan.host, "info", {}, timeout=20)
    return {
        "host": plan.host,
        "path": NODE_PATH,
        "version": info.get("version"),
        "python": info.get("python"),
    }
