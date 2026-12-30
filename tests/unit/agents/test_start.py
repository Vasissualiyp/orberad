import importlib.util
import os
import shlex
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agentctl_core import agents
from agentctl_core.agents import records
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import HarnessError, NotFound, Refused, TmuxError
from agentctl_core.model import ids
from agentctl_core.model.types import Actor, Launch

PERSON = Actor("cli", human=True)


def fake_git(tmp_path: Path, monkeypatch, body: str) -> None:
    directory = tmp_path / "bin"
    directory.mkdir()
    script = directory / "git"
    script.write_text("#!/bin/sh\n" + body + "\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def exports(rec) -> dict[str, str]:
    lines = (Path(rec.run_dir) / "launch.sh").read_text().splitlines()
    return dict(shlex.split(line)[1].split("=", 1) for line in lines if line.startswith("export "))


def leftovers(env) -> list[str]:
    return [r.key for r in env.ctx.store.all()] + [p.name for p in env.ctx.paths.run_dir.iterdir()]


def test_an_idle_start(env, tmp_path: Path) -> None:
    (tmp_path / "link").symlink_to(env.project)
    rec = env.start(cwd=str(tmp_path / "link"))
    assert ids.valid_key(rec.key) and rec.key.startswith("memory-")
    assert (rec.state, rec.source, rec.host, rec.kind) == ("idle", "start", "box1", "memory")
    assert rec.cwd == str(env.project.resolve())
    assert (rec.project, rec.branch) == ("demo-project", "")
    assert rec.started_at and rec.state_since
    assert (rec.task, rec.last_prompt, rec.spawned_by) == ("", "", None)
    assert rec.pid == 5000
    assert (rec.tmux.pane_id, rec.tmux.socket) == ("%0", str(env.tmux.socket))
    window = env.tmux.windows[0]
    assert window["session"] == "actl-demo-project"
    assert window["name"] == "memory:demo-project"
    script = Path(rec.run_dir) / "launch.sh"
    assert window["argv"] == ("/bin/sh", str(script))
    assert script.read_text().endswith(f"\nexec memory --key {rec.key}\n")
    assert window["env"] == {}  # nothing on a command line: launch.sh exports it
    assert mode(script) == 0o600
    assert window["cwd"] == rec.cwd
    assert mode(Path(rec.run_dir)) == 0o700
    launch = env.harness.launches[0]
    assert launch.hook_argv == (sys.executable, "-P", "-m", "agentctl_core.hook")
    assert (launch.ref, launch.run_dir) == (f"box1/{rec.key}", rec.run_dir)


def test_a_start_with_a_prompt_and_every_field(env) -> None:
    rec = env.start(
        # the code of the plugin "sample" acting for an agent: it may set its own ref
        actor=Actor("plugin:sample", agent="box1/claude-parent"),
        prompt="do\n  the thing " + "x" * 600,
        model="m1",
        name="scout",
        origin="mcp",
        refs={"sample": "1"},
        x={"sample": {"a": 1}},
        tmux_session="mine",
        args=("--a",),
    )
    assert rec.state == "working"
    assert rec.task.startswith("do the thing x") and len(rec.task) == 80
    assert len(rec.last_prompt) == 500
    assert (rec.spawned_by, rec.origin, rec.model, rec.name) == (
        "box1/claude-parent",
        "mcp",
        "m1",
        "scout",
    )
    assert rec.refs == {"sample": "1"} and rec.x == {"sample": {"a": 1}}
    assert env.tmux.windows[0]["session"] == "mine"
    assert env.harness.launches[0].args == ("--a",)


def test_an_unknown_spawner_is_recorded_as_unknown(env) -> None:
    rec = env.start(actor=Actor("cli", agent="unknown"))
    assert (rec.spawned_by, rec.started_by) == ("unknown", "unknown")


def test_the_record_says_who_asked(env) -> None:
    web = Actor("web", human=True, device="d1", via="click")
    assert env.start(actor=web).started_by == "person"
    assert env.start(actor=Actor("cli", human=True)).started_by == "cli"
    assert env.start(actor=Actor("mcp", agent="box1/memory-lead")).started_by == "agent"
    rec = env.start(actor=Actor("plugin:planner"))
    assert rec.started_by == "plugin:planner" and records.card(rec).started_by == "plugin:planner"
    with pytest.raises(Refused):  # no field of a person's to change
        records.set_user_fields(rec, {"started_by": "person"}, actor=web)


@pytest.mark.parametrize("labels", [{"refs": {"planner": "task/t1"}}, {"origin": "planner"}])
def test_an_agent_cannot_label_what_it_starts(env, labels) -> None:
    for caller in ("box1/memory-lead", "unknown"):
        with pytest.raises(Refused) as caught:
            env.start(actor=Actor("cli", agent=caller), **labels)
        assert caught.value.code == "inside_agent"
    assert not env.ctx.store.all() and not env.tmux.windows
    env.start(actor=Actor("cli", human=True), **labels)  # outside an agent as before


def test_prompt_control_characters_are_removed(env) -> None:
    env.start(prompt="a\x1b[31mb\x00c")
    assert env.harness.launches[0].prompt == "a[31mbc"
    env.start(prompt="  \n ")
    assert env.harness.launches[1].prompt is None


def test_the_environment_of_the_window(env, monkeypatch) -> None:
    env.ctx.paths.config_file.parent.mkdir(parents=True, exist_ok=True)
    from agentctl_core.kernel import config

    env.ctx.paths.config_file.write_text(
        '[agents.env]\nFROM_CONFIG = "c"\nBOTH = "c"\nACTL_AGENT = "claude-evil"\n'
        "[harness.memory]\nwork_s = 1.5\n"
    )
    env.ctx.config = config.load(env.ctx.paths)
    rec = env.start(env={"BOTH": "s", "ACTL_HOST_NAME": "other", "ACTL_AGENT": "claude-evil"})
    sent = exports(rec)
    assert env.tmux.windows[0]["env"] == {}
    assert sent["ACTL_AGENT"] == rec.key
    assert env.harness.launches[0].env["ACTL_AGENT"] == rec.key
    assert sent["ACTL_HOST_NAME"] == "other"  # StartSpec.env is the last word on everything else
    assert sent["ACTL_HOME"] == str(env.ctx.paths.home)
    assert sent["XDG_STATE_HOME"] == os.environ["XDG_STATE_HOME"]
    assert (sent["FROM_CONFIG"], sent["BOTH"]) == ("c", "s")
    assert env.harness.launches[0].settings == {"work_s": 1.5}


def test_launch_files_are_private(env) -> None:
    env.harness.files = {"settings.json": "{}", "sub/extra": "é"}
    old = os.umask(0o022)
    try:
        rec = env.start()
    finally:
        os.umask(old)
    run_dir = Path(rec.run_dir)
    assert mode(run_dir / "settings.json") == 0o600
    assert mode(run_dir / "sub") == 0o700
    assert (run_dir / "sub" / "extra").read_text() == "é"


def test_the_name_of_the_launch_script_is_reserved(env) -> None:
    env.harness.files = {"sub/../launch.sh": "x"}
    with pytest.raises(HarnessError):
        env.start()
    env.harness.files = {"./launch.sh": "x"}
    with pytest.raises(HarnessError, match="reserved"):
        env.start()
    assert leftovers(env) == [] and env.tmux.windows == []


@pytest.mark.parametrize("args", [("a\0b",), ("\ud800",)])
def test_an_argument_no_program_can_receive(env, args) -> None:
    env.harness.launch = lambda spec: Launch(argv=("memory", *spec.args))
    with pytest.raises(HarnessError):
        env.start(args=args)
    assert leftovers(env) == [] and env.tmux.windows == []


def test_the_first_prompt_is_limited_in_bytes(env) -> None:
    env.start(prompt="é" * 50_000)
    before = leftovers(env), env.journal()
    with pytest.raises(Refused) as caught:
        env.start(prompt="é" * 50_001)
    assert caught.value.code == "bad_request"
    assert (leftovers(env), env.journal()) == before


@pytest.mark.parametrize("name", ["../x", "/tmp/x", "a/../../x", "", "."])
def test_a_launch_file_outside_the_run_directory(env, name) -> None:
    env.harness.files = {"good": "1", name: "bad"}
    with pytest.raises(HarnessError):
        env.start()
    assert leftovers(env) == []
    assert env.tmux.windows == []


def test_a_tmux_failure_leaves_nothing(env) -> None:
    env.tmux.fail = "no server"
    with pytest.raises(TmuxError):
        env.start()
    assert leftovers(env) == []
    assert not env.ctx.store.tombstoned(env.harness.launches[0].key)
    journal = env.journal()
    assert len(journal) == 2
    assert "agent.added" in journal[0] and "agent.removed" in journal[1]


def test_a_record_whose_event_cannot_be_journaled_is_taken_back(env, monkeypatch) -> None:
    def broken(event):
        raise OSError("disk full")

    monkeypatch.setattr(env.ctx.journal, "append", broken)
    with pytest.raises(OSError, match="disk full"):
        env.start()
    assert leftovers(env) == []


def test_the_first_error_is_reported_when_cleaning_up_fails_too(env, monkeypatch) -> None:
    def broken(key):
        raise OSError("cannot remove")

    env.tmux.fail = "no server"
    monkeypatch.setattr(env.ctx.store, "remove", broken)
    with pytest.raises(TmuxError, match="no server"):
        env.start()
    assert list(env.ctx.paths.run_dir.iterdir()) == []


def test_a_failure_after_the_window_closes_it(env, monkeypatch) -> None:
    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(env.ctx.store, "set_fields", broken)
    with pytest.raises(OSError, match="disk full"):
        env.start()
    assert env.tmux.killed == ["%0"]
    assert leftovers(env) == []


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"cwd": "/nonexistent/demo"}, "bad_request"),
        ({"cwd": "relative"}, "bad_request"),
        ({"host": "box2"}, "unsupported"),
        ({"join_project": "p-x"}, "planned"),
    ],
)
def test_refused_starts(env, fields, code) -> None:
    with pytest.raises(Refused) as caught:
        env.start(**fields)
    assert caught.value.code == code
    assert env.journal() == []


def test_this_host_and_a_home_relative_directory_are_accepted(env, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    assert env.start(host="box1", cwd="~/demo-project").cwd == str(env.project.resolve())


def test_resume_needs_the_capability(env) -> None:
    env.harness.caps = frozenset({"submit"})
    with pytest.raises(Refused) as caught:
        env.start(resume="abc")
    assert caught.value.code == "unsupported"


def test_unknown_kind_and_viewer(env) -> None:
    with pytest.raises(NotFound):
        env.start(kind="nothing")
    with pytest.raises(Refused) as caught:
        env.start(actor=Actor("web", human=True, role="viewer"))
    assert caught.value.code == "viewer"
    assert leftovers(env) == []


@pytest.mark.parametrize(
    ("body", "project", "branch"),
    [
        ('printf "/srv/demo-repo\\n.git\\nfeature/x\\n"', "demo-repo", "feature/x"),
        ('printf "/srv/demo-repo\\n.git\\nHEAD\\n"', "demo-repo", ""),
        ('printf "/srv/demo-repo\\n.git\\nHEAD\\n"; exit 128', "demo-repo", ""),
        ("exit 128", "demo-project", ""),
    ],
)
def test_project_and_branch_come_from_git(
    env, tmp_path, monkeypatch, body, project, branch
) -> None:
    fake_git(tmp_path, monkeypatch, body)
    rec = env.start()
    assert (rec.project, rec.branch) == (project, branch)


def test_a_hanging_git_is_abandoned(env, tmp_path, monkeypatch) -> None:
    fake_git(tmp_path, monkeypatch, "sleep 30")
    began = time.monotonic()
    rec = env.start()
    assert time.monotonic() - began < 2
    assert (rec.project, rec.branch) == ("demo-project", "")
    agents.kill(rec, actor=PERSON)


def test_a_resumed_agent_has_its_session_id_from_the_start(env) -> None:
    assert env.start(resume="sess-1").session_id == "sess-1"
    assert env.start().session_id is None


def fake_mcp(monkeypatch, result) -> None:
    real = importlib.util.find_spec

    def find_spec(name, *args):
        if name != "agentctl_core.mcp.server":
            return real(name, *args)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(importlib.util, "find_spec", find_spec)


@pytest.mark.parametrize("missing", [None, ModuleNotFoundError("agentctl_core.mcp")])
def test_no_mcp_server_is_injected_while_there_is_none(env, monkeypatch, missing) -> None:
    fake_mcp(monkeypatch, missing)
    env.start()
    assert env.harness.launches[0].mcp is None


def test_the_mcp_server_is_injected_when_it_exists(env, monkeypatch) -> None:
    fake_mcp(monkeypatch, object())
    env.start()
    command = [sys.executable, "-P", "-m", "agentctl_core", "mcp"]
    assert env.harness.launches[0].mcp == {"name": "actl", "command": command, "env": {}}


def test_mcp_can_be_switched_off(env, monkeypatch) -> None:
    fake_mcp(monkeypatch, object())
    env.ctx.config = Config({"agents": {"mcp": False}})
    env.start()
    assert env.harness.launches[0].mcp is None


def git(*args: str) -> None:
    identity = ["-c", "user.name=alice", "-c", "user.email=alice@example.com"]
    subprocess.run(["git", *identity, *args], check=True, capture_output=True)


def test_the_git_common_dir_is_recorded(env, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    repo, tree = env.project, tmp_path / "tree"
    assert "git_common" not in env.start().extra
    git("-C", str(repo), "init", "-q", "-b", "main")
    common = os.path.realpath(repo / ".git")
    assert env.start().extra["git_common"] == common  # no commits yet
    git("-C", str(repo), "commit", "-q", "--allow-empty", "-m", "one")
    git("-C", str(repo), "worktree", "add", "-q", "-b", "side", str(tree))
    (repo / "sub").mkdir()
    for cwd, branch in ((repo, "main"), (repo / "sub", "main"), (tree, "side")):
        rec = env.start(cwd=str(cwd))
        assert (rec.extra["git_common"], rec.branch) == (common, branch)
