"""The program's own tmux server: every command names its socket with -S."""

from __future__ import annotations

import os
import re
import stat
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from agentctl_core.kernel.config import Config, load
from agentctl_core.kernel.errors import TmuxError
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Agent, PaneText
from agentctl_core.tmux import capture, keys, panes
from agentctl_core.tmux.panes import PaneInfo

MAX_SOCKET_PATH = 100  # bytes; a unix socket address holds little more
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Inherited by the server from whoever started it, and each would mislead: a tmux inside
# tmux, or a shell in a new window that believes it is the agent that started the server.
_DROPPED_ENV = ("TMUX", "TMUX_PANE", "ACTL_AGENT")
_NO_SERVER = (
    "no server running",
    "error connecting",
    "server exited unexpectedly",
    "lost server",
)
_DUPLICATE_OR_GONE = ("duplicate session", "can't find session", *_NO_SERVER)


class TmuxServer:
    def __init__(
        self,
        socket: Path,
        *,
        tmux_bin: str | None = None,
        timeout: float = 5.0,
        runner: Callable[..., subprocess.CompletedProcess] | None = None,
        server_pid: int | None = None,
    ) -> None:
        self.socket = Path(socket)
        self.tmux_bin = tmux_bin or os.environ.get("ACTL_TMUX_BIN") or "tmux"
        self.timeout = timeout
        self.runner = runner or subprocess.run
        # Pane ids start again at %0 when a server restarts. With the pid of the server a
        # pane belonged to, a pane of the same id on a later server is not taken for it.
        self.server_pid = server_pid

    def run(self, *args: str, input: bytes | None = None) -> str:
        # -u: without a UTF-8 locale tmux would replace non-ASCII characters with "_".
        argv = [self.tmux_bin, "-S", str(self.socket), "-u", *map(_literal, args)]
        env = {k: v for k, v in os.environ.items() if k not in _DROPPED_ENV}
        stdin = {"stdin": subprocess.DEVNULL} if input is None else {"input": input}
        try:
            done = self.runner(
                argv, capture_output=True, timeout=self.timeout, env=env, check=False, **stdin
            )
        except FileNotFoundError:
            raise TmuxError("tmux not found") from None
        except subprocess.TimeoutExpired:
            raise TmuxError(f"tmux {_describe(args)}: no answer in {self.timeout} s") from None
        except (OSError, ValueError) as error:  # ValueError: a NUL or a lone surrogate
            raise TmuxError(f"tmux {_describe(args)}: {error}") from None
        if done.returncode != 0:
            reason = _decode(done.stderr).strip() or f"exit status {done.returncode}"
            raise TmuxError(f"tmux {_describe(args)}: {reason}")
        return _decode(done.stdout)

    def alive(self) -> bool:
        try:
            self.run("list-sessions")
        except TmuxError:
            return False
        return True

    def new_window(
        self,
        session: str,
        cwd: str,
        argv: Sequence[str],
        *,
        env: Mapping[str, str],
        name: str,
    ) -> PaneInfo:
        session = session_name(session)
        if not argv:
            raise TmuxError("new window: no command")
        options = ["-c", _unexpanded(cwd), "-n", _unexpanded(name)]
        for key, value in env.items():
            if not _ENV_NAME.fullmatch(key):
                raise TmuxError(f"invalid environment variable name: {key!r}")
            if "\0" in value:
                raise TmuxError(f"environment variable {key} holds a NUL byte")
            options += ["-e", f"{key}={value}"]
        if self.socket.parent == socket_root():
            ensure_socket_dir(self.socket.parent)
        # tmux executes several arguments as they are, but gives a single one to the user's shell.
        command = argv if len(argv) > 1 else ("/bin/sh", "-c", 'exec "$0"', *argv)
        try:
            out = self._create(session, options, command)
        except TmuxError as error:
            # Another start created the session, or its last window closed, in between.
            if not any(text in str(error) for text in _DUPLICATE_OR_GONE):
                raise
            out = self._create(session, options, command)
        found = panes.parse(out)
        if not found:
            raise TmuxError("new window: tmux returned no pane")
        return found[0]

    def _create(self, session: str, options: list[str], command: Sequence[str]) -> str:
        try:
            existing = self.run("list-sessions", "-F", "#{session_name}").split("\n")
        except TmuxError as error:
            if not no_server(error):
                raise
            existing = []
        if session in existing:
            head = ["new-window", "-d", "-P", "-F", panes.FORMAT, "-t", f"={session}:"]
        else:
            head = ["new-session", "-d", "-P", "-F", panes.FORMAT, "-s", _unexpanded(session)]
        return self.run(*head, *options, *command)

    def panes(self) -> list[PaneInfo]:
        found = panes.listing(self)
        if self.server_pid is None:
            return found
        return [p for p in found if p.server_pid == self.server_pid]

    def pane(self, pane_id: str) -> PaneInfo | None:
        return next((p for p in self.panes() if p.pane_id == pane_id), None)

    def check_pane(self, pane_id: str) -> str:
        """`pane_id`, unless acting on it could reach a pane other than the one meant."""
        # An empty target would mean "the current pane", which is someone else's.
        if not panes.valid_id(pane_id):
            raise TmuxError(f"not a pane id: {pane_id!r}")
        if self.server_pid is not None:
            for p in panes.listing(self):
                if p.pane_id == pane_id and p.server_pid != self.server_pid:
                    raise TmuxError(f"pane {pane_id} is gone")
        return pane_id

    def capture(self, pane_id: str, *, lines: int = 200, ansi: bool = False) -> PaneText:
        return capture.capture(self, self.check_pane(pane_id), lines=lines, ansi=ansi)

    def resize(self, pane_id: str, cols: int, rows: int) -> bool | None:
        """Give the pane's window this size. None, and nothing done, while a terminal is
        attached to its session; else whether the size changed."""
        target = self.check_pane(pane_id)
        size = "#{session_attached} #{window_width} #{window_height}"
        attached, *old = self.run("display-message", "-p", "-t", target, size).split()
        if attached != "0":
            return None
        if old == [str(cols), str(rows)]:
            return False
        self.run("resize-window", "-t", target, "-x", str(cols), "-y", str(rows))
        # resize-window pins the size; a terminal attached later must get its own again
        self.run("set-option", "-w", "-u", "-t", target, "window-size")
        return True

    def send_text(self, pane_id: str, text: str) -> None:
        keys.send_text(self, self.check_pane(pane_id), text)

    def send_keys(self, pane_id: str, *names: str) -> None:
        keys.send_keys(self, self.check_pane(pane_id), *names)

    def kill_pane(self, pane_id: str) -> bool:
        if not panes.valid_id(pane_id) or self.pane(pane_id) is None:
            return False
        try:
            self.run("kill-pane", "-t", pane_id)
        except TmuxError:
            if self.pane(pane_id) is None:
                return False
            raise
        return True

    def kill_server(self) -> None:
        try:
            self.run("kill-server")
        except TmuxError as error:
            if not no_server(error):
                raise


def session_name(name: str) -> str:
    """A session name tmux keeps as it is: it rewrites or refuses some characters."""
    cleaned = "".join("_" if c in ".:\\" or not c.isprintable() else c for c in name)
    return cleaned or "actl"


def no_server(error: TmuxError) -> bool:
    return any(text in str(error) for text in _NO_SERVER)


def _literal(arg: str) -> str:
    # tmux reads an argument that ends in ";" as the end of a command.
    return arg[:-1] + "\\;" if arg.endswith(";") else arg


def _unexpanded(value: str) -> str:
    # Session names, window names and start directories are format-expanded by tmux.
    return value.replace("#", "##")


def _decode(data: bytes | str | None) -> str:
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data or ""


def _describe(args: Sequence[str]) -> str:
    """The command for an error message, without typed text, prompts or environment values."""
    if not args:
        return ""
    if args[0] in ("new-window", "new-session"):
        return args[0]
    if args[0] == "send-keys" and "-l" in args and "--" in args:
        args = args[: args.index("--")]
    return " ".join(args)


def socket_root() -> Path:
    return Path(f"/tmp/actl-{os.getuid()}")  # noqa: S108 - checked by ensure_socket_dir


def ensure_socket_dir(directory: Path) -> None:
    """Create the socket directory, or refuse one that another user could have prepared."""
    try:
        directory.mkdir(mode=0o700)
        directory.chmod(0o700)  # the umask may have removed owner bits
    except FileExistsError:
        pass
    except OSError as error:
        raise TmuxError(f"cannot create {directory}: {error}") from None
    info = os.lstat(directory)
    if not stat.S_ISDIR(info.st_mode):
        raise TmuxError(f"{directory} is not a directory; remove it and try again")
    if info.st_uid != os.getuid():
        raise TmuxError(f"{directory} belongs to another user; refusing to use it")
    if info.st_mode & 0o077:
        raise TmuxError(f"{directory} is open to other users; run: chmod 700 {directory}")


def default_server(paths: Paths, config: Config | None = None) -> TmuxServer:
    config = load(paths) if config is None else config
    configured = config.get("tmux.socket", "")
    socket = Path(configured) if configured else paths.tmux_socket()
    if not socket.is_absolute():
        raise TmuxError(f"the tmux socket path must be absolute: {socket}")
    if len(os.fsencode(socket)) > MAX_SOCKET_PATH:
        raise TmuxError(f"tmux socket path longer than {MAX_SOCKET_PATH} bytes: {socket}")
    if socket.parent == socket_root():
        ensure_socket_dir(socket.parent)
    return TmuxServer(socket)


def server_for(rec: Agent) -> TmuxServer:
    if rec.tmux is None or not rec.tmux.socket:
        raise TmuxError(f"agent {rec.key} has no tmux pane")
    socket = Path(rec.tmux.socket)
    # /tmp is emptied at boot: anyone may have made the directory and a server since.
    if socket.parent == socket_root():
        ensure_socket_dir(socket.parent)
    return TmuxServer(socket, server_pid=rec.tmux.server_pid)
