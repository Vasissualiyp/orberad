"""Where the program keeps its files, and the identity of this installation."""

from __future__ import annotations

import os
import re
import secrets
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from orberad.kernel.clock import iso
from orberad.kernel.errors import NoHome, StoreError
from orberad.kernel.store import JsonStore, ensure_dir

NAME = "orberad"
PROTOCOL = 1

# `<kind>-<id>`, never containing "..": a key becomes a file name.
KEY_RE = re.compile(r"^(?!.*\.\.)[a-z][a-z0-9_]{0,15}-[A-Za-z0-9_.-]{1,64}\Z")
_INSTANCE_ID = re.compile(r"[0-9a-f]{12}\Z")

_XDG = {
    "config": ("XDG_CONFIG_HOME", ".config"),
    "data": ("XDG_DATA_HOME", ".local/share"),
    "state": ("XDG_STATE_HOME", ".local/state"),
    "cache": ("XDG_CACHE_HOME", ".cache"),
}


@dataclass(frozen=True)
class Instance:
    id: str
    protocol: int


def account_home(env: Mapping[str, str] | None = None) -> Path | None:
    """HOME, else None. Never the password database: a process with a small environment would
    read and write the real files of whoever runs it."""
    env = os.environ if env is None else env
    return Path(env["HOME"]) if env.get("HOME") else None


def require_home(env: Mapping[str, str] | None = None) -> Path:
    found = account_home(env)
    if found is None:
        raise NoHome(
            "HOME is not set: set it, or ORBERAD_HOME (or all four XDG_*_HOME) for the program's "
            "files"
        )
    return found


def expand_user(path: str | os.PathLike[str], env: Mapping[str, str] | None = None) -> str:
    """os.path.expanduser, but "~" is HOME or nothing (NoHome). "~name" asks for that account."""
    text = os.fspath(path)
    if text == "~" or text.startswith("~/"):
        return str(require_home(env)).rstrip("/") + text[1:] or "/"
    return os.path.expanduser(text)


def tool_home(variable: str, default: str) -> Path | None:
    """Where a harness keeps its files: what `variable` names, else `default` under HOME; None
    when neither is set."""
    if given := os.environ.get(variable):
        return Path(given)
    home = account_home()
    return None if home is None else home / default


def _private(directory: Path) -> None:
    ensure_dir(directory)
    if stat.S_IMODE(directory.stat().st_mode) != 0o700:
        directory.chmod(0o700)


class Paths:
    home: Path | None  # ORBERAD_HOME when set
    config_dir: Path
    config_file: Path
    config_d: Path
    data_dir: Path
    plugins_dir: Path
    state_dir: Path
    records_dir: Path
    run_dir: Path
    journal_dir: Path
    auth_dir: Path
    plugin_state_dir: Path
    cache_dir: Path

    def __init__(self, roots: Mapping[str, Path], home: Path | None = None) -> None:
        """Use from_env; roots holds "config", "data", "state" and "cache"."""
        self.home = home
        self.config_dir = roots["config"]
        self.config_file = self.config_dir / "config.toml"
        self.config_d = self.config_dir / "config.d"
        self.data_dir = roots["data"]
        self.plugins_dir = self.data_dir / "plugins"
        self.state_dir = roots["state"]
        self.records_dir = self.state_dir / "records"
        self.run_dir = self.state_dir / "run"
        self.journal_dir = self.state_dir / "journal"
        self.auth_dir = self.state_dir / "auth"
        self.plugin_state_dir = self.state_dir / "plugins"
        self.cache_dir = roots["cache"]

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Paths:
        env = os.environ if env is None else env
        if env.get("ORBERAD_HOME"):
            # Absolute: started agents inherit it and run elsewhere.
            home = Path(env["ORBERAD_HOME"]).absolute()
            return cls({name: home / name for name in _XDG}, home)
        roots = {}
        for name, (variable, fallback) in _XDG.items():
            given = env.get(variable, "")
            # The XDG rules say to ignore a relative value.
            base = Path(given) if os.path.isabs(given) else require_home(env) / fallback
            roots[name] = base / NAME
        return cls(roots)

    def ensure(self) -> None:
        """Create the state directories, and make any looser mode 0700 again."""
        for directory in (
            self.state_dir,
            self.records_dir,
            self.run_dir,
            self.journal_dir,
            self.auth_dir,
            self.plugin_state_dir,
        ):
            _private(directory)

    def instance(self) -> Instance:
        """Read instance.json, creating it once; racing processes end with the same id."""
        store = JsonStore(self.state_dir / "instance.json")
        data = store.read()
        if "id" not in data:
            data = store.update(_new_instance)
        ident, protocol = data.get("id"), data.get("protocol", PROTOCOL)
        # The id becomes part of a socket path.
        if not isinstance(ident, str) or not _INSTANCE_ID.match(ident):
            raise StoreError(f"{store.path}: id is not 12 hex digits")
        return Instance(ident, protocol)

    def tmux_socket(self) -> Path:
        # A fixed short place: socket paths are limited and homes may be network mounts. The
        # directory is created, and its owner and mode checked, by the tmux layer.
        directory = Path(f"/tmp/orberad-{os.getuid()}")  # noqa: S108
        return directory / f"{self.instance().id}.sock"

    def agent_run_dir(self, key: str) -> Path:
        if not KEY_RE.match(key):
            raise ValueError(f"not an agent key: {key!r}")
        return self.run_dir / key


def _new_instance(data: dict) -> dict | None:
    if "id" in data:
        return None
    return {**data, "id": secrets.token_hex(6), "protocol": PROTOCOL, "created": iso()}
