"""plugin.toml: what is accepted, what is refused and how the refusal reads."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from orberad.plugins import manifest
from orberad.plugins.manifest import ManifestError, Need

# The example of plugin contract version 0, which stays valid as written.
V0 = """
manifest = 1
id = "sample"
name = "Sample"
version = "0.1.0"
description = "One plain sentence."
license = "AGPL-3.0-or-later"
[requires]
core = ">=1,<2"
[optional]
[python]
dependencies = []
[system]
commands = []
services = []
[entry]
python = "orberad_sample:contributor"
"""


def parse(text: str = V0) -> manifest.Manifest:
    return manifest.parse(text, root=Path("/tree"))


def changed(old: str, new: str) -> str:
    assert old in V0
    return V0.replace(old, new)


def test_contract_v0_example_parses() -> None:
    m = parse()
    assert (m.id, m.name, m.version, m.core) == ("sample", "Sample", "0.1.0", ">=1,<2")
    assert m.entry == "orberad_sample:contributor"
    assert m.requires == m.optional == {}
    assert m.python == m.commands == m.services == m.warnings == ()
    assert (m.homepage, m.node_entry) == ("", "")
    assert m.uses == {"network": (), "files": (), "programs": ()}
    assert m.root == Path("/tree")


@pytest.mark.parametrize(
    ("line", "key"),
    [
        ("manifest = 1", "manifest"),
        ('id = "sample"', "id"),
        ('name = "Sample"', "name"),
        ('version = "0.1.0"', "version"),
        ('description = "One plain sentence."', "description"),
        ('license = "AGPL-3.0-or-later"', "license"),
        ('core = ">=1,<2"', "requires.core"),
        ('python = "orberad_sample:contributor"', "entry.python"),
    ],
)
def test_a_missing_required_key_is_named(line: str, key: str) -> None:
    with pytest.raises(ManifestError, match=f"^plugin.toml: {key}: is required"):
        parse(changed(line, ""))


@pytest.mark.parametrize(
    ("old", "new", "key"),
    [
        ("manifest = 1", "manifest = 2", "manifest"),
        ("manifest = 1", "manifest = true", "manifest"),
        ('id = "sample"', 'id = "Sample"', "id"),
        ('id = "sample"', 'id = "core"', "id"),
        ('id = "sample"', 'id = "sample-a"', "id"),
        ('name = "Sample"', f'name = "{"x" * 61}"', "name"),
        ('name = "Sample"', 'name = "a\\u001b[2Kb"', "name"),
        ('name = "Sample"', 'name = "a\\u202eb"', "name"),
        ('version = "0.1.0"', 'version = "0.1"', "version"),
        ('description = "One plain sentence."', f'description = "{"x" * 201}"', "description"),
        ('license = "AGPL-3.0-or-later"', 'license = ""', "license"),
        ('name = "Sample"', 'name = "Sample"\nhomepage = "http://example.com/"', "homepage"),
        ('name = "Sample"', 'name = "Sample"\nhomepage = "https://["', "homepage"),
        ('core = ">=1,<2"', 'core = "~=1.0"', "requires.core"),
        ('core = ">=1,<2"', 'core = ">=1"\nsample = ""', "requires.sample"),
        ('core = ">=1,<2"', 'core = ">=1"\nother = "1.x"', "requires.other"),
        ("[optional]", '[optional]\ncore = ""', "optional.core"),
        ('"orberad_sample:contributor"', '"orberad_other:contributor"', "entry.python"),
        ('"orberad_sample:contributor"', '"orberad_sampler:contributor"', "entry.python"),
        ('"orberad_sample:contributor"', '"orberad_sample"', "entry.python"),
        ('"orberad_sample:contributor"', '"orberad_sample:c"\nnode = "os:system"', "entry.node"),
        ("commands = []", 'commands = [{name = "tmux"}]', r"system.commands\[0\].reason"),
        (
            "commands = []",
            'commands = [{name = "a", reason = "b", check = []}]',
            r"system.commands\[0\].check",
        ),
        ("services = []", "services = [3]", r"system.services\[0\]"),
        ("dependencies = []", 'dependencies = "httpx"', "python.dependencies"),
    ],
)
def test_bad_values_are_refused_with_their_key(old: str, new: str, key: str) -> None:
    with pytest.raises(ManifestError, match=f"plugin.toml: {key}: "):
        parse(changed(old, new))


@pytest.mark.parametrize(
    ("item", "why"),
    [
        ("pkg @ https://example.com/pkg.whl", "direct URL"),
        ("https://example.com/pkg.whl", "direct URL"),
        ("--index-url https://example.com/", "direct URL"),
        ("httpx --hash=sha256:00", "not a requirement"),
        ("-r other.txt", "not a requirement"),
        ("httpx\n", "control characters"),
        ("x" * 201, "longer than 200"),
    ],
)
def test_requirements_that_are_not_plain_are_refused(item: str, why: str) -> None:
    text = changed("dependencies = []", f"dependencies = [{json.dumps(item)}]")
    with pytest.raises(ManifestError, match=why):
        parse(text)


def test_at_most_30_requirements() -> None:
    items = json.dumps([f"p{n}" for n in range(31)])
    with pytest.raises(ManifestError, match="more than 30"):
        parse(changed("dependencies = []", f"dependencies = {items}"))


def test_full_manifest() -> None:
    text = changed(
        "commands = []",
        'commands = ["tmux", {name = "rclone", reason = "to sync", check = ["rclone", "version"],'
        " optional = true}]",
    )
    text = text.replace(
        "services = []",
        'services = ["Home Assistant", {name = "Store", reason = "to save", setting = "url"}]',
    )
    text = text.replace(
        "dependencies = []", """dependencies = ["httpx[http2]>=0.27; os_name=='a'"]"""
    )
    text = text.replace('core = ">=1,<2"', 'core = ">=1,<2"\nhomebox = ">=0.2,<1"')
    text = text.replace("[optional]", '[optional]\nvoice = ""')
    text = text.replace(':contributor"', ':contributor"\nnode = "orberad_sample.node:contributor"')
    text += '[uses]\nnetwork = ["api.example.com"]\nprograms = ["tmux"]\n'
    m = parse(text)
    assert m.requires == {"homebox": ">=0.2,<1"}
    assert m.optional == {"voice": ""}
    assert m.commands == (
        Need("tmux"),
        Need("rclone", "to sync", optional=True, check=("rclone", "version")),
    )
    assert m.services == (Need("Home Assistant"), Need("Store", "to save", setting="url"))
    assert m.node_entry == "orberad_sample.node:contributor"
    assert m.uses == {"network": ("api.example.com",), "files": (), "programs": ("tmux",)}
    data = manifest.to_dict(m)
    assert data["root"] == "/tree"
    assert data["commands"][1]["check"] == ["rclone", "version"]
    assert json.loads(json.dumps(data)) == data


def test_unknown_keys_warn() -> None:
    m = parse(changed('name = "Sample"', 'name = "Sample"\nextra = 1') + "[uses]\ncamera = []\n")
    assert m.warnings == (
        "plugin.toml: unknown key 'extra'",
        "plugin.toml: unknown key 'uses.camera'",
    )


@pytest.mark.parametrize("text", ["not toml [", "x = " + "[" * 100_000])
def test_unreadable_toml(text: str) -> None:
    with pytest.raises(ManifestError, match="not valid TOML"):
        parse(text)


def test_read(tmp_path: Path) -> None:
    with pytest.raises(ManifestError, match=r"plugin\.toml: cannot read"):
        manifest.read(tmp_path)
    file = tmp_path / "plugin.toml"
    file.write_text(V0)
    assert manifest.read(tmp_path).root == tmp_path
    file.write_bytes(b"\xff")
    with pytest.raises(ManifestError, match="not UTF-8"):
        manifest.read(tmp_path)
    file.write_text(V0 + "#" * manifest.MAX_BYTES)
    with pytest.raises(ManifestError, match="larger than 64 KiB"):
        manifest.read(tmp_path)


def test_read_does_not_open_a_pipe(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "plugin.toml")
    with pytest.raises(ManifestError, match="not a file"):
        manifest.read(tmp_path)


@pytest.mark.parametrize(
    ("version", "spec", "expected"),
    [
        ("1.3", ">=1,<2", True),
        ("2.0", ">=1,<2", False),
        ("0.1.0", ">=0.2,<1", False),
        ("0.2.0", ">=0.2", True),
        ("1.2.3", "==1.2.3", True),
        ("1.2.3", ">1.2.3", False),
        ("1.2.3", "<=1.2.3", True),
        ("9.9.9", "", True),
        ("9.9.9", "*", True),
    ],
)
def test_fits(version: str, spec: str, expected: bool) -> None:
    assert manifest.fits(version, spec) is expected


@pytest.mark.parametrize(("version", "spec"), [("1", ""), ("1.0", "^1"), ("1.0", ">=1..0")])
def test_fits_refuses_bad_input(version: str, spec: str) -> None:
    with pytest.raises(ManifestError):
        manifest.fits(version, spec)


def test_ids_and_package_names() -> None:
    assert manifest.package_name("homebox-xr") == "orberad_homebox_xr"
    manifest.check_id("a" * 40)
    manifest.check_id("web", reserved=False)
    for bad in ["", "a" * 41, "1a", "a_b", "a\n", "web"]:
        with pytest.raises(ManifestError):
            manifest.check_id(bad)
    assert ManifestError("x").code == "manifest"
