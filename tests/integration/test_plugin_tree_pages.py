"""Plugins from a tree on a real server, and scripts/demo-plugins, the proof of the framework."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

from orberad.kernel.paths import Paths
from orberad.testing import plugins, require_home
from orberad.testing.web import PERSON, ServerProcess

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "scripts" / "demo-plugins"
STEPS = 13


def _boot_of(shell: str) -> dict:
    return json.loads(shell.partition('id="boot"')[2].partition(">")[2].partition("</script>")[0])


def _new_sample(tree: Path) -> Path:
    scaffold = [sys.executable, "-P", "-m", "orberad", "plugin", "new", "sample", str(tree)]
    subprocess.run(scaffold, check=True, capture_output=True)
    return tree


def test_the_template_plugin_from_a_tree_serves_everything(tmp_path: Path) -> None:
    with plugins.fixture_server(_new_sample(tmp_path / "orberad-sample")) as server:
        get = server.session.get
        assert get("/api/x/sample/hello").json() == {"hello": "sample"}
        assert b"Hello from sample" in get("/x/sample/").body
        entry = next(u for u in _boot_of(get("/app/sample").body.decode())["plugins"])
        assert entry.endswith("/x/sample/page.js") and b"sample-hello" in get(entry).body
        assert get("/api/settings").json()["values"] is not None


@pytest.mark.e2e
@pytest.mark.parametrize("size", ["DESKTOP", "PHONE"])
def test_its_page_and_its_setting_in_a_browser(tmp_path: Path, size: str) -> None:
    from playwright.sync_api import expect

    from orberad.testing import browser

    home = plugins.home_with(_new_sample(tmp_path / "orberad-sample"))
    server = ServerProcess("--fixture", env={"ORBERAD_HOME": str(home)})
    with server, browser.browser_page(viewport=getattr(browser, size)) as page:
        watch = browser.watch_console(page)
        browser.paired_page(server, page)
        page.goto(server.url + "app/sample")
        expect(page.get_by_test_id("sample-hello")).to_have_text("sample")
        page.goto(server.url + "app/settings#sample")
        expect(page.get_by_label("Greeting", exact=True)).to_be_visible()
        browser.assert_clean(watch)


def _wrapper(directory: Path, python: Path | str) -> Path:
    """An `orberad` that takes its caller for a person, as the server tests do: the tests may run
    inside an agent, and `orberad` changes no plugin for one."""
    person = directory / "person.py"
    person.write_text(PERSON, encoding="utf-8")
    orberad = directory / "orberad"
    orberad.write_text(f'#!/bin/sh\nexec "{python}" -P "{person}" "$@"\n', encoding="utf-8")
    orberad.chmod(0o755)
    return orberad


def _demo(orberad: Path, home: Path, cwd: Path, tmux: str, python: str = sys.executable) -> str:
    """`python` runs the demo's own checks: with Playwright they use a browser."""
    require_home()
    env = {**os.environ, "ORBERAD_HOME": str(home), "ORBERAD": str(orberad), "PYTHON": python}
    env["ORBERAD_TMUX_BIN"] = tmux  # the demo starts a fake agent in a real terminal
    env.pop("ORBERAD_AGENT", None)
    done = subprocess.run(
        [str(DEMO)], cwd=cwd, env=env, capture_output=True, text=True, timeout=600, check=False
    )
    said = done.stdout + done.stderr
    assert done.returncode == 0, said[-6000:]
    assert done.stdout.splitlines()[-1] == "demo-plugins: OK"
    assert f"demo-plugins: {STEPS}. " in done.stdout, said
    assert "the page is checked" in done.stdout
    return done.stdout


def _left_over(home: Path) -> list[str]:
    """Processes and the tmux socket of the run's home."""
    found = []
    for process in Path("/proc").glob("[0-9]*"):
        try:
            environment = (process / "environ").read_bytes().split(b"\0")
        except OSError:
            continue
        if f"ORBERAD_HOME={home}".encode() in environment:
            found.append((process / "cmdline").read_bytes().replace(b"\0", b" ").decode())
    socket = Paths.from_env({"ORBERAD_HOME": str(home)}).tmux_socket()
    return found + ([str(socket)] if socket.exists() else [])


def test_the_demo_runs_and_leaves_nothing(tmp_path: Path, real_tmux_bin: str) -> None:
    home = tmp_path / "home"
    _demo(_wrapper(tmp_path, sys.executable), home, tmp_path, real_tmux_bin)
    assert _left_over(home) == []


def _bare_python(venv: Path) -> Path:
    make = [sys.executable, "-m", "venv", "--without-pip", str(venv)]
    subprocess.run(make, check=True, capture_output=True)
    return venv / "bin" / "python"


def _installed(directory: Path) -> Path:
    """The python of a new environment that has orberad outside the source tree, laid out as its
    wheel is (the package and the licence); what orberad depends on comes from this environment."""
    venv = directory / "venv"
    python = _bare_python(venv)
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    site = venv / "lib" / version / "site-packages"
    ignored = shutil.ignore_patterns("__pycache__", "relaymark")  # as in pyproject.toml
    shutil.copytree(ROOT / "src" / "orberad", site / "orberad", ignore=ignored)
    info = site / "orberad-0.0.0.dist-info" / "licenses"
    info.mkdir(parents=True)
    shutil.copy(ROOT / "LICENSE", info / "LICENSE")
    (info.parent / "METADATA").write_text("Name: orberad\nVersion: 0.0.0\n")
    (info.parent / "RECORD").write_text("orberad-0.0.0.dist-info/licenses/LICENSE,,\n")
    paths = dict.fromkeys((sysconfig.get_path("purelib"), sysconfig.get_path("platlib")))
    (site / "dependencies.pth").write_text("".join(f"{p}\n" for p in paths), encoding="utf-8")
    return python


def test_the_demo_runs_with_an_installed_orberad(tmp_path: Path, real_tmux_bin: str) -> None:
    python = _installed(tmp_path)
    where = subprocess.run(
        [str(python), "-P", "-c", "import orberad; print(orberad.__file__)"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert where.stdout.startswith(str(tmp_path))
    home = tmp_path / "home"
    # no Playwright for the checks here: the page is checked with HTTP requests
    bare = str(_bare_python(tmp_path / "bare"))
    said = _demo(_wrapper(tmp_path, python), home, tmp_path, real_tmux_bin, bare)
    assert "the page is checked with HTTP requests" in said
    assert _left_over(home) == []


def test_the_demo_refuses_a_home_that_is_not_empty(tmp_path: Path) -> None:
    (tmp_path / "kept").write_text("mine\n")
    env = {**os.environ, "ORBERAD_HOME": str(tmp_path), "ORBERAD": shutil.which("true") or "true"}
    done = subprocess.run([str(DEMO)], env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 1 and "is not empty" in done.stderr
    assert (tmp_path / "kept").read_text() == "mine\n" and not (tmp_path / "demo").exists()
