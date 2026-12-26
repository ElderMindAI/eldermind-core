"""Changes of gate and line over a stretch of time, checked against a plain scan.

As in `test_hd_sky.py`, the scan never uses the search under test: it reads the
longitude the natal engine reads, minute after minute.
"""

from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone

import pytest
import swisseph as swe

from eldermind_core import ENGINE_VERSION
from eldermind_core.core.errors import DateOutOfRangeError
from eldermind_core.core.hd_constants import HD_BODY_IDS
from eldermind_core.services.ephemeris import compute_planet_position
from eldermind_core.services.hd_sky import hd_sky
from eldermind_core.services.hd_timeline import _between, cut_timeline, hd_timeline
from eldermind_core.services.human_design import longitude_to_gate_line

UTC = timezone.utc
MINUTE = timedelta(minutes=1)
DAY = timedelta(days=1)


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)


def jd_of(moment: datetime) -> float:
    return swe.julday(moment.year, moment.month, moment.day, moment.hour + moment.minute / 60.0)


def parse(stamp: str) -> datetime:
    assert stamp.endswith(":00Z")
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def scan(planet_id: int, start: datetime, minutes: int) -> list[tuple[int, int, int, int]]:
    """(gate, line, opposite gate, opposite line) in every minute from `start`, both ends included."""
    states = []
    for i in range(minutes + 1):
        longitude = compute_planet_position(jd_of(start + i * MINUTE), "", planet_id)["longitude"]
        here, there = (longitude_to_gate_line(x % 360.0) for x in (longitude, longitude + 180.0))
        states.append((here["gate"], here["line"], there["gate"], there["line"]))
    return states


def body_of(timeline: dict, name: str) -> dict:
    return next(b for b in timeline["bodies"] if b["name"] == name)


def replay(body: dict, moment: datetime) -> dict:
    """The state of a body in a minute, as the frontend reads it from the lists."""
    now = {"gate": body["gate"], "line": body["line"], "gate_from": body["gate_from"], "retrograde": body["retrograde"]}
    later = [c for c in body["changes"] if parse(c["at"]) > moment]
    for change in body["changes"][: len(body["changes"]) - len(later)]:
        if change["gate"] != now["gate"]:
            now["gate_from"] = change["at"]
        now |= {"gate": change["gate"], "line": change["line"]}
    for turn in body["turns"]:
        if parse(turn["at"]) <= moment:
            now["retrograde"] = turn["retrograde"]
    end = {"at": body["line_until"], "gate": None, "line": body["next_line"]}
    line_end = (later + [end])[0]
    gate_end = next((c for c in later if c["gate"] != now["gate"]), {"at": body["gate_until"], "gate": body["next_gate"]})
    return now | {
        "line_until": line_end["at"],
        "next_line": line_end["line"],
        "gate_until": gate_end["at"],
        "next_gate": gate_end["gate"],
    }


# --- against a scan of every minute ----------------------------------------------


@pytest.mark.parametrize(
    ("day", "why"),
    [
        (utc(2016, 12, 19), "Mercury turns back: 12 hours in gate 54, then 38 again"),
        (utc(1975, 1, 30), "Mercury visits line 30.2 for 9.5 hours around its station"),
        (utc(2027, 3, 20), "the Sun crosses 0 degrees; an ordinary day for the others"),
    ],
)
def test_every_minute_of_three_days(day: datetime, why: str) -> None:
    timeline = hd_timeline(day, day + DAY)
    for planet_id in dict.fromkeys(HD_BODY_IDS.values()):
        states = scan(planet_id, day, 1440)
        for name in (n for n, pid in HD_BODY_IDS.items() if pid == planet_id):
            side = slice(2, 4) if name in ("Earth", "SouthNode") else slice(0, 2)
            seen = [s[side] for s in states]
            body = body_of(timeline, name)
            assert (body["gate"], body["line"]) == seen[0], name
            expected = [
                {"at": (day + i * MINUTE).strftime("%Y-%m-%dT%H:%M:%SZ"), "gate": seen[i][0], "line": seen[i][1]}
                for i in range(1, 1441)
                if seen[i] != seen[i - 1]
            ]
            assert body["changes"] == expected, (name, why)


def test_the_retrograde_days_are_what_they_say() -> None:
    mercury = body_of(hd_timeline(utc(2016, 12, 19), utc(2016, 12, 20)), "Mercury")
    assert (mercury["gate"], [(c["at"], c["gate"]) for c in mercury["changes"]]) == (
        38, [("2016-12-19T04:45:00Z", 54), ("2016-12-19T17:05:00Z", 38)],
    )  # fmt: skip
    assert [t["retrograde"] for t in mercury["turns"]] == [True]
    mercury = body_of(hd_timeline(utc(1975, 1, 30), utc(1975, 1, 31)), "Mercury")
    assert [(c["gate"], c["line"]) for c in mercury["changes"]] == [(30, 2), (30, 1)]


def test_every_reversal_of_the_node_is_found() -> None:
    """November 2026, among them a step forward of 79 minutes on the 17th."""
    start, end = utc(2026, 11, 1), utc(2026, 12, 1)
    turns = body_of(hd_timeline(start, end), "NorthNode")["turns"]
    backwards = [
        swe.calc_ut(jd_of(start + i * 10 * MINUTE), swe.TRUE_NODE, swe.FLG_SPEED)[0][3] < 0 for i in range(30 * 144 + 1)
    ]
    seen = [(start + i * 10 * MINUTE, backwards[i]) for i in range(1, len(backwards)) if backwards[i] != backwards[i - 1]]
    assert len(turns) == len(seen) == 5
    for turn, (at, back) in zip(turns, seen, strict=True):
        assert at - 10 * MINUTE < parse(turn["at"]) <= at and turn["retrograde"] == back
    assert ("2026-11-17T11:49:00Z", "2026-11-17T13:08:00Z") in list(zip([t["at"] for t in turns], [t["at"] for t in turns[1:]]))

# --- against hd_sky --------------------------------------------------------------


@pytest.mark.parametrize("start", [utc(1900, 1, 1), utc(1962, 2, 1), utc(2026, 12, 14, 7, 33), utc(2094, 7, 9, 23, 59)])
def test_any_minute_replays_to_the_sky_of_that_minute(start: datetime) -> None:
    """All times and names `hd_sky` gives can be read from the lists, also at both ends."""
    minutes = 23 * 1440 + 417
    timeline = hd_timeline(start, start + minutes * MINUTE)
    rng = random.Random(f"hd-6 {start}")
    for i in [0, minutes, *(rng.randrange(minutes) for _ in range(10))]:
        moment = start + i * MINUTE
        for expected in hd_sky(moment)["bodies"]:
            found = replay(body_of(timeline, expected["name"]), moment)
            assert found == {k: expected[k] for k in found}, (expected["name"], moment)


def test_positions_between_the_samples() -> None:
    """The cubic a page draws with stays within 2 seconds of arc for every body."""
    start = utc(2026, 12, 1)
    timeline = hd_timeline(start, start + 31 * DAY)
    grid = parse(timeline["longitudes_from"])
    step = timeline["longitudes_step_minutes"]
    assert grid <= start - step * MINUTE
    rng = random.Random("hd-6 positions")
    for i in [0, 31 * 1440, *(rng.randrange(31 * 1440) for _ in range(120))]:
        moment = start + i * MINUTE
        k, rest = divmod(int((moment - grid) / MINUTE), step)
        for body in timeline["bodies"]:
            real = compute_planet_position(jd_of(moment), "", HD_BODY_IDS[body["name"]])["longitude"]
            real += 180.0 if body["name"] in ("Earth", "SouthNode") else 0.0
            points = [real + (x - real + 180.0) % 360.0 - 180.0 for x in body["longitudes"][k - 1 : k + 3]]
            assert abs(_between(*points, rest / step) - real) < 2 / 3600, (body["name"], moment)


# --- joining and shape -----------------------------------------------------------


def test_stretches_join_without_a_gap_or_a_repeat() -> None:
    """Cut in the very minute of a change, which belongs to the first part only."""
    start, end = utc(2027, 1, 28), utc(2027, 2, 3)
    whole = hd_timeline(start, end)
    moon = body_of(whole, "Moon")
    cuts = [parse(moon["changes"][k]["at"]) for k in (3, 20)] + [utc(2027, 2, 1)]
    for cut in cuts:
        left, right = hd_timeline(start, cut), hd_timeline(cut, end)
        for a, b, both in zip(left["bodies"], right["bodies"], whole["bodies"], strict=True):
            for key in ("changes", "turns"):
                assert a[key] + b[key] == both[key]
            end_of_left = replay(a, cut)
            assert end_of_left == replay(b, cut) == replay(both, cut)


def test_a_stretch_cut_from_whole_months_is_the_same_as_computed() -> None:
    """Also one that starts or ends in the minute of a change, on a border or inside one gate."""
    borders = [utc(2026, 11, 1), utc(2026, 12, 1), utc(2027, 1, 1), utc(2027, 2, 1)]
    months = [hd_timeline(a, b) for a, b in zip(borders, borders[1:])]
    assert cut_timeline(months[1:2], borders[1], borders[2]) == months[1]
    change = parse(body_of(months[1], "Moon")["changes"][200]["at"])
    stretches = [
        (utc(2026, 11, 14, 5, 17), utc(2027, 1, 15, 5, 17)),
        (utc(2026, 12, 1), utc(2027, 2, 1)),
        (change, change + 3 * DAY),
        (change - DAY, change),
        (change + MINUTE, change + MINUTE),
        (utc(2026, 12, 31, 23, 59), utc(2027, 1, 1, 0, 1)),
        (utc(2026, 11, 1), utc(2026, 11, 1, 11, 59)),
    ]
    for start, end in stretches:
        parts = [m for m in months if parse(m["from"]) <= end and parse(m["to"]) >= start]
        assert cut_timeline(parts, start, end) == hd_timeline(start, end), (start, end)


def test_cutting_needs_parts_that_cover_the_stretch() -> None:
    a, b, c = (hd_timeline(utc(2027, 1, d), utc(2027, 1, d + 1)) for d in (1, 2, 4))
    for parts, start, end in (
        ([], utc(2027, 1, 1), utc(2027, 1, 1)),
        ([a, b], utc(2027, 1, 1), utc(2027, 1, 3, 0, 1)),
        ([a, b], utc(2026, 12, 31, 23, 59), utc(2027, 1, 2)),
        ([b, c], utc(2027, 1, 2), utc(2027, 1, 5)),
        ([a, b], utc(2027, 1, 2), utc(2027, 1, 1)),
    ):
        with pytest.raises(ValueError, match="cover"):
            cut_timeline(parts, start, end)

def test_shape() -> None:
    timeline = hd_timeline(utc(2027, 3, 1, 0, 0), datetime(2027, 3, 8, 1, 0, 59, tzinfo=timezone(timedelta(hours=1))))
    json.dumps(timeline)
    assert list(timeline) == [
        "from", "to", "bodies", "longitudes_from", "longitudes_step_minutes", "engine_version",
    ]  # fmt: skip
    assert (timeline["from"], timeline["to"]) == ("2027-03-01T00:00:00Z", "2027-03-08T00:00:00Z")
    assert timeline["engine_version"] == ENGINE_VERSION
    assert [b["name"] for b in timeline["bodies"]] == list(HD_BODY_IDS)
    assert len({len(b["longitudes"]) for b in timeline["bodies"]}) == 1
    for body in timeline["bodies"]:
        assert list(body) == [
            "name", "gate", "line", "retrograde", "gate_from", "changes", "turns",
            "gate_until", "next_gate", "line_until", "next_line", "longitudes",
        ]  # fmt: skip
        assert all(0.0 <= x < 360.0 for x in body["longitudes"])
    sun, earth = body_of(timeline, "Sun"), body_of(timeline, "Earth")
    assert [c["at"] for c in sun["changes"]] == [c["at"] for c in earth["changes"]]
    assert sun["turns"] == earth["turns"] == body_of(timeline, "Moon")["turns"] == []


def test_a_single_minute_is_a_stretch_too() -> None:
    at = utc(2026, 12, 26, 10, 0)
    timeline = hd_timeline(at, at)
    assert all(b["changes"] == b["turns"] == [] for b in timeline["bodies"])
    assert body_of(timeline, "Moon")["gate_until"] == "2026-12-26T18:32:00Z"


def test_bad_input_is_refused() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        hd_timeline(datetime(2026, 12, 1), utc(2027, 1, 1))
    with pytest.raises(ValueError, match="before start"):
        hd_timeline(utc(2027, 1, 1), utc(2026, 12, 1))
    with pytest.raises(DateOutOfRangeError):
        hd_timeline(utc(2300, 1, 1), utc(2300, 1, 2))
