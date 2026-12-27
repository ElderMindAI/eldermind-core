"""The one Swiss Ephemeris data file this engine uses: `seas_18.se1`, for Chiron.

Every other body is computed by the analytic (Moshier) theory built into the
library and needs no file. Chiron has no such theory, so without the file it
simply is not in the chart.

The file is **not in this repository**. It belongs to Astrodienst and is
licensed like the library itself (AGPL or the Swiss Ephemeris Professional
License), while this repository is source-available with all rights reserved, so
it must not be passed on from here. Fetch it from the authors, once per copy of
the engine; the SHA-256 is checked:

    python -m eldermind_core.ephe
    python -m eldermind_core.ephe path/to/seas_18.se1     (already downloaded)

Swiss Ephemeris keeps the search path separately in every thread, so the path is
set by each thread that asks for Chiron. Doing so changes no other body: the
planets keep coming from the Moshier theory, bit for bit
(`tests/test_ephe_file.py`). That holds as long as this directory has no `sepl`
or `semo` file, which would move the planets and the Moon to another theory.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Final

import swisseph as swe

DIRECTORY: Final[Path] = Path(__file__).resolve().parent
CHIRON_FILE: Final[Path] = DIRECTORY / "seas_18.se1"

#: Release `v2.10.3final` of github.com/aloistr/swisseph, the one that goes with
#: the library version pinned in `pyproject.toml`. Covers the years 1800-2399.
CHIRON_URL: Final[str] = (
    "https://raw.githubusercontent.com/aloistr/swisseph/af9823fe7b06ffefe3d3968fdc5680be8b5eec5f/ephe/seas_18.se1"
)
CHIRON_SHA256: Final[str] = "df4e9a08186f91e2c91f454ee2d404bf5ecbe61500b2324c28d26e6da2076dc6"

_thread = threading.local()


def chiron_available() -> bool:
    """Whether Chiron can be computed; also points this thread at the file."""
    if getattr(_thread, "ready", False):
        return True
    if not CHIRON_FILE.is_file():
        return False
    swe.set_ephe_path(str(DIRECTORY))
    _thread.ready = True
    return True


__all__ = ["CHIRON_FILE", "CHIRON_SHA256", "CHIRON_URL", "DIRECTORY", "chiron_available"]
