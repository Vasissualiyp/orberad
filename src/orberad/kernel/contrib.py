from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol


class Contributor(Protocol):
    """Anything with these attributes and register(api). Built-ins are listed in builtin.py; plugins
    are fed into the same list (planned). `requires`/`optional` name owners (plugin ids); core is
    always present."""

    id: str  # unique, e.g. "core.agents", "sample-a"
    owner: str  # "core" or the plugin id; the namespace of the points it defines
    requires: tuple[str, ...]  # owners that must be present and healthy (missing attribute = ())
    optional: tuple[str, ...]  # owners used when present (missing attribute = ())

    def register(self, api: Any) -> None: ...


@dataclass(frozen=True)
class BootEntry:
    id: str
    owner: str
    status: str  # "ok" | "skipped" | "failed"
    reason: str = ""  # why skipped or failed; shown in doctor and Settings


@dataclass(frozen=True)
class Policy:
    role: str = "owner"
    human: bool = False
    rate: str | None = None
    audit: str | None = None
    csrf: bool = True
    body: str = "json"
    max_body: int = 1_048_576
    stream: bool = False
    setup_ok: bool = False
    step_up: bool = False
    own_rate: bool = False  # counts against `rate` only, not against the general "post"
    # False: the audit line keeps field names, ids, numbers and lengths, never a text
    audit_text: bool = True
    audit_target: str | None = None  # the path parameter that names the target, else {ref} or {id}


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    handler: Callable[..., Any]
    policy: Policy
    doc: str = ""


@dataclass(frozen=True)
class CliCommand:
    name: str  # "web", "new", "<plugin>"
    help: str
    target: str  # lazy "package.module:object" with configure(parser) and run(args, out) -> int
    inside_agent: str = "allow"  # "allow" | "refuse"


@dataclass(frozen=True)
class PanelType:
    type: str
    # validate/normalise a panel state; raise ValueError
    check: Callable[[dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class CardField:
    id: str  # stored under card.x.<id>
    fn: Callable[[Any], dict[str, Any] | None]  # fn(Agent) -> small dict; cached by record rev
    budget_ms: int = 20  # over budget: skipped for that card and logged
    # a bus event of the owner ("<owner>.*"): its data["refs"] (all when absent) are computed
    # again and sent as changed cards
    refresh: str | None = None


@dataclass(frozen=True)
class DoctorCheck:
    id: str  # "<owner>.<name>"
    # run() -> {"status": "ok" | "warn" | "fail", "detail": str, "fix": str}; 3 s, only by
    # `orberad doctor`; fix is shown as text, never run
    run: Callable[[], dict[str, Any]]


@dataclass(frozen=True)
class HostField:
    id: str  # stored under HostRow.x.<id>; a plugin's is its id or starts with "<id>."
    fn: Callable[[Any, Any], dict[str, Any] | None]  # fn(HostConf, HostRow) -> small dict
    budget_ms: int = 20  # over budget: skipped for that row and logged


@dataclass(frozen=True)
class LaunchSettings:
    id: str  # "<owner>.<name>"
    kind: str  # the harness kind whose settings file it adds to
    # settings(LaunchSpec) -> top-level keys for the file, or None; only keys the harness names
    # in plugin_settings_keys are kept
    settings: Callable[[Any], dict[str, Any] | None]
    budget_ms: int = 50  # over budget or raising: skipped for that start and logged


@dataclass(frozen=True)
class RefResolver:
    prefix: str  # "job" for "@job:<id>"
    # id -> {"label", "instruction", "text"?}; one with a parameter `target` is also told the agent
    # the message goes to, {"ref", "host"}
    resolve: Callable[..., dict[str, Any]]


@dataclass(frozen=True)
class SettingsSchema:
    owner: str
    scope: str  # "server" | "device"
    schema: dict[str, Any]  # JSON schema object; per property: "default", "x-secret", "x-restart"


@dataclass(frozen=True)
class Worker:
    id: str
    # run(stop: threading.Event); returns when stop is set (loop) or after one pass (every)
    run: Callable[[Any], None]
    every: float | None = None  # seconds between passes; None = run once as a loop
    when: str = "always"  # "always" | "watched" (only while a browser stream is open)


@dataclass(frozen=True)
class McpTool:
    name: str  # "fleet_*" for core, "<plugin>_*" for plugins
    schema: dict[str, Any]  # JSON schema of the arguments
    handler: Callable[[dict[str, Any], Any], dict[str, Any]]  # handler(args, caller: Actor)
    rails: str = "read"  # rails action checked before the handler
    description: str = ""


@dataclass(frozen=True)
class NotifyKind:
    id: str
    title: str
    default: bool = True


@dataclass(frozen=True)
class NotifyChannel:
    id: str
    # send(note, target); a channel can never answer a prompt
    send: Callable[[dict[str, Any], dict[str, Any]], None]
    per_device: bool = False  # one call per device; otherwise one call per note


@dataclass(frozen=True)
class TimelineKind:
    type: str  # "x.<plugin>.<name>"
    fields: dict[str, Any]  # JSON schema of data
    glyph: str = "·"
    retention: str = "normal"  # "short" | "normal" | "long"


# What AssetBundle.permissions may name (Permissions-Policy features).
BROWSER_FEATURES = (
    "accelerometer",
    "camera",
    "display-capture",
    "geolocation",
    "gyroscope",
    "hid",
    "magnetometer",
    "microphone",
    "midi",
    "serial",
    "usb",
    "xr-spatial-tracking",
)


@dataclass(frozen=True)
class AssetBundle:
    owner: str
    directory: str  # absolute path of the files
    entries: tuple[str, ...] = ()  # entry modules relative to directory
    surface: str = "app"  # "app" | "login" | "<plugin page id>"
    css: tuple[str, ...] = ()
    precache: bool = False
    permissions: tuple[str, ...] = ()  # browser features the page of the surface may use


@dataclass(frozen=True)
class AgentAction:
    id: str
    label: str
    applies: Callable[[Any], bool]  # applies(Card)
    run: Callable[[Any, Any], dict[str, Any]]  # run(Card, Actor) on the server
    rails: str = "send"
    zone: str | None = None


@dataclass(frozen=True)
class NodeOp:
    op: str
    handler: Callable[[dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class ProjectSource:
    id: str
    list: Callable[[str], list[dict[str, Any]]]  # list(host) -> [{"name", "path"}]


@dataclass(frozen=True)
class GroupRule:
    type: str
    match: Callable[[Any, dict[str, Any]], bool]  # match(Agent, rule)
    schema: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AttachOpener:
    id: str
    command: Callable[[Any], list[str]]  # command(Agent) -> argv


@dataclass(frozen=True)
class FilterField:
    name: str  # "host:", "kind:", ...
    values: Callable[[], list[str]] | None = None


@dataclass(frozen=True)
class Theme:
    id: str
    label: str
    css: str  # path relative to the owner's asset bundle
    kind: str = "scheme"  # "scheme" (brightness: light, dark) | "look" (a design)
    extra: tuple[str, ...] = ()  # look: more files for both brightnesses, after css
    light: tuple[str, ...] = ()  # look: files only while the page is light
    dark: tuple[str, ...] = ()  # look: files only while the page is dark


@dataclass(frozen=True)
class StartSource:
    id: str
    label: str
    options: Callable[[dict[str, Any]], list[dict[str, Any]]]


@dataclass(frozen=True)
class GroupField:
    id: str  # stored under group.x.<id>
    schema: dict[str, Any]


@dataclass(frozen=True)
class SseEvent:
    name: str  # bus event name "<plugin>.<name>"; sent to browsers as "x.<plugin>.<name>"
    scope: str = "all"  # "all" | "watched" (only streams watching event.scope)
    # event -> frame data (None = drop)
    project: Callable[[Any], dict[str, Any] | None] | None = None
    role: str = "viewer"  # "viewer" | "owner" (only streams of owner devices)


@dataclass(frozen=True)
class PersonChannel:
    id: str  # "<plugin>.<name>": a chat through which the owner reads and answers prompts
    title: str  # shown on the Devices page and in notes


@dataclass(frozen=True)
class RateCategory:
    name: str
    per_minute: int


class Transport(Protocol):
    id: str

    def run(
        self, host: Any, argv: list[str], *, input: bytes | None = None, timeout: float = 20.0
    ) -> tuple[int, bytes, bytes]: ...


# (name, item type or None for JS-only/duck-typed items, key)
CORE_POINTS: tuple[tuple[str, type | None, str | tuple[str, ...] | None], ...] = (
    ("core.routes", Route, ("method", "path")),
    ("core.cli", CliCommand, "name"),
    ("core.panel_types", PanelType, "type"),
    ("core.card_fields", CardField, "id"),
    ("core.launch_settings", LaunchSettings, "id"),
    ("core.host_fields", HostField, "id"),
    ("core.doctor_checks", DoctorCheck, "id"),
    ("core.refs", RefResolver, "prefix"),
    ("core.settings", SettingsSchema, ("owner", "scope")),
    ("core.workers", Worker, "id"),
    ("core.mcp_tools", McpTool, "name"),
    ("core.notify_kinds", NotifyKind, "id"),
    ("core.notify_channels", NotifyChannel, "id"),
    ("core.timeline_kinds", TimelineKind, "type"),
    ("core.assets", AssetBundle, ("owner", "surface")),
    ("core.agent_actions", AgentAction, "id"),
    ("core.node_ops", NodeOp, "op"),
    ("core.harnesses", None, "id"),
    ("core.transports", None, "id"),
    ("core.project_sources", ProjectSource, "id"),
    ("core.group_rules", GroupRule, "type"),
    ("core.attach_openers", AttachOpener, "id"),
    ("core.filter_fields", FilterField, "name"),
    ("core.themes", Theme, "id"),
    ("core.start_sources", StartSource, "id"),
    ("core.login_providers", None, "id"),
    ("core.group_fields", GroupField, "id"),
    ("core.sse_events", SseEvent, "name"),
    ("core.rate_limits", RateCategory, "name"),
    ("core.person_channels", PersonChannel, "id"),
)
