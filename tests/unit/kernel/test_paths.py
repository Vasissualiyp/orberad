import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from agentctl_core.kernel.errors import StoreError
from agentctl_core.kernel.paths import KEY_RE, Paths


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_actl_home_layout(tmp_path):
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path)})
    assert paths.home == tmp_path
    assert paths.config_file == tmp_path / "config" / "config.toml"
    assert paths.config_d == tmp_path / "config" / "config.d"
    assert paths.plugins_dir == tmp_path / "data" / "plugins"
    assert paths.records_dir == tmp_path / "state" / "records"
    assert paths.run_dir == tmp_path / "state" / "run"
    assert paths.journal_dir == tmp_path / "state" / "journal"
    assert paths.auth_dir == tmp_path / "state" / "auth"
    assert paths.plugin_state_dir == tmp_path / "state" / "plugins"
    assert paths.cache_dir == tmp_path / "cache"


def test_a_relative_actl_home_becomes_absolute():
    assert Paths.from_env({"ACTL_HOME": "rel"}).home == Path.cwd() / "rel"


def test_xdg_layout():
    env = {"HOME": "/home/alice", "XDG_DATA_HOME": "/data", "XDG_CACHE_HOME": "relative"}
    paths = Paths.from_env(env)
    assert paths.home is None
    assert paths.config_dir == Path("/home/alice/.config/agentctl-core")
    assert paths.data_dir == Path("/data/agentctl-core")
    assert paths.state_dir == Path("/home/alice/.local/state/agentctl-core")
    assert paths.cache_dir == Path("/home/alice/.cache/agentctl-core")


def test_from_env_defaults_to_the_process_environment(isolated):
    assert Paths.from_env().home == isolated


def test_ensure_creates_private_directories_and_fixes_loose_ones(tmp_path):
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path / "a")})
    paths.records_dir.mkdir(parents=True)
    paths.records_dir.chmod(0o755)
    paths.ensure()
    paths.ensure()
    for directory in (paths.state_dir, paths.records_dir, paths.run_dir, paths.journal_dir):
        assert mode(directory) == 0o700
    assert mode(paths.auth_dir) == mode(paths.plugin_state_dir) == 0o700


def test_instance_is_stable(tmp_path):
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path)})
    first = paths.instance()
    assert len(first.id) == 12 and first.protocol == 1
    assert Paths.from_env({"ACTL_HOME": str(tmp_path)}).instance() == first
    stored = json.loads((paths.state_dir / "instance.json").read_text())
    assert stored["rev"] == 1 and stored["created"]


def test_racing_processes_get_one_instance_id(tmp_path):
    code = (
        "import sys; from agentctl_core.kernel.paths import Paths; "
        "sys.stdin.read(); print(Paths.from_env().instance().id)"
    )
    env = {**os.environ, "ACTL_HOME": str(tmp_path)}
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", code],
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        for _ in range(4)
    ]
    for proc in procs:
        proc.stdin.close()  # released together
    ids = {proc.stdout.read().strip() for proc in procs}
    assert [proc.wait(timeout=30) for proc in procs] == [0] * 4
    assert len(ids) == 1 and len(ids.pop()) == 12


def test_a_bad_instance_id_is_refused(tmp_path):
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path)})
    paths.instance()
    (paths.state_dir / "instance.json").write_text('{"v":1,"rev":1,"id":"../../x"}')
    with pytest.raises(StoreError):
        paths.tmux_socket()


def test_tmux_socket(tmp_path):
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path)})
    socket = paths.tmux_socket()
    assert socket.parent == Path(f"/tmp/actl-{os.getuid()}")
    assert socket.name == f"{paths.instance().id}.sock"


def test_agent_run_dir(tmp_path):
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path)})
    key = "claude-0a1b2c3d4e5f"
    assert paths.agent_run_dir(key) == paths.run_dir / key
    for bad in ["../x", "a/b", "claude-x..y", "claude-", "-x", "Claude-1", "claude-1\n"]:
        with pytest.raises(ValueError):
            paths.agent_run_dir(bad)
        assert not KEY_RE.fullmatch(bad)


def test_importing_the_kernel_reads_no_environment(tmp_path):
    code = (
        "import importlib, logging, pkgutil, agentctl_core.kernel as k\n"
        "for m in pkgutil.iter_modules(k.__path__):\n"
        "    importlib.import_module('agentctl_core.kernel.' + m.name)\n"
        "assert logging.getLogger('actl').level == logging.NOTSET\n"
        "import sys; assert 'agentctl_core.model' not in sys.modules\n"
    )
    env = {**os.environ, "ACTL_LOG": "debug", "ACTL_HOME": str(tmp_path / "h")}
    subprocess.run([sys.executable, "-c", code], env=env, timeout=30, check=True)
    assert not (tmp_path / "h").exists()
