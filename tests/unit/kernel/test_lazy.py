from __future__ import annotations

import asyncio
import sys
import threading
from pathlib import Path

import pytest

from agentctl_core.kernel.lazy import lazy, resolve


@pytest.fixture
def module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    name = "lazy_sample"
    (tmp_path / f"{name}.py").write_text(
        "import builtins, time\n"
        "builtins.lazy_imports = getattr(builtins, 'lazy_imports', 0) + 1\n"
        "time.sleep(0.05)\n"
        "def add(a, b=1): return a + b\n"
        "async def later(x): return x\n"
        "def fail(): raise NotImplementedError('planned: this')\n"
        "class Thing:\n"
        "    def twice(x): return 2 * x\n"
        "value = 3\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr("builtins.lazy_imports", 0, raising=False)
    yield name
    sys.modules.pop(name, None)


def test_imports_on_the_first_call_only(module: str) -> None:
    add = lazy(f"{module}:add")
    assert module not in sys.modules
    assert add(1) == 2 and add(1, b=4) == 5
    assert sys.modules[module]
    assert lazy(f"{module}:Thing.twice")(4) == 8


def test_name_and_repr_show_the_target(module: str) -> None:
    add = lazy(f"{module}:add")
    assert add.__name__ == f"{module}:add"
    assert f"{module}:add" in repr(add)
    assert module not in sys.modules


def test_one_import_for_many_threads(module: str) -> None:
    add = lazy(f"{module}:add")
    results: list[int] = []
    threads = [threading.Thread(target=lambda: results.append(add(2))) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    import builtins

    assert results == [3] * 8 and builtins.lazy_imports == 1


def test_async_targets_are_awaited_by_the_caller(module: str) -> None:
    assert asyncio.run(lazy(f"{module}:later")(7)) == 7


def test_errors_of_the_call_are_not_wrapped(module: str) -> None:
    with pytest.raises(NotImplementedError, match="planned: this"):
        lazy(f"{module}:fail")()


@pytest.mark.parametrize(
    "target", ["", "nocolon", ":attr", "mod:", "no_such_module_x:y", "os:no_such", ".os:sep"]
)
def test_a_bad_target_names_itself(target: str) -> None:
    call = lazy(target)  # nothing happens yet
    for attempt in (call, lambda: resolve(target)):
        with pytest.raises(ImportError) as error:
            attempt()
        assert target in str(error.value)


def test_a_module_that_fails_at_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "lazy_broken.py").write_text("raise RuntimeError('boom')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.raises(ImportError, match=r"lazy_broken:x.*boom"):
        resolve("lazy_broken:x")


def test_resolve_gives_any_object_lazy_only_callables(module: str) -> None:
    assert resolve(f"{module}:value") == 3
    with pytest.raises(ImportError, match="not callable"):
        lazy(f"{module}:value")()
