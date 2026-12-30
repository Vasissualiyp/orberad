"""model.types is every declared type under one name: it only re-exports."""

from __future__ import annotations

import ast
from pathlib import Path

from agentctl_core.kernel import types as kernel_types
from agentctl_core.model import actions, agent, fleet, history, lifecycle, turns
from agentctl_core.model import types as model_types

SUBJECTS = (agent, turns, actions, fleet, history, lifecycle)


def test_every_name_is_the_object_of_its_subject_module() -> None:
    for name in model_types.__all__:
        homes = [m for m in (*SUBJECTS, kernel_types) if name in vars(m)]
        assert homes, name
        assert all(vars(m)[name] is getattr(model_types, name) for m in homes), name


def test_every_declared_class_is_reexported() -> None:
    for module in SUBJECTS:
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                assert node.name in model_types.__all__, node.name


def test_the_module_holds_no_logic() -> None:
    tree = ast.parse(Path(model_types.__file__).read_text(encoding="utf-8"))
    for node in tree.body[1:]:  # after the docstring
        is_all = isinstance(node, ast.Assign) and node.targets[0].id == "__all__"
        assert isinstance(node, ast.ImportFrom) or is_all, ast.dump(node)
    assert len(set(model_types.__all__)) == len(model_types.__all__)
