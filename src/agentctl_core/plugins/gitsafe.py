"""The only place the plugin framework runs git: fetching and reading.

What a repository holds is untrusted, and nothing in it may run before the person agrees. So
there is never a checkout (no hook, content filter, LFS or attribute runs): `gittree` writes
trees from git objects, after every name and size was checked.

As `agents.gitx` (which this package may not import) does for an agent's repository, the file-system
monitor, hooks and lazy fetching are off; filters need a checkout or `status`, and neither happens.
Our bare repository's configuration is also rewritten before each fetch.
"""

from __future__ import annotations

import contextlib
import os
import re
import selectors
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import ActlError
from agentctl_core.plugins.gitsource import MAX_URL, Source, parse_source, redact_url

# What a source is lives in gitsource.py; callers of git find these here too.
__all__ = ["MAX_URL", "Source", "parse_source", "redact_url"]

MAX_REPO = 200 * 1024 * 1024
MAX_OUT = 64 * 1024 * 1024
MAX_ERRORS = 1024 * 1024  # a server's messages go to a file of ours
FETCHED = "refs/actl/fetched"
_CONFIG = "[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = true\n"
# They choose another repository, inject configuration or (ALLOW_PROTOCOL) replace the rules.
_DROPPED = frozenset(
    [
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_COMMON_DIR",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_NAMESPACE",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_CONFIG_PARAMETERS",
        "GIT_ALLOW_PROTOCOL",
    ]
)
# A named protocol rule beats the general one, and the person's configuration may hold some;
# an https server may redirect to any protocol that is allowed (curl's ftp ones too).
_SETTINGS = f"""protocol.allow=never protocol.https.allow=always protocol.ssh.allow=always
    protocol.http.allow=never protocol.git.allow=never protocol.ext.allow=never
    protocol.ftp.allow=never protocol.ftps.allow=never
    core.hooksPath={os.devnull} core.fsmonitor=false core.symlinks=false submodule.recurse=false
    fetch.recurseSubmodules=false transfer.fsckObjects=true credential.interactive=false
    init.defaultRefFormat=files""".split()


_COMMIT = re.compile(r"[0-9a-f]{40}")
# The server is a stranger's: none of the person's agent or forwardings of `Host *` reach it.
_SSH_OPTIONS = (
    "-o BatchMode=yes -o ForwardAgent=no -o ForwardX11=no -o ClearAllForwardings=yes"
    " -o PermitLocalCommand=no"
)


class GitError(ActlError):
    code = "git"


class _TooLarge(GitError):
    pass


def shown(text: str, limit: int = 200) -> str:
    """A repository's words for a terminal: no escape, newline or direction override."""
    return "".join(c if c.isprintable() else "?" for c in text)[:limit]


def _environment() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _DROPPED}
    askpass = env.get("GIT_ASKPASS")
    if askpass is not None and not shutil.which(askpass):
        del env["GIT_ASKPASS"]
    return env | {
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_PROTOCOL_FROM_USER": "0",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "LC_ALL": "C",
    }


def run_bounded(
    argv: Sequence[str],
    *,
    env: Mapping[str, str],
    timeout: float,
    max_out: int,
    cwd: Path | None = None,
    input: bytes | None = None,
    watch: Callable[[], None] | None = None,
) -> tuple[int, bytes, bytes]:
    """(exit code, stdout, start of stderr) of a process group of its own, which is killed when
    it takes too long, says too much or `watch` raises."""
    with tempfile.TemporaryFile() as given, tempfile.TemporaryFile() as errors:
        given.write(input or b"")
        given.seek(0)
        pipes = {"stdin": given, "stdout": subprocess.PIPE, "stderr": errors}
        try:
            proc = subprocess.Popen(argv, cwd=cwd, env=env, start_new_session=True, **pipes)
        except OSError as error:
            raise GitError(f"{argv[0]} could not be run: {error.strerror}") from None
        deadline = time.monotonic() + timeout

        def check() -> None:
            if os.fstat(errors.fileno()).st_size > MAX_ERRORS:
                raise GitError("git gave more output than is accepted")
            if watch:
                watch()

        done = False
        try:
            out = _collect(proc, deadline, max_out, check)
            proc.wait(timeout=max(0.0, deadline - time.monotonic()))
            done = True
        except subprocess.TimeoutExpired:
            what = "git" if argv[0] == "git" else "byte-compiling"
            raise GitError(f"{what} did not finish within {timeout:g} s") from None
        finally:
            if not done:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
            proc.stdout.close()
        errors.seek(0)
        return proc.returncode, out, errors.read(65536)


def ended(proc: subprocess.Popen) -> bool:
    """Whether the child has ended, without reaping it: until it is reaped its number is the
    group's alone, so that a kill of the group cannot meet somebody else's."""
    if not hasattr(os, "waitid"):  # macOS before Python 3.13
        return proc.poll() is not None
    try:
        return os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
    except ChildProcessError:  # reaped already
        return True


def _collect(
    proc: subprocess.Popen, deadline: float, max_out: int, check: Callable[[], None]
) -> bytes:
    out = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ)
        while True:
            exited = ended(proc)
            left = deadline - time.monotonic()
            if left <= 0 and not exited:
                raise subprocess.TimeoutExpired(proc.args, 0)
            step = 0 if exited else min(left, 0.05)
            ready = bool(selector.get_map()) and bool(selector.select(step))
            chunk = os.read(proc.stdout.fileno(), 65536) if ready else b""
            if ready and not chunk:
                selector.unregister(proc.stdout)
            out += chunk
            check()
            if len(out) > max_out:
                raise GitError("git gave more output than is accepted")
            # Nothing left to read: a helper left running (an ssh master) may hold the pipe
            # open for ever.
            if exited and (not chunk or left <= 0):
                return bytes(out)
            if not selector.get_map():  # output closed, still running: keep watching it
                time.sleep(step)


def git(
    args: Sequence[str],
    *,
    cwd: Path | None = None,
    timeout: float = 120,
    input: bytes | None = None,
    allow_file: bool = False,
    max_out: int = MAX_OUT,
) -> bytes:
    """The output of `git args...` under the rules of this module; GitError on any failure."""
    limits = {"timeout": timeout, "max_out": max_out}
    return _git(args, allow_file=allow_file, cwd=cwd, input=input, **limits)


def _git(
    args: Sequence[str], *, allow_file: bool, extra: Mapping[str, str] | None = None, **bounds: Any
) -> bytes:
    file_rule = f"protocol.file.allow={'always' if allow_file else 'never'}"
    argv = ["git", *(part for s in (*_SETTINGS, file_rule) for part in ("-c", s)), *args]
    code, out, err = run_bounded(argv, env=_environment() | dict(extra or {}), **bounds)
    if code:
        raise GitError(shown(redact_url(_why(err.decode("utf-8", "replace"), code))))
    return out


# git's words for what a person can act on
_PLAIN = (
    (re.compile(r"couldn't find remote ref (\S+)"), r"it has no branch, tag or commit \1"),
    (re.compile(r".* does not appear to be a git repository"), "there is no git repository there"),
    (re.compile(r"repository '.*' not found", re.I), "there is no git repository there"),
)


def _why(err: str, code: int) -> str:
    """The line of git's messages that says what went wrong, without its "fatal: "."""
    lines = [line.strip() for line in err.splitlines()]
    lines = [line for line in lines if line and not line.startswith(("hint:", "warning:"))]
    # git's own conclusion, unless it only adds that it could not read after ssh said why
    told = [line for line in lines if "Could not read from remote" not in line]
    found = next((line for line in told if line.startswith(("fatal:", "error:"))), "")
    found = found or (told or lines or [f"git ended with exit {code}"])[0]
    found = re.sub(r"^(fatal|error): ", "", found)
    for pattern, plain in _PLAIN:
        if pattern.fullmatch(found):
            return pattern.sub(plain, found)
    return found


def _succeeds(args: Sequence[str]) -> bool:
    try:
        git(args)
    except GitError:
        return False
    return True


def _ssh(repo: Path, source: Source) -> dict[str, str]:
    """An ssh that asks nothing, only when the person chose none: our variable would override
    their `core.sshCommand`."""
    if source.local or source.url.startswith("https://"):
        return {}
    if "GIT_SSH_COMMAND" in os.environ or "GIT_SSH" in os.environ:
        return {}
    if _succeeds([git_dir(repo), "config", "--get", "core.sshCommand"]):
        return {}
    return {"GIT_SSH_COMMAND": f"ssh {_SSH_OPTIONS}"}


def git_dir(repo: Path) -> str:
    # Named outright: discovering a bare repository can be forbidden (safe.bareRepository).
    return f"--git-dir={Path(repo).absolute()}"


def full_commit(value: str) -> str:
    if not _COMMIT.fullmatch(value):
        raise GitError("that is not a full commit id")
    return value


def fetch(repo: Path, source: Source) -> str:
    """Fetch the source's ref into the bare `repo` (made if needed) and return the commit."""
    repo = Path(repo).absolute()
    new = not (repo / "HEAD").is_file()
    if new:
        repo.parent.mkdir(parents=True, exist_ok=True)
        git(
            ["init", "--bare", "--template=", "--object-format=sha1", "--end-of-options", str(repo)]
        )
    (repo / "config").write_text(_CONFIG, encoding="utf-8")
    flags = "--no-tags --no-recurse-submodules --no-write-fetch-head --no-auto-maintenance"
    wanted = f"+{source.ref or 'HEAD'}:{FETCHED}"
    args = [git_dir(repo), "fetch", *flags.split(), "--end-of-options", source.url, wanted]

    def bounded() -> None:
        if _size(repo) > MAX_REPO:
            raise _TooLarge(f"the repository is larger than {MAX_REPO // (1024 * 1024)} MB")

    try:
        # Watched while it runs: a server could fill the disk long before the time is up.
        limits = {"watch": bounded, "timeout": 120, "max_out": MAX_OUT}
        try:
            _git(args, allow_file=source.local, extra=_ssh(repo, source), **limits)
        except _TooLarge:
            raise
        except GitError as error:
            raise GitError(f"could not fetch {shown(redact_url(source.url))}: {error}") from None
        bounded()
    except _TooLarge:
        shutil.rmtree(repo)
        raise
    except BaseException:
        # A git that was killed leaves its unfinished packs. A clone made by this call goes
        # whole; an older one keeps its history (rollback and update notices read it), and
        # what else a fetch left in it counts towards MAX_REPO, which removes it all.
        if new:
            shutil.rmtree(repo, ignore_errors=True)
        else:
            _drop_unfinished(repo)
        raise
    out = git([git_dir(repo), "rev-parse", "--verify", f"{FETCHED}^{{commit}}"])
    return full_commit(out.decode().strip())


def _drop_unfinished(repo: Path) -> None:
    for path in (repo / "objects").glob("**/tmp_*"):
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            with contextlib.suppress(OSError):
                path.unlink()


def _size(root: Path) -> int:
    total = 0
    for directory, _, names in os.walk(root):
        for name in names:
            with contextlib.suppress(FileNotFoundError):  # git renames while we look
                total += os.lstat(os.path.join(directory, name)).st_size
    return total


def _log(repo: Path, *args: str) -> list[bytes]:
    options = ["log", "-z", "--no-show-signature", "--encoding=UTF-8", "--no-decorate"]
    out = git([git_dir(repo), *options, *args, "--"])
    return out.removesuffix(b"\0").split(b"\0") if out else []


def commit_info(repo: Path, commit: str) -> dict:
    """{"commit", "date": ISO UTC, "subject"}."""
    found = _log(repo, "-1", "--format=%ct %s", full_commit(commit))
    stamp, _, subject = found[0].decode("utf-8", "replace").partition(" ")
    try:
        date = iso(int(stamp))
    except (ValueError, OverflowError, OSError):
        date = ""
    return {"commit": commit, "date": date, "subject": shown(subject)}


def subjects(repo: Path, old: str, new: str, limit: int = 50) -> tuple[list[str], bool]:
    """(subjects of the commits of `new` that `old` lacks, newest first; history rewritten)."""
    ancestor = [git_dir(repo), "merge-base", "--is-ancestor", full_commit(old), full_commit(new)]
    kept = _succeeds(ancestor)
    # The old commit may be gone altogether, after a history rewrite and a new clone.
    there = kept or _succeeds([git_dir(repo), "cat-file", "-e", f"{old}^{{commit}}"])
    since = f"{old}..{new}" if there else new
    found = _log(repo, f"--max-count={int(limit)}", "--format=%s", since)
    return [shown(s.decode("utf-8", "replace")) for s in found], not kept


def changed_files(repo: Path, old: str, new: str, limit: int = 100) -> dict:
    """{"added", "changed", "removed": counts, "list": the first `limit` {"path", "change"}}."""
    args = ["diff-tree", "-r", "-z", "--no-renames", "--name-status"]
    fields = git([git_dir(repo), *args, full_commit(old), full_commit(new)]).split(b"\0")[:-1]
    result: dict = {"added": 0, "changed": 0, "removed": 0, "list": []}
    for status, path in zip(fields[::2], fields[1::2], strict=True):
        letter = status.decode()[:1]
        letter = letter if letter in ("A", "D") else "M"
        result[{"A": "added", "M": "changed", "D": "removed"}[letter]] += 1
        if len(result["list"]) < limit:
            name = shown(path.decode("utf-8", "replace"), 400)
            result["list"].append({"path": name, "change": letter})
    return result


def read_blob(repo: Path, commit: str, path: str, limit: int = 65536) -> bytes:
    """One file of a commit; GitError when it is missing or larger than `limit`."""
    name = f"{full_commit(commit)}:{path}"
    size = int(git([git_dir(repo), "cat-file", "-s", name]))
    if size > limit:
        raise GitError(f"{shown(path)} is larger than {limit} bytes")
    return git([git_dir(repo), "cat-file", "blob", name])
