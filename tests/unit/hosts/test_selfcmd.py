import json
import subprocess
import sys
import zipfile
from pathlib import Path

from orberad.kernel import selfcmd

SOURCE = Path(selfcmd.__file__)
PROBE = "import json, sys\nif __name__ == '__main__':\n    print(json.dumps(sys.argv[1:]))\n"


def test_module_form_outside_an_archive() -> None:
    assert selfcmd.module_argv("a.b", "x", "y z") == [
        sys.executable,
        "-P",
        "-m",
        "a.b",
        "x",
        "y z",
    ]
    assert selfcmd.orberad_argv("mcp") == [sys.executable, "-P", "-m", "orberad", "mcp"]


def test_module_form_runs_from_any_directory(tmp_path: Path) -> None:
    (tmp_path / "orberad.py").write_text("raise SystemExit('the directory was imported')")
    argv = selfcmd.orberad_argv("--version")
    done = subprocess.run(argv, cwd=tmp_path, capture_output=True, text=True, check=True)
    assert "0." in done.stdout


def test_archive_form_inside_a_zip(tmp_path: Path) -> None:
    folder = tmp_path / "a b's $(x)"
    folder.mkdir()
    with zipfile.ZipFile(folder / "node.pyz", "w") as archive:
        files = {
            "__init__.py": "",
            "__main__.py": PROBE,
            "probe.py": PROBE,
            "kernel/__init__.py": "",
            "kernel/selfcmd.py": SOURCE.read_text(),
        }
        for name, source in files.items():
            # a fixed date: SOURCE_DATE_EPOCH of a build shell may lie before what a zip can hold
            archive.writestr(zipfile.ZipInfo(f"orberad/{name}"), source)
    # found from a relative path, used from another directory, as a hook of an agent is
    ask = (
        "import json, sys; sys.path.insert(0, 'node.pyz'); "
        "from orberad.kernel import selfcmd; "
        "print(json.dumps([selfcmd.orberad_argv('mcp', 'a b'), "
        "selfcmd.module_argv('orberad.probe', '--n', \"'q\")]))"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", ask], cwd=folder, capture_output=True, text=True, check=True
    )
    for argv, expected in zip(
        json.loads(done.stdout), [["mcp", "a b"], ["--n", "'q"]], strict=True
    ):
        assert argv[:3] == [sys.executable, "-P", "-c"]
        ran = subprocess.run(argv, cwd=tmp_path, capture_output=True, text=True, check=True)
        assert json.loads(ran.stdout) == expected
