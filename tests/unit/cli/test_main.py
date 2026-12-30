"""The command line itself: how commands are loaded, errors mapped, --version and help."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from agentctl_core.cli import main, output, version
from agentctl_core.kernel import about, errors
from agentctl_core.kernel.boot import Booted, boot
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.contrib import CliCommand
from agentctl_core.kernel.corepoints import CorePoints
from agentctl_core.kernel.paths import Paths

MODULE = "sample_command_for_tests"


class Contribution:
    id = "probe"
    owner = "probe"

    def __init__(self, *items: CliCommand) -> None:
        self.items = items

    def register(self, api: Any) -> None:
        for item in self.items:
            api.points.contribute("core.cli", item)


def booted_with(*items: CliCommand) -> Booted:
    return boot([CorePoints(), Contribution(*items)], paths=Paths.from_env(), config=Config())


def probe(monkeypatch: pytest.MonkeyPatch, action: Any, **fields: Any) -> Booted:
    """A booted registry whose command `probe` does `action(args, out)`."""

    class Command:
        @staticmethod
        def configure(parser: Any) -> None:
            parser.add_argument("word", nargs="?")

        @staticmethod
        def run(args: Any, out: Any) -> Any:
            return action(args, out)

    module = types.ModuleType(MODULE)
    module.Command = Command
    monkeypatch.setitem(sys.modules, MODULE, module)
    return booted_with(CliCommand("probe", "a probe", f"{MODULE}:Command", **fields))


def run(booted: Booted, *argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    status = main.run(list(argv), booted, out, err)
    return status, out.getvalue(), err.getvalue()


def raising(error: BaseException) -> Any:
    def action(args: Any, out: Any) -> None:
        raise error

    return action


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (errors.ConfigError("c.toml", 1, "bad"), 2, "config"),
        (errors.Refused("bad_request", "no"), 2, "bad_request"),
        (errors.Refused("confirm_required", "no"), 3, "confirm_required"),
        (errors.Refused("stale", "moved"), 5, "stale"),
        (errors.Refused("host_down", "down"), 3, "host_down"),
        (errors.Refused("something_new", "no"), 3, "something_new"),
        (errors.NotFound("gone"), 4, "not_found"),
        (errors.Ambiguous("which", ("a", "b")), 4, "ambiguous"),
        (errors.Conflict(3), 5, "conflict"),
        (errors.Denied("bad_code"), 3, "denied"),
        (errors.RateLimited(7), 3, "rate"),
        (errors.TmuxError("broken"), 1, "tmux"),
        (errors.StoreError("broken"), 1, "store"),
        (NotImplementedError("planned: more"), 3, "planned"),
        (NotImplementedError("something else"), 1, "internal"),
        (TimeoutError("slow"), 1, "timeout"),
        (ValueError("secret detail"), 1, "internal"),
    ],
)
def test_every_error_has_an_exit_code(
    monkeypatch: pytest.MonkeyPatch, error: BaseException, status: int, code: str
) -> None:
    booted = probe(monkeypatch, raising(error))
    got, out, err = run(booted, "probe", "--json")
    body = json.loads(err)
    assert (got, out, body["code"]) == (status, "", code)
    assert "secret detail" not in err


def test_an_unexpected_error_names_an_id_and_logs_it(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    booted = probe(monkeypatch, raising(ValueError("secret detail")))
    status, _, err = run(booted, "probe")
    assert status == 1 and err.startswith("actl: internal error (") and "see the log" in err
    ident = err.split("(")[1].split(")")[0]
    assert ident in caplog.text and "Traceback" in caplog.text


@pytest.mark.parametrize(
    ("error", "status"), [(KeyboardInterrupt(), 130), (SystemExit(4), 4), (SystemExit("x"), 1)]
)
def test_interrupts_and_exits(
    monkeypatch: pytest.MonkeyPatch, error: BaseException, status: int
) -> None:
    assert run(probe(monkeypatch, raising(error)), "probe")[0] == status


def test_a_reader_that_goes_away_is_quiet(tmp_path: Path) -> None:
    code = "import sys\nfrom agentctl_core.entry import main\nsys.exit(main(['--help']))"
    booted_env = {**os.environ, "ACTL_HOME": str(tmp_path / "h")}
    command = f'"{sys.executable}" -c "{code}" | true'
    done = subprocess.run(
        ["/bin/sh", "-c", command], env=booted_env, capture_output=True, text=True, check=False
    )
    assert "Traceback" not in done.stderr


def test_json_is_taken_before_and_after_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    booted = probe(monkeypatch, lambda args, out: print(args.json, args.word, file=out))
    assert run(booted, "probe")[1] == "False None\n"
    assert run(booted, "--json", "probe", "w")[1] == "True w\n"
    assert run(booted, "probe", "w", "--json")[1] == "True w\n"
    assert run(booted, "probe", "--", "--json")[1] == "False --json\n"
    assert run(booted, "probe", "--js")[0] == 2  # no abbreviations


def test_a_command_refused_inside_an_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    ran = []
    booted = probe(monkeypatch, lambda args, out: ran.append(1), inside_agent="refuse")
    monkeypatch.setenv("ACTL_AGENT", "fake-000000000001")
    status, _, err = run(booted, "probe", "--json")
    assert status == 3 and json.loads(err)["code"] == "inside_agent" and ran == []
    monkeypatch.delenv("ACTL_AGENT")
    from agentctl_core.agents import rails

    monkeypatch.setattr(rails, "_under_harness", lambda pid, proc: False)
    assert run(booted, "probe")[0] == 0 and ran == [1]


def test_only_the_chosen_command_is_imported(monkeypatch: pytest.MonkeyPatch) -> None:
    booted = booted_with(
        CliCommand("good", "works", f"{MODULE}:Command"),
        CliCommand("broken", "cannot load", "no_such_module_x:Command"),
    )
    module = types.ModuleType(MODULE)
    module.Command = main.HookCommand
    monkeypatch.setitem(sys.modules, MODULE, module)
    status, out, _ = run(booted, "--help")
    assert status == 0 and "works" in out and "cannot load" in out and "130  interrupted" in out
    assert run(booted, "good", "--help")[0] == 0
    status, _, err = run(booted, "broken", "--json")
    assert status == 1 and json.loads(err)["code"] == "internal"


def test_no_command_prints_the_help(monkeypatch: pytest.MonkeyPatch) -> None:
    status, out, _ = run(probe(monkeypatch, lambda *a: 0))
    assert status == 2 and "usage: actl" in out


def test_the_hook_command_calls_the_hook(monkeypatch: pytest.MonkeyPatch) -> None:
    booted = booted_with(CliCommand("hook", "h", "agentctl_core.cli.main:HookCommand"))
    assert run(booted, "--json", "hook", "claude", "Stop")[0] == 0


def test_clean_and_fit() -> None:
    assert output.clean("a\tb\nc\x1b[1md\u2066e\x00") == "a b cde"
    assert output.clean("a\n\tb\r", lines=True) == "a\n\tb"
    assert output.fit("abcdef", 4) == "abc…" and output.width(output.fit("宽宽宽", 4)) <= 4
    assert output.width("é") == 1


def test_version_text(capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(version, "source_url", lambda: None)
    assert version.run(as_json=False) == 0
    first, licence, source = capsys.readouterr().out.splitlines()
    assert first == "agentctl-core 0.1.0.dev0 (interface 1.18)"
    assert "AGPL-3.0-or-later" in licence and "no warranty" in licence
    assert source == "Source: run `actl web serve` and open /about/source.tar.gz"


@pytest.mark.parametrize(
    ("urls", "found"),
    [
        (None, None),
        (["Home, https://example.com/a"], None),
        (["Home, https://example.com/a", "Source, https://example.com/b"], "https://example.com/b"),
    ],
)
def test_the_source_url_comes_from_the_package(
    monkeypatch: pytest.MonkeyPatch, urls: list[str] | None, found: str | None
) -> None:
    class Data:
        def get_all(self, name: str) -> list[str] | None:
            return urls

    monkeypatch.setattr(about.metadata, "metadata", lambda name: Data())
    assert about.source_url() == found
    out = io.StringIO()
    version.run(as_json=True, out=out)
    assert json.loads(out.getvalue()) == {
        "version": "0.1.0.dev0",
        "interface": "1.18",
        "license": "AGPL-3.0-or-later",
        "source": found,
    }


def python(code: str, *flags: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *flags, "-c", code], capture_output=True, text=True, check=True
    )


def test_version_boots_nothing_even_with_a_broken_config() -> None:
    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True)
    paths.config_file.write_text("not [ toml")
    code = (
        "import sys\nfrom agentctl_core.entry import main\n"
        "assert main(['--version', '--json']) == 0\n"
        "for name in ('cli.contrib', 'harness.contrib', 'cli.main', 'web.contrib'):\n"
        "    assert 'agentctl_core.' + name not in sys.modules, name\n"
    )
    assert json.loads(python(code).stdout)["license"] == "AGPL-3.0-or-later"


def test_listing_imports_no_server_and_no_route_handler() -> None:
    # sys.modules, not -X importtime: that does not report importlib.import_module.
    code = (
        "import json, sys\nfrom agentctl_core.entry import main\n"
        "assert main(['ls', '--json']) == 0\n"
        "print(json.dumps(sorted(sys.modules)))\n"
    )
    listed, modules = python(code).stdout.splitlines()
    body = json.loads(listed)
    assert body["cards"] == []
    assert [(h["name"], h["local"]) for h in body["hosts"]] == [("box1", True)]
    imported = set(json.loads(modules))
    assert "agentctl_core.cli.ls" in imported
    heavy = {"starlette", "uvicorn", "segno", "textual"}
    assert not {n for n in imported if n.split(".")[0] in heavy}
    assert "agentctl_core.web.app" not in imported
    # builtin imports the modules that declare the routes; no other handler module comes with them
    routes = {n for n in imported if n.startswith("agentctl_core.web.routes.")}
    assert routes <= {
        f"agentctl_core.web.routes.{name}" for name in ("contrib", "account", "notify", "plugins")
    }
