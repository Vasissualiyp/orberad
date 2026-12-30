from orberad.testing.web import exchange
from orberad.web.pipeline import listener


def test_the_exchange_learns_its_listener() -> None:
    ex = exchange()
    assert listener.stage(ex) is None
    assert (ex.listener, ex.trust) == ("127.0.0.1:8790", "none")
