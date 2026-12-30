"""The documents match the program: their commands parse, their links resolve."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from agentctl_core import builtin
from agentctl_core.cli import main
from agentctl_core.kernel.boot import boot
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.paths import Paths

ROOT = Path(__file__).resolve().parent.parent
DOCS = [
    ROOT / name
    for name in (
        "README.md",
        "CLAUDE.md",
        "CONTRIBUTING.md",
        "SECURITY.md",
        "docs/development.md",
        "docs/extending.md",
        "docs/hosts.md",
        "docs/groups.md",
        "docs/mcp.md",
        "docs/plugins.md",
        "docs/plugin-authors.md",
        "docs/workspaces.md",
        "docs/timeline.md",
        "docs/notifications.md",
    )
] + sorted((ROOT / "docs/deploy").glob("*.md"))
FENCE = re.compile(r"^```[^\n]*\n(.*?)^```", re.M | re.S)
INLINE = re.compile(r"`([^`\n]+)`")
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
# the commands of the sample extension and of the template's plugin, which the base does not have
SAMPLES = ("sample-b", "demo", "<id>")


def commands(text: str) -> list[list[str]]:
    """The arguments of every `actl ...` in code blocks and inline code."""
    lines = [line for block in FENCE.findall(text) for line in block.splitlines()]
    lines += INLINE.findall(FENCE.sub("", text))
    found = []
    for line in lines:
        words = shlex.split(line, comments=True) if "actl" in line else []
        while words and re.match(r"[A-Z_]+=", words[0]):
            del words[0]
        if len(words) > 1 and words[0] == "actl":
            found.append(words[1:])
    return found


@pytest.fixture(scope="module")
def cli_items(tmp_path_factory: pytest.TempPathFactory) -> dict:
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path_factory.mktemp("docs"))})
    config = Config()
    booted = boot(
        builtin.contributors(config=config, env={}, plugins=False), paths=paths, config=config
    )
    return {item.name: item for item in booted.points.items("core.cli")}


def test_the_checker_finds_commands() -> None:
    text = 'run `actl ls -a` or\n```\nX=1 actl new "a b"  # actl no\necho actl\n```\n'
    assert commands(text) == [["new", "a b"], ["ls", "-a"]]


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.name)
def test_every_command_in_the_documents_parses(path: Path, cli_items: dict) -> None:
    for argv in commands(path.read_text()):
        if argv[0] in SAMPLES or argv in (["--help"], ["--version"]):
            continue
        args, _ = main.split_json(argv)
        args = [a for a in args if a != "--safe"]  # entry.py takes it before parsing
        assert args[0] in cli_items, f"{path.name}: actl {' '.join(argv)}"
        if len(args) == 1:  # a command named in passing, without its arguments
            continue
        parser, _ = main.build_parser(cli_items, args[0])
        parser.parse_args(args)


def test_the_readme_shows_the_commands() -> None:
    named = {argv[0] for argv in commands((ROOT / "README.md").read_text())}
    assert {"doctor", "new", "ls", "peek", "send", "kill", "web"} <= named


@pytest.mark.parametrize("path", DOCS, ids=lambda p: p.name)
def test_relative_links_resolve(path: Path) -> None:
    for target in LINK.findall(path.read_text()):
        if "://" not in target and not target.startswith("#"):
            assert (path.parent / target.partition("#")[0]).exists(), f"{path.name}: {target}"


def test_agents_md_is_claude_md() -> None:
    link = ROOT / "AGENTS.md"
    assert link.is_symlink() and str(link.readlink()) == "CLAUDE.md"
    assert link.resolve() == ROOT / "CLAUDE.md"
    assert len((ROOT / "CLAUDE.md").read_text().splitlines()) < 80
