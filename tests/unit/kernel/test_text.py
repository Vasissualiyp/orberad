import pytest

from agentctl_core.kernel.text import cap, one_line, plain, safe_name, strip_ansi


def test_cap_and_one_line():
    assert cap("abc", 2) == ("ab", True)
    assert cap("ab", 2) == ("ab", False)
    assert cap(None, 2) == ("", False)
    assert cap(12345, 3) == ("123", True)
    assert one_line("  a\n\tb   c ", 3) == "a b"
    assert one_line(None, 3) == ""


@pytest.mark.parametrize(
    ("given", "shown"),
    [
        (None, ""),
        ("plain text", "plain text"),
        ("[not json", "[not json"),
        ("{x} marks the spot", "{x} marks the spot"),
        ({"type": "t", "message": "m"}, "m"),
        ('{"error": {"message": "deep"}}', "deep"),
        ("{'type': 'provider.no-route'}", "provider.no-route"),
        ({"a": 1, "b": None}, "a=1 b="),
        (["x", None, {"name": "y"}], "x; y"),
        (7, "7"),
    ],
)
def test_plain(given, shown):
    assert plain(given) == shown


def test_plain_survives_deep_input():
    assert isinstance(plain("[" * 100000), str)
    nested = []
    for _ in range(5000):
        nested = [nested]
    assert isinstance(plain(nested), str)


def test_strip_ansi():
    coloured = "\x1b[1;31mred\x1b[0m \x1b]0;title\x07ok \x1b]8;;u\x1b\\link\x1b(B\x1b7\x1b[?25l"
    assert strip_ansi(coloured) == "red ok link"


@pytest.mark.parametrize(
    ("given", "name"),
    [
        ("../../etc/passwd", "passwd"),
        ("a\\b\\c.txt", "c.txt"),
        ("-rf", "rf"),
        ("  .hidden", "hidden"),
        ("x\u202etxt.exe\x00\n", "xtxt.exe"),
        ("a  b??c.", "a_b_c"),
        ("ünï.png", "ünï.png"),
        ("...", "file"),
        ("", "file"),
    ],
)
def test_safe_name(given, name):
    assert safe_name(given) == name


def test_safe_name_is_bounded_and_keeps_the_extension():
    assert safe_name("a" * 300 + ".tar.gz", 20) == "a" * 17 + ".gz"
    assert len(safe_name("𝔸" * 200 + ".png").encode()) <= 255
    for n in range(1, 8):
        assert 0 < len(safe_name("name.extension", n)) <= n
        assert 0 < len(safe_name("", n)) <= n
