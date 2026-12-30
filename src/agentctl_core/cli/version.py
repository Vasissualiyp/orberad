"""`actl --version`: what this program is, its licence and where its source is."""

from __future__ import annotations

import sys
from typing import TextIO

from agentctl_core import INTERFACE_VERSION, __version__
from agentctl_core.cli import output
from agentctl_core.kernel.about import LICENSE, source_url

NOTICE = f"Licence: GNU AGPL v3 or later ({LICENSE}). This program comes with no warranty."
NO_URL = "run `actl web serve` and open /about/source.tar.gz"


def run(as_json: bool, out: TextIO | None = None) -> int:
    out = out or sys.stdout
    url = source_url()
    if as_json:
        data = {
            "version": __version__,
            "interface": INTERFACE_VERSION,
            "license": LICENSE,
            "source": url,
        }
        output.emit_json(out, data)
    else:
        print(f"agentctl-core {__version__} (interface {INTERFACE_VERSION})", file=out)
        print(NOTICE, file=out)
        print(f"Source: {url or NO_URL}", file=out)
    return output.EXIT_OK
