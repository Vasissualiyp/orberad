"""Start an agent: a record, its launch files and a window on the program's tmux server."""

from __future__ import annotations

import contextlib
import importlib.util
import os
import re
import shlex
import shutil
import signal
import subprocess
import threading
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

from agentctl_core.agents import gitx, launchsettings, rails, records, startcap, worktree
from agentctl_core.agents.choices import remember
from agentctl_core.agents.models import resolve as resolve_model
from agentctl_core.agents.names import assign as assign_name
from agentctl_core.agents.names import check as check_name
from agentctl_core.agents.send import clean_text
from agentctl_core.harness import registry
from agentctl_core.harness.base import Harness
from agentctl_core.harness.common import words
from agentctl_core.kernel import selfcmd
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import HarnessError, Refused
from agentctl_core.kernel.paths import expand_user
from agentctl_core.kernel.text import cap, one_line
from agentctl_core.model import ids, state
from agentctl_core.model.types import Actor, Agent, Launch, LaunchSpec, StartSpec
from agentctl_core.tmux.panes import PaneInfo

# -P: the hook runs in the agent's directory, whose files must not shadow Python modules.
HOOK_ARGV = tuple(selfcmd.module_argv("agentctl_core.hook"))
GIT_TIMEOUT_S = 0.5
# The kernel takes no single argument over 128 KB, and a harness gets its prompt as one.
MAX_PROMPT_BYTES = 100_000
LAUNCH_SCRIPT = "launch.sh"
PRETRUST = "pretrust"  # in the run directory: the watcher may answer the trust dialog
PRETRUST_KEY = "harness.claude.pretrust"
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
XDG = ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME")


def admit(actor: Actor) -> None:
    """Every start passes here exactly once, a revive too, after all its checks: the one place
    for limits on starting, so that a refused start does not count."""
    rails.check(actor, "start", None)
    startcap.take(actor)


TOOLS = ("all", "read")  # StartSpec.tools


def start(spec: StartSpec) -> Agent:
    """Start an agent and return its record. A start that fails leaves nothing behind."""
    rails.check(spec.actor, "start", None)
    rails.check_labels(spec)
    spec = rails.start_tools(spec)
    ctx = records.context()
    harness = registry.get(spec.kind)
    cwd = _check(spec, harness, ctx.host)
    prompt = _clean_prompt(spec.prompt)
    spec = replace(spec, model=resolve_model(spec.kind, spec.model))
    key = ids.new_key(spec.kind)
    named = _name(spec, ctx, key, cwd)
    origin, tree, branch = cwd, None, ""
    if spec.worktree is not None:
        branch = worktree.branch_for(spec.worktree or named.get("name") or key[-8:])
        cwd = tree = worktree.create(cwd, branch)
    run_dir = ctx.paths.agent_run_dir(key)
    try:
        admit(spec.actor)  # after every check, a worktree made is taken back when it refuses
        ctx.paths.ensure()
        run_dir.mkdir(mode=0o700)
        rec = _record(spec, ctx, key, cwd=origin, prompt=prompt, run_dir=run_dir)
        if tree:  # project and git_common are the repository's, not the worktree's
            rec = replace(rec, cwd=tree, branch=branch, refs={**rec.refs, "worktree": branch})
        rec = ctx.store.create(state.merge(rec, named))
        if spec.kind == "claude" and rails.person(spec.actor) and ctx.config.get(PRETRUST_KEY):
            (run_dir / PRETRUST).touch(mode=0o600)
        rec = _launch(spec, ctx, harness, rec, prompt)
    except BaseException:
        with contextlib.suppress(Exception):  # the first error is the one to report
            ctx.store.remove(key)
        shutil.rmtree(run_dir, ignore_errors=True)
        if tree:
            with contextlib.suppress(Exception):
                worktree.remove(origin, tree)
        raise
    with contextlib.suppress(Exception):  # a recent-directory list is a convenience
        remember(origin)
    return rec


def _name(spec: StartSpec, ctx: records.Context, key: str, cwd: str) -> dict[str, Any]:
    """The record's name fields: the given name checked, else one assigned."""
    old = records.fetch(spec.successor_of) if spec.successor_of else None
    if spec.name is not None:
        return {"name": check_name(spec.name, ctx.store.all())}
    new = Agent(key=key, host=ctx.host, kind=spec.kind, cwd=cwd, session_id=spec.resume)
    return assign_name(new, successor_of=old)


def _check(spec: StartSpec, harness: Harness, host: str) -> str:
    """Refuse what cannot be started; returns the resolved working directory."""
    if spec.host not in (None, host):
        raise Refused("unsupported", "other machines are planned")
    if spec.join_project or spec.group:
        raise Refused("planned", "groups and projects are planned")
    if spec.resume and spec.worktree is not None:
        raise Refused("bad_request", "a resumed session keeps its directory")
    if spec.resume and "resume" not in harness.caps:
        raise Refused("unsupported", f"{harness.label} cannot resume a session")
    _check_tools(spec.tools, harness, spec.args, by=spec.actor.agent)
    expanded = expand_user(spec.cwd)
    if not os.path.isabs(expanded) or not os.path.isdir(expanded):
        raise Refused("bad_request", f"not a directory: {spec.cwd!r}")
    return os.path.realpath(expanded)


def _check_tools(
    tools: str,
    harness: Harness,
    args: tuple[str, ...] = (),
    settings: Mapping[str, Any] = {},
    by: str | None = None,
) -> None:
    """Refuse "read" where the harness cannot promise it, or where `args` or the harness's
    config (`settings`) name its own tool or permission flags, which could give back what
    "read" takes away."""
    if tools not in TOOLS:
        raise Refused("bad_request", f"tools must be one of {', '.join(TOOLS)}")
    if tools == "all":
        return
    if "read_only" not in harness.caps:
        why = f" (agents that {by} starts get no more tools than it has)" if by else ""
        raise Refused("bad_request", f"{harness.label} cannot start with reading tools only{why}")
    flags = getattr(harness, "tool_flags", frozenset())
    named = [a for a in args if a.split("=", 1)[0] in flags]
    if named:
        raise Refused("bad_request", f"reading tools only cannot go with {', '.join(named)}")
    for key in ("command", "args"):
        found = [a for a in words(settings, harness.id, key, []) if a.split("=", 1)[0] in flags]
        if found:
            where = f"harness.{harness.id}.{key}"
            raise Refused("bad_request", f"reading tools only cannot go with {found[0]} in {where}")


def _clean_prompt(prompt: str | None) -> str | None:
    if prompt is None or not prompt.strip():
        return None
    prompt = clean_text(prompt)
    if len(prompt.encode()) > MAX_PROMPT_BYTES:
        raise Refused("bad_request", f"first prompt longer than {MAX_PROMPT_BYTES} bytes")
    return prompt


def _record(
    spec: StartSpec, ctx: records.Context, key: str, *, cwd: str, prompt: str | None, run_dir: Path
) -> Agent:
    now = iso(clock=ctx.clock)
    project, branch, git_common = _git_info(cwd)
    return Agent(
        key=key,
        host=ctx.host,
        kind=spec.kind,
        state="working" if prompt else "idle",
        state_since=now,
        source="start",
        origin=spec.origin,
        refs=dict(spec.refs),
        spawned_by=spec.actor.agent,
        started_by=rails.started_by(spec.actor),
        tools=spec.tools,
        cwd=cwd,
        project=project,
        branch=branch,
        model=spec.model,
        session_id=spec.resume,
        run_dir=str(run_dir),
        started_at=now,
        last_event_at=now,
        task=one_line(prompt, 80),
        last_prompt=cap(prompt, 500)[0],
        x=dict(spec.x),
        extra={"git_common": git_common} if git_common else {},
    )


def environment(spec: StartSpec, ctx: records.Context, key: str) -> dict[str, str]:
    """A tmux window inherits the server's environment, so everything is passed explicitly."""
    env = {"ACTL_AGENT": key, "ACTL_HOST_NAME": ctx.host}
    if ctx.paths.home is not None:
        env["ACTL_HOME"] = os.path.abspath(ctx.paths.home)
    env.update({name: os.environ[name] for name in XDG if os.environ.get(name)})
    env.update(ctx.config.get("agents.env", {}))
    env.update(spec.env)
    return env


def _mcp_server(ctx: records.Context) -> dict[str, Any] | None:
    """The fleet's MCP server, injected into the agent when there is one to run."""
    if not ctx.config.get("agents.mcp", True):
        return None
    try:
        found = importlib.util.find_spec("agentctl_core.mcp.server")
    except ModuleNotFoundError:  # no agentctl_core.mcp package
        return None
    if found is None:
        return None
    return {"name": "actl", "command": selfcmd.actl_argv("mcp"), "env": {}}


def _launch(
    spec: StartSpec, ctx: records.Context, harness: Harness, rec: Agent, prompt: str | None
) -> Agent:
    server, pane = open_window(
        ctx,
        harness,
        rec,
        env=environment(spec, ctx, rec.key),
        session=spec.tmux_session,
        prompt=prompt,
        model=spec.model,
        resume=spec.resume,
        args=tuple(spec.args),
    )
    try:
        fields = {"tmux": pane.loc(server.socket), "pid": pane.pane_pid}
        return ctx.store.set_fields(rec.key, fields, source="start")
    except BaseException:
        with contextlib.suppress(Exception):
            server.kill_pane(pane.pane_id)
        raise


def open_window(
    ctx: records.Context,
    harness: Harness,
    rec: Agent,
    *,
    env: Mapping[str, str],
    session: str | None,
    prompt: str | None = None,
    model: str | None = None,
    resume: str | None = None,
    args: tuple[str, ...] = (),
    again: bool = False,
) -> tuple[Any, PaneInfo]:
    """Run the harness for the record in a new window; returns the tmux server and the pane.
    With `again` the launch files of an earlier start of this record are replaced."""
    # Hooks, so agents, report both, and a harness could take "--flag" for an option of its own.
    if any(value and value.startswith("-") for value in (resume, model)):
        raise Refused("bad_request", "a session id or a model cannot start with a dash")
    launch_spec = LaunchSpec(
        key=rec.key,
        ref=ids.ref(rec.host, rec.key),
        kind=rec.kind,
        cwd=rec.cwd,
        run_dir=rec.run_dir or "",
        hook_argv=HOOK_ARGV,
        env={**env, "ACTL_AGENT": rec.key},
        prompt=prompt,
        model=model,
        resume=resume,
        args=args,
        mcp=_mcp_server(ctx),
        settings=dict(ctx.config.section(f"harness.{rec.kind}")),
        tools=rec.tools,
    )
    # a revive never starts with more than the record says
    _check_tools(rec.tools, harness, args, launch_spec.settings)
    launch_spec = replace(launch_spec, plugin_settings=launchsettings.collect(harness, launch_spec))
    launch = harness.launch(launch_spec)
    if prompt and not launch.prompt_in_argv:
        raise HarnessError(f"{harness.label} cannot take a first prompt")
    # exported by the script, never given to tmux: a command line is visible to every user, and
    # the values may be secrets. The key is the agent's identity: nothing overrides it.
    exports = {**launch_spec.env, **launch.env, "ACTL_AGENT": rec.key}
    command = write_launch(Path(launch_spec.run_dir), launch, env=exports, again=again)
    name = Path(rec.cwd).name or "root"
    server = ctx.tmux()
    pane = server.new_window(
        session or f"actl-{rec.project or name}",
        rec.cwd,
        command,
        env={},
        name=launch.window_name or f"{rec.kind}:{name}",
    )
    return server, pane


def write_launch(
    run_dir: Path, launch: Launch, *, env: Mapping[str, str] | None = None, again: bool = False
) -> tuple[str, ...]:
    """Write the launch files and a script that becomes the harness; returns how to run it.

    The script keeps a long prompt out of the tmux command, whose size is limited, and out of
    reach of any shell the user configured. `exec` makes the pane's process the harness.
    """
    root = run_dir.resolve()
    lines = []
    for name, value in (env or {}).items():
        if not ENV_NAME.fullmatch(name):
            raise HarnessError(f"invalid environment variable name: {name!r}")
        lines.append(f"export {name}={shlex.quote(value)}\n")
    lines.append(f"exec {shlex.join(launch.argv)}\n")
    try:
        script = "".join(lines).encode("utf-8", "surrogateescape")
    except UnicodeEncodeError as error:
        raise HarnessError(f"launch argument is not text: {error.reason}") from None
    if not launch.argv or b"\0" in script:
        raise HarnessError("launch command is empty or holds a NUL character")
    targets = [(root / LAUNCH_SCRIPT, script)]
    for relative, text in launch.files.items():
        path = Path(relative)
        target = (root / path).resolve()
        if path.is_absolute() or ".." in path.parts or root not in target.parents:
            raise HarnessError(f"launch file escapes the run directory: {relative!r}")
        if target == root / LAUNCH_SCRIPT:
            raise HarnessError(f"launch file name is reserved: {relative!r}")
        targets.append((target, text.encode()))
    for target, content in targets:
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if again:
            target.unlink(missing_ok=True)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
    return ("/bin/sh", str(root / LAUNCH_SCRIPT))


def _run_capped(argv: list[str], timeout: float) -> tuple[int, str] | None:
    """(returncode, stdout) of argv, or None when it did not finish within `timeout` seconds.

    Unlike subprocess.run the killed child is not waited for: git on a stalled network mount
    sits in uninterruptible I/O for a long time after the kill.
    """
    try:
        process = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
            env=gitx.environment(),
            start_new_session=True,
        )
    except OSError:
        return None
    out: list[str] = []
    reader = threading.Thread(target=lambda: out.append(process.communicate()[0]), daemon=True)
    reader.start()
    reader.join(timeout)
    if reader.is_alive():
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
        return None
    return process.returncode, out[0] if out else ""


def _git_info(cwd: str) -> tuple[str, str, str | None]:
    """(project, branch, git common dir) from one git process; outside a repository the
    directory's own name, "" and None."""
    argv = ["git", "-C", cwd, *gitx.SAFE, "rev-parse"]
    argv += ["--show-toplevel", "--git-common-dir", "--abbrev-ref", "HEAD"]
    result = _run_capped(argv, GIT_TIMEOUT_S)
    project, branch, common = Path(cwd).name, "", None
    if result is not None:
        code, lines = result[0], result[1].splitlines()
        # the first two are also printed by a repository without commits
        if len(lines) > 1 and os.path.isabs(lines[0]):
            project = Path(lines[0]).name
            common = os.path.realpath(os.path.join(cwd, lines[1]))  # may be relative to cwd
            if code == 0 and len(lines) > 2 and lines[2] != "HEAD":
                branch = lines[2]
    return project, branch, common
