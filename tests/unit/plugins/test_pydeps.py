"""Installing the plugins' packages, with a fake uv and a fake pip that record how they were run."""

from __future__ import annotations

import io
import json
import os
import sys
import time
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

import pytest

from orberad.kernel import config
from orberad.kernel.errors import Refused
from orberad.kernel.paths import Paths
from orberad.kernel.store import JsonStore
from orberad.plugins import lock, manifest, pydeps, pyenv
from orberad.testing.plugins import home_with, make_tree

# Both fakes: log the call, resolve every requirement as 1.0, "install" empty distributions.
# FAKE_CONFLICT="a,b c" makes resolving fail when all of a group are asked for together.
FAKE = r"""
import json, os, re, sys, time
from pathlib import Path

args = sys.argv[1:]
given = Path(args[args.index("-r") + 1]) if "-r" in args else Path(args[-1])
text = given.read_text()
names = [re.match(r"[A-Za-z0-9._-]+", line)[0] for line in text.splitlines()
         if re.match(r"[A-Za-z0-9]", line)]
constraints = Path(args[args.index("-c") + 1]).read_text() if "-c" in args else ""
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps({"argv": args, "cwd": os.getcwd(), "given": text, "pid": os.getpid(),
                          "constraints": constraints,
                          "pip_user": os.environ.get("PIP_USER")}) + "\n")
time.sleep(float(os.environ.get("FAKE_SLEEP", "0")))
if os.environ.get("FAKE_ERROR"):
    sys.exit(os.environ["FAKE_ERROR"])
for group in os.environ.get("FAKE_CONFLICT", "").split():
    bare = "!" in group  # a conflict with the constraints only
    wanted = set(group.strip("!").split(","))
    if wanted <= set(names) and (constraints or not bare):
        sys.exit("  x No solution found when resolving dependencies:\n  Because of " + group)
pins = "".join(f"{n}==1.0 \\\n    --hash=sha256:{'ab' * 32}\n    # via x\n" for n in names)
if "compile" in args:
    Path(args[args.index("-o") + 1]).write_text(pins)
    sys.exit(0)
if "--dry-run" in args:
    sys.exit(0)
target = Path(args[args.index("--target") + 1])
for name in names:
    info = target / f"{name.replace('-', '_')}-1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n")
if "--report" in args:
    items = [{"metadata": {"name": n, "version": "1.0"},
              "download_info": {"archive_info": {"hashes": {"sha256": "cd" * 32}}}} for n in names]
    Path(args[args.index("--report") + 1]).write_text(json.dumps({"install": items}))
"""


@pytest.fixture
def paths() -> Paths:
    return Paths.from_env()


@pytest.fixture
def log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "calls.jsonl"
    path.write_text("")
    monkeypatch.setenv("FAKE_LOG", str(path))
    monkeypatch.setattr(sys, "path", list(sys.path))
    return path


@pytest.fixture
def uv(tmp_path: Path, log: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "fake-uv"
    directory.mkdir()
    script = directory / "uv"
    script.write_text(f"#!{sys.executable}\n{FAKE}")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")
    return log


def calls(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text().splitlines()]


def declared(plugin_id: str, *python: str) -> manifest.Manifest:
    text = (
        f'manifest = 1\nid = "{plugin_id}"\nname = "x"\nversion = "0.1.0"\ndescription = "d"\n'
        f'license = "MIT"\n[requires]\ncore = ">=1"\n[python]\n'
        f"dependencies = {json.dumps(list(python))}\n"
        f'[entry]\npython = "orberad_{plugin_id}:contributor"\n'
    )
    return manifest.parse(text, root=Path("/nowhere"))


def plan(paths: Paths, *enabled: manifest.Manifest) -> dict:
    return pydeps.plan(paths, config.load(paths), list(enabled))


def refused(paths: Paths, *enabled: manifest.Manifest) -> str:
    with pytest.raises(Refused) as error:
        plan(paths, *enabled)
    assert error.value.code == "python_deps"
    return error.value.text


def dist(directory: Path, name: str, extra: str = "") -> None:
    info = directory / f"{name.replace('-', '_')}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {name}\nVersion: 1.0\n{extra}", encoding="utf-8"
    )


def test_nothing_is_wanted(paths: Paths, uv: Path) -> None:
    assert plan(paths) == {}
    assert plan(paths, declared("one")) == {}
    assert calls(uv) == []


def test_what_orberad_has_installs_nothing(paths: Paths, uv: Path) -> None:
    value = plan(paths, declared("one", "packaging>=20", 'orberad-absent; python_version < "2"'))
    assert value["dir"] is None and value["resolved"] == []
    assert value["by_plugin"] == {
        "one": ["packaging>=20", 'orberad-absent; python_version < "2"'],
    }
    assert value["key"] == pyenv.key(value["requirements"])
    assert calls(uv) == []
    assert not (paths.plugins_dir / ".python").exists()


def test_a_version_orberad_does_not_have_is_installed(paths: Paths, uv: Path) -> None:
    assert plan(paths, declared("one", "packaging<1"))["dir"]


def test_uv_installs_wheels_with_hashes_under_orberads_versions(paths: Paths, uv: Path) -> None:
    value = plan(paths, declared("one", "orberad-fake>=1", "packaging"))
    compile_, install = calls(uv)
    root = paths.plugins_dir / ".python"
    for call in (compile_, install):
        argv = call["argv"]
        assert argv[argv.index("--only-binary") + 1] == ":all:"
        assert argv[argv.index("--python") + 1] == sys.executable
        assert not any("orberad-fake" in word for word in argv)  # only in the file
        assert Path(call["cwd"]).is_relative_to(root)
    assert compile_["argv"][:2] == ["pip", "compile"]
    assert "--generate-hashes" in compile_["argv"]
    assert compile_["given"] == "orberad-fake>=1\n"
    assert "\npackaging==" in "\n" + compile_["constraints"]
    assert install["argv"][:2] == ["pip", "install"]
    assert {"--require-hashes", "--no-deps"} <= set(install["argv"])
    target = Path(install["argv"][install["argv"].index("--target") + 1])
    assert target.is_relative_to(root)

    directory = Path(value["dir"])
    assert directory == root / value["key"]
    assert pyenv.complete(directory, value["key"])
    assert value["requirements"] == ["orberad-fake>=1", "packaging"]
    assert value["resolved"] == [
        {"name": "orberad-fake", "version": "1.0", "hashes": ["sha256:" + "ab" * 32]}
    ]
    assert [p.name for p in root.iterdir()] == [value["key"]]  # nothing left over
    assert pyenv.check(
        paths, {"python": value}, declared("one", "orberad-fake>=1", "packaging")
    ) == (
        "ok",
        "",
    )


def test_a_finished_directory_is_used_again(paths: Paths, uv: Path) -> None:
    first = plan(paths, declared("one", "orberad-fake"))
    assert plan(paths, declared("one", "orberad-fake")) == first
    assert len(calls(uv)) == 2


def test_an_unfinished_directory_is_built_again(paths: Paths, uv: Path) -> None:
    directory = Path(plan(paths, declared("one", "orberad-fake"))["dir"])
    (directory / pyenv.COMPLETE).unlink()
    (directory / "half").write_text("")
    plan(paths, declared("one", "orberad-fake"))
    assert pyenv.complete(directory, directory.name)
    assert not (directory / "half").exists()


def test_a_plugins_directory_does_not_count_as_orberads(paths: Paths, uv: Path) -> None:
    other = paths.plugins_dir / ".python" / "old"
    dist(other, "orberad-fake")
    sys.path.append(str(other))
    assert plan(paths, declared("one", "orberad-fake"))["dir"]
    assert "orberad-fake" not in calls(uv)[0]["constraints"]


def test_an_extra_counts_only_with_what_it_needs(paths: Paths, uv: Path, tmp_path: Path) -> None:
    site = tmp_path / "base"
    dist(
        site,
        "orberad-base",
        'Provides-Extra: fast\nRequires-Dist: orberad-speed; extra == "fast"\n',
    )
    sys.path.append(str(site))
    assert plan(paths, declared("one", "orberad-base"))["dir"] is None
    assert plan(paths, declared("one", "orberad-base[fast]"))["dir"]
    dist(site, "orberad-speed")
    assert plan(paths, declared("one", "orberad-base[fast]"))["dir"] is None


@pytest.mark.parametrize(
    "text",
    [
        "--index-url=https://example.com/simple",
        "-r /etc/passwd",
        "x @ https://example.com/x-1.0-py3-none-any.whl",
        "x\n--extra-index-url=https://example.com/",
    ],
)
def test_only_a_requirement_reaches_the_tool(paths: Paths, uv: Path, text: str) -> None:
    # The manifest refuses these too: this is the second door.
    hostile = manifest.Manifest(**{**vars(declared("one")), "python": (text,)})
    assert "not a supported requirement" in refused(paths, hostile)
    assert calls(uv) == []


def test_the_callers_directory_is_not_the_tools(
    paths: Paths, uv: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hostile = tmp_path / "checkout"
    hostile.mkdir()
    monkeypatch.chdir(hostile)
    plan(paths, declared("one", "orberad-fake"))
    assert all(Path(c["cwd"]).is_relative_to(paths.plugins_dir) for c in calls(uv))


def test_a_conflict_names_both_plugins(
    paths: Paths, uv: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CONFLICT", "orberad-new,orberad-old")
    old = {"by_plugin": {"one": ["orberad-old"], "other": ["orberad-else"]}}
    lock.update(paths, lambda data: {**data, "python": old})
    text = refused(
        paths,
        declared("one", "orberad-old"),
        declared("other", "orberad-else"),
        declared("two", "orberad-new"),
    )
    assert text.startswith("the Python packages of two conflict with those of one: ")
    assert "No solution found when resolving dependencies: Because of" in text
    assert not list((paths.plugins_dir / ".python").iterdir())  # nothing installed or left
    assert not any("install" in c["argv"] for c in calls(uv))


def test_a_conflict_with_orberad_is_said_so(
    paths: Paths, uv: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CONFLICT", "!orberad-new")
    text = refused(paths, declared("one", "orberad-old"), declared("two", "orberad-new"))
    assert text.startswith("the Python packages of two conflict with orberad's own packages: ")


def test_a_package_that_does_not_resolve_at_all_blames_nobody(
    paths: Paths, uv: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_CONFLICT", "orberad-new")
    text = refused(paths, declared("one", "orberad-new"))
    assert text.startswith("the Python packages of one could not be installed: ")


def test_another_failure_is_not_a_conflict_and_shows_no_password(
    paths: Paths, uv: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        "FAKE_ERROR", "error: cannot reach https://alice:secret@example.com/x \x1b[m"
    )
    text = refused(paths, declared("one", "orberad-fake"))
    assert "could not be installed: " in text and "example.com" in text
    assert "secret" not in text and "\x1b" not in text
    assert len(calls(uv)) == 1


def test_a_tool_that_hangs_is_stopped(
    paths: Paths, uv: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_SLEEP", "60")
    monkeypatch.setattr(pydeps, "TIMEOUT_S", 1.0)
    started = time.monotonic()
    assert "did not finish within 1 s" in refused(paths, declared("one", "orberad-fake"))
    assert time.monotonic() - started < 30
    with pytest.raises(ProcessLookupError):
        os.kill(calls(uv)[0]["pid"], 0)


def test_neither_uv_nor_pip(paths: Paths, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pydeps.shutil, "which", lambda name: None)
    monkeypatch.setattr(pydeps.importlib.util, "find_spec", lambda name: None)
    assert pydeps.tool() is None
    assert refused(paths, declared("one", "orberad-b>=1", "orberad-a")) == (
        "the plugins need Python packages (orberad-a, orberad-b); install uv or pip, "
        "or provide them in orberad's own environment"
    )


def test_pip_installs_wheels_under_orberads_versions(
    paths: Paths, log: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = tmp_path / "fake-pip" / "pip"
    fake.mkdir(parents=True)
    (fake / "__main__.py").write_text(FAKE)
    hostile = tmp_path / "checkout" / "pip"
    hostile.mkdir(parents=True)
    (hostile / "__main__.py").write_text("raise SystemExit('the pip of the caller ran')")
    monkeypatch.chdir(hostile.parent)
    monkeypatch.setenv("PYTHONPATH", str(fake.parent))
    monkeypatch.setattr(pydeps.shutil, "which", lambda name: None)
    monkeypatch.setattr(pydeps.importlib.util, "find_spec", lambda name: object())
    assert pydeps.tool() == [sys.executable, "-m", "pip"]

    value = plan(paths, declared("one", "orberad-fake"))
    (call,) = calls(log)
    argv = call["argv"]
    assert argv[0] == "install"
    assert argv[argv.index("--only-binary") + 1] == ":all:"
    assert {"--no-input", "--disable-pip-version-check", "-c", "--report"} <= set(argv)
    assert Path(argv[argv.index("--target") + 1]).is_relative_to(paths.plugins_dir)
    assert value["resolved"] == [
        {"name": "orberad-fake", "version": "1.0", "hashes": ["sha256:" + "cd" * 32]}
    ]

    monkeypatch.setenv("FAKE_CONFLICT", "orberad-x,orberad-y")
    text = refused(paths, declared("one", "orberad-x"), declared("two", "orberad-y"))
    assert "of one conflict with those of two" in text
    assert all("--dry-run" in c["argv"] for c in calls(log)[2:])


def test_sync_writes_the_lock_for_the_enabled_plugins(
    tmp_path: Path, uv: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    on = make_tree(tmp_path / "one", "one", python=["orberad-one"])
    off = make_tree(tmp_path / "two", "two", python=["orberad-two"])
    home = home_with([on, off], linked=True)
    monkeypatch.setenv("ORBERAD_HOME", str(home))
    paths = Paths.from_env()
    lock.set_enabled(paths, ["two"], False)
    args = Namespace(booted=SimpleNamespace(paths=paths, config=config.load(paths)), json=False)
    out = io.StringIO()
    assert pydeps.cmd_sync(args, out) == 0
    assert out.getvalue() == "1 Python package for one\n"
    python = lock.read(paths)["python"]
    assert python["by_plugin"] == {"one": ["orberad-one"]}
    assert Path(python["dir"]).is_dir()

    args.json = True
    out = io.StringIO()
    lock.set_enabled(paths, ["one"], False)
    pydeps.cmd_sync(args, out)
    assert json.loads(out.getvalue()) == {"python": {}, "restart": False}
    assert lock.read(paths)["python"] == {}


def test_prune_keeps_what_is_named_young_or_in_use(paths: Paths) -> None:
    root = paths.plugins_dir / ".python"
    for name in ("named", "old", "young"):
        (root / name).mkdir(parents=True)
    for name in ("named", "old"):
        os.utime(root / name, (0, 0))
    lock.update(paths, lambda data: {**data, "python": {"key": "named"}})
    server = JsonStore(paths.state_dir / "web.json")
    server.write({"pid": os.getpid()})
    assert pydeps.prune(paths) == []
    server.write({})
    assert pydeps.prune(paths) == [str(root / "old")]
    assert sorted(p.name for p in root.iterdir()) == ["named", "young"]


def test_pip_user_does_not_break_the_target(
    paths: Paths, log: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """pip refuses `--target` together with a user install."""
    fake = tmp_path / "fake-pip" / "pip"
    fake.mkdir(parents=True)
    refusal = """import os, sys
if os.environ.get("PIP_USER", "0") != "0" and "--target" in sys.argv:
    sys.exit("ERROR: Can not combine '--user' and '--target'")
"""
    (fake / "__main__.py").write_text(refusal + FAKE)
    monkeypatch.setenv("PYTHONPATH", str(fake.parent))
    monkeypatch.setenv("PIP_USER", "1")
    monkeypatch.setattr(pydeps.shutil, "which", lambda name: None)
    monkeypatch.setattr(pydeps.importlib.util, "find_spec", lambda name: object())

    assert plan(paths, declared("one", "orberad-fake"))["resolved"]
    assert [call["pip_user"] for call in calls(log)] == ["0"]
