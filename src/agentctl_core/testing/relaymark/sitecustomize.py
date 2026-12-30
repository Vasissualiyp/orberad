"""The mark of the stand-in ssh (testing.fakessh), which puts this directory on the path of the
`actl node call` it runs: `node.serve` is the same, with its relay seam answering "ssh".

Product code reads nothing of it. The directory takes itself off the path at once, so that no
program which the node starts, an agent's tmux server among them, has the mark."""

from __future__ import annotations

import contextlib
import functools
import importlib
import importlib.abc
import importlib.util
import os
import sys
from types import ModuleType

_HERE = os.path.dirname(os.path.abspath(__file__))
_NODE = "agentctl_core.hosts.node"


def _without(path: list[str]) -> list[str]:
    return [p for p in path if os.path.abspath(p or ".") != _HERE]


class _Relayed(importlib.abc.MetaPathFinder):
    """Gives `serve` its answer once the node module is there, wherever it is imported from."""

    def find_spec(self, name: str, path: object, target: object = None) -> object:
        if name != _NODE:
            return None
        sys.meta_path.remove(self)
        spec = importlib.util.find_spec(name)
        if spec is None or spec.loader is None:
            return None
        loader, run = spec.loader, spec.loader.exec_module

        def exec_module(module: ModuleType) -> None:
            run(module)
            if module.__name__ == _NODE:  # one loader serves a whole zip archive
                module.serve = functools.partial(module.serve, relay=lambda: "ssh")

        loader.exec_module = exec_module
        return spec


if "PYTHONPATH" in os.environ:
    kept = _without(os.environ["PYTHONPATH"].split(os.pathsep))
    os.environ["PYTHONPATH"] = os.pathsep.join(kept)
    if not os.environ["PYTHONPATH"]:
        del os.environ["PYTHONPATH"]
sys.meta_path.insert(0, _Relayed())
# the interpreter's own sitecustomize, which this one stood in front of
sys.path[:] = _without(sys.path)
del sys.modules["sitecustomize"]
with contextlib.suppress(ImportError):
    importlib.import_module("sitecustomize")
