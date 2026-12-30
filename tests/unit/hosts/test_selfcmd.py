import json
import subprocess
import sys
import zipfile
from pathlib import Path

from agentctl_core.kernel import selfcmd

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
    assert selfcmd.actl_argv("mcp") == [sys.executable, "-P", "-m", "agentctl_core", "mcp"]


def test_module_form_runs_from_any_directory(tmp_path: Path) -> None:
    (tmp_path / "agentctl_core.py").write_text("raise SystemExit('the directory was imported')")
    argv = selfcmd.actl_argv("--version")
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
            archive.writestr(zipfile.ZipInfo(f"agentctl_core/{name}"), source)
    # found from a relative path, used from another directory, as a hook of an agent is
    ask = (
        "import json, sys; sys.path.insert(0, 'node.pyz'); "
        "from agentctl_core.kernel import selfcmd; "
        "print(json.dumps([selfcmd.actl_argv('mcp', 'a b'), "
        "selfcmd.module_argv('agentctl_core.probe', '--n', \"'q\")]))"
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
