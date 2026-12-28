"""Transits to a birth chart, checked against a plain scan and against the calendar of a year.

The scan never uses the search under test: it reads the longitude of the
ephemeris on a fixed grid. All birth data is made up.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from eldermind_core.core.errors import DateOutOfRangeError
from eldermind_core.services.ephemeris import _utc_to_julian_day_ut
from eldermind_core.services.natal_transits import SCANS, TRANSITING, natal_transits
from eldermind_core.services.transits import EXACT_ORB, aspect_orb, tropical_longitude
from eldermind_core.services.year_windows import SPAN_ORBS, aspect_spans, natal_point, point_range

UTC = timezone.utc
MINUTE = timedelta(minutes=1)
ANGLES = {"Conjunction": 0.0, "Sextile": 60.0, "Square": 90.0, "Trine": 120.0, "Opposition": 180.0}
LONGITUDES = {
    "Sun": 54.31, "Moon": 298.71, "Mercury": 39.18, "Venus": 12.42, "Mars": 348.9, "Jupiter": 99.74, "Saturn": 295.12,
    "Uranus": 278.96, "Neptune": 284.23, "Pluto": 225.85, "NorthNode": 310.17, "Ascendant": 171.4, "Midheaven": 81.05,
}  # fmt: skip
POINTS = [natal_point(name, longitude) for name, longitude in LONGITUDES.items()]


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)


def parse(stamp: str) -> datetime:
    assert stamp.endswith(":00Z")
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def engine_name(body: str) -> str:
    return "TrueNode" if body == "NorthNode" else body


def orb_at(window: dict, moment: datetime, half_width: float = 0.0) -> float:
    longitude = tropical_longitude(_utc_to_julian_day_ut(moment), engine_name(window["body"]))
    return max(0.0, aspect_orb(longitude, LONGITUDES[window["point"]], ANGLES[window["aspect"]]) - half_width)


def in_force(windows: list[dict], moment: datetime) -> set[tuple[str, str, str]]:
    return {
        (w["body"], w["aspect"], w["point"])
        for w in windows
        if any(parse(s["from"]) <= moment <= parse(s["until"]) for s in w["stays"])
    }


@pytest.fixture(scope="module")
def january() -> list[dict]:
    return natal_transits(POINTS, utc(2027, 1, 1), utc(2027, 2, 1))


def test_everything_in_force_is_there_and_nothing_else(january: list[dict]) -> None:
    """Every body, point and aspect, every three hours of a month, by hand."""
    for hour in range(0, 31 * 24 + 1, 3):
        moment = utc(2027, 1, 1) + timedelta(hours=hour)
        jd = _utc_to_julian_day_ut(moment)
        expected, edge = set(), set()
        for body in TRANSITING:
            longitude = tropical_longitude(jd, engine_name(body))
            for name, natal in LONGITUDES.items():
                for aspect, angle in ANGLES.items():
                    beyond = aspect_orb(longitude, natal, angle) - SCANS[body].orb
                    if beyond <= 0:
                        expected.add((body, aspect, name))
                    # The minute of the edge itself, and the node, whose wobble over the edge is one stay.
                    if abs(beyond) < 0.01 or (body == "NorthNode" and abs(beyond) < 0.6):
                        edge.add((body, aspect, name))
        assert in_force(january, moment) - edge == expected - edge, moment


def test_the_moments_are_the_moments(january: list[dict]) -> None:
    for window in january:
        orb = SCANS[window["body"]].orb
        for stay in window["stays"]:
            for at, inside in ((parse(stay["from"]), 1), (parse(stay["until"]), -1)):
                # Within a minute of the edge, on either side of it.
                assert orb_at(window, at + 2 * inside * MINUTE) < orb < orb_at(window, at - 2 * inside * MINUTE), window
        assert window["passes"], window
        for found in window["passes"]:
            at = parse(found["at"])
            assert orb_at(window, at) == pytest.approx(found["orb"], abs=0.012)
            assert found["exact"] == (found["orb"] < EXACT_ORB)
            assert any(parse(s["from"]) <= at <= parse(s["until"]) for s in window["stays"])
            if found["exact"] and window["body"] != "NorthNode":
                assert (
                    orb_at(window, at) <= min(orb_at(window, at - 3 * MINUTE), orb_at(window, at + 3 * MINUTE)) + 1e-9
                )


def test_the_same_windows_as_in_the_calendar_of_a_year() -> None:
    """Whoever has both must find the same dates: this is what the paid calendar prints."""
    names = {"Sun": "Sun", "Moon": "Moon", "NorthNode": "TrueNode", "Ascendant": "Ascendant", "Midheaven": "Midheaven"}
    points = [natal_point(engine, LONGITUDES[name]) for name, engine in names.items()]
    year = aspect_spans(points, 2027)
    ours = natal_transits(
        points,
        utc(2026, 12, 31, 23),
        utc(2027, 12, 31, 23),
        ["Mars", "Jupiter", "Saturn", "Uranus", "Neptune", "Pluto", "NorthNode"],
    )
    found = {(engine_name(w["body"]), w["aspect"], w["point"], w["stays"][0]["from"]): w for w in ours}
    assert len(year) > 8
    for window in year:
        same = found[window["body"], window["aspect"], window["target"], window["start_utc"].replace("Z", ":00Z")]
        assert same["stays"][-1]["until"] == window["end_utc"].replace("Z", ":00Z")
        assert len(same["stays"]) == len(window["segments"])
        assert [p["at"] for p in same["passes"]] == [p["moment_utc"].replace("Z", ":00Z") for p in window["passes"]]
        assert [p["exact"] for p in same["passes"]] == [p["exact"] for p in window["passes"]]


def test_a_window_reaches_beyond_the_days_asked_about(january: list[dict]) -> None:
    window = next(w for w in january if (w["body"], w["aspect"], w["point"]) == ("Jupiter", "Square", "Sun"))
    assert [s["from"][:10] for s in window["stays"]] == ["2026-10-20", "2027-01-09", "2027-06-17"]
    assert window["stays"][-1]["until"].startswith("2027-07-04")
    assert [(p["at"][:10], p["retrograde"]) for p in window["passes"]] == [
        ("2026-10-31", False),
        ("2027-01-24", True),
        ("2027-06-26", False),
    ]


def test_a_pause_between_two_passes_is_no_transit() -> None:
    """In December Jupiter is away from the square it comes back to in January."""
    december = natal_transits(POINTS, utc(2026, 12, 1), utc(2026, 12, 20), ["Jupiter"])
    assert ("Square", "Sun") not in {(w["aspect"], w["point"]) for w in december}


def test_two_sides_of_an_aspect_are_two_events() -> None:
    """Venus gets from the trine before a point to the trine after it within the pause that joins a loop."""
    found = natal_transits([natal_point("Sun", 0.0)], utc(2027, 1, 1), utc(2027, 12, 31), ["Venus"])
    trines = [w for w in found if w["aspect"] == "Trine"]
    assert len(trines) >= 2
    assert all(len(w["stays"]) == 1 for w in trines)


def test_mercury_between_two_noons_is_found() -> None:
    """At its fastest it crosses the orb of 1 degree in less than a day: exact at midnight, away at both noons."""
    [window] = natal_transits([natal_point("Sun", 34.37)], utc(2027, 4, 26), utc(2027, 4, 28), ["Mercury"])
    assert (window["aspect"], window["passes"][0]["at"][:13]) == ("Conjunction", "2027-04-27T00")


def test_an_arc_makes_exact_a_stretch_of_time() -> None:
    arc = point_range("Sun", [313.9, 314.4, 314.9])
    windows = natal_transits([arc], utc(2027, 1, 1), utc(2027, 3, 1))
    assert {w["body"] for w in windows} >= {"Sun", "Moon", "Mercury"}
    for window in windows:
        for found in window["passes"]:
            if not found["exact"]:
                assert "exact_from" not in found
                continue
            begin, end = parse(found["exact_from"]), parse(found["exact_until"])
            assert begin <= parse(found["at"]) <= end
            for edge in (begin, end):
                longitude = tropical_longitude(_utc_to_julian_day_ut(edge), engine_name(window["body"]))
                assert aspect_orb(longitude, 314.4, ANGLES[window["aspect"]]) == pytest.approx(
                    0.5 + EXACT_ORB, abs=0.02
                )
    moon = [w for w in windows if w["body"] == "Moon"]
    # A degree of arc and a tenth: about two hours of the Moon.
    for window in moon:
        length = parse(window["passes"][0]["exact_until"]) - parse(window["passes"][0]["exact_from"])
        assert timedelta(hours=1.6) < length < timedelta(hours=2.4)


def test_two_months_together_are_the_same_as_both_at_once() -> None:
    first = natal_transits(POINTS, utc(2027, 1, 1), utc(2027, 2, 1), ["Moon", "Mercury", "Saturn"])
    second = natal_transits(POINTS, utc(2027, 2, 1), utc(2027, 3, 1), ["Moon", "Mercury", "Saturn"])
    whole = natal_transits(POINTS, utc(2027, 1, 1), utc(2027, 3, 1), ["Moon", "Mercury", "Saturn"])
    key = lambda w: (w["body"], w["aspect"], w["point"], w["stays"][0]["from"])  # noqa: E731
    joined = {key(w): w for w in [*first, *second]}
    assert joined == {key(w): w for w in whole}


def test_bad_moments() -> None:
    with pytest.raises(ValueError):
        natal_transits(POINTS, datetime(2027, 1, 1), utc(2027, 1, 2))
    with pytest.raises(ValueError):
        natal_transits(POINTS, utc(2027, 1, 2), utc(2027, 1, 1))
    with pytest.raises(DateOutOfRangeError):
        natal_transits(POINTS, utc(1500, 1, 1), utc(1500, 1, 2))


def test_the_orbs_are_those_of_the_calendar() -> None:
    for body, scan in SCANS.items():
        if body != "Moon":
            assert scan.orb == SPAN_ORBS[engine_name(body)]
