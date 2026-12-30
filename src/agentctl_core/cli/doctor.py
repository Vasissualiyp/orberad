"""`actl doctor`: checks of this installation, each with a status and, when bad, one fix.

It only looks: nothing is created or repaired, and the only request it makes is to a server
of this program on a loopback address.
"""

from __future__ import annotations

import argparse
import http.client
import ipaddress
import os
import platform
import re
import shutil
import ssl
import stat
import subprocess
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO
from urllib.parse import urlsplit

from agentctl_core import agents
from agentctl_core.agents import names
from agentctl_core.cli import doctorplugins, exposure, hookinstall, output
from agentctl_core.harness.opencode import launch as opencode_launch
from agentctl_core.harness.opencode import store as opencode_store
from agentctl_core.kernel import config as configuration
from agentctl_core.kernel.boot import Booted
from agentctl_core.kernel.contrib import BootEntry
from agentctl_core.kernel.errors import ActlError, HarnessError
from agentctl_core.kernel.store import JsonStore
from agentctl_core.tmux import server as tmux

PYTHON_MIN = (3, 11)
TMUX_MIN = (3, 2)
PROBE_TIMEOUT_S = 3.0
LISTED = 5  # offending files named in one line
HARNESS_KINDS = ("claude", "codex", "opencode")


@dataclass(frozen=True)
class Check:
    id: str
    status: str  # "ok" | "warn" | "fail"
    detail: str
    fix: str = ""


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--exposure", action="store_true", help="only how far the web server is reachable"
        )

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        booted = args.booted
        checks = exposure.checks(booted) if args.exposure else list(run_checks(booted))
        failed = any(check.status == "fail" for check in checks)
        if args.json:
            data = {"ok": not failed, "checks": checks}
            if not args.exposure:
                data["boot"] = args.booted.report
            output.emit_json(out, data)
        else:
            for line in lines(checks):
                print(line, file=out)
        return output.EXIT_ERROR if failed else output.EXIT_OK


def lines(checks: Iterable[Check]) -> Iterator[str]:
    for check in checks:
        yield f"{check.status:<4}  {check.id:<8}  {output.clean(check.detail)}"
        if check.status != "ok" and check.fix:
            first, *more = check.fix.split("\n")
            yield f"{'':16}fix: {first}"
            yield from (f"{'':21}{line}" for line in more)  # under the first, as a start prints it


def run_checks(booted: Booted) -> Iterator[Check]:
    yield python_check()
    yield tmux_check()
    yield socket_check(booted)
    yield claude_check(booted)
    for kind in HARNESS_KINDS:
        yield harness_check(booted, kind, f"harness.{kind}")
    yield state_check(booted.paths.state_dir)
    yield config_check(booted)
    yield from boot_checks("boot", booted.report)
    yield from plugin_checks(booted)
    yield exposure.summary(booted)
    yield exposure.people(booted)
    yield from agent_checks(booted)
    yield from server_checks(booted.paths.state_dir / "web.json")
    yield from doctorplugins.plugin_checks(booted, Check)


def python_check() -> Check:
    version = platform.python_version()
    if sys.version_info >= PYTHON_MIN:
        return Check("python", "ok", version)
    return Check("python", "fail", version, "run the program with Python 3.11 or newer")


def tmux_check() -> Check:
    name = os.environ.get("ACTL_TMUX_BIN") or "tmux"
    install = "install tmux 3.2 or newer, or set ACTL_TMUX_BIN"
    path = shutil.which(name)
    if path is None:
        return Check("tmux", "fail", f"{name} not found", install)
    try:
        done = subprocess.run(
            [path, "-V"], capture_output=True, text=True, timeout=5, check=False, errors="replace"
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return Check("tmux", "fail", f"{path} does not run: {error}", install)
    if done.returncode != 0:
        return Check("tmux", "fail", f"{path} -V failed", install)
    said = done.stdout.strip()
    found = re.search(r"(\d+)\.(\d+)", said)
    if not found:  # a build from the development branch names no number
        return Check("tmux", "warn", f"unknown version: {said}", install)
    if (int(found[1]), int(found[2])) < TMUX_MIN:
        return Check("tmux", "fail", f"{said} is too old", install)
    return Check("tmux", "ok", f"{said} ({path})")


def socket_check(booted: Booted) -> Check:
    configured = booted.config.get("tmux.socket", "")
    if configured:
        socket = Path(configured)
        fix = "set [tmux] socket to an absolute path in an existing directory, or remove it"
        too_long = len(os.fsencode(socket)) > tmux.MAX_SOCKET_PATH
        if not socket.is_absolute() or too_long or not socket.parent.is_dir():
            return Check("socket", "fail", f"unusable tmux socket path: {socket}", fix)
        if socket.parent != tmux.socket_root():
            return Check("socket", "ok", str(socket))
    directory = tmux.socket_root()
    try:
        info = os.lstat(directory)
    except FileNotFoundError:
        return Check("socket", "ok", f"{directory} is made at the first start")
    except OSError as error:
        return Check("socket", "fail", f"{directory}: {error}", f"remove {directory}")
    if not stat.S_ISDIR(info.st_mode):
        return Check("socket", "fail", f"{directory} is not a directory", f"remove {directory}")
    if info.st_uid != os.getuid():
        fix = f"have its owner remove {directory}"
        return Check("socket", "fail", f"{directory} belongs to another user", fix)
    if info.st_mode & 0o077:
        fix = f"chmod 700 {directory}"
        return Check("socket", "fail", f"{directory} is open to other users", fix)
    return Check("socket", "ok", f"{directory} is private")


def claude_check(booted: Booted) -> Check:
    return harness_check(booted, "claude", "claude")


def harness_check(booted: Booted, kind: str, ident: str) -> Check:
    """The harness's program is looked up, never run."""
    command = booted.config.get(f"harness.{kind}.command", [kind])
    name = "Claude Code" if kind == "claude" else kind
    fix = f"install {name}, or set [harness.{kind}] command"
    if not command:
        return Check(ident, "warn", f"[harness.{kind}] command is empty", fix)
    path = shutil.which(command[0])
    if path is None:
        return Check(ident, "warn", f"{command[0]} not found on PATH", fix)
    return Check(ident, "ok", path)


def agent_checks(booted: Booted) -> Iterator[Check]:
    checks = (plugin_check, database_check, words_check, deny_check, worktree_check)
    for check in (*checks, revive_check, sockets_check, hooks_check):
        yield check(booted)


def plugin_check(booted: Booted) -> Check:
    path = opencode_launch.PLUGIN_DIR / "index.js"
    status = "ok" if path.is_file() else "fail"
    return Check("opencode.plugin", status, str(path), "install the program again")


def database_check(booted: Booted) -> Check:
    try:
        path = opencode_store.db_path(booted.config.section("harness.opencode"))
    except HarnessError as error:
        return Check("opencode.db", "warn", str(error), "set HOME")
    if not path.exists():
        return Check("opencode.db", "ok", "no database yet")
    try:
        opencode_store.connect(path).close()
    except HarnessError as error:
        return Check("opencode.db", "warn", str(error), "transcripts fall back to the screen")
    return Check("opencode.db", "ok", str(path))


def words_check(booted: Booted) -> Check:
    hosts = booted.config.get("names.hosts", {})
    used = {booted.config.get("names.category", "animals"), *hosts.values()}
    bad = sorted(c for c in used if names.words(c) == ("agent",))
    detail = f"cannot load: {', '.join(bad)}" if bad else ", ".join(sorted(used))
    fix = "set [names] category to a word list, one word per line"
    return Check("names.words", "warn" if bad else "ok", detail, fix)


def deny_check(booted: Booted) -> Check:
    deny = booted.config.get("models.deny", [])
    status = "ok" if all(glob.strip() for glob in deny) else "warn"
    return Check("models.deny", status, f"{len(deny)} pattern(s)", "remove empty patterns")


def worktree_check(booted: Booted) -> Check:
    root = booted.config.get("agents.worktree_root", "")
    usable = os.path.isabs(root) and os.path.isdir(root) and os.access(root, os.W_OK | os.X_OK)
    status = "ok" if usable or not root else "fail"
    fix = "set [agents] worktree_root to a writable directory, as an absolute path"
    return Check("worktree.root", status, root or "beside each repository (<repo>-wt-<name>)", fix)


def revive_check(booted: Booted) -> Check:
    # without a state directory nothing can be pending, and asking would make one
    pending = agents.revive_pending() if booted.paths.state_dir.exists() else ()
    status = "warn" if pending else "ok"
    return Check("revive.pending", status, f"{len(pending)} agent(s)", "run actl revive")


def sockets_check(booted: Booted) -> Check:
    extra = booted.config.get("discover.extra_sockets", [])
    bad = [path for path in extra if not _own_socket(path)]
    detail = f"not a socket of yours: {', '.join(bad)}" if bad else f"{len(extra)} extra"
    fix = "correct [discover] extra_sockets"
    return Check("discover.sockets", "warn" if bad else "ok", detail, fix)


def _own_socket(path: str) -> bool:
    try:
        info = os.stat(path)
    except OSError:
        return False
    return stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid()


def hooks_check(booted: Booted) -> Check:
    try:
        path = hookinstall.settings_file()
        found = hookinstall.tagged(hookinstall.load(path)[1])
    except ActlError as error:
        return Check("hooks.global", "warn", str(error), "correct the file it names")
    said = f"installed in {path}" if found else "not installed"
    return Check("hooks.global", "ok", said)


def state_check(state_dir: Path) -> Check:
    """Nothing under the state directory is open to other users."""
    if not state_dir.exists():
        return Check("state", "ok", f"{state_dir} is not made yet")
    wrong = []
    for path, info in _walk(state_dir):
        if stat.S_ISLNK(info.st_mode):
            continue
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            wrong.append(str(path))
    if not wrong:
        return Check("state", "ok", f"{state_dir} is private")
    named = ", ".join(sorted(wrong)[:LISTED])
    if len(wrong) > LISTED:
        named += f" and {len(wrong) - LISTED} more"
    return Check("state", "fail", f"open to other users: {named}", f"chmod -R go= {state_dir}")


def _walk(top: Path) -> Iterator[tuple[Path, os.stat_result]]:
    """`top` and everything in it; what vanishes meanwhile is skipped."""
    paths = [top]
    for directory, folders, files in os.walk(top):
        paths += [Path(directory, name) for name in (*folders, *files)]
    for path in paths:
        try:
            yield path, os.lstat(path)
        except OSError:
            continue


def config_check(booted: Booted) -> Check:
    try:
        read = configuration.load(booted.paths).files
    except ActlError as error:
        return Check("config", "fail", str(error), "correct the file it names")
    return Check("config", "ok", ", ".join(map(str, read)) or "no file, the defaults apply")


def boot_checks(name: str, report: Iterable[BootEntry]) -> Iterator[Check]:
    for entry in report:
        detail = f"{entry.id}: {entry.status}" + (f", {entry.reason}" if entry.reason else "")
        if entry.status == "failed":
            fix = f"correct or remove it, or add {entry.owner!r} to [plugins] disabled"
            yield Check(name, "fail", detail, fix)
        elif entry.status == "skipped" and entry.reason != "disabled in config":
            yield Check(name, "warn", detail, "install or enable what it requires")
        else:
            yield Check(name, "ok", detail)


def plugin_checks(booted: Booted) -> Iterator[Check]:
    """One check for each thing wrong with an installed plugin."""
    from agentctl_core.plugins import status

    for row in status.doctor_rows(booted.paths, booted.config, report=booted.report):
        yield Check(row["id"], row["status"], row["detail"], row["fix"])


def loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def server_checks(path: Path) -> Iterator[Check]:
    """The running server as web.json describes it, with its boot report and workers."""
    restart = "stop it, then start `actl web serve` again"
    try:
        data = JsonStore(path).read() if path.exists() else {}
    except (ActlError, OSError) as error:
        yield Check("server", "warn", f"cannot read {path}: {error}", restart)
        return
    pid = data.get("pid")
    if not isinstance(pid, int) or pid <= 0:
        yield Check("server", "ok", "not running")
        return
    if not _alive(pid):
        detail = f"not running, but {path.name} is left from pid {pid}"
        yield Check("server", "warn", detail, "the next `actl web serve` replaces it")
        return
    yield _probe(data.get("urls"), pid)
    report = data.get("boot")
    if isinstance(report, list):
        yield from boot_checks("server", _entries(report))
    yield from _worker_checks(data.get("workers"))


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False
    return True


def _probe(urls: object, pid: int) -> Check:
    """A server of ours answers a request without a session with 401."""
    fix = "stop it, then start `actl web serve` again"
    url = urls[0] if isinstance(urls, list) and urls else None
    try:
        parts = urlsplit(url) if isinstance(url, str) else None
        host, port = (parts.hostname, parts.port) if parts else (None, None)
    except ValueError:
        host, port = None, None
    if not host or not port or not loopback(host):
        return Check("server", "warn", f"pid {pid} runs, but names no loopback URL", fix)
    # http.client ignores proxy settings: the request stays on this machine.
    if parts.scheme == "https":
        # Nothing is sent but the request line, and the certificate is for another name.
        unchecked = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        unchecked.check_hostname, unchecked.verify_mode = False, ssl.CERT_NONE
        connection = http.client.HTTPSConnection(
            host, port, timeout=PROBE_TIMEOUT_S, context=unchecked
        )
    else:
        connection = http.client.HTTPConnection(host, port, timeout=PROBE_TIMEOUT_S)
    try:
        connection.request("GET", "/api/session")
        status = connection.getresponse().status
    except (OSError, http.client.HTTPException) as error:
        return Check("server", "fail", f"pid {pid} at {url} does not answer: {error}", fix)
    finally:
        connection.close()
    if status != 401:
        return Check("server", "fail", f"{url} answers {status}, not 401", fix)
    return Check("server", "ok", f"running at {url} (pid {pid})")


def _entries(report: list) -> Iterator[BootEntry]:
    for row in report:
        if isinstance(row, dict):
            values = (str(row.get(k) or "") for k in ("id", "owner", "status", "reason"))
            yield BootEntry(*values)


def _worker_checks(workers: object) -> Iterator[Check]:
    if not isinstance(workers, list):
        return
    for row in workers:
        if not isinstance(row, dict):
            continue
        error = row.get("last_error")
        detail = f"worker {row.get('id')}: {row.get('state')}"
        if error:
            yield Check("worker", "warn", f"{detail}, last error: {error}", "see the server's log")
        else:
            yield Check("worker", "ok", detail)
