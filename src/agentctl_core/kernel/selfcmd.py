"""How to run this same program again, from an installation or from the node archive."""

from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

import agentctl_core


def _archive() -> str | None:
    """The zip archive the package was imported from, else None."""
    for parent in Path(os.path.abspath(agentctl_core.__file__)).parents:
        if parent.is_file() and zipfile.is_zipfile(parent):
            return str(parent)
    return None


def module_argv(module: str, *args: str) -> list[str]:
    """The argv that runs `module` of this program with `args`.

    -P keeps the working directory off the module path: what lies there must not be imported.
    """
    archive = _archive()
    if archive is None:
        return [sys.executable, "-P", "-m", module, *args]
    code = (
        f"import runpy, sys; sys.path.insert(0, {archive!r}); "
        f"runpy.run_module({module!r}, run_name='__main__', alter_sys=True)"
    )
    return [sys.executable, "-P", "-c", code, *args]


def actl_argv(*args: str) -> list[str]:
    """The argv that runs this same actl program with `args`."""
    return module_argv("agentctl_core", *args)
