from dataclasses import dataclass

import pytest

from agentctl_core.kernel.errors import FrozenError, PointError
from agentctl_core.kernel.points import Points


@dataclass
class Item:
    method: str
    path: str = "/x"


@pytest.fixture
def points():
    points = Points()
    points.define("core.items", Item, owner="core", key="method")
    return points


def test_owner_namespace(points):
    points.define("sample-a.items", None, owner="sample-a")
    for name, owner in [
        ("core.other", "sample-a"),
        ("sample-b.items", "sample-a"),
        ("sample-a.", "sample-a"),
        ("items", "sample-a"),
        ("Bad.x", "Bad"),
    ]:
        with pytest.raises(PointError):
            points.define(name, None, owner=owner)


def test_duplicates_name_both_owners(points):
    points.define("p.x", None, owner="p")
    with pytest.raises(PointError, match=r"by p and p"):
        points.define("p.x", None, owner="p")
    points.contribute("core.items", Item("GET"), owner="alpha")
    with pytest.raises(PointError, match=r"by alpha and beta"):
        points.contribute("core.items", Item("GET"), owner="beta")
    assert len(points.items("core.items")) == 1


def test_tuple_keys_and_dict_items(points):
    points.define("core.r", None, owner="core", key=("method", "path"))
    points.contribute("core.r", {"method": "GET", "path": "/api/x"}, owner="a")
    points.contribute("core.r", Item("POST"), owner="b")
    assert points.get("core.r", "GET /api/x") == {"method": "GET", "path": "/api/x"}
    assert points.owner_of("core.r", "POST /x") == "b"
    assert points.get("core.r", "none") is None and points.owner_of("core.r", "none") is None
    with pytest.raises(PointError, match="no path"):
        points.contribute("core.r", {"method": "GET"}, owner="a")


def test_points_without_a_key_keep_order(points):
    points.define("core.free", None, owner="core")
    for n in (2, 1, 2):
        points.contribute("core.free", n, owner="a")
    assert points.items("core.free") == (2, 1, 2)
    assert points.defined() == ("core.items", "core.free")


def test_type_check_validator_and_unknown_point(points):
    with pytest.raises(PointError, match="not Item"):
        points.contribute("core.items", "text", owner="a")

    def refuse(item, owner):
        raise PointError(f"no {owner}")

    points.define("core.picky", None, owner="core", key="id", validate=refuse)
    with pytest.raises(PointError, match="no a"):
        points.contribute("core.picky", {"id": "1"}, owner="a")
    assert points.items("core.picky") == ()
    with pytest.raises(PointError):
        points.contribute("core.absent", 1, owner="a")
    with pytest.raises(PointError):
        points.items("core.absent")


def test_frozen(points):
    points.freeze()
    assert points.frozen
    with pytest.raises(FrozenError):
        points.define("core.new", None, owner="core")
    with pytest.raises(FrozenError):
        points.contribute("core.items", Item("GET"), owner="a")
