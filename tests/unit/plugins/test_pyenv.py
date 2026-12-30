"""The boot side of Python packages: the directory key, what counts as present, sys.path."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from orberad.kernel.paths import Paths
from orberad.plugins import manifest, pyenv


@pytest.fixture(autouse=True)
def own_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "path", list(sys.path))


@pytest.fixture
def paths() -> Paths:
    return Paths.from_env()


def declared(*python: str) -> manifest.Manifest:
    text = (
        'manifest = 1\nid = "one"\nname = "One"\nversion = "0.1.0"\ndescription = "d"\n'
        f'license = "MIT"\n[requires]\ncore = ">=1"\n[python]\ndependencies = {list(python)!r}\n'
        '[entry]\npython = "orberad_one:contributor"\n'
    )
    return manifest.parse(text, root=Path("/nowhere"))


def dist(directory: Path, name: str) -> None:
    info = directory / f"{name.replace('-', '_')}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n")


def installed_lock(paths: Paths, *requirements: str, names: tuple[str, ...] = ()) -> dict:
    key = pyenv.key(requirements)
    directory = paths.plugins_dir / ".python" / key
    for name in names:
        dist(directory, name)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / pyenv.COMPLETE).write_text(key + "\n")
    python = {
        "key": key,
        "dir": str(directory),
        "requirements": list(requirements),
        "by_plugin": {"one": list(requirements)},
    }
    return {"python": python}


def test_the_key_follows_requirements_and_python(monkeypatch: pytest.MonkeyPatch) -> None:
    key = pyenv.key(["b", "a"])
    assert key == pyenv.key(["a", "b"])
    assert len(key) == 16 and int(key, 16) >= 0
    assert key != pyenv.key(["a"])
    monkeypatch.setattr(sys, "version_info", (3, 99, 0))
    assert pyenv.key(["a", "b"]) != key


def test_no_requirements_are_ok(paths: Paths) -> None:
    assert pyenv.check(paths, {}, declared()) == ("ok", "")


def test_a_package_in_the_directory_is_ok(paths: Paths) -> None:
    lock = installed_lock(paths, "Orberad_Fake.pkg>=1", names=("orberad-fake-pkg",))
    assert pyenv.check(paths, lock, declared("Orberad_Fake.pkg>=1")) == ("ok", "")


def test_a_package_of_orberad_needs_no_directory(paths: Paths) -> None:
    lock = installed_lock(paths, "packaging>=1")
    lock["python"]["dir"] = None
    assert pyenv.check(paths, lock, declared("packaging>=1")) == ("ok", "")


@pytest.mark.parametrize("by_plugin", [{}, {"one": ["orberad-other"]}])
def test_requirements_the_lock_does_not_have_need_sync(paths: Paths, by_plugin: dict) -> None:
    lock = installed_lock(paths, "orberad-fake", names=("orberad-fake",))
    lock["python"]["by_plugin"] = by_plugin
    state, reason = pyenv.check(paths, lock, declared("orberad-fake"))
    assert state == "needs-sync" and "orberad plugin sync" in reason


def test_an_unfinished_directory_needs_sync(paths: Paths) -> None:
    lock = installed_lock(paths, "orberad-fake", names=("orberad-fake",))
    (Path(lock["python"]["dir"]) / pyenv.COMPLETE).unlink()
    assert pyenv.check(paths, lock, declared("orberad-fake"))[0] == "needs-sync"
    before = list(sys.path)
    pyenv.activate(lock)
    assert sys.path == before


def test_packages_of_another_python_need_sync(
    paths: Paths, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = installed_lock(paths, "orberad-fake", names=("orberad-fake",))
    monkeypatch.setattr(sys, "version_info", (3, 99, 0))
    state, reason = pyenv.check(paths, lock, declared("orberad-fake"))
    assert state == "needs-sync" and "another Python" in reason
    before = list(sys.path)
    pyenv.activate(lock)
    assert sys.path == before


def test_a_missing_package_blocks(paths: Paths) -> None:
    lock = installed_lock(paths, "orberad-absent")
    assert pyenv.check(paths, lock, declared("orberad-absent")) == (
        "blocked",
        "Python package orberad-absent is missing",
    )


def test_a_requirement_with_a_marker_is_not_judged_at_boot(paths: Paths) -> None:
    requirement = 'orberad-absent; sys_platform == "nothing"'
    lock = installed_lock(paths, requirement)
    assert pyenv.check(paths, lock, declared(requirement)) == ("ok", "")


def test_what_plugins_put_on_the_path_is_not_orberads_environment(
    paths: Paths, tmp_path: Path
) -> None:
    linked = tmp_path / "tree"
    dist(linked / "src", "orberad-absent")
    (linked / "plugin.toml").write_text("")
    pushed = paths.plugins_dir / "two" / "abc" / "src"
    dist(pushed, "orberad-absent")
    sys.path += [str(linked / "src"), str(pushed)]
    lock = installed_lock(paths, "orberad-absent")
    assert pyenv.check(paths, lock, declared("orberad-absent"))[0] == "blocked"


def test_the_directory_goes_to_the_end_of_the_path_once(paths: Paths) -> None:
    lock = installed_lock(paths, "orberad-fake", names=("orberad-fake",))
    pyenv.activate(lock)
    pyenv.activate(lock)
    assert sys.path[-1] == lock["python"]["dir"]
    assert sys.path.count(lock["python"]["dir"]) == 1


def test_a_relative_directory_is_never_added(paths: Paths, monkeypatch: pytest.MonkeyPatch) -> None:
    lock = installed_lock(paths, "orberad-fake", names=("orberad-fake",))
    directory = Path(lock["python"]["dir"])
    monkeypatch.chdir(directory.parent)
    lock["python"]["dir"] = directory.name
    pyenv.activate(lock)
    assert directory.name not in sys.path


def test_nothing_to_activate() -> None:
    before = list(sys.path)
    pyenv.activate({})
    pyenv.activate({"python": {}})
    assert sys.path == before
