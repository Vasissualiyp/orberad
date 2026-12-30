"""plugins.push: a plugin copied to another machine, which believes nothing about the archive."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tracemalloc
import zipfile
from pathlib import Path

import pytest

from orberad.kernel import config as configs
from orberad.kernel.errors import OrberadError, Refused
from orberad.kernel.paths import Paths
from orberad.plugins import gitsafe, install, loader, lock, push
from orberad.testing import fakessh
from orberad.testing import plugins as helpers
from orberad.testing.web import PERSON

ALICE = {"surface": "cli", "human": True, "agent": None, "role": "owner"}
# The other machine of these tests: its own `orberad`.
NODE = """\
import sys
from orberad.entry import main
sys.exit(main(sys.argv[1:]))
"""


def config(paths: Paths, text: str = "") -> configs.Config:
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    paths.config_file.write_text(text)
    return configs.load(paths)


def make(root: Path, **how) -> Path:
    tree = helpers.make_tree(root / "demo", "demo", **how)
    (tree / "tests").mkdir(exist_ok=True)
    (tree / "tests" / "test_it.py").write_text("")
    (tree / "static").mkdir(exist_ok=True)
    (tree / "static" / "page.js").write_text("")
    (tree / "src" / "orberad_demo" / "data.json").write_text("{}")
    return tree


def linked(tmp_path: Path, **how) -> tuple[Paths, configs.Config, Path]:
    """A sending machine with `demo` linked, and ORBERAD_HOME then the receiving one."""
    tree = make(tmp_path, **how)
    home = helpers.home_with(tree, tmp_path / "sender", linked=True)
    paths = Paths.from_env({"ORBERAD_HOME": str(home)})
    return paths, config(paths), tree


def payload_of(tmp_path: Path, **how) -> dict:
    paths, settings, _ = linked(tmp_path, **how)
    return {**push.build(paths, settings, "demo"), "actor": ALICE, "from": "box1"}


def members(payload: dict) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(payload["zip_b64"]))) as archive:
        return archive.namelist()


def test_the_archive_holds_only_code_and_licence(tmp_path) -> None:
    payload = payload_of(tmp_path)
    assert members(payload) == [
        "LICENSE",
        "plugin.toml",
        "src/orberad_demo/__init__.py",
        "src/orberad_demo/plugin.py",
    ]


def test_the_archive_is_the_same_whenever_it_is_made(tmp_path) -> None:
    paths, settings, tree = linked(tmp_path)
    first = push.build(paths, settings, "demo")
    for path in tree.rglob("*"):
        os.utime(path, (1, 1))
    assert push.build(paths, settings, "demo") == first


def test_a_plugin_that_is_too_large_is_refused(tmp_path) -> None:
    paths, settings, tree = linked(tmp_path)
    blob = base64.b64encode(os.urandom(3 * 1024 * 1024)).decode()
    (tree / "src" / "orberad_demo" / "big.py").write_text(f"X = '{blob}'\n")
    with pytest.raises(Refused, match=r"larger than 2\.5 MB"):
        push.build(paths, settings, "demo")


@pytest.mark.parametrize("where", ["src/orberad_demo/extra.py", "LICENSE.more"])
def test_a_link_is_not_followed(tmp_path, where) -> None:
    paths, settings, tree = linked(tmp_path)
    (tmp_path / "secret").write_text("x")
    (tree / where).symlink_to(tmp_path / "secret")
    with pytest.raises(Refused, match="symbolic link"):
        push.build(paths, settings, "demo")


def test_only_git_and_linked_plugins_are_pushed(tmp_path) -> None:
    paths = Paths.from_env()
    settings = config(paths, f"[plugins]\npaths = [{json.dumps(str(make(tmp_path)))}]\n")
    with pytest.raises(Refused, match="not config"):
        push.build(paths, settings, "demo")


def test_receive_installs_a_read_only_tree_that_loads(tmp_path) -> None:
    marker = tmp_path / "ran"
    body = f"open({str(marker)!r}, 'w').close()\nclass Plugin:\n    pass\n"
    payload = payload_of(tmp_path, body=body)
    assert push.receive(payload) == {"id": "demo", "commit": payload["commit"], "version": "0.1.0"}
    assert not marker.exists()  # nothing of it ran
    paths = Paths.from_env()
    entry = lock.entry(paths, "demo")
    assert entry["source"] == {"kind": "pushed", "from": "box1"}
    assert entry["enabled"] is True and entry["tree"] == payload["tree_py"]
    tree = lock.tree_dir(paths, "demo", payload["commit"])
    assert lock.tree_digest(tree) == payload["tree_py"]
    assert not (tree / "plugin.toml").stat().st_mode & stat.S_IWUSR
    (found,) = loader.discover(paths, config(paths))
    assert (found.state, found.reason) == ("load", "")
    assert push.receive(payload)["commit"] == payload["commit"]  # again is fine


def test_a_second_push_keeps_the_version_before(tmp_path) -> None:
    push.receive(payload_of(tmp_path / "a"))
    second = payload_of(tmp_path / "b", version="0.2.0")
    push.receive(second)
    entry = lock.entry(Paths.from_env(), "demo")
    assert entry["version"] == "0.2.0"
    assert [p["version"] for p in entry["previous"]] == ["0.1.0"]


def nothing_installed() -> bool:
    paths = Paths.from_env()
    return not lock.read(paths)["plugins"] and not list(paths.plugins_dir.glob("demo/*"))


@pytest.mark.parametrize(
    "actor",
    [
        None,
        {**ALICE, "human": False},
        {**ALICE, "agent": "box1:fake-000000000001"},
        {**ALICE, "human": "yes"},
        {**ALICE, "role": "viewer"},
        {**ALICE, "surface": "plugin:demo"},
    ],
)
def test_receive_refuses_whoever_is_not_a_person(tmp_path, actor) -> None:
    payload = {**payload_of(tmp_path), "actor": actor}
    with pytest.raises(Refused) as refused:
        push.receive(payload)
    assert refused.value.code == "human_only"
    assert nothing_installed()


def zipped(files: dict[str, bytes], *, mode: int = stat.S_IFREG | 0o644, how: int = 8) -> str:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in files.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = mode << 16
            info.compress_type = how
            archive.writestr(info, data)
    return base64.b64encode(out.getvalue()).decode()


def forged(tmp_path: Path, extra: dict[str, bytes], **how) -> dict:
    """A push that is right in everything, digest included, but for `extra` in its archive."""
    payload = payload_of(tmp_path)
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(payload["zip_b64"]))) as archive:
        files = {n: archive.read(n) for n in archive.namelist()}
    files |= extra
    listed = [push._File(n, False, d) for n, d in files.items()]
    return {**payload, "zip_b64": zipped(files, **how), "tree_py": push._digest(listed)}


@pytest.mark.parametrize(
    "name",
    [
        "src/../../escape.py",
        "/etc/x.py",
        "src/orberad_demo/x.pyc",
        "src/orberad_demo/__pycache__/x.py",
        "src/.git/x.py",
        "src/orberad_demo/-x.py",
        "src/orberad_demo/Plugin.py",  # one file with plugin.py on some systems
        "setup.py",
        "src/orberad_demo/data.sh",
        ".orberad-tree",
        "src/",
    ],
)
def test_receive_refuses_a_bad_name(tmp_path, name) -> None:
    with pytest.raises(OrberadError) as refused:
        push.receive(forged(tmp_path, {name: b"x"}))
    assert refused.value.code == "bad_request"
    assert nothing_installed()
    assert not list(tmp_path.rglob("escape.py"))


@pytest.mark.parametrize("how", [{"mode": stat.S_IFLNK | 0o644}, {"how": zipfile.ZIP_BZIP2}])
def test_receive_refuses_links_and_other_compressions(tmp_path, how) -> None:
    with pytest.raises(Refused):
        push.receive(forged(tmp_path, {}, **how))
    assert nothing_installed()


SIZE = 64 * 1024 * 1024


def test_receive_does_not_inflate_more_than_the_header_says(tmp_path) -> None:
    payload = forged(tmp_path, {"src/orberad_demo/bomb.py": bytes(SIZE)})
    data = bytearray(base64.b64decode(payload["zip_b64"]))
    real = SIZE.to_bytes(4, "little")
    assert data.count(real) == 2  # the local and the central header
    data = bytes(data).replace(real, (10).to_bytes(4, "little"))
    payload = {**payload, "zip_b64": base64.b64encode(data).decode()}
    tracemalloc.start()
    try:
        with pytest.raises(Refused, match="cannot be read"):
            push.receive(payload)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < SIZE // 4
    assert nothing_installed()


def test_receive_limits_size(tmp_path, monkeypatch) -> None:
    payload = payload_of(tmp_path)
    with monkeypatch.context() as patched:
        patched.setattr(push, "MAX_ZIP", len(base64.b64decode(payload["zip_b64"])) - 1)
        with pytest.raises(Refused, match="larger than"):
            push.receive(payload)
    monkeypatch.setattr(push.gittree, "MAX_TOTAL", 10)
    with pytest.raises(Refused, match="larger than"):
        push.receive(payload)
    assert nothing_installed()


def test_receive_recomputes_the_digest(tmp_path) -> None:
    payload = payload_of(tmp_path)
    changed = forged(tmp_path / "b", {"src/orberad_demo/more.py": b"x = 1\n"})
    with pytest.raises(Refused, match="digest"):
        push.receive({**payload, "zip_b64": changed["zip_b64"]})
    assert nothing_installed()


@pytest.mark.parametrize(
    "change",
    [
        {"manifest_sha": hashlib.sha256(b"other").hexdigest()},
        {"version": "9.9.9"},
        {"id": "other"},
        {"id": "../x"},
        {"id": "core"},
        {"commit": "../../../../escape"},
        {"commit": "a" * 39},
        {"zip_b64": "!!!"},
        {"zip_b64": base64.b64encode(b"not a zip").decode()},
        {"tree_py": None},
    ],
)
def test_receive_refuses_what_does_not_match(tmp_path, change) -> None:
    with pytest.raises(OrberadError):
        push.receive({**payload_of(tmp_path), **change})
    assert nothing_installed()


@pytest.mark.parametrize(
    "source",
    [
        {"kind": "git", "url": "https://example.com/orberad-demo.git", "ref": ""},
        {"kind": "linked", "path": "/nowhere"},
        {"kind": "pushed", "from": "box3"},
    ],
)
def test_receive_does_not_replace_another_source(tmp_path, source) -> None:
    payload = payload_of(tmp_path)
    paths = Paths.from_env()
    lock.put(paths, "demo", {"source": source, "commit": "b" * 40, "enabled": True})
    with pytest.raises(Refused) as refused:
        push.receive(payload)
    assert refused.value.code == "plugin_conflict"
    assert lock.entry(paths, "demo")["source"] == source


def test_receive_does_not_hide_behind_a_configured_plugin(tmp_path) -> None:
    payload = payload_of(tmp_path)
    paths = Paths.from_env()
    tree = make(tmp_path / "other")
    config(paths, f"[plugins]\npaths = [{json.dumps(str(tree))}]\n")
    with pytest.raises(Refused) as refused:
        push.receive(payload)
    assert refused.value.code == "plugin_conflict"


def test_listing(tmp_path) -> None:
    payload = payload_of(tmp_path)
    push.receive(payload)
    assert push.listing({}) == {
        "plugins": [{"id": "demo", "version": "0.1.0", "commit": payload["commit"], "state": "ok"}]
    }


class Machines:
    """box1 pushes to box2, a home of its own behind the stand-in ssh."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.other = root / "box2"
        program = self.other / ".local" / "bin" / "orberad"
        program.parent.mkdir(parents=True)
        (self.other / "node.py").write_text(NODE)
        program.write_text(f'#!/bin/sh\nexec "{sys.executable}" -P "$HOME/node.py" "$@"\n')
        program.chmod(0o755)
        (root / "bin").mkdir()
        ssh = fakessh.write_script(root / "bin")
        self.paths = Paths.from_env()
        config(self.paths, '[[hosts]]\nname = "box2"\n')
        self.env = {**os.environ, **fakessh.environment(ssh, {"box2": self.other})}
        self.there = Paths.from_env({"ORBERAD_HOME": str(self.other / "orberad")})

    def orberad(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        program = ["-c", PERSON] if not env else ["-m", "orberad"]
        return subprocess.run(
            [sys.executable, "-P", *program, *args],
            env={**self.env, **env},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )


@pytest.fixture
def machines(tmp_path):
    return Machines(tmp_path)


def installed_from_git(machines: Machines) -> str:
    bare = machines.root / "demo.git"
    commit = helpers.git_repo(make(machines.root), bare)
    source = gitsafe.parse_source(str(bare), allow_local=True)
    settings = configs.load(machines.paths)
    shown = install.fetch_notice(machines.paths, settings, source)
    install.install(machines.paths, settings, shown, trial=None)
    return commit


def test_push_a_git_plugin_to_another_machine(machines) -> None:
    commit = installed_from_git(machines)
    asked = machines.orberad("plugin", "push", "demo", "box2")
    assert asked.returncode == 3 and "box2" in asked.stderr and commit[:12] in asked.stderr
    assert lock.entry(machines.there, "demo") is None  # not without agreement
    done = machines.orberad("plugin", "push", "demo", "box2", "--yes", "--json")
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {
        "pushed": "demo",
        "host": "box2",
        "commit": commit,
        "version": "0.1.0",
    }
    entry = lock.entry(machines.there, "demo")
    assert (entry["commit"], entry["source"]["kind"]) == (commit, "pushed")
    assert entry["source"]["from"] == "box1"


def test_a_damaged_tree_is_not_pushed(machines) -> None:
    commit = installed_from_git(machines)
    file = lock.tree_dir(machines.paths, "demo", commit) / "plugin.toml"
    file.chmod(0o644)
    file.write_text(file.read_text() + "\n# changed\n")
    with pytest.raises(Refused, match="not the ones installed"):
        push.build(machines.paths, configs.load(machines.paths), "demo")


def test_an_agent_cannot_push(machines) -> None:
    installed_from_git(machines)
    done = machines.orberad(
        "plugin", "push", "demo", "box2", "--yes", ORBERAD_AGENT="fake-000000000001"
    )
    assert done.returncode == 3 and "agent" in done.stderr
    assert lock.entry(machines.there, "demo") is None


def test_an_agent_with_ssh_cannot_claim_to_be_a_person(tmp_path) -> None:
    """`orberad node call` run by an agent: the node takes the claim away."""
    payload = payload_of(tmp_path)
    sender = payload.pop("from")
    request = json.dumps({"v": 1, "op": "plugin.receive", "from": sender, "payload": payload})
    done = subprocess.run(
        [sys.executable, "-P", "-c", NODE, "node", "call", "plugin.receive"],
        env={**os.environ, "ORBERAD_AGENT": "fake-000000000001"},
        input=request,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert '"human_only"' in done.stdout, done.stdout + done.stderr
    assert nothing_installed()


def test_a_push_keeps_a_disabled_plugin_disabled(tmp_path) -> None:
    push.receive(payload_of(tmp_path / "a"))
    paths = Paths.from_env()
    lock.set_enabled(paths, ["demo"], False)

    push.receive(payload_of(tmp_path / "b", version="0.2.0"))

    entry = lock.entry(paths, "demo")
    assert (entry["version"], entry["enabled"]) == ("0.2.0", False)
    (found,) = loader.discover(paths, config(paths))
    assert found.state == "disabled"
