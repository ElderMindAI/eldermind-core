"""The live Human Design sky: every window checked against a plain scan.

The scans here never use `hd_sky`'s own search: they read the longitude the
natal engine reads and look at every minute (or every few minutes) in turn.
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone

import pytest
import swisseph as swe

from eldermind_core import ENGINE_VERSION
from eldermind_core.core.errors import DateOutOfRangeError
from eldermind_core.core.hd_constants import HD_BODY_IDS, HD_CENTERS, HD_GATE_SEQUENCE
from eldermind_core.services import hd_sky as module
from eldermind_core.services.ephemeris import compute_planet_position
from eldermind_core.services.hd_sky import hd_body, hd_sky
from eldermind_core.services.human_design import (
    compute_human_design,
    longitude_to_gate_line,
    transit_gate_window,
)

UTC = timezone.utc
MINUTE = timedelta(minutes=1)


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)


def jd_of(moment: datetime) -> float:
    return swe.julday(moment.year, moment.month, moment.day, moment.hour + moment.minute / 60.0)


def seen(body: str, moment: datetime) -> tuple[int, int]:
    """(gate, line) the way a birth chart computed at `moment` has them."""
    longitude = compute_planet_position(jd_of(moment), body, HD_BODY_IDS[body])["longitude"]
    found = longitude_to_gate_line((longitude + (180.0 if body in ("Earth", "SouthNode") else 0.0)) % 360.0)
    return found["gate"], found["line"]


def parse(stamp: str) -> datetime:
    assert stamp.endswith(":00Z")
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def assert_window_holds(body: str, moment: datetime, step: timedelta) -> dict:
    """The window is right at both ends to the minute and unbroken every `step`."""
    found = hd_body(body, moment)
    gate, line = seen(body, moment)
    assert (found["gate"], found["line"]) == (gate, line)
    gate_from, gate_until, line_until = (parse(found[k]) for k in ("gate_from", "gate_until", "line_until"))
    assert gate_from <= moment < line_until <= gate_until

    assert seen(body, gate_from)[0] == gate != seen(body, gate_from - MINUTE)[0]
    assert seen(body, gate_until - MINUTE)[0] == gate != seen(body, gate_until)[0]
    assert seen(body, line_until - MINUTE) == (gate, line) != seen(body, line_until)
    assert found["next_gate"] == seen(body, gate_until)[0]
    assert found["next_line"] == seen(body, line_until)[1]
    at = gate_from
    while at < gate_until:
        assert seen(body, at)[0] == gate, at
        at += step
    at = moment
    while at < line_until:
        assert seen(body, at) == (gate, line), at
        at += step
    return found


# --- the control from the plan -------------------------------------------------


def test_control_sky_of_26_december_2026() -> None:
    """Plan §2: gates and lines read off bodygraph.io for the same morning."""
    sky = hd_sky(utc(2026, 12, 26, 10, 0))
    assert sky["at"] == "2026-12-26T10:00:00Z"
    assert {b["name"]: f"{b['gate']}.{b['line']}" for b in sky["bodies"]} == {
        "Sun": "58.1", "Earth": "52.1", "Moon": "33.1", "NorthNode": "49.3", "SouthNode": "4.3",
        "Mercury": "10.3", "Venus": "1.6", "Mars": "40.4", "Jupiter": "29.3", "Saturn": "17.5",
        "Uranus": "20.3", "Neptune": "25.4", "Pluto": "41.3",
    }  # fmt: skip
    assert [c["id"] for c in sky["channels"]] == ["10-20"]
    assert sky["defined_centers"] == ["Throat", "G"]
    assert sky["engine_version"] == ENGINE_VERSION
    retrograde = {b["name"] for b in sky["bodies"] if b["retrograde"]}
    assert retrograde == {"NorthNode", "SouthNode", "Jupiter", "Uranus"}


def test_shape_and_names() -> None:
    sky = hd_sky(utc(2031, 5, 4, 3, 2))
    json.dumps(sky)
    assert [b["name"] for b in sky["bodies"]] == list(HD_BODY_IDS)
    assert "TrueNode" not in json.dumps(sky)
    for body in sky["bodies"]:
        assert list(body) == [
            "name", "longitude", "gate", "line", "retrograde", "gate_from", "gate_until",
            "next_gate", "line_until", "next_line", "fixing",
        ]  # fmt: skip
        assert body["fixing"] is None
        assert body["next_gate"] != body["gate"]
    assert sky["defined_centers"] == [c for c in HD_CENTERS if c in sky["defined_centers"]]


# --- the Moon, minute by minute ------------------------------------------------


@pytest.mark.parametrize("day", [utc(1961, 3, 8), utc(2004, 2, 29), utc(2027, 10, 31)])
def test_moon_matches_a_minute_by_minute_scan(day: datetime) -> None:
    """Every minute of the day has the values and windows a plain scan gives."""
    margin = timedelta(hours=14)  # the Moon crosses a gate in at most ~11.5 h
    first = day - margin
    states = [seen("Moon", first + i * MINUTE) for i in range(int((2 * margin + timedelta(days=1)) / MINUTE))]
    start = int(margin / MINUTE)
    changes = 0
    probes = set(range(start, start + 1440, 37))
    for i in range(start, start + 1440):
        if states[i] != states[i - 1]:
            changes += 1
            probes |= {i - 1, i}  # both sides of every change in the day
    assert changes >= 12  # about one line every 1.8 h
    for i in sorted(probes):
        gate, line = states[i]
        begin = i
        while states[begin - 1][0] == gate:
            begin -= 1
        end = i
        while states[end][0] == gate:
            end += 1
        line_end = i
        while states[line_end] == (gate, line):
            line_end += 1
        found = hd_body("Moon", first + i * MINUTE)
        assert (found["gate"], found["line"]) == (gate, line)
        assert parse(found["gate_from"]) == first + begin * MINUTE
        assert parse(found["gate_until"]) == first + end * MINUTE
        assert parse(found["line_until"]) == first + line_end * MINUTE
        assert (found["next_gate"], found["next_line"]) == (states[end][0], states[line_end][1])
        assert found["retrograde"] is False


# --- retrograde motion ---------------------------------------------------------


def test_mercury_returns_to_the_gate_it_came_from() -> None:
    """December 2016: Mercury touches gate 54 for half a day and goes back to 38.

    The order of the wheel would announce gate 61 as the next one, and a scan
    with steps longer than the visit would not see gate 54 at all.
    """
    before = assert_window_holds("Mercury", utc(2016, 12, 14, 12), timedelta(minutes=20))
    assert (before["gate"], before["next_gate"], before["retrograde"]) == (38, 54, False)
    inside = assert_window_holds("Mercury", utc(2016, 12, 19, 8), timedelta(minutes=5))
    assert (inside["gate"], inside["next_gate"]) == (54, 38)
    assert (inside["gate_from"], inside["gate_until"]) == ("2016-12-19T04:45:00Z", "2016-12-19T17:05:00Z")
    after = assert_window_holds("Mercury", utc(2016, 12, 24), timedelta(minutes=20))
    assert (after["gate"], after["next_gate"], after["retrograde"]) == (38, 58, True)


def test_mercury_line_visited_only_around_the_station() -> None:
    """30 January 1975: 9.5 hours in line 30.2, then back in 30.1."""
    before = assert_window_holds("Mercury", utc(1975, 1, 29, 12), timedelta(minutes=5))
    assert (before["gate"], before["line"], before["next_line"]) == (30, 1, 2)
    inside = assert_window_holds("Mercury", utc(1975, 1, 30, 12), timedelta(minutes=5))
    assert (inside["line"], inside["next_line"], inside["line_until"]) == (2, 1, "1975-01-30T15:36:00Z")


def test_mars_retrograde_loop() -> None:
    """Mars, winter 2024/25: forward to the station, back, and forward again."""
    forward = assert_window_holds("Mars", utc(2024, 11, 20), timedelta(hours=1))
    back = assert_window_holds("Mars", utc(2025, 1, 15), timedelta(hours=1))
    again = assert_window_holds("Mars", utc(2025, 4, 1), timedelta(hours=1))
    assert [w["retrograde"] for w in (forward, back, again)] == [False, True, False]

    def step(window: dict) -> int:
        here, there = (HD_GATE_SEQUENCE.index(window[k]) for k in ("gate", "next_gate"))
        return (there - here + 32) % 64 - 32

    assert step(back) == -1 and step(again) == 1


@pytest.mark.parametrize(
    ("body", "minutes"),
    [("Sun", 60), ("Earth", 60), ("Venus", 60), ("NorthNode", 180), ("SouthNode", 180), ("Jupiter", 360),
     ("Saturn", 360), ("Uranus", 1440), ("Neptune", 1440), ("Pluto", 1440)],
)  # fmt: skip
def test_other_bodies_at_random_moments(body: str, minutes: int) -> None:
    rng = random.Random(f"hd-2 {body}")
    span = int((utc(2100, 12, 31) - utc(1900, 1, 1)) / MINUTE)
    for _ in range(4):
        moment = utc(1900, 1, 1) + rng.randrange(span) * MINUTE
        assert_window_holds(body, moment, timedelta(minutes=minutes))


def test_the_flag_of_the_node_is_its_real_direction() -> None:
    """The node trembles, so a flag taken over two seconds is noise; over an hour it is not."""
    rng = random.Random("hd-6 node")
    checked = 0
    for _ in range(150):
        moment = utc(1950, 1, 1) + rng.randrange(80 * 365 * 1440) * MINUTE
        before, after = (swe.calc_ut(jd_of(moment + k * 30 * MINUTE), swe.TRUE_NODE, 0)[0][0] for k in (-1, 1))
        travelled = (after - before + 180.0) % 360.0 - 180.0
        if abs(travelled) > 1e-4:
            assert hd_body("NorthNode", moment)["retrograde"] == (travelled < 0), moment
            checked += 1
    assert checked > 130

# --- edges of the wheel --------------------------------------------------------


def test_gate_25_lies_across_zero_aries() -> None:
    """Gate 25 runs from 358.25 to 3.875 degrees: the equinox is inside it."""
    eve, day = utc(2027, 3, 20, 12), utc(2027, 3, 21, 12)
    windows = [assert_window_holds("Sun", m, timedelta(minutes=30)) for m in (eve, day)]
    assert windows[0]["longitude"] > 359.0 and windows[1]["longitude"] < 1.0
    for key in ("gate", "gate_from", "gate_until", "next_gate"):
        assert windows[0][key] == windows[1][key]
    assert (windows[0]["gate"], windows[0]["next_gate"]) == (25, 17)
    # The Earth crosses 180 degrees in the same minutes, in gate 46.
    earth = hd_body("Earth", eve)
    assert (earth["gate"], earth["next_gate"], earth["gate_until"]) == (46, 18, windows[0]["gate_until"])


def test_a_body_moving_backwards_over_zero_aries() -> None:
    """Neptune, retrograde back into Pisces in October 2025, stays in gate 25."""
    window = assert_window_holds("Neptune", utc(2025, 10, 22), timedelta(days=1))
    assert window["gate"] == 25 and window["retrograde"] is True
    assert parse(window["gate_from"]) < utc(2025, 4, 1) < utc(2025, 10, 22) < parse(window["gate_until"])


def test_the_seam_of_the_wheel_at_302_degrees() -> None:
    window = assert_window_holds("Sun", utc(2027, 1, 21, 12), timedelta(minutes=30))
    assert (window["gate"], window["next_gate"]) == (60, 41)
    assert hd_body("Sun", parse(window["gate_until"]))["longitude"] == pytest.approx(302.0, abs=0.001)


# --- the minute grid -----------------------------------------------------------


def test_sky_changes_at_next_change_at_and_not_before() -> None:
    def values(sky: dict) -> list[tuple[int, int]]:
        return [(b["gate"], b["line"]) for b in sky["bodies"]]

    at = utc(2026, 12, 26, 10, 0)
    for _ in range(6):
        sky = hd_sky(at)
        change = parse(sky["next_change_at"])
        assert change > at
        assert values(hd_sky(change - MINUTE)) == values(sky)
        assert values(hd_sky(change)) != values(sky)
        at = change


def test_seconds_are_cut_and_zones_converted() -> None:
    expected = hd_sky(utc(2026, 12, 26, 10, 0))
    assert hd_sky(utc(2026, 12, 26, 10, 0, 59, 999_999)) == expected
    warsaw = datetime(2026, 12, 26, 11, 0, tzinfo=timezone(timedelta(hours=1)))
    assert hd_sky(warsaw) == expected


def test_same_values_as_a_birth_chart_at_that_minute() -> None:
    for moment in (utc(1933, 7, 2, 4, 15), utc(1999, 8, 11, 11, 3), utc(2064, 1, 1)):
        chart = compute_human_design(jd_of(moment))["personality"]
        sky = hd_sky(moment)["bodies"]
        keys = ("name", "longitude", "gate", "line")
        assert [{k: b[k] for k in keys} for b in sky] == [{k: b[k] for k in keys} for b in chart]


def test_windows_agree_with_the_dates_of_the_report() -> None:
    """`transit_gate_window` (untouched) gives the same stays as dates."""
    moment = utc(2026, 12, 26, 10, 0)
    for body in hd_sky(moment)["bodies"]:
        name = {"NorthNode": "TrueNode"}.get(body["name"], body["name"])
        window = transit_gate_window(name, jd_of(moment))
        assert window["active_from"] == body["gate_from"][:10], name
        assert window["active_until"] == body["gate_until"][:10], name


def test_top_speeds_are_never_exceeded() -> None:
    """The search is only safe while no body is faster than its `_MOTION` entry."""
    rng = random.Random("hd-2 speeds")
    first, last = swe.julday(1899, 1, 1, 0.0), swe.julday(2101, 12, 31, 0.0)
    assert set(module._MOTION) == set(HD_BODY_IDS.values())
    for planet_id, motion in module._MOTION.items():
        fastest = max(
            abs(swe.calc_ut(rng.uniform(first, last), planet_id, swe.FLG_SPEED)[0][3]) for _ in range(1500)
        )
        assert fastest < motion.top_speed
        assert fastest > motion.top_speed * 0.85  # and the entry is not a wild guess


def test_bad_input_is_refused() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        hd_sky(datetime(2026, 12, 26, 10, 0))
    with pytest.raises(DateOutOfRangeError):
        hd_sky(utc(2300, 1, 1))
    with pytest.raises(ValueError, match="unknown body"):
        hd_body("TrueNode", utc(2026, 12, 26))
