"""scripts/size_check.py holds the program under its ceilings, wherever the clone lies."""

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "size_check.py"


@pytest.fixture(params=["clone", "testing/vendor/fixture/clone"])
def check(request, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The script over a small program: 4 counted lines of Python and 3 of JavaScript."""
    root = tmp_path / request.param
    pkg = root / "src" / "pkg"
    for folder in ("testing", "web/fixture", "web/vendor"):
        (pkg / folder).mkdir(parents=True)
        (pkg / folder / "more.py").write_text("x = 1\n" * 50)
        (pkg / folder / "more.js").write_text("f();\n" * 50)
    (pkg / "a.py").write_text(
        '"""Doc."""\n\n# a comment\nx = 1  # one\n\n    # more\ny = 2\nz = 3\n'
    )
    (pkg / "b.js").write_text("/** a\n * b */\nf();\n\n// no\ng(); // yes\n  /* no */\nh();\n")
    (pkg / "c.css").write_text("a {}\n" * 50)
    spec = importlib.util.spec_from_file_location("size_check_here", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ROOT", root)
    monkeypatch.setattr(module, "ALLOW", root / "none.txt")
    return module


def test_what_is_counted(check) -> None:
    assert check.totals() == {"Python": 4, "JavaScript": 3}


@pytest.mark.parametrize(
    ("python", "js", "said"), [(4, 3, ""), (3, 3, "Python: 4"), (4, 2, "JavaScript: 3")]
)
def test_it_fails_only_over_a_ceiling(check, monkeypatch, capsys, python, js, said) -> None:
    monkeypatch.setattr(check, "CEILINGS", {"Python": python, "JavaScript": js})
    assert check.main() == (1 if said else 0)
    err = capsys.readouterr().err
    assert (said in err) if said else not err
