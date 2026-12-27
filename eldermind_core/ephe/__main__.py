"""Put `seas_18.se1` in place: download it from the authors, or take a local copy."""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

from eldermind_core.ephe import CHIRON_FILE, CHIRON_SHA256, CHIRON_URL


def _is_right(data: bytes) -> bool:
    return hashlib.sha256(data).hexdigest() == CHIRON_SHA256


def install(source: str | None = None) -> str:
    """Write the file unless the right one is already there. Returns what happened."""
    if source is None and CHIRON_FILE.is_file() and _is_right(CHIRON_FILE.read_bytes()):
        return f"already there: {CHIRON_FILE}"
    if source is None:
        with urllib.request.urlopen(CHIRON_URL, timeout=60) as response:  # noqa: S310 - constant https address
            data = response.read()
    else:
        data = Path(source).read_bytes()
    if not _is_right(data):
        raise SystemExit(f"wrong SHA-256, nothing written: {source or CHIRON_URL}")
    # Written aside and renamed: a running process never opens half a file.
    partial = CHIRON_FILE.with_suffix(".part")
    partial.write_bytes(data)
    partial.replace(CHIRON_FILE)
    return f"written: {CHIRON_FILE} ({len(data)} bytes)"


if __name__ == "__main__":
    if len(sys.argv) > 2:
        raise SystemExit("usage: python -m eldermind_core.ephe [path/to/seas_18.se1]")
    print(install(sys.argv[1] if len(sys.argv) == 2 else None))
