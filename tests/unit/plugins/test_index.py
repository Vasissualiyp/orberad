"""plugins.index: an index gives names and URLs, never trust."""

from __future__ import annotations

import argparse
import io
import json
import os
import time
from pathlib import Path

import pytest

from agentctl_core.kernel import config as configs
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.plugins import gitsafe, index, installcmd, ops, status
from agentctl_core.testing import plugins as helpers

DEMO = "https://example.com/actl-demo.git"
OTHER = "https://example.com/fork/actl-demo.git"


def plugin(ident: str = "demo", url: str = DEMO, **more: object) -> str:
    fields = {"id": ident, "name": "Demo", "description": "Says hello.", "url": url, **more}
    return "[[plugin]]\n" + "".join(f"{k} = {json.dumps(v)}\n" for k, v in fields.items())


class Env:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.paths = Paths.from_env()
        self.urls: list[str] = []

    def publish(self, *entries: str, name: str = "one", head: str = "index = 1\n") -> str:
        tree = self.root / "src" / name
        tree.mkdir(parents=True, exist_ok=True)
        (tree / "index.toml").write_text(head + "".join(entries))
        bare = self.root / f"{name}.git"
        helpers.git_repo(tree, bare)
        url = f"file://{bare}"
        if url not in self.urls:
            self.urls.append(url)
        return url

    def config(self) -> configs.Config:
        self.paths.config_dir.mkdir(parents=True, exist_ok=True)
        text = f"[plugins]\nindexes = {json.dumps(self.urls)}\n"
        self.paths.config_file.write_text(text)
        return configs.load(self.paths)

    def refresh(self, **how: float) -> list[dict]:
        return index.refresh(self.paths, self.config(), **how)

    def url_of(self, ident: str = "demo") -> str | None:
        return index.url_of(self.paths, self.config(), ident)


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def test_refresh_then_entries_and_search(env) -> None:
    url = env.publish(plugin(tags=["greeting"], license="MIT"), plugin("other", OTHER))
    assert env.url_of() is None  # nothing fetched yet
    assert env.refresh() == [{"url": url, "fetched": True, "error": ""}]
    assert env.url_of() == DEMO
    assert env.url_of("nothing") is None
    config = env.config()
    assert [e["id"] for e in index.entries(env.paths, config)] == ["demo", "other"]
    for word in ("DEM", "hello", "Greet"):
        assert "demo" in [e["id"] for e in index.search(env.paths, config, word)]
    assert index.search(env.paths, config, "greet")[0] == {
        "id": "demo",
        "name": "Demo",
        "description": "Says hello.",
        "url": DEMO,
        "tags": ["greeting"],
        "license": "MIT",
        "index": url,
    }


def test_url_of_never_fetches(env, monkeypatch) -> None:
    env.publish(plugin())
    env.refresh()
    monkeypatch.setattr(gitsafe, "git", lambda *a, **k: pytest.fail("git ran"))
    monkeypatch.setattr(gitsafe, "fetch", lambda *a, **k: pytest.fail("fetched"))
    assert env.url_of() == DEMO


def test_a_copy_is_fetched_again_only_when_it_is_old(env) -> None:
    env.publish(plugin())
    env.refresh()
    env.publish(plugin(url=OTHER))
    assert env.refresh()[0]["fetched"] is False
    assert env.url_of() == DEMO
    (copy,) = env.paths.cache_dir.glob("plugins/index/*/index.toml")
    old = time.time() - 2 * index.MAX_AGE_S
    os.utime(copy, (old, old))
    assert env.refresh()[0]["fetched"] is True
    assert env.url_of() == OTHER


@pytest.mark.parametrize(
    "url",
    [
        "/tmp/actl-demo",
        "./actl-demo",
        "file:///tmp/actl-demo",
        "http://example.com/x.git",
        "ext::sh -c id",
        "https://alice:secret@example.com/x.git",
        "-uhttps://example.com/x.git",
    ],
)
def test_an_entry_with_a_url_that_is_not_accepted_is_left_out(env, url) -> None:
    env.publish(plugin(url=url), plugin("other", OTHER))
    (result,) = env.refresh()
    assert "entry 1 left out" in result["error"]
    assert "secret" not in result["error"]
    assert env.url_of() is None
    assert env.url_of("other") == OTHER


@pytest.mark.parametrize(
    "entry",
    [
        plugin("Bad Id"),
        plugin("core"),
        plugin(name="x\u001b[2J"),
        plugin(description="two\nlines"),
        plugin(name=""),
        plugin(tags="demo"),
        plugin(license="x" * 81),
    ],
)
def test_an_entry_that_is_not_usable_is_left_out(env, entry) -> None:
    env.publish(entry)
    assert "left out" in env.refresh()[0]["error"]
    assert index.entries(env.paths, env.config()) == []


@pytest.mark.parametrize("head", ["index = 2\n", "", "index = [\n"])
def test_a_broken_index_keeps_the_copy_that_worked(env, head) -> None:
    env.publish(plugin())
    env.refresh()
    env.publish(plugin(url=OTHER), head=head)
    assert env.refresh(max_age_s=0)[0]["error"]
    assert env.url_of() == DEMO


def test_an_unreachable_index_does_not_stop_the_others(env) -> None:
    env.urls.append(f"file://{env.root}/missing.git")
    env.publish(plugin())
    missing, good = env.refresh()
    assert missing["error"] and not missing["fetched"]
    assert good["fetched"]
    assert env.url_of() == DEMO


def test_two_urls_for_one_id_are_refused(env) -> None:
    env.publish(plugin(), name="one")
    env.publish(plugin(url=OTHER), name="two")
    env.refresh()
    with pytest.raises(Refused) as refused:
        env.url_of()
    assert refused.value.code == "plugin_conflict"
    assert DEMO in str(refused.value) and OTHER in str(refused.value)


def test_the_same_url_twice_is_no_conflict(env) -> None:
    env.publish(plugin(), name="one")
    env.publish(plugin(), name="two")
    env.refresh()
    assert env.url_of() == DEMO


def test_an_index_removed_from_the_config_is_forgotten(env) -> None:
    env.publish(plugin())
    env.refresh()
    env.urls.clear()
    assert env.url_of() is None


def booted(env: Env) -> argparse.Namespace:
    return argparse.Namespace(paths=env.paths, config=env.config())


def test_add_by_id_takes_the_url_of_the_index(env) -> None:
    env.publish(plugin())
    args = argparse.Namespace(source="demo", ref="")
    source, ident = installcmd._source_of(args, env.paths, env.config())
    assert (source.url, source.local, ident) == (DEMO, False, "demo")
    args.source = "nothing"
    with pytest.raises(NotFound):
        installcmd._source_of(args, env.paths, env.config())


def test_cmd_search(env) -> None:
    env.publish(plugin())
    out = io.StringIO()
    args = argparse.Namespace(word="hello", json=False, booted=booted(env))
    assert index.cmd_search(args, out) == 0
    assert "demo" in out.getvalue() and DEMO in out.getvalue()
    out = io.StringIO()
    args.json = True
    index.cmd_search(args, out)
    assert [r["id"] for r in json.loads(out.getvalue())["results"]] == ["demo"]


def test_two_urls_for_one_id_only_stop_add(env) -> None:
    """What mentions a missing plugin says nothing about it; `add ID` reports the conflict."""
    env.publish(plugin())
    env.publish(plugin(url="https://example.com/other.git"), name="two")
    env.refresh()
    with pytest.raises(Refused):
        env.url_of()
    settings = env.config()
    assert index.offered(env.paths, settings, "demo") is None
    assert ops._hint(env.paths, settings, "demo") == ""
    tree = helpers.make_tree(env.paths.home / "needy", "needy", requires={"demo": ""})
    helpers.home_with(tree, env.paths.home, linked=True)
    row = status.row(env.paths, env.config(), "needy")
    assert row["missing"]["plugins"] == [{"id": "demo"}]
    with pytest.raises(Refused) as error:
        ops.enable(env.paths, env.config(), ["needy"])
    assert error.value.code == "missing_prereq"
