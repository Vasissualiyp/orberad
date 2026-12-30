import pytest

from agentctl_core.kernel.config import Config, load
from agentctl_core.kernel.errors import ConfigError
from agentctl_core.kernel.paths import Paths


@pytest.fixture
def paths(tmp_path):
    paths = Paths.from_env({"ACTL_HOME": str(tmp_path)})
    paths.config_d.mkdir(parents=True)
    return paths


def test_defaults_when_files_are_missing(paths):
    config = load(paths)
    assert config.files == ()
    assert config.get("web.listen") == [{"address": "127.0.0.1:8790", "trust": "none"}]
    assert config.get("web.session.idle_days") == 7.0
    assert config.get("agents.default_kind") == "claude"
    assert config.get("nothing.here", 3) == 3
    assert config.section("plugins.x") == {}


def test_merge_order_and_replaced_arrays(paths):
    (paths.config_d / "20-b.toml").write_text(
        '[harness.claude]\nargs=["b"]\n[agents.env]\nB="2"\nA="b"'
    )
    (paths.config_d / "10-a.toml").write_text(
        '[harness.claude]\nargs=["a","a"]\n[agents.env]\nA="a"\n[instance]\nhost_name="box2"'
    )
    paths.config_file.write_text('[agents.env]\nA="main"')
    (paths.config_d / ".#10-a.toml").symlink_to("nowhere")
    config = load(paths)
    assert config.get("harness.claude.args") == ["b"]
    assert config.get("harness.claude.command") == ["claude"]
    assert config.get("agents.env") == {"A": "main", "B": "2"}
    assert config.get("instance.host_name") == "box2"
    assert [p.name for p in config.files] == ["10-a.toml", "20-b.toml", "config.toml"]


def test_bad_toml_names_file_and_line(paths):
    paths.config_file.write_text("[web]\n\npublic_url = \n")
    with pytest.raises(ConfigError) as raised:
        load(paths)
    assert raised.value.file == str(paths.config_file)
    assert raised.value.line == 3


@pytest.mark.parametrize(
    ("toml", "key"),
    [
        ('[web.session]\nidle_days = "x"', "web.session.idle_days"),
        ("[web.session]\nidle_days = true", "web.session.idle_days"),
        ('[harness.claude]\ncommand = "claude"', "harness.claude.command"),
        ("[agents.env]\nA = 1", "agents.env"),
        ("web = 3", "web must be a table"),
        ("[web]\nlisten = [{trust = 'none'}]", "web.listen"),
        ("[notify]\npush_hosts = 'example.com'", "notify.push_hosts"),
        ("[notify]\nsubject = 1", "notify.subject"),
        ('[timeline]\nretention_long = "a year"', "timeline.retention_long"),
        ("[timeline]\nwal = 'yes'", "timeline.wal"),
    ],
)
def test_wrong_core_types(paths, toml, key):
    (paths.config_d / "x.toml").write_text(toml)
    with pytest.raises(ConfigError, match=key) as raised:
        load(paths)
    assert raised.value.file.endswith("x.toml")


def test_unknown_keys_are_kept_and_listeners_get_a_trust(paths):
    paths.config_file.write_text(
        '[plugins.sample]\nx = 1\n[web]\nother = 2\n[[web.listen]]\naddress = "unix:/s"'
    )
    config = load(paths)
    assert config.section("plugins.sample") == {"x": 1}
    assert config.get("web.other") == 2
    assert config.get("web.listen") == [{"address": "unix:/s", "trust": "none"}]


def test_the_config_cannot_be_changed_from_outside():
    config = Config()
    config.get("web.listen").append({})
    config["agents"]["env"]["X"] = "1"
    assert len(config.get("web.listen")) == 1 and config.get("agents.env") == {}
    assert "web" in config and len(config) > 3
