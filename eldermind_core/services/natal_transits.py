"""Transits to a birth chart over a stretch of time: from when until when, and when exactly.

The live calculator asks for the days a person can see on the slider and gets
every stay of a planet within the orb of a natal point that touches them. A
stay is given whole, also where it reaches beyond those days: Pluto may stand
near one point for years.

The search is `aspect_groups` of `year_windows`, with the same orbs, so a window
shown here has the same moments as in the calendar of a year. What is added:

* the sextile and the Moon as a transiting body;
* each side of an aspect by itself (60 degrees before a point and 60 after it).
  A fast planet gets from one to the other within the pause that joins the
  passes of one retrograde loop, and they are two events;
* a denser grid for Mercury, which can cross the whole orb between two noons;
* a shorter way for the Moon, which makes over a hundred transits a month and
  never turns back: each edge is one crossing, found with a few positions.

A natal point is a longitude, or the arc it covers on a day without a known
hour (`year_windows.point_range`). For an arc "exact" is a stretch of time.

The node is called ``NorthNode``, as in `western_chart`. Moments are UTC to the
minute.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Final

from eldermind_core.core.reference import assert_date_in_range
from eldermind_core.services.ephemeris import _utc_to_julian_day_ut
from eldermind_core.services.transits import (
    EXACT_ORB,
    bisect_change,
    jd_to_datetime,
    longitude_speed,
    tropical_longitude,
)
from eldermind_core.services.year_windows import (
    SPAN_ORBS,
    _one_node_pass_per_burst,
    _orb_to,
    aspect_groups,
    natal_point,
)


@dataclass(frozen=True)
class _Scan:
    """How a body is looked at: its orb, samples a day, and days beyond the stretch.

    The margin has to hold a whole window with all its passes; a body that never
    turns back needs only its own stay.
    """

    orb: float
    per_day: int
    margin_days: int
    #: Degrees between two samples at top speed, with a little to spare.
    step: float


_SLOW: Final[_Scan] = _Scan(orb=1.5, per_day=1, margin_days=1100, step=0.3)

#: Every transiting body, in the order of the chart.
SCANS: Final[dict[str, _Scan]] = {
    "Sun": _Scan(SPAN_ORBS["Sun"], per_day=1, margin_days=6, step=1.1),
    "Moon": _Scan(1.0, per_day=12, margin_days=2, step=1.4),
    "Mercury": _Scan(SPAN_ORBS["Mercury"], per_day=2, margin_days=200, step=1.2),
    "Venus": _Scan(SPAN_ORBS["Venus"], per_day=1, margin_days=300, step=1.3),
    "Mars": _Scan(SPAN_ORBS["Mars"], per_day=1, margin_days=400, step=0.9),
    "Jupiter": _SLOW,
    "Saturn": _SLOW,
    "Uranus": _SLOW,
    "Neptune": _SLOW,
    "Pluto": _SLOW,
    "NorthNode": _SLOW,
}
TRANSITING: Final[tuple[str, ...]] = tuple(SCANS)

#: Both sides of every aspect, as the way from the natal point to the transiting body.
_SIDES: Final[tuple[tuple[float, str], ...]] = (
    (0.0, "Conjunction"),
    (60.0, "Sextile"),
    (-60.0, "Sextile"),
    (90.0, "Square"),
    (-90.0, "Square"),
    (120.0, "Trine"),
    (-120.0, "Trine"),
    (180.0, "Opposition"),
)

_ENGINE_NAME: Final[dict[str, str]] = {"NorthNode": "TrueNode"}


@lru_cache(maxsize=1 << 16)
def _sample(engine_name: str, per_day: int, index: int) -> float:
    """Longitudes on a grid that is the same for everybody; whole Julian Days are noons."""
    return tropical_longitude(index / per_day, engine_name)


def _reach(series: Sequence[float]) -> tuple[float, float]:
    """The lowest and the highest longitude of a path, counted on past 360."""
    at = low = high = series[0]
    for before, now in zip(series, series[1:]):
        at += (now - before + 180.0) % 360.0 - 180.0
        low, high = min(low, at), max(high, at)
    return low, high


def _crossing(goal: float, travelled: Sequence[float], grid: Sequence[float]) -> float:
    """When the Moon stands at `goal`, a longitude counted on past 360 like `travelled`."""
    k = min(max(bisect_right(travelled, goal) - 1, 0), len(grid) - 2)
    speed = (travelled[k + 1] - travelled[k]) / (grid[k + 1] - grid[k])
    moment, ahead = grid[k], travelled[k] - goal
    # Between two samples the speed hardly changes, so this ends after two or three positions.
    while abs(ahead) > 1e-4:
        moment -= ahead / speed
        ahead = (tropical_longitude(moment, "Moon") - goal + 180.0) % 360.0 - 180.0
    return moment


def _moon_stays(target: dict, orb: float, travelled: Sequence[float], grid: Sequence[float]) -> list[dict]:
    """What `aspect_groups` gives, for the body that crosses every degree once and in order."""
    half = target["half_width"]
    centre = travelled[0] + (target["longitude"] - travelled[0]) % 360.0
    stays = []
    while centre + half + orb < travelled[-1]:
        if centre - half - orb > travelled[0]:
            at = {
                key: _crossing(centre + way, travelled, grid)
                for key, way in (("start_jd", -half - orb), ("jd", 0.0), ("end_jd", half + orb))
            }
            found = {"jd": at["jd"], "orb": 0.0, "exact": True}
            if half > 0:
                found["exact_from_jd"] = _crossing(centre - half - EXACT_ORB, travelled, grid)
                found["exact_to_jd"] = _crossing(centre + half + EXACT_ORB, travelled, grid)
            stays.append({"start_jd": at["start_jd"], "end_jd": at["end_jd"], "passes": [found]})
        centre += 360.0
    return stays


def _exact_edges(name: str, target: dict, peak: float, step: float) -> tuple[float, float]:
    """From when until when the body stands on the arc of a point, going out from a moment when it does.

    The same stretch as `_exact_range` of `year_windows` gives, found without
    its grid; a test holds the dates of the two together.
    """

    def inside(t: float) -> bool:
        return _orb_to(target, tropical_longitude(t, name), 0.0) < EXACT_ORB

    before, after = peak - step, peak + step
    while inside(before):
        before -= step
    while inside(after):
        after += step
    return bisect_change(inside, before, before + step), bisect_change(inside, after - step, after)


def _stamp(jd_ut: float) -> str:
    return jd_to_datetime(jd_ut).strftime("%Y-%m-%dT%H:%M:00Z")


def _passes(engine_name: str, found: list[dict]) -> list[dict]:
    if engine_name == "TrueNode":
        found = _one_node_pass_per_burst(found)
    passes: list[dict] = []
    until = None
    for item in found:
        arc = "exact_from_jd" in item
        if arc and until is not None and item["exact_from_jd"] <= until:
            # The body turned back on the arc: one stretch of exactness, up to the later end.
            until = max(until, item["exact_to_jd"])
            passes[-1]["exact_until"] = _stamp(until)
            continue
        entry = {
            "at": _stamp(item["jd"]),
            "exact": item["exact"],
            "orb": round(item["orb"], 3),
            "retrograde": longitude_speed(item["jd"], engine_name) < 0.0,
        }
        until = item["exact_to_jd"] if arc else None
        if arc:
            entry |= {"exact_from": _stamp(item["exact_from_jd"]), "exact_until": _stamp(until)}
        passes.append(entry)
    return passes


def natal_transits(
    points: Iterable[dict], start: datetime, end: datetime, bodies: Iterable[str] = TRANSITING
) -> list[dict]:
    """Every transit to `points` in force at some moment between `start` and `end`.

    Args:
        points: of `year_windows.natal_point` or `point_range`; any names.
        start, end: timezone-aware, both within the range of the ephemeris.
        bodies: the transiting ones, names of `TRANSITING`.

    Returns:
        JSON-ready windows, in the order of the bodies, the points and the aspects:

        * ``body``, ``aspect``, ``point``;
        * ``stays``: ``from`` and ``until`` of every time within the orb. A
          planet that turns back leaves and returns, so there may be up to a few
          of them, also before `start` and after `end`;
        * ``passes``: every closest approach, with ``at``, ``exact``, ``orb``
          and ``retrograde``. ``exact`` is False when the planet turns back
          short of the degree. For an arc there are also ``exact_from`` and
          ``exact_until``, and ``at`` is only some moment between them.

    Raises:
        ValueError: a moment is naive, or `end` is before `start`.
        DateOutOfRangeError: outside the window the ephemeris is trusted for.
    """
    for moment in (start, end):
        if moment.tzinfo is None or moment.utcoffset() is None:
            raise ValueError(f"moment must be timezone-aware, got naive {moment!r}")
        assert_date_in_range(moment.date(), field="at")
    first, last = _utc_to_julian_day_ut(start), _utc_to_julian_day_ut(end)
    if last < first:
        raise ValueError("end is before start")
    points = list(points)

    windows = []
    for body in bodies:
        scan, name = SCANS[body], _ENGINE_NAME.get(body, body)
        low, high = int(first * scan.per_day) - 1, int(last * scan.per_day) + 2
        margin = scan.margin_days * scan.per_day
        path_from, path_to = _reach([_sample(name, scan.per_day, k) for k in range(low, high + 1)])
        grid: list[float] = []
        series: list[float] = []
        travelled: list[float] = []
        for point in points:
            near = scan.orb + point["half_width"] + scan.step
            for side, aspect in _SIDES:
                target = natal_point(point["name"], point["longitude"] + side, point["half_width"])
                # Most points are nowhere near the way of the body in these days.
                if (target["longitude"] - path_from + near) % 360.0 > path_to - path_from + 2 * near:
                    continue
                if not grid:
                    indices = range(low - margin, high + margin + 1)
                    grid = [k / scan.per_day for k in indices]
                    series = [_sample(name, scan.per_day, k) for k in indices]
                    if body == "Moon":
                        travelled = [series[0]]
                        for longitude in series[1:]:
                            travelled.append(travelled[-1] + (longitude - travelled[-1]) % 360.0)
                if body == "Moon":
                    groups = [[stay] for stay in _moon_stays(target, scan.orb, travelled, grid)]
                else:
                    groups = aspect_groups(name, target, 0.0, grid, series, limit=scan.orb)
                for stays in groups:
                    if not any(s["start_jd"] <= last and s["end_jd"] >= first for s in stays):
                        continue
                    if point["half_width"] > 0 and body != "Moon":
                        for found in (p for s in stays for p in s["passes"] if p["exact"]):
                            edges = _exact_edges(name, target, found["jd"], 1 / scan.per_day)
                            found["exact_from_jd"], found["exact_to_jd"] = edges
                    windows.append(
                        {
                            "body": body,
                            "aspect": aspect,
                            "point": point["name"],
                            "stays": [{"from": _stamp(s["start_jd"]), "until": _stamp(s["end_jd"])} for s in stays],
                            "passes": _passes(name, [p for s in stays for p in s["passes"]]),
                        }
                    )
    return windows


__all__ = ["SCANS", "TRANSITING", "natal_transits"]
