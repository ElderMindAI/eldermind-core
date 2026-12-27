"""The Chiron file: it moves nothing else, works in every thread, and is the right one.

Without the file these tests are skipped; put it in place with
`python -m eldermind_core.ephe`.
"""

from __future__ import annotations

import struct
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import pytest
import swisseph as swe

from eldermind_core import ephe
from eldermind_core.ephe import __main__ as installer
from eldermind_core.services.western_chart import BODY_IDS, bodies_now, western_chart

needs_file = pytest.mark.skipif(
    not ephe.CHIRON_FILE.is_file(), reason="no seas_18.se1: run `python -m eldermind_core.ephe`"
)

MOMENTS = [2415020.5 + i * 733.137 for i in range(100)]  # 1900 to 2100

#: Apparent geocentric longitude of Chiron, ecliptic and equinox of date, from
#: JPL Horizons (target 2060, observer 500@399, quantity 31), read on 2026-12-27.
#: The far ends differ by the unknown part of delta T, not by the orbit.
HORIZONS_CHIRON: list[tuple[tuple[int, int, int, float], float]] = [
    ((1903, 4, 11, 5.25), 292.5776530),
    ((1925, 8, 30, 22 + 40 / 60), 28.0018575),
    ((1941, 1, 7, 13 + 5 / 60), 119.2461627),
    ((1958, 6, 19, 2.5), 322.4674929),
    ((1969, 11, 2, 17 + 55 / 60), 3.1120390),
    ((1977, 3, 25, 9 + 20 / 60), 29.8048296),
    ((1988, 10, 14, 23 + 10 / 60), 97.1692032),
    ((1999, 12, 31, 12.0), 251.5029861),
    ((2011, 7, 4, 6.75), 335.1765921),
    ((2024, 2, 29, 19 + 35 / 60), 17.2245032),
    ((2050, 5, 5, 0.0), 250.3309824),
    ((2098, 9, 21, 14 + 25 / 60), 214.8446864),
]


def in_new_thread(work: Callable[[], object]) -> object:
    """Swiss Ephemeris has its own state in every thread, so this starts clean."""
    with ThreadPoolExecutor(1) as pool:
        return pool.submit(work).result()


def bits(chiron_between: bool = False) -> list[tuple]:
    """Everything else the engine reads from the library, as raw bytes."""
    found: list[tuple] = []
    for jd in MOMENTS:
        for name, pid in {**BODY_IDS, "MeanNode": swe.MEAN_NODE}.items():
            if name == "Chiron":
                continue
            for flags in (0, swe.FLG_SPEED, swe.FLG_SIDEREAL):
                if chiron_between:
                    swe.calc_ut(jd, swe.CHIRON, swe.FLG_SPEED)
                position, used = swe.calc_ut(jd, pid, flags)
                found.append((jd, name, flags, struct.pack("<6d", *position), used))
        cusps, axes = swe.houses_ex(jd, 50.06, 19.94, b"P", 0)
        found.append((jd, "houses", struct.pack("<12d", *cusps), struct.pack("<8d", *axes)))
        found.append((jd, "delta T and ayanamsa", struct.pack("<2d", swe.deltat(jd), swe.get_ayanamsa(jd))))
    return found


@needs_file
def test_the_file_changes_no_other_number() -> None:
    def work() -> tuple[list[tuple], ...]:
        swe.set_sid_mode(swe.SIDM_LAHIRI)
        without = bits()
        with pytest.raises(swe.Error):
            swe.calc_ut(MOMENTS[0], swe.CHIRON, 0)
        assert ephe.chiron_available()
        swe.set_sid_mode(swe.SIDM_LAHIRI)
        after = bits()
        return without, after, bits(chiron_between=True)

    without, after, mixed = in_new_thread(work)
    assert after == without
    assert mixed == without


@needs_file
def test_every_thread_gets_chiron_and_the_same_chart() -> None:
    barrier = threading.Barrier(4)

    def work(_: int) -> dict:
        barrier.wait(timeout=30)
        return western_chart(2451943.0625, 50.0619, 19.9369)

    with ThreadPoolExecutor(4) as pool:
        charts = list(pool.map(work, range(4)))
    assert "Chiron" in {body["name"] for body in charts[0]["bodies"]}
    assert all(chart == charts[0] for chart in charts)


@needs_file
@pytest.mark.parametrize(("moment", "longitude"), HORIZONS_CHIRON)
def test_chiron_agrees_with_jpl(moment: tuple[int, int, int, float], longitude: float) -> None:
    assert ephe.chiron_available()
    ours = swe.calc_ut(swe.julday(*moment), swe.CHIRON, 0)[0][0]
    assert abs((ours - longitude + 180.0) % 360.0 - 180.0) * 3600.0 < 1.0


def test_only_the_chiron_file_may_lie_there() -> None:
    """A `sepl` or `semo` file would move the planets and the Moon to another theory."""
    assert {path.name for path in ephe.DIRECTORY.glob("*.se*")} <= {ephe.CHIRON_FILE.name}


@needs_file
def test_the_file_is_the_pinned_one() -> None:
    assert installer._is_right(ephe.CHIRON_FILE.read_bytes())


def test_without_the_file_only_chiron_is_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(ephe, "CHIRON_FILE", tmp_path / "seas_18.se1")

    def work() -> tuple[list[str], dict]:
        return list(bodies_now()), western_chart(2451943.0625, 50.0619, 19.9369)

    names, chart = in_new_thread(work)
    assert names == [name for name in BODY_IDS if name != "Chiron"]
    assert [body["name"] for body in chart["bodies"]] == names
    assert "Chiron" not in str(chart)


def test_a_wrong_file_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    target, wrong = tmp_path / "seas_18.se1", tmp_path / "other"
    wrong.write_bytes(b"not an ephemeris")
    monkeypatch.setattr(installer, "CHIRON_FILE", target)
    with pytest.raises(SystemExit):
        installer.install(str(wrong))
    assert not target.exists()
