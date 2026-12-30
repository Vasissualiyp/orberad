"""The security rules of installing from git (spec section 11), one test each.

A hostile repository is built object by object, past the checks git itself makes when it is
asked nicely, and a hostile configuration is the person's own or planted in our clone.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path

import pytest

from agentctl_core.kernel.errors import Refused
from agentctl_core.plugins import gitsafe, gittree

LINK, SUBMODULE, FILE = "120000", "160000", "100644"


def clean_env() -> dict[str, str]:
    """For the git that builds the hostile repositories: none of the settings under test."""
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    for who in ("AUTHOR", "COMMITTER"):
        env |= {f"GIT_{who}_NAME": "t", f"GIT_{who}_EMAIL": "t@example.com"}
    return env


def run_git(repo: Path, *args: str, data: bytes | None = None) -> str:
    argv = ["git", f"--git-dir={repo}", *args]
    done = subprocess.run(argv, env=clean_env(), input=data, check=True, capture_output=True)
    return done.stdout.decode().strip()


def make_repo(
    bare: Path, entries: Sequence[tuple[str, str | bytes, bytes]], subject: str = "first"
) -> str:
    """A bare repository whose branch main holds `entries` (mode, path, content), written as
    raw objects: names and modes that `git add` would not accept come through."""
    init = ["git", "init", "-q", "--bare", "--template=", "-b", "main", str(bare)]
    subprocess.run(init, env=clean_env(), check=True)
    tree: dict[bytes, object] = {}
    for mode, path, content in entries:
        *parents, name = (path if isinstance(path, bytes) else path.encode()).split(b"/")
        node = tree
        for parent in parents:
            node = node.setdefault(parent, {})
        node[name] = (mode, content)
    blobs: dict[bytes, str] = {}

    def blob(content: bytes) -> str:
        if content not in blobs:
            blobs[content] = run_git(bare, "hash-object", "-w", "--stdin", data=content)
        return blobs[content]

    def write(node: dict) -> str:
        raw = b""
        for name, item in node.items():
            if isinstance(item, dict):
                mode, oid = "40000", write(item)
            elif item[0] == SUBMODULE:
                mode, oid = SUBMODULE, "1" * 40
            else:
                mode, oid = item[0], blob(item[1])
            raw += mode.encode() + b" " + name + b"\0" + bytes.fromhex(oid)
        return run_git(bare, "hash-object", "-w", "-t", "tree", "--literally", "--stdin", data=raw)

    commit = run_git(bare, "commit-tree", "-m", subject, write(tree))
    run_git(bare, "update-ref", "refs/heads/main", commit)
    return commit


def local(bare: Path) -> gitsafe.Source:
    return gitsafe.Source(str(bare), "", True)


def export_of(tmp_path: Path, entries) -> str:
    """Export a repository with these entries; the clone is written past fetch's fsck."""
    repo = tmp_path / "repo.git"
    commit = make_repo(repo, entries)
    return gittree.export(repo, commit, tmp_path / "out")


def person_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    file = tmp_path / "gitconfig"
    file.write_text(text, encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(file))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def script(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.fixture
def commands(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The argv of every process gitsafe starts."""
    seen: list[list[str]] = []
    real = subprocess.Popen

    class Spy(real):
        def __init__(self, argv, *args, **kwargs):
            seen.append(list(argv))
            super().__init__(argv, *args, **kwargs)

    monkeypatch.setattr(gitsafe.subprocess, "Popen", Spy)
    return seen


# Only https, ssh and local paths


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("http://example.com/a", "plain http"),
        ("git://example.com/a", "only https, ssh and local paths"),
        ("ext::sh -c id", "spaces"),
        ("ext::id", "only https, ssh and local paths"),
        ("fd::3", "only https, ssh and local paths"),
        ("ftp://example.com/a", "only https, ssh and local paths"),
        ("HTTPS://example.com/a", "only https, ssh and local paths"),
        ("plain-name", "only https, ssh and local paths"),
        ("ssh://-oProxyCommand=x/a", "start with '-'"),
        ("-oProxyCommand=x:a", "may not start"),
        ("git@-host:a", "start with '-'"),
        ("example.com:-a", "start with '-'"),
        ("https://example.com/a/-b", "start with '-'"),
        ("https://example.com/a\x1b[2J", "control characters"),
        ("https://example.com/" + "a" * 400, "at most 400"),
        ("https://example.com", "not a valid https URL"),
    ],
)
def test_refused_sources(text: str, said: str) -> None:
    with pytest.raises(Refused) as caught:
        gitsafe.parse_source(text, allow_local=True)
    assert caught.value.code == "unsafe_source"
    assert said in caught.value.text


@pytest.mark.parametrize("text", ["/tmp/x", "./x", "~/x", "file:///tmp/x"])
def test_local_sources_only_where_allowed(text: str) -> None:
    with pytest.raises(Refused) as caught:
        gitsafe.parse_source(text, allow_local=False)
    assert caught.value.code == "unsafe_source"


@pytest.mark.parametrize(
    "ref", ["--upload-pack=x", "-x", "a..b", "a//b", "a.lock", "a/", "a:b", "a b", "+a", "a*"]
)
def test_a_ref_is_never_an_option_or_a_refspec(ref: str) -> None:
    with pytest.raises(Refused):
        gitsafe.parse_source("https://example.com/a", ref=ref, allow_local=False)


def test_a_url_is_never_an_option(tmp_path: Path, commands: list[list[str]]) -> None:
    with pytest.raises(Refused):
        gitsafe.parse_source("-uhttps://example.com/a", allow_local=False)
    bare = tmp_path / "o.git"
    make_repo(bare, [(FILE, "a", b"a")])
    gitsafe.fetch(tmp_path / "r.git", local(bare))
    fetch = next(argv for argv in commands if "fetch" in argv)
    assert fetch[fetch.index(str(bare)) - 1] == "--end-of-options"


def test_git_is_told_to_refuse_every_other_protocol(commands: list[list[str]]) -> None:
    gitsafe.git(["version"])
    given = [commands[0][i + 1] for i, word in enumerate(commands[0]) if word == "-c"]
    assert "protocol.allow=never" in given
    assert "protocol.file.allow=never" in given
    assert "core.fsmonitor=false" in given
    assert f"core.hooksPath={os.devnull}" in given


@pytest.mark.parametrize("how", ["configuration", "environment"])
def test_the_persons_settings_cannot_allow_a_command_transport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    marker = tmp_path / "ran"
    if how == "configuration":
        person_config(tmp_path, monkeypatch, '[protocol "ext"]\n\tallow = always\n')
    else:
        monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "ext")
    with pytest.raises(gitsafe.GitError):
        gitsafe.git(["ls-remote", f"ext::sh -c touch% {marker}"])
    assert not marker.exists()


def test_a_rewritten_url_cannot_reach_a_local_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare = tmp_path / "o.git"
    make_repo(bare, [(FILE, "a", b"a")])
    person_config(
        tmp_path, monkeypatch, f'[url "file://{bare}"]\n\tinsteadOf = https://example.com/a\n'
    )
    source = gitsafe.parse_source("https://example.com/a", allow_local=False)
    with pytest.raises(gitsafe.GitError, match="not allowed"):
        gitsafe.fetch(tmp_path / "r.git", source)


def test_variables_that_choose_a_repository_or_add_settings_are_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare = tmp_path / "o.git"
    first = make_repo(bare, [(FILE, "a", b"a")])
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("GIT_OBJECT_DIRECTORY", str(tmp_path / "nowhere"))
    other = tmp_path / "other.git"
    make_repo(other, [(FILE, "a", b"other")])
    rewrite = f"'url.{other}.insteadOf'='{bare}'"  # would fetch another repository
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", rewrite)
    assert gitsafe.fetch(tmp_path / "r.git", local(bare)) == first


# Credentials


@pytest.mark.parametrize(
    "text",
    [
        "https://u:s3cret@example.com/x",
        "https://s3cret@example.com/x",
        "https://u:s3cret@example.com",
        "ssh://u:s3cret@example.com/x",
        "u:s3cret@example.com:x",
    ],
)
def test_credentials_in_a_url_are_refused_and_never_repeated(text: str) -> None:
    with pytest.raises(Refused) as caught:
        gitsafe.parse_source(text, allow_local=False)
    assert "credentials" in caught.value.text
    assert "s3cret" not in caught.value.text


def test_gits_own_words_are_redacted(tmp_path: Path) -> None:
    stub = "echo \"fatal: unable to access 'https://u:s3cret@example.com/'\" >&2; exit 128"
    script(tmp_path / "bin" / "git", stub)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
        with pytest.raises(gitsafe.GitError) as caught:
            gitsafe.git(["version"])
    assert "s3cret" not in str(caught.value)


def test_a_commit_subject_cannot_drive_the_terminal(tmp_path: Path) -> None:
    repo = tmp_path / "r.git"
    first = make_repo(repo, [(FILE, "a", b"a")], subject="ok\x1b[2J\u202egnp\rWarning")
    subject = gitsafe.commit_info(repo, first)["subject"]
    assert subject.isprintable()
    assert subject.startswith("ok?")


# Nothing runs


def test_no_hooks_and_no_templates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    marker = tmp_path / "ran"
    hooks = tmp_path / "template" / "hooks"
    for name in ("post-checkout", "reference-transaction"):
        script(hooks / name, f"touch {marker}")
    person_config(
        tmp_path,
        monkeypatch,
        f"[init]\n\ttemplateDir = {hooks.parent}\n[core]\n\thooksPath = {hooks}\n",
    )
    bare = tmp_path / "o.git"
    commit = make_repo(bare, [(FILE, "a", b"a")])
    repo = tmp_path / "r.git"
    gitsafe.fetch(repo, local(bare))
    gittree.export(repo, commit, tmp_path / "out")
    assert not marker.exists()
    assert not (repo / "hooks").exists()


def test_what_is_planted_in_our_clone_is_not_read(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    bare = tmp_path / "o.git"
    make_repo(bare, [(FILE, "a", b"a")])
    repo = tmp_path / "r.git"
    gitsafe.fetch(repo, local(bare))
    run_git(repo, "update-ref", "-d", gitsafe.FETCHED)
    with (repo / "config").open("a") as handle:
        # git 2.54 runs hooks named in the configuration, whatever core.hooksPath says.
        handle.write(
            f'[hook "x"]\n\tevent = reference-transaction\n\tcommand = "touch {marker} #"\n'
        )
    gitsafe.fetch(repo, local(bare))
    assert not marker.exists()


def test_no_filters_and_no_lfs_smudge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    marker = tmp_path / "ran"
    person_config(
        tmp_path,
        monkeypatch,
        f'[filter "evil"]\n\tsmudge = touch {marker}; cat\n\tclean = touch {marker}; cat\n',
    )
    bare = tmp_path / "o.git"
    pointer = b"version https://git-lfs.github.com/spec/v1\noid sha256:00\nsize 1\n"
    commit = make_repo(bare, [(FILE, ".gitattributes", b"* filter=evil\n"), (FILE, "a", pointer)])
    repo = tmp_path / "r.git"
    gitsafe.fetch(repo, local(bare))
    gittree.export(repo, commit, tmp_path / "out")
    assert (tmp_path / "out" / "a").read_bytes() == pointer
    assert not marker.exists()


# What a tree may hold


@pytest.mark.parametrize(
    ("entries", "said"),
    [
        ([(LINK, "link", b"/etc/passwd")], "symbolic link: link"),
        ([(SUBMODULE, "sub", b"")], "submodule: sub"),
        ([(FILE, ".git/config", b"x")], ".git/config has a forbidden name"),
        ([(FILE, "a/.GiT/x", b"x")], "forbidden name"),
        ([(FILE, "../x", b"x")], "../x has a forbidden name"),
        ([(FILE, "./x", b"x")], "forbidden name"),
        ([(FILE, "-rf", b"x")], "-rf has a forbidden name"),
        ([(FILE, "a\\b", b"x")], "forbidden name"),
        ([(FILE, "a:b", b"x")], "forbidden name"),
        ([(FILE, "a\nb", b"x")], "a?b has a forbidden name"),
        ([(FILE, b"a\xff", b"x")], "not a UTF-8 name"),
        ([(FILE, "\u00e9" * 128, b"x")], "too long"),
        ([(FILE, "/".join("d" * 21), b"x")], "deeper"),
        ([(FILE, "README", b"x"), (FILE, "Readme", b"y")], "same name: Readme"),
        ([(FILE, "Src/a", b"x"), (FILE, "src/b", b"y")], "same name: src/b"),
        ([(FILE, "\u00e9", b"x"), (FILE, "e\u0301", b"y")], "same name"),
        ([(FILE, "src/__pycache__/a.pyc", b"x")], "compiled Python"),
        ([(FILE, "src/__PyCache__/a", b"x")], "compiled Python"),
        ([(FILE, "src/a.pyc", b"x")], "compiled Python"),
        ([(FILE, "src/a.PYO", b"x")], "compiled Python"),
        ([(FILE, ".actl-tree", b"sha256:0")], "installer's own"),
    ],
)
def test_refused_trees(tmp_path: Path, entries, said: str) -> None:
    with pytest.raises(gitsafe.GitError) as caught:
        export_of(tmp_path, entries)
    assert said in str(caught.value)
    assert not (tmp_path / "out").exists()
    assert not list(tmp_path.glob(".tmp-*"))


def test_the_same_name_twice(tmp_path: Path) -> None:
    repo = tmp_path / "r.git"
    make_repo(repo, [(FILE, "a", b"x")])
    oid = bytes.fromhex(run_git(repo, "rev-parse", "main:a"))
    raw = (b"100644 a\0" + oid) * 2
    tree = run_git(repo, "hash-object", "-w", "-t", "tree", "--literally", "--stdin", data=raw)
    commit = run_git(repo, "commit-tree", "-m", "twice", tree)
    with pytest.raises(gitsafe.GitError, match="same name"):
        gittree.export(repo, commit, tmp_path / "out")


@pytest.mark.parametrize(
    ("entries", "said"),
    [
        ([(FILE, f"f{n}", b"x") for n in range(5001)], "more than 5000 files"),
        ([(FILE, "big", bytes(10 * 1024 * 1024 + 1))], "big is larger than 10 MB"),
        ([(FILE, f"f{n}", bytes(9 * 1024 * 1024)) for n in range(6)], "50 MB together"),
    ],
    ids=["count", "one file", "together"],
)
def test_size_limits_are_checked_before_content_is_read(
    tmp_path: Path, commands: list[list[str]], entries, said: str
) -> None:
    with pytest.raises(gitsafe.GitError, match=said):
        export_of(tmp_path, entries)
    assert not any("cat-file" in argv for argv in commands)


def test_a_repository_too_large_is_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bare = tmp_path / "o.git"
    make_repo(bare, [(FILE, "a", hashlib.shake_256(b"x").digest(3 * 1024 * 1024))])
    monkeypatch.setattr(gitsafe, "MAX_REPO", 1024 * 1024)
    with pytest.raises(gitsafe.GitError, match="larger than 1 MB"):
        gitsafe.fetch(tmp_path / "r.git", local(bare))
    assert not (tmp_path / "r.git").exists()


# Time and output


def stub_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    script(tmp_path / "bin" / "git", body)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")


def test_a_fetch_is_stopped_as_soon_as_it_is_too_large(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "r.git"
    repo.mkdir()
    (repo / "HEAD").write_text("ref: refs/heads/main\n")  # a clone that needs no init
    # A server that sends more than may be kept and then stays connected.
    stub_git(tmp_path, monkeypatch, f"head -c 3000000 /dev/zero > {repo}/tmp_pack\nexec sleep 60")
    monkeypatch.setattr(gitsafe, "MAX_REPO", 1024 * 1024)
    source = gitsafe.parse_source("https://example.com/a", allow_local=False)
    started = time.monotonic()
    with pytest.raises(gitsafe.GitError, match="the repository is larger than 1 MB"):
        gitsafe.fetch(repo, source)
    assert time.monotonic() - started < 20
    assert not repo.exists()


def test_a_flood_of_messages_is_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stub_git(tmp_path, monkeypatch, "exec cat /dev/zero >&2")
    with pytest.raises(gitsafe.GitError, match="more output"):
        gitsafe.git(["version"], timeout=30)


def _runs(pid: str) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:  # it is gone, perhaps since the file was opened
        return False
    return stat.rpartition(")")[2].split()[0] != "Z"


def test_git_that_hangs_is_stopped_with_its_children(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = tmp_path / "pid"
    script(tmp_path / "bin" / "git", f"sleep 60 &\necho $! > {pid}\nsleep 60")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    started = time.monotonic()
    with pytest.raises(gitsafe.GitError, match="did not finish within 3 s"):
        gitsafe.git(["version"], timeout=3)
    assert time.monotonic() - started < 20
    deadline = time.monotonic() + 5
    while _runs(pid.read_text().strip()):
        assert time.monotonic() < deadline, "the child of git is still running"
        time.sleep(0.05)


def test_a_helper_left_behind_does_not_hold_the_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pid = tmp_path / "pid"
    script(tmp_path / "bin" / "git", f"sleep 30 &\necho $! > {pid}\necho done")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    try:
        started = time.monotonic()
        assert gitsafe.git(["version"], timeout=60) == b"done\n"
        assert time.monotonic() - started < 10
    finally:
        os.kill(int(pid.read_text()), 9)


def test_output_is_not_collected_without_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script(tmp_path / "bin" / "git", "exec cat /dev/zero")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    with pytest.raises(gitsafe.GitError, match="more output"):
        gitsafe.git(["version"], max_out=1 << 20, timeout=30)
