"""plugins.install: add from git, update, rollback, prune."""

from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from agentctl_core.kernel import config as configs
from agentctl_core.kernel.errors import ActlError, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.plugins import gitsafe, install, installcmd, lock, pydeps, scaffold
from agentctl_core.plugins import notice as notices
from agentctl_core.testing import plugins as helpers
from agentctl_core.testing.web import PERSON


class Env:
    """An ACTL_HOME, remotes made of bare repositories and a trial that says yes."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.paths = Paths.from_env()
        self.trials: list[dict] = []
        self.verdict = {"ok": True, "reason": ""}

    def config(self, text: str = "") -> configs.Config:
        self.paths.config_dir.mkdir(parents=True, exist_ok=True)
        self.paths.config_file.write_text(text)
        return configs.load(self.paths)

    def trial(self, path: Path, concerns: set[str]) -> dict:
        self.trials.append(json.loads(path.read_text()))
        return self.verdict

    def publish(self, ident: str = "demo", *, code: str = "", at: str = "", **how) -> str:
        """Commit a version of the plugin to its remote and return the commit."""
        tree = self.root / "src" / ident
        helpers.make_tree(tree, ident, **how)
        if code:
            init = tree / "src" / f"actl_{ident}" / "__init__.py"
            init.write_text(code + init.read_text())
        return helpers.git_repo(tree, self.remote(at or ident))

    def remote(self, name: str = "demo") -> Path:
        return self.root / "remotes" / f"{name}.git"

    def notice(self, name: str = "demo", *, config: str = "", ref: str = "") -> dict:
        source = gitsafe.parse_source(str(self.remote(name)), ref=ref, allow_local=True)
        return install.fetch_notice(self.paths, self.config(config), source)

    def add(self, ident: str = "demo", **how) -> str:
        commit = self.publish(ident, **how)
        install.install(self.paths, self.config(), self.notice(ident), trial=self.trial)
        return commit

    def updates(self, ident: str = "demo") -> list[dict]:
        return install.check_updates(self.paths, self.config(), [ident])

    def upgrade(self, ident: str = "demo", **how) -> str:
        commit = self.publish(ident, **how)
        (shown,) = self.updates(ident)
        install.update(self.paths, self.config(), shown, trial=self.trial)
        return commit

    def entry(self, ident: str = "demo") -> dict:
        return lock.entry(self.paths, ident)

    def tree(self, commit: str, ident: str = "demo") -> Path:
        return lock.tree_dir(self.paths, ident, commit)

    def snapshot(self) -> tuple:
        """The lock and every installed tree."""
        root = self.paths.plugins_dir
        trees = sorted(str(p) for p in root.glob("[!.]*/*"))
        return lock.read(self.paths), trees


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def refused(code: str, call, *args: object, **kwargs: object) -> Refused:
    with pytest.raises(Refused) as caught:
        call(*args, **kwargs)
    assert caught.value.code == code, caught.value
    return caught.value


def no_marker(tmp_path: Path) -> tuple[str, Path]:
    marker = tmp_path / "ran"
    return f"open({str(marker)!r}, 'w').close()\n", marker


def args(env: Env, **how: object) -> argparse.Namespace:
    booted = types.SimpleNamespace(paths=env.paths, config=env.config())
    defaults = {"booted": booted, "json": False, "yes": True, "force": False, "ref": ""}
    defaults |= {"expect": ""}
    return argparse.Namespace(**defaults | {"check": False, "ids": [], "to": ""} | how)


def answer(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    stdin = io.StringIO(text)
    stdin.isatty = lambda: True
    monkeypatch.setattr(sys, "stdin", stdin)


def test_the_notice_of_the_template_plugin(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2030-01-01T12:00:00+00:00")
    tree = env.root / "new"
    scaffold.new("demo", tree)
    env.remote().parent.mkdir()
    for command in (
        ["init", "-q", "--bare", "--template=", "-b", "main", str(env.remote())],
        [f"--git-dir={env.remote()}", f"--work-tree={tree}", "add", "-A"],
        [f"--git-dir={env.remote()}", f"--work-tree={tree}", "commit", "-qm", "first"],
    ):
        who = {f"GIT_{w}_NAME": "t" for w in ("AUTHOR", "COMMITTER")}
        who |= {f"GIT_{w}_EMAIL": "t@example.com" for w in ("AUTHOR", "COMMITTER")}
        isolated = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        stamp = {"GIT_COMMITTER_DATE": "2030-01-01T12:00:00+00:00"}
        subprocess.run(["git", *command], env=os.environ | who | isolated | stamp, check=True)

    shown = env.notice()

    assert shown["lines"] == [
        'Plugin demo "Demo" 0.1.0',
        f"Source:   {env.remote()} (ref default branch)",
        f"Commit:   {shown['commit']}",
        '          2030-01-01 12:00 UTC  "first"',
        "Requires: core >=1,<2",
        "A plugin is code that runs as you, with all your rights: it can read and change "
        "your files,",
        "run programs and use the network. Install only plugins whose authors you trust.",
    ]


def test_nothing_runs_or_is_written_before_agreement(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    code, marker = no_marker(env.root)
    env.publish(code=code)
    how = {"source": f"file://{env.remote()}", "yes": False}

    for reply in (None, "n\n", "\n"):
        if reply is not None:
            answer(monkeypatch, reply)
        refused("confirm_required", installcmd.cmd_add, args(env, **how), io.StringIO())

    assert not marker.exists()
    assert env.snapshot() == (lock.read(env.paths), [])
    assert env.entry() is None
    assert not list(env.paths.plugins_dir.glob("**/*.py"))


def test_install_writes_the_tree_the_clone_and_one_entry(env: Env) -> None:
    commit = env.publish()
    shown = env.notice()

    done = install.install(env.paths, env.config(), shown, trial=env.trial)

    assert done == {"id": "demo", "commit": commit, "version": "0.1.0", "restart": False}
    entry = env.entry()
    assert entry["source"] == {"kind": "git", "url": str(env.remote()), "ref": ""}
    assert (entry["commit"], entry["enabled"], entry["previous"]) == (commit, True, [])
    assert entry["tree"] == lock.tree_digest(env.tree(commit))
    assert entry["trial"]["ok"] is True
    # The trial saw the entry as it was going to be.
    assert env.trials[0]["plugins"]["demo"]["commit"] == commit
    assert (env.paths.plugins_dir / "demo" / "repo.git" / "HEAD").is_file()
    assert not list((env.paths.plugins_dir / ".incoming").iterdir())


def test_the_commit_that_was_shown_is_installed(env: Env) -> None:
    first = env.publish()
    shown = env.notice()
    env.publish(version="0.2.0")

    install.install(env.paths, env.config(), shown, trial=env.trial)

    assert (env.entry()["commit"], env.entry()["version"]) == (first, "0.1.0")


@pytest.mark.parametrize("what", ["manifest_sha", "rehashed", "ref", "commit", "url", "id", "gone"])
def test_a_notice_that_no_longer_fits_installs_nothing(env: Env, what: str) -> None:
    env.publish()
    second = env.publish(version="0.2.0")
    shown = env.notice(ref="main")
    if what == "manifest_sha":
        shown["manifest_sha"] = "0" * 64
    elif what == "rehashed":  # consistent in itself, but not the manifest of the commit
        shown["manifest_sha"] = "0" * 64
        shown["notice_id"] = notices.notice_id(shown)
    elif what == "ref":  # another ref than was shown would be written to the lock
        shown["source"]["ref"] = "other"
    elif what == "commit":
        shown["commit"] = second[::-1]
    elif what == "url":
        shown["source"]["url"] = str(env.remote("other"))
    elif what == "id":
        shown["id"] = "other"
    else:
        shutil.rmtree(env.paths.plugins_dir / ".incoming")

    refused("notice_changed", install.install, env.paths, env.config(), shown, trial=env.trial)

    assert env.snapshot() == (lock.read(env.paths), [])
    assert env.entry() is None


def test_a_failed_trial_leaves_lock_and_disk_as_they_were(env: Env) -> None:
    env.publish()
    shown = env.notice()
    env.verdict = {"ok": False, "reason": "it stopped the process"}

    error = refused(
        "trial_failed", install.install, env.paths, env.config(), shown, trial=env.trial
    )

    assert "it stopped the process" in str(error)
    assert env.snapshot() == (lock.read(env.paths), [])
    assert not (env.paths.plugins_dir / "demo").exists()
    env.verdict = {"ok": True}
    first = env.add()
    before = env.snapshot()
    env.publish(version="0.2.0")
    (newer,) = env.updates()
    env.verdict = {"ok": False, "reason": "boom"}

    refused("trial_failed", install.update, env.paths, env.config(), newer, trial=env.trial)

    assert env.snapshot() == before
    assert env.entry()["commit"] == first


def test_an_id_is_installed_from_one_source(env: Env) -> None:
    env.add()
    env.publish(at="copy")

    other = refused("plugin_conflict", env.notice, "copy")
    same = refused("plugin_conflict", env.notice, "demo")

    assert str(env.remote("demo")) in str(other) and str(env.remote("copy")) in str(other)
    assert "actl plugin update demo" in str(same)


def test_a_needed_command_is_checked(env: Env) -> None:
    env.publish(commands=["no-such-program"])
    shown = env.notice()
    how = {"trial": env.trial}

    refused("missing_prereq", install.install, env.paths, env.config(), shown, **how)
    assert env.entry() is None
    install.install(env.paths, env.config(), shown, force=True, **how)

    assert env.entry()["version"] == "0.1.0"


def test_a_package_beside_the_plugins_own_is_refused_untried(env: Env) -> None:
    code, marker = no_marker(env.root)
    env.publish(code=code)
    (env.root / "src" / "demo" / "src" / "json.py").write_text("")
    helpers.git_repo(env.root / "src" / "demo", env.remote())

    error = refused(
        "bad_request", install.install, env.paths, env.config(), env.notice(), trial=env.trial
    )

    assert "json.py" in str(error)
    assert (env.trials, env.entry(), marker.exists()) == ([], None, False)
    assert not (env.paths.plugins_dir / "demo").exists()


def test_the_python_packages_are_tried_and_written_with_the_entry(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    planned = []

    def plan(paths, config, enabled):
        planned.append(sorted(m.id for m in enabled))
        wanted = ["packaging"]
        key = install.loader.importlib.import_module("agentctl_core.plugins.pyenv").key(wanted)
        return {"key": key, "dir": None, "requirements": wanted, "by_plugin": {"demo": wanted}}

    monkeypatch.setattr(pydeps, "plan", plan)
    env.add("other")

    env.add(python=["packaging"])

    assert planned == [["demo", "other"]]
    assert env.trials[-1]["python"]["by_plugin"] == {"demo": ["packaging"]}
    assert lock.read(env.paths)["python"] == env.trials[-1]["python"]


def test_an_update_shows_what_changes_and_keeps_the_old_version(env: Env) -> None:
    env.add("other")
    first = env.add(version="0.2.0")
    assert env.updates() == []
    second = env.publish(version="0.1.0", requires={"other": ">=0.1"})

    (shown,) = env.updates()

    update = shown["update"]
    assert update["from"] == {"commit": first, "version": "0.2.0"}
    assert (update["downgrade"], update["rewritten"]) == (True, False)
    assert update["subjects"] == ["A version of the plugin"]
    assert next(c for c in update["changes"] if c["key"] == "requires.other")["important"]
    assert "Warning:  The version goes down: 0.2.0 -> 0.1.0" in shown["lines"]
    assert "Manifest: ! requires.other: none -> >=0.1" in shown["lines"]
    assert env.entry()["commit"] == first  # looking changes nothing

    install.update(env.paths, env.config(), shown, trial=env.trial)

    entry = env.entry()
    assert (entry["commit"], entry["version"]) == (second, "0.1.0")
    assert [p["commit"] for p in entry["previous"]] == [first]
    # The same notice does not apply twice.
    refused("notice_changed", install.update, env.paths, env.config(), shown, trial=env.trial)


def test_an_installed_commit_gone_with_a_rewritten_history(env: Env) -> None:
    env.add()
    shutil.rmtree(env.remote())
    shutil.rmtree(env.paths.plugins_dir / "demo" / "repo.git")
    env.publish(version="0.3.0")

    (shown,) = env.updates()

    assert shown["update"]["rewritten"] and shown["update"]["files"]["unknown"]
    assert any(line.startswith("Warning:  History was rewritten") for line in shown["lines"])
    install.update(env.paths, env.config(), shown, trial=env.trial)
    assert env.entry()["version"] == "0.3.0"


def test_a_plugin_that_is_off_is_updated_without_running_it(env: Env) -> None:
    env.add()
    lock.set_enabled(env.paths, ["demo"], False)
    env.trials.clear()
    code, marker = no_marker(env.root)

    second = env.upgrade(version="0.2.0", code=code)

    assert (env.entry()["commit"], env.entry()["enabled"]) == (second, False)
    assert (env.trials, marker.exists()) == ([], False)


def test_a_version_that_a_dependant_cannot_use_is_refused(env: Env) -> None:
    first = env.add("base")
    env.add(requires={"base": "<0.2"})
    env.publish("base", version="0.2.0")
    (shown,) = env.updates("base")

    error = refused(
        "missing_prereq", install.update, env.paths, env.config(), shown, trial=env.trial
    )

    assert str(error).startswith("demo would not load")
    assert env.entry("base")["commit"] == first


def test_three_versions_are_kept_and_one_in_use(env: Env) -> None:
    commits = [env.add()]
    for n in range(2, 4):
        commits.append(env.upgrade(version=f"0.{n}.0"))
    assert all(env.tree(c).is_dir() for c in commits)
    # A server still runs the first.
    web = {"pid": os.getpid(), "plugins": {"demo": {"commit": commits[0]}}}
    JsonStore(env.paths.state_dir / "web.json").write(web)

    commits.append(env.upgrade(version="0.4.0"))

    assert [p["commit"] for p in env.entry()["previous"]] == [commits[2], commits[1]]
    assert all(env.tree(c).is_dir() for c in commits)
    (env.paths.state_dir / "web.json").unlink()
    assert install.prune(env.paths) == [str(env.tree(commits[0]))]
    assert [env.tree(c).is_dir() for c in commits] == [False, True, True, True]


def test_prune_takes_only_old_leftovers(env: Env) -> None:
    env.add()
    root = env.paths.plugins_dir
    old = [root / "demo" / ".tmp-0000000a", root / ".incoming" / "abcabcabcabc"]
    young = [root / "demo" / ".tmp-0000000b", root / ".incoming" / "defdefdefdef"]
    for path in [*old, *young]:
        path.mkdir(parents=True)
    # the candidate lock of a trial boot that was killed
    stale, fresh = root / ".candidate-a.json", root / ".candidate-b.json"
    stale.write_text("{}")
    fresh.write_text("{}")
    for path in [*old, stale]:
        os.utime(path, (time.time() - 7200,) * 2)

    assert sorted(install.prune(env.paths)) == sorted(map(str, [*old, stale]))
    assert all(path.is_dir() for path in young) and fresh.is_file() and not stale.exists()


def test_rollback_swaps_current_and_previous(env: Env) -> None:
    first = env.add()
    second = env.upgrade(version="0.2.0")
    third = env.upgrade(version="0.3.0")
    how = {"trial": env.trial}

    done = install.rollback(env.paths, env.config(), "demo", **how)

    assert (done["from"], done["to"]) == (third, second)
    assert env.entry()["version"] == "0.2.0"
    assert [p["commit"] for p in env.entry()["previous"]] == [third, first]
    for wrong in ("zzzzzzz", second[:12], first[:6]):
        refused("bad_request", install.rollback, env.paths, env.config(), "demo", to=wrong, **how)
    install.rollback(env.paths, env.config(), "demo", to=first[:7], **how)
    assert env.entry()["commit"] == first
    assert env.entry()["trial"]["ok"]


def test_rollback_uses_the_kept_tree_or_writes_it_again(env: Env) -> None:
    first = env.add()
    second = env.upgrade(version="0.2.0")
    repo = env.paths.plugins_dir / "demo" / "repo.git"
    repo.rename(env.root / "aside")

    install.rollback(env.paths, env.config(), "demo", trial=env.trial)
    assert env.entry()["commit"] == first

    (env.root / "aside").rename(repo)
    spoiled = env.tree(second) / "LICENSE"
    spoiled.chmod(0o644)
    spoiled.write_text("changed by hand\n")
    install.rollback(env.paths, env.config(), "demo", trial=env.trial)

    assert env.entry()["commit"] == second
    assert lock.tree_digest(env.tree(second)) == env.entry()["tree"]


def test_rollback_without_an_earlier_version(env: Env) -> None:
    env.add()

    refused("bad_request", install.rollback, env.paths, env.config(), "demo", trial=None)


def test_the_commands(env: Env, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setattr(installcmd, "_trial", lambda paths: env.trial)
    env.publish()
    out = io.StringIO()

    how = {"source": f"file://{env.remote()}", "json": True}
    assert installcmd.cmd_add(args(env, **how), out) == 0
    added = json.loads(out.getvalue())
    assert (added["added"], added["notice"]["id"], added["restart"]) == ("demo", "demo", False)
    second = env.publish(version="0.2.0")

    out = io.StringIO()
    assert installcmd.cmd_update(args(env, check=True, json=True), out) == 0
    seen = json.loads(out.getvalue())
    assert (seen["updates"][0]["commit"], seen["updated"]) == (second, [])
    assert env.entry()["version"] == "0.1.0"

    capsys.readouterr()
    answer(monkeypatch, "n\n")
    refused("confirm_required", installcmd.cmd_update, args(env, yes=False), io.StringIO())
    assert "Update demo? [y/N]" in capsys.readouterr().err
    answer(monkeypatch, "y\n")
    out = io.StringIO()
    assert installcmd.cmd_update(args(env, yes=False), out) == 0
    assert out.getvalue() == "updated demo to 0.2.0\n"

    out = io.StringIO()
    assert installcmd.cmd_rollback(args(env, id="demo"), out) == 0
    assert out.getvalue().startswith(f"demo: {second[:7]} -> ")


def test_one_dead_source_does_not_stop_the_other_updates(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(installcmd, "_trial", lambda paths: env.trial)
    env.add("aaa")
    env.add("demo")
    shutil.rmtree(env.remote("aaa"))
    env.publish(version="0.2.0")
    out = io.StringIO()

    assert installcmd.cmd_update(args(env, json=True), out) == 1

    done = json.loads(out.getvalue())
    assert done["updated"] == ["demo"]
    assert [f["id"] for f in done["failed"]] == ["aaa"]


def test_an_index_names_a_url_and_nothing_else(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    env.publish()
    urls = {"demo": f"file://{env.remote()}", "other": "https://example.com/other.git"}
    index = types.ModuleType("agentctl_core.plugins.index")
    index.refresh = lambda paths, config: []
    index.url_of = lambda paths, config, ident: urls.get(ident)
    monkeypatch.setitem(sys.modules, index.__name__, index)
    monkeypatch.setattr("agentctl_core.plugins.index", index, raising=False)

    # A local path from an index is refused, although the command line would take it.
    refused("unsafe_source", installcmd.cmd_add, args(env, source="demo"), io.StringIO())
    with pytest.raises(ActlError) as caught:
        installcmd.cmd_add(args(env, source="missing"), io.StringIO())
    assert caught.value.code == "not_found"
    source = gitsafe.parse_source(str(env.remote()), allow_local=True)
    refused(
        "plugin_conflict",
        install.fetch_notice,
        env.paths,
        env.config(),
        source,
        index_id="other",
    )


@pytest.mark.parametrize("code", ["import os\nos._exit(9)\n", ""])
def test_add_with_the_real_trial(env: Env, code: str) -> None:
    env.publish(code=code)
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            PERSON,
            "--json",
            "plugin",
            "add",
            f"file://{env.remote()}",
            "--yes",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    if code:
        assert done.returncode != 0 and "trial_failed" in done.stderr, done.stderr
        assert env.entry() is None
        assert not (env.paths.plugins_dir / "demo").exists()
    else:
        assert done.returncode == 0, done.stderr
        assert env.entry()["trial"]["ok"] is True


def test_the_check_of_a_disabled_plugin_never_runs(env: Env) -> None:
    marker = env.root / "checked"
    check = {"name": "sh", "reason": "to test", "check": ["sh", "-c", f"touch {marker}"]}
    env.add()
    lock.set_enabled(env.paths, ["demo"], False)

    env.upgrade(version="0.2.0", commands=[check])

    assert env.entry()["version"] == "0.2.0"
    assert not marker.exists()
