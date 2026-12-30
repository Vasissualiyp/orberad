from __future__ import annotations


class OrberadError(Exception):
    """Base of every error the base raises on purpose. `code` is a stable token for programs."""

    code = "error"


class ConfigError(OrberadError):
    code = "config"

    def __init__(self, file: str, line: int | None, message: str) -> None:
        super().__init__(f"{file}:{line or '?'}: {message}")
        self.file, self.line, self.message = file, line, message


class StoreError(OrberadError):
    code = "store"


class NoHome(OrberadError):
    """HOME is needed and not set: the password database is never asked for one."""

    code = "no_home"


class Conflict(StoreError):
    """expect_rev did not match; `current` is the revision on disk, or the current value itself
    (a JSON object, or None when it is gone) where the caller needs it to merge."""

    code = "conflict"

    def __init__(self, current: int | dict | None, message: str = "changed elsewhere") -> None:
        super().__init__(message)
        self.current = current


class StoreVersionError(StoreError):
    """The file was written by a newer program (its `v` is higher than this code knows)."""

    code = "store_version"


class PointError(OrberadError):
    code = "point"


class FrozenError(PointError):
    code = "frozen"


class BootError(OrberadError):
    code = "boot"


class ServiceMissing(OrberadError):
    code = "service_missing"


class NotFound(OrberadError):
    code = "not_found"


class Ambiguous(NotFound):
    code = "ambiguous"

    def __init__(self, message: str, candidates: tuple[str, ...]) -> None:
        super().__init__(message)
        self.candidates = candidates


class Refused(OrberadError):
    """A rail refused an action. `code` is one of REFUSED_CODES; `text` is shown to people."""

    def __init__(self, code: str, text: str, **extra: object) -> None:
        super().__init__(text)
        self.code, self.text, self.extra = code, text, dict(extra)


def bad_request(text: str) -> Refused:  # the core's own; a plugin raises Refused
    return Refused("bad_request", text)


class TmuxError(OrberadError):
    code = "tmux"


class HarnessError(OrberadError):
    code = "harness"


class Denied(OrberadError):
    """Login or session refusal. `code` goes to the audit log only; people see a generic text."""

    def __init__(self, code: str) -> None:
        super().__init__("not allowed")
        self.code = code


class RateLimited(OrberadError):
    code = "rate"

    def __init__(self, retry_after: int) -> None:
        super().__init__(f"too many requests, retry in {retry_after} s")
        self.retry_after = retry_after


# code -> (HTTP status, CLI exit code)
REFUSED_CODES: dict[str, tuple[int, int]] = {
    "bad_request": (400, 2),
    "confirm_required": (400, 3),
    "human_only": (403, 3),
    "inside_agent": (403, 3),
    "viewer": (403, 3),
    "not_yours": (403, 3),
    "stale": (409, 5),
    "dead": (409, 3),
    "alive": (409, 3),
    "permission_pending": (409, 3),
    "subagent": (409, 3),
    "busy": (409, 3),
    "denied_model": (400, 3),
    "unsupported": (501, 3),
    "host_down": (502, 3),
    "planned": (501, 3),
    "step_up": (403, 3),
    "last_method": (409, 3),
    "hop_limit": (403, 3),
    "plugin_conflict": (409, 3),
    "missing_prereq": (409, 3),
    "dependants": (409, 3),
    "trial_failed": (409, 3),
    "unsafe_source": (400, 2),
    "notice_changed": (409, 5),
    "git": (502, 3),
    "python_deps": (409, 3),
    "too_large": (413, 3),
}
