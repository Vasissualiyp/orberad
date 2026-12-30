import sys
from pathlib import Path

from orberad.testing import plugins

ROOT = Path(__file__).resolve().parents[1]


def test_it_keeps_the_contract():
    try:
        assert plugins.contract(ROOT) == []
    finally:
        # the boot imported the package; other tests of one run start without it
        for name in [n for n in sys.modules if n.partition(".")[0] == "orberad_tally"]:
            del sys.modules[name]
