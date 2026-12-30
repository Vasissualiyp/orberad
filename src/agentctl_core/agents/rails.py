"""Who may do what to an agent, and whether this process is itself an agent."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from agentctl_core.agents import records
from agentctl_core.kernel import config as configuration
from agentctl_core.kernel import plugincode
from agentctl_core.kernel.errors import ActlError, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.model import ids
from agentctl_core.model.types import Actor, Agent, StartSpec

ACTIONS = frozenset(
    {
        "read",
        "start",
        "send",
        "send_force",
        "answer",
        "kill",
        "delete",
        "mark",
        "seen",
        "pin",
        "label",
        "name",
        "dismiss",
        "model",
        "handoff",
        "duplicate",
        "revive",
        "upload",
        "continue",
        "outbox_publish",
    }
)
NEEDS_HUMAN = frozenset({"send_force", "answer"})
# besides a person, the agent that started the one acted on
FOR_SPAWNER = frozenset({"kill", "delete"})
NOT_FOR_SUBAGENTS = frozenset(
    {
        *("send", "send_force", "answer", "kill", "model"),
        *("handoff", "duplicate", "revive", "delete"),
        *("upload", "continue", "outbox_publish"),
    }
)
NOT_FOR_DEAD = frozenset(
    {"send", "send_force", "answer", "kill", "mark", "model", "upload", "continue"}
)
# a record found on a tmux server that is not ours (origin "discovered") is only looked at
NOT_FOR_DISCOVERED = frozenset(
    {"send", "send_force", "answer", "kill", "model", "handoff", "continue"}
)
NEEDS_DEAD = frozenset({"revive", "delete"})

HARNESSES = ("claude", "codex", "opencode")
SCRIPT_HOSTS = frozenset({"node", "nodejs", "bun"})
UNKNOWN = "unknown"
# the origins core itself gives; an agent gives no other, and no refs
AGENT_ORIGINS = frozenset({"user", "mcp", "web", "handoff", "duplicate"})
ANCESTORS = 8
# the live taps (agents.taps fills it) -> whether an answer has taken it
TAPS: dict = {}


def check(
    actor: Actor,
    action: str,
    rec: Agent | None,
    expect_since: str | None = None,
    *,
    tap: object = None,
) -> None:
    """Raise Refused unless `actor` may do `action` to `rec` as the person last saw it. `tap`
    lets a plugin's channel answer the one prompt it was made for, and nothing else."""
    if action not in ACTIONS:
        raise Refused("bad_request", f"unknown action {action!r}")
    if actor.role != "owner" and action != "read":
        raise Refused("viewer", "a viewer can only look")
    _check_human(actor, action, rec, tap)
    if action == "answer" and not expect_since:
        raise Refused("bad_request", "an answer must name the state it answers")
    if rec is None:
        return
    if expect_since is not None and expect_since != rec.state_since:
        raise Refused(
            "stale",
            "the agent has moved on since you looked",
            state=rec.state,
            state_since=rec.state_since,
        )
    if rec.parent and action in NOT_FOR_SUBAGENTS:
        raise Refused("subagent", "a subagent is controlled through the agent that owns it")
    if rec.origin == "discovered" and action in NOT_FOR_DISCOVERED:
        raise Refused("unsupported", "this agent runs on a tmux server actl does not own")
    if action == "outbox_publish":
        _check_outbox(actor, rec)
    named_by_agent = action == "name" and actor.agent and not person(actor)
    # "unknown" is nobody: it is not the "unknown" that started another agent
    mine = actor.agent != UNKNOWN and actor.agent in (_ref(rec), rec.spawned_by)
    if named_by_agent and not mine:
        text = "an agent names only itself and agents it started"
        raise Refused("inside_agent", text, by_ref=True)
    if rec.state == "dead" and action in NOT_FOR_DEAD:
        raise Refused("dead", "the agent is dead")
    if rec.state != "dead" and action in NEEDS_DEAD:
        raise Refused("alive", "the agent is still running; stop it first")


def _relayed(actor: Actor) -> bool:
    """Whether another machine says who acts. Here that is a command line, `actl node call`, which
    any process can run with any request."""
    return (actor.via or "").startswith("node:")


def started_by(actor: Actor) -> str:
    """What the record says of who started it (contract 8.4), from the acting actor only."""
    if actor.surface.startswith("plugin:") and not _relayed(actor):
        return actor.surface
    if actor.agent:
        return UNKNOWN if actor.agent == UNKNOWN else "agent"
    if actor.surface == "cli" or _relayed(actor):
        return "cli"  # not seen inside an agent, which is not proof of a person
    if actor.surface == "web" and actor.human and actor.device:
        return "person"
    return UNKNOWN


def check_labels(spec: StartSpec) -> None:
    """Refuse an agent that puts an origin or refs on what it starts: plugins read them. A
    plugin acting for an agent keeps its own namespace, and refs no installed plugin holds.
    The machine that relays a start has checked it: only there is the plugin's code seen."""
    if not spec.actor.agent or _relayed(spec.actor):
        return
    code = plugincode.acting(spec.actor.surface)
    wrong = [
        f"ref {key!r}"
        for key in spec.refs
        if not code or plugincode.owner(key, code) not in (None, *code)
    ]
    if spec.origin not in AGENT_ORIGINS and plugincode.owner(spec.origin, code) not in code:
        wrong.insert(0, f"origin {spec.origin!r}")
    if wrong:
        text = (
            f"an agent cannot set the {wrong[0]} of what it starts: leave it out, or let a plugin "
            "or a command line outside any agent start it"
        )
        raise Refused("inside_agent", text)


def person(actor: Actor) -> bool:
    """Whether a person acts: a plugin surface never is one."""
    return actor.human and not actor.surface.startswith("plugin:")


def _check_human(actor: Actor, action: str, rec: Agent | None, tap: object) -> None:
    if person(actor) or action not in NEEDS_HUMAN | FOR_SPAWNER:
        return
    tapped = action == "answer" and tap is not None and rec is not None and actor.agent is None
    if tapped and tap_holds(tap, _ref(rec)):
        return
    if (
        action in FOR_SPAWNER
        and rec is not None
        and actor.agent not in (None, UNKNOWN)
        and actor.agent == rec.spawned_by
    ):
        return
    if actor.agent:
        # by_ref: another agent might have done it, which `node.serve` explains to an unseen one
        which = {"by_ref": True} if action in FOR_SPAWNER else {}
        raise Refused("inside_agent", "an agent cannot do this; ask the person", **which)
    raise Refused("human_only", "only a person can do this")


def tap_holds(tap: object, ref: str) -> bool:
    """A live tap, by identity, for `ref`, whose chat may still answer."""
    found = next((live for live in list(TAPS) if live is tap), None)
    return found is not None and found.ref == ref and found.still() is True


def _check_outbox(actor: Actor, rec: Agent) -> None:
    """An agent publishes into its own outbox only; otherwise a person names the agent."""
    if actor.agent is None:
        if not person(actor):
            raise Refused("human_only", "only a person can do this")
    elif actor.agent != _ref(rec):
        text = "an agent can publish into its own outbox only"
        raise Refused("inside_agent", text, by_ref=True)


def _ref(rec: Agent) -> str:
    return ids.ref(rec.host, rec.key)


SSH_LEVELS = 20  # how far above a request its sshd may be
CHAIN_MAX = 1000  # a harness is looked for up to here
WHOLE_MAP = ["0", "0", "4294967295"]  # the uid map of the first user namespace


def relay_state(pid: int | None = None, *, proc: Path = Path("/proc")) -> str:
    """What is above this process, for a request that says a person sent it (needs /proc):
    "ssh" (a root-owned sshd, and no known harness between: an agent may run in a login shell),
    else why not: "no_proc", "namespace" (in a user namespace of somebody's own, "root" proves
    nothing), "agent", "sshd_user", "tailscale" or "none"."""
    found = "none"
    try:
        if (proc / "self" / "uid_map").read_text().split() != WHOLE_MAP:
            return "namespace"
        pid = os.getppid() if pid is None else pid
        for level in range(CHAIN_MAX):
            if pid <= 1:
                return found
            lines = (proc / str(pid) / "status").read_text(errors="replace").splitlines()
            status = dict(line.split(":", 1) for line in lines if ":" in line)
            name, root = status["Name"].strip(), status["Uid"].split() == ["0"] * 4
            if name.startswith("sshd"):
                if root and level < SSH_LEVELS:
                    return "ssh"
                found = found if root else "sshd_user"
            elif name == "tailscaled" and root and found == "none":
                found = "tailscale"
            argv = (proc / str(pid) / "cmdline").read_bytes().decode(errors="replace")
            if _is_harness(argv.split("\0")):
                return "agent"
            pid = int(status["PPid"])
    except (OSError, KeyError, ValueError):
        return "no_proc"
    return "agent"  # too long a chain to rule one out


def over_ssh(pid: int | None = None, *, proc: Path = Path("/proc")) -> bool:
    return relay_state(pid, proc=proc) == "ssh"


def accepts_relayed() -> bool:
    """`[fleet] accept_relayed_people`, from the config files of this machine and nowhere else."""
    config = configuration.load(Paths.from_env())
    return config.get("fleet.accept_relayed_people", False) is True


def believed(state: str) -> bool:
    """Whether a request of another machine is believed when it says that a person or a certain
    agent sent it, with `relay_state()` as it is here. The setting never makes an agent's request
    a person's."""
    return state == "ssh" or (state != "agent" and accepts_relayed())


RELAY_WHY = {
    "no_proc": "this machine cannot read in /proc what is above the request",
    "namespace": "the request runs in a user namespace of its own, where root proves nothing",
    "agent": "a coding agent is above the request",
    "sshd_user": "the sshd above the request does not run as root",
    "tailscale": "the request came through Tailscale SSH and not through a root-owned sshd",
    "none": "there is no root-owned sshd above the request",
}
RELAY_WAY_OUT = (
    "Run `actl doctor` there; if you accept what it gives up, set [fleet] "
    "accept_relayed_people = true in its config.toml."
)
AGENT_WAY_OUT = "Reach it by a login that no agent runs; no setting changes this."


def relay_refusal(host: str, state: str, *, agent: bool = False) -> str:
    """Why `host` does not believe that a person sent a request, or the agent it names, and what
    to do about it."""
    way_out = AGENT_WAY_OUT if state == "agent" else RELAY_WAY_OUT
    who = "which agent" if agent else "that a person"
    return f"{host} cannot tell {who} sent this: {RELAY_WHY[state]}. {way_out}"


def cli_actor(
    env: Mapping[str, str] | None = None, pid: int | None = None, *, proc: Path = Path("/proc")
) -> Actor:
    """The actor of a command line: a person, unless an agent is running it."""
    agent = inside_agent(env, pid, proc=proc)
    return Actor("cli", human=agent is None, agent=agent)


def inside_agent(
    env: Mapping[str, str] | None = None, pid: int | None = None, *, proc: Path = Path("/proc")
) -> str | None:
    """The ref of the agent this process runs in, "unknown" for one not started here, or None."""
    values = os.environ if env is None else env
    key = values.get("ACTL_AGENT")
    if key is None:
        if not _under_harness(os.getpid() if pid is None else pid, proc):
            return None
        return UNKNOWN
    if not ids.valid_key(key):
        return UNKNOWN
    host = records.context().host if env is None else ids.own_host(env=env)
    return ids.ref(host, key)


def _under_harness(pid: int, proc: Path) -> bool:
    """Whether the process or one of its ancestors is a known harness (needs /proc)."""
    for _ in range(ANCESTORS):
        if pid <= 1:
            break
        try:
            cmdline = (proc / str(pid) / "cmdline").read_bytes()
            stat = (proc / str(pid) / "stat").read_text(errors="replace")
            parent = int(stat.rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
        if _is_harness(cmdline.decode(errors="replace").split("\0")):
            return True
        pid = parent
    return False


def _is_harness(argv: list[str]) -> bool:
    if not argv or not argv[0]:
        return False
    program = Path(argv[0].split()[0]).name.lower().lstrip(".")
    if program.removesuffix("-wrapped") in HARNESSES:
        return True
    if program not in SCRIPT_HOSTS:
        return False
    script = next((arg for arg in argv[1:] if arg and not arg.startswith("-")), "")
    return any(re.search(rf"(?:^|[/@]){kind}(?:[-./]|$)", script) for kind in HARNESSES)


def start_tools(spec: StartSpec) -> StartSpec:
    """A start asked for by an agent whose record says tools "read" is itself "read": through
    MCP, the command line inside an agent, duplicate and handoff alike. Run before a start is
    sent to another machine, which does not have the caller's record; a caller whose record is
    not found here changes nothing."""
    return replace(spec, tools="read") if caller_reads(spec.actor) else spec


def caller_reads(actor: Actor) -> bool:
    """Whether `actor` is an agent whose record here says tools "read"; False when not found."""
    if not actor.agent:
        return False
    try:
        return records.fetch(actor.agent).tools == "read"
    except ActlError:
        return False


def check_remote_tools(actor: Actor, rec: Agent) -> None:
    """A duplicate or handoff on another machine, asked by an agent with reading tools only, of
    an agent with more: refused here, as the far machine cannot look the caller up. A record
    without `tools` (an older machine) has every tool."""
    if rec.tools != "read" and caller_reads(actor):
        text = "an agent with reading tools only cannot copy an agent with more on another machine"
        raise Refused("bad_request", text)
