"""Ends the process while it is imported: whatever loads it must name it, not die silently."""

import os

os._exit(9)
