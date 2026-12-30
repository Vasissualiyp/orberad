import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from agentctl_core.agents import records
from agentctl_core.hosts import node, protocol, setup
from agentctl_core.kernel.errors import Refused
from agentctl_core.testing import fakessh
from agentctl_core.testing.agents import make_context

CONFIG = """\
[[hosts]]
name = "box2"
[[hosts]]
name = "box3"
mode = "agentless"
[[hosts]]
name = "box4"
node = ["actl"]
"""


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    config = tmp_path / "actl" / "config"
    config.mkdir(parents=True)
    (config / "config.toml").write_text(CONFIG)
    restore = records.use(make_context(tmp_path))
    home = tmp_path / "box2"
    home.mkdir()
    fakessh.install(tmp_path, monkeypatch, {"box2": home})
    yield home
    restore()


def built(tmp_path: Path, name: str = "work") -> Path:
    (tmp_path / name).mkdir()
    return setup.build(tmp_path / name)


def test_archive_is_deterministic_and_leaves_out_web_auth_tui_cli_testing(tmp_path: Path) -> None:
    first = built(tmp_path, "a")
    assert first.read_bytes() == built(tmp_path, "b").read_bytes()
    with zipfile.ZipFile(first) as archive:
        names = archive.namelist()
    assert names == sorted(names) and "__main__.py" in names
    assert "agentctl_core/hosts/node.py" in names and "agentctl_core/hook.py" in names
    parts = {name.split("/")[1] for name in names if "/" in name}
    assert not parts & set(setup.EXCLUDE)
    lists = {name for name in names if name.startswith("agentctl_core/agents/wordlists/")}
    assert "agentctl_core/agents/wordlists/animals.txt" in lists
    assert all(name.endswith(".py") and "__pycache__" not in name for name in set(names) - lists)


def old_python(main: str, *args: str) -> subprocess.CompletedProcess:
    code = f"import sys; sys.version_info = (3, 8, 0); sys.argv = ['x', *sys.argv[1:]]\n{main}"
    return subprocess.run(
        [sys.executable, "-I", "-c", code, *args], capture_output=True, check=False
    )


def test_an_old_python_is_told_what_it_lacks() -> None:
    done = old_python(setup.MAIN, "node", "call", "info")
    assert done.returncode == 0
    with pytest.raises(protocol.WrongVersion, match=r"Python 3\.11 or newer is needed"):
        protocol.parse_answer(done.stdout, host="box2")
    assert old_python(setup.MAIN, "mcp").returncode == 1


def test_archive_runs_node_info_without_third_party_modules(tmp_path: Path) -> None:
    done = subprocess.run(
        [sys.executable, "-I", "-S", str(built(tmp_path)), "node", "call", "info"],
        input=protocol.request("info", {}, sender="box1"),
        capture_output=True,
        check=True,
        cwd=tmp_path,
    )
    assert protocol.parse_answer(done.stdout, host="box1")["protocol"] == 1


def test_plan_shows_commands_and_needs_yes(remote: Path, tmp_path: Path) -> None:
    plan = setup.plan("box2", work=tmp_path)
    assert Path(plan.archive).is_file()
    install, check = plan.commands
    assert install.startswith("ssh box2 -- sh -c 'umask 077 && ")
    assert check == "ssh box2 -- python3 .local/share/actl/node.pyz node call info"
    with pytest.raises(Refused) as refused:
        setup.run(plan, yes=False)
    assert refused.value.code == "confirm_required" and install in str(refused.value)
    assert not (remote / ".local").exists()


@pytest.mark.parametrize("host", ["box1", "box3", "box4"])
def test_plan_refuses_custom_node_or_agentless(remote: Path, tmp_path: Path, host: str) -> None:
    with pytest.raises(Refused) as refused:
        setup.plan(host, work=tmp_path)
    assert refused.value.code == "unsupported"


def test_run_puts_the_archive_in_place(remote: Path, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(node, "call", lambda *a, **k: {"version": "1", "python": "3"})
    plan = setup.plan("box2", work=tmp_path)
    answer = setup.run(plan, yes=True)
    assert answer == {"host": "box2", "path": setup.NODE_PATH, "version": "1", "python": "3"}
    installed = remote / setup.NODE_PATH
    assert installed.read_bytes() == Path(plan.archive).read_bytes()
    assert installed.stat().st_mode & 0o777 == 0o600
    assert [p.name for p in installed.parent.iterdir()] == ["node.pyz"]


def test_run_that_cannot_reach_the_host(remote: Path, tmp_path: Path, monkeypatch) -> None:
    plan = setup.plan("box2", work=tmp_path)
    monkeypatch.setenv(fakessh.MAP_ENV, json.dumps({}))
    with pytest.raises(Refused) as refused:
        setup.run(plan, yes=True)
    assert refused.value.extra == {"host": "box2", "status": "unreachable"}


def test_run_installs_through_fake_ssh_atomically_and_reports_info(
    remote: Path, tmp_path: Path
) -> None:
    answer = setup.run(setup.plan("box2", work=tmp_path), yes=True)
    assert (answer["host"], answer["path"]) == ("box2", setup.NODE_PATH)
    assert answer["version"] and answer["python"]


def test_archive_carries_the_word_lists(tmp_path: Path) -> None:
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]);"
        "from agentctl_core.agents import names; print(len(names.words('animals')))"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-S", "-c", code, str(built(tmp_path))],
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
    )
    assert int(done.stdout) > 10 and "no usable word list" not in done.stderr
