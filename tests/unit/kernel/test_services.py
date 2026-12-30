import pytest

from agentctl_core.kernel.errors import FrozenError, PointError, ServiceMissing
from agentctl_core.kernel.services import Services


@pytest.fixture
def services():
    services = Services()
    services.provide("core.thing", "obj", version="1.3", owner="core")
    return services


@pytest.mark.parametrize("spec", ["", ">=1.2,<2", "==1.3.0", ">1.2", "<=1.3", " >= 1 "])
def test_fitting_specs(services, spec):
    assert services.require("core.thing", spec) == "obj"


@pytest.mark.parametrize("spec", ["==1.0", ">=2", "<1.3", ">=1.2,<1.3"])
def test_other_specs(services, spec):
    assert services.get("core.thing", spec) is None
    with pytest.raises(ServiceMissing, match=r"1\.3"):
        services.require("core.thing", spec)


def test_missing_and_bad_input(services):
    assert services.get("nope") is None and services.version("nope") is None
    with pytest.raises(ServiceMissing):
        services.require("nope")
    with pytest.raises(ValueError):
        services.require("core.thing", "~=1")
    with pytest.raises(ValueError):
        services.provide("x", 1, version="one", owner="a")
    assert services.version("core.thing") == "1.3"


def test_duplicate_names_both_owners(services):
    with pytest.raises(PointError, match="by core and alpha"):
        services.provide("core.thing", 1, version="1.0", owner="alpha")


def test_frozen(services):
    services.freeze()
    with pytest.raises(FrozenError):
        services.provide("x", 1, version="1.0", owner="a")
