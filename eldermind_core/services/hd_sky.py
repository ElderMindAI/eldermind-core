"""The Human Design sky at a moment: where the thirteen bodies are and when each moves on.

`human_design.py` answers for a birth chart and gives transit windows as dates.
This module serves the live calculator: gate and line of every body, when it
entered its gate, when it leaves the gate and the line, and what comes next,
all to the minute.

The sky lives on a grid of whole UTC minutes. A moment is cut down to its
minute, and every returned time is the first whole minute with the new value:

    gate(m) == g   exactly when   gate_from <= m < gate_until

so a page that reloads at `next_change_at` always finds the new state there.
(The same rule as `day_variants`: a birth recorded at that minute gets the new
result.) A stay shorter than a minute does not exist on this grid.

How a change is found. A body cannot cover the distance to the edge of its gate
faster than its top speed allows, so far from the edge the search jumps by that
much and cannot miss anything. Near the edge it walks in short steps and, where
the body turns between two of them, checks the turning point too: a planet can
step over the edge and come back within hours. Then it bisects to the minute.
Because of retrograde motion the next gate is read from the sky at the minute
of leaving, never assumed from the order of the wheel.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Final

import swisseph as swe

from eldermind_core import ENGINE_VERSION
from eldermind_core.core.hd_constants import (
    HD_BODY_IDS,
    HD_CENTERS,
    HD_GATE_DEGREES,
    HD_GATE_START_DEGREES,
    HD_LINE_DEGREES,
)
from eldermind_core.core.reference import assert_date_in_range
from eldermind_core.services.ephemeris import _utc_to_julian_day_ut, compute_planet_position
from eldermind_core.services.human_design import _defined_channels, longitude_to_gate_line

_EPOCH: Final[datetime] = datetime(1970, 1, 1, tzinfo=timezone.utc)
_MINUTE: Final[timedelta] = timedelta(minutes=1)
_DAY_MINUTES: Final[int] = 1440

# Bodies read opposite another one. 180 degrees is exactly 32 gates, so they
# change gate and line in the same minute as the body they mirror.
_OPPOSITE: Final[frozenset[str]] = frozenset({"Earth", "SouthNode"})

# No body stays in one gate longer than about 1,550 days (Pluto near aphelion,
# from 2093); a search running past this limit is a bug, not a slow planet.
_LIMIT_MINUTES: Final[int] = 20 * 366 * _DAY_MINUTES


@dataclass(frozen=True)
class _Motion:
    """Top speed (degrees a day, either way) and the short step near an edge.

    Speeds measured 1899-2101 plus at least 2%. The step is far below the
    shortest time between two turning points of the body, so it holds at most
    one. The true node wobbles and turns every few days, hence its one hour.
    """

    top_speed: float
    step_minutes: int


_MOTION: Final[dict[int, _Motion]] = {
    swe.SUN: _Motion(1.05, 6 * 60),
    swe.MOON: _Motion(15.8, 30),
    swe.MERCURY: _Motion(2.26, 6 * 60),
    swe.VENUS: _Motion(1.30, 12 * 60),
    swe.MARS: _Motion(0.82, 12 * 60),
    swe.JUPITER: _Motion(0.25, 2 * _DAY_MINUTES),
    swe.SATURN: _Motion(0.135, 2 * _DAY_MINUTES),
    swe.URANUS: _Motion(0.066, 4 * _DAY_MINUTES),
    swe.NEPTUNE: _Motion(0.042, 4 * _DAY_MINUTES),
    swe.PLUTO: _Motion(0.042, 4 * _DAY_MINUTES),
    swe.TRUE_NODE: _Motion(0.27, 60),
}


def _moment(minute: int) -> datetime:
    return _EPOCH + minute * _MINUTE


def _stamp(minute: int) -> str:
    return _moment(minute).strftime("%Y-%m-%dT%H:%M:%SZ")


class _Track:
    """One ephemeris body on the minute grid (minutes since 1970, UTC)."""

    def __init__(self, planet_id: int) -> None:
        self.planet_id = planet_id
        self.motion = _MOTION[planet_id]
        self._longitudes: dict[int, float] = {}
        self._speeds: dict[int, float] = {}

    def longitude(self, minute: int) -> float:
        found = self._longitudes.get(minute)
        if found is None:
            jd = _utc_to_julian_day_ut(_moment(minute))
            result, _ = swe.calc_ut(jd, self.planet_id, 0)
            found = self._longitudes[minute] = float(result[0]) % 360.0
        return found

    def speed(self, minute: int) -> float:
        """Degrees a day, from the ephemeris itself; below zero in retrograde motion.

        A chart takes the difference of two places two seconds apart. For the
        planets that gives the same direction, but the true node trembles by more
        than it travels in that time, so there every third flag would be wrong.
        """
        found = self._speeds.get(minute)
        if found is None:
            jd = _utc_to_julian_day_ut(_moment(minute))
            found = self._speeds[minute] = float(swe.calc_ut(jd, self.planet_id, swe.FLG_SPEED)[0][3])
        return found

    def retrograde(self, minute: int) -> bool:
        return self.speed(minute) < 0.0

    def gate_line(self, minute: int, offset: float = 0.0) -> tuple[int, int]:
        # Rounded like `compute_planet_position`, so a boundary falls in the
        # same minute as in a chart computed for that moment.
        longitude = (round(self.longitude(minute), 6) + offset) % 360.0
        found = longitude_to_gate_line(longitude)
        return found["gate"], found["line"]

    def _cell(self, minute: int, width: float) -> int:
        """Number of the gate or line on the wheel, by its `width` in degrees."""
        gate, line = self.gate_line(minute)
        return gate if width == HD_GATE_DEGREES else gate * 10 + line

    def _free_minutes(self, minute: int, width: float) -> int:
        """How long the body certainly stays between the edges around it."""
        inside = (self.longitude(minute) - HD_GATE_START_DEGREES) % width
        return int(min(inside, width - inside) / self.motion.top_speed * _DAY_MINUTES)

    def _advances(self, minute: int) -> bool:
        ahead = self.longitude(minute + 1) - self.longitude(minute)
        return (ahead + 180.0) % 360.0 - 180.0 > 0.0

    def _turning_minute(self, low: int, high: int) -> int:
        """The minute between `low` and `high` where the motion reverses."""
        before = self._advances(low)
        while high - low > 1:
            middle = (low + high) // 2
            if self._advances(middle) == before:
                low = middle
            else:
                high = middle
        return high

    def edge(self, minute: int, width: float, direction: int) -> tuple[int, int]:
        """The last minute of the present stay and the one just outside it.

        `direction` is 1 for the end of the stay and -1 for its beginning.
        """
        cell = self._cell(minute, width)
        step = self.motion.step_minutes
        inside, outside = minute, None
        while outside is None:
            jump = max(step, self._free_minutes(inside, width))
            probe = inside + direction * jump
            if abs(probe - minute) > _LIMIT_MINUTES:
                raise RuntimeError(f"body {self.planet_id} does not leave its gate near {_stamp(minute)}")
            if self._cell(probe, width) != cell:
                outside = probe
            elif jump == step and self._advances(inside) != self._advances(probe):
                turn = self._turning_minute(min(inside, probe), max(inside, probe))
                if self._cell(turn, width) != cell:
                    outside = turn
            if outside is None:
                inside = probe
        while abs(outside - inside) > 1:
            middle = (inside + outside) // 2
            if self._cell(middle, width) == cell:
                inside = middle
            else:
                outside = middle
        return inside, outside


def _to_minute(moment: datetime) -> int:
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError(f"moment must be timezone-aware, got naive {moment!r}")
    utc = moment.astimezone(timezone.utc).replace(second=0, microsecond=0)
    assert_date_in_range(utc.date(), field="at")
    return (utc - _EPOCH) // _MINUTE


def _body(name: str, minute: int, track: _Track, edges: tuple[int, int, int]) -> dict:
    offset = 180.0 if name in _OPPOSITE else 0.0
    gate_from, gate_until, line_until = edges
    jd = _utc_to_julian_day_ut(_moment(minute))
    position = compute_planet_position(jd, name, track.planet_id)
    gate, line = track.gate_line(minute, offset)
    return {
        "name": name,
        "longitude": round((position["longitude"] + offset) % 360.0, 6),
        "gate": gate,
        "line": line,
        "retrograde": track.retrograde(minute),
        "gate_from": _stamp(gate_from),
        "gate_until": _stamp(gate_until),
        "next_gate": track.gate_line(gate_until, offset)[0],
        "line_until": _stamp(line_until),
        "next_line": track.gate_line(line_until, offset)[1],
        # Exaltation and detriment: filled from the table of stage HD-W1.
        "fixing": None,
    }


def _edges(track: _Track, minute: int) -> tuple[int, int, int]:
    """(gate_from, gate_until, line_until) as minutes."""
    gate_from, _ = track.edge(minute, HD_GATE_DEGREES, -1)
    _, gate_until = track.edge(minute, HD_GATE_DEGREES, 1)
    _, line_until = track.edge(minute, HD_LINE_DEGREES, 1)
    return gate_from, gate_until, line_until


def hd_body(name: str, moment: datetime) -> dict:
    """One body of `hd_sky`: the same dictionary, without the rest of the sky."""
    if name not in HD_BODY_IDS:
        raise ValueError(f"unknown body {name!r}; expected one of {list(HD_BODY_IDS)}")
    minute = _to_minute(moment)
    track = _Track(HD_BODY_IDS[name])
    return _body(name, minute, track, _edges(track, minute))


def hd_sky(moment: datetime) -> dict:
    """The Human Design sky at `moment` (timezone-aware, cut to the minute).

    Returns:
        A JSON-ready dict; every time is UTC, to the minute, ``...:00Z``:

        * ``at``: the minute the sky is computed for.
        * ``bodies``: the 13 bodies in `HD_BODY_IDS` order, each with ``name``,
          ``longitude``, ``gate``, ``line``, ``retrograde``, ``gate_from``,
          ``gate_until``, ``next_gate``, ``line_until``, ``next_line`` and
          ``fixing`` (None for now). When ``line_until`` equals ``gate_until``,
          ``next_line`` is a line of ``next_gate``. The node is ``NorthNode``,
          as in a birth chart (transit positions elsewhere say ``TrueNode``).
        * ``channels`` and ``defined_centers``: what the sky defines by itself.
        * ``next_change_at``: the first minute any gate or line differs.
        * ``engine_version``.

    Raises:
        ValueError: `moment` is naive.
        DateOutOfRangeError: outside the window the ephemeris is trusted for.
    """
    minute = _to_minute(moment)
    tracks = {planet_id: _Track(planet_id) for planet_id in dict.fromkeys(HD_BODY_IDS.values())}
    edges = {planet_id: _edges(track, minute) for planet_id, track in tracks.items()}
    bodies = [_body(name, minute, tracks[pid], edges[pid]) for name, pid in HD_BODY_IDS.items()]

    channels = _defined_channels({body["gate"] for body in bodies})
    defined = {center for channel in channels for center in channel["centers"]}
    return {
        "at": _stamp(minute),
        "bodies": bodies,
        "channels": channels,
        "defined_centers": [center for center in HD_CENTERS if center in defined],
        "next_change_at": _stamp(min(line_until for _, _, line_until in edges.values())),
        "engine_version": ENGINE_VERSION,
    }


__all__ = ["hd_body", "hd_sky"]
