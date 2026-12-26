"""The Human Design sky over a stretch of time: every change of gate and line.

`hd_sky` answers for one minute. This module lists, for each of the thirteen
bodies, all the minutes in which its gate or line becomes another one, so that a
page can move the sky back and forth, draw a strip of gates or fill a calendar
without asking again. It works on the same grid of whole UTC minutes:

    the state in minute m is the last change with `at` <= m, or the opening
    state when there is none.

A change is listed when from < at <= to. Two stretches that share a border can
therefore be put together by joining their lists: nothing is lost on the border
and nothing appears twice.

How the changes are found. Bodies that can turn back go through the search of
`hd_sky`, one change after another. The Sun and the Moon only move forward, so
they cross every edge once and in order: a curve through positions twelve hours
apart says where, and the ephemeris itself then confirms the minute.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Final

import swisseph as swe

from eldermind_core import ENGINE_VERSION
from eldermind_core.core.hd_constants import (
    HD_BODY_IDS,
    HD_GATE_DEGREES,
    HD_GATE_START_DEGREES,
    HD_LINE_DEGREES,
)
from eldermind_core.services.hd_sky import _OPPOSITE, _stamp, _to_minute, _Track
from eldermind_core.services.human_design import longitude_to_gate_line

#: Positions are given every twelve hours, at 00:00 and 12:00 UTC. A cubic
#: through the four nearest ones stays within 2 seconds of arc of the ephemeris
#: for every body, so the places between them need no further data.
LONGITUDE_STEP_MINUTES: Final[int] = 720

# These never move backwards.
_STEADY: Final[frozenset[int]] = frozenset({swe.SUN, swe.MOON})

# The true node turns every few days, now and then for an hour only.
_NODE_TURN_STEP_MINUTES: Final[int] = 180


def _between(before: float, left: float, right: float, after: float, t: float) -> float:
    """The cubic through values at -1, 0, 1 and 2, read at `t`."""
    return (
        -t * (t - 1.0) * (t - 2.0) / 6.0 * before
        + (t + 1.0) * (t - 1.0) * (t - 2.0) / 2.0 * left
        - (t + 1.0) * t * (t - 2.0) / 2.0 * right
        + (t + 1.0) * t * (t - 1.0) / 6.0 * after
    )


def _steady_changes(track: _Track, first: int, last: int, samples: range) -> list[int]:
    """Minutes in (first, last] in which a body that only moves forward changes its line."""
    # Degrees travelled from the start of the wheel, growing past 360.
    travelled = [(track.longitude(samples[0]) - HD_GATE_START_DEGREES) % 360.0]
    for minute in samples[1:]:
        ahead = (track.longitude(minute) - HD_GATE_START_DEGREES - travelled[-1]) % 360.0
        travelled.append(travelled[-1] + ahead)

    found: list[int] = []
    k = 1
    edge = (int(travelled[k] // HD_LINE_DEGREES) + 1) * HD_LINE_DEGREES
    while True:
        while k < len(samples) - 2 and travelled[k + 1] < edge:
            k += 1
        if k == len(samples) - 2:
            return found
        points = travelled[k - 1 : k + 3]
        t = 0.5
        for _ in range(6):
            t += (edge - _between(*points, t)) / (points[2] - points[1])
        minute = samples[k] + int(t * samples.step) + 1
        # The curve is a guess; the change is where the ephemeris has it.
        beyond = longitude_to_gate_line((HD_GATE_START_DEGREES + edge + HD_LINE_DEGREES / 2.0) % 360.0)
        new = (beyond["gate"], beyond["line"])
        while track.gate_line(minute) != new:
            minute += 1
        while track.gate_line(minute - 1) == new:
            minute -= 1
        if minute > last:
            return found
        if minute > first:
            found.append(minute)
        edge += HD_LINE_DEGREES


def _searched_changes(track: _Track, first: int, last: int) -> list[int]:
    """The same for any body, one `hd_sky` search after another."""
    found: list[int] = []
    minute = track.edge(first, HD_LINE_DEGREES, 1)[1]
    while minute <= last:
        found.append(minute)
        minute = track.edge(minute, HD_LINE_DEGREES, 1)[1]
    return found


def _turns(track: _Track, first: int, last: int) -> tuple[bool, list[tuple[int, bool]]]:
    """Whether the body moves backwards at `first`, and every reversal in (first, last].

    The probes stand on a grid of their own, not on `first`: next to a station
    the speed is so close to zero that another probe could end a minute off.
    """
    if track.planet_id in _STEADY:
        return False, []
    step = _NODE_TURN_STEP_MINUTES if track.planet_id == swe.TRUE_NODE else track.motion.step_minutes
    grid = range((first // step - 1) * step, (last // step + 2) * step + 1, step)
    probes = list(grid)
    for left, middle, right in zip(grid, grid[1:], grid[2:]):
        before, now, after = (track.speed(minute) for minute in (left, middle, right))
        if abs(now) < abs(before) and abs(now) <= abs(after) and before * now > 0.0 < now * after:
            # Slowest here, without a reversal at the probes: the node can still turn
            # and turn again in between. The bottom of the curve shows it.
            lowest = middle - round(step * (after - before) / (2.0 * (after - 2.0 * now + before)))
            if track.retrograde(lowest) != (now < 0.0):
                probes.append(lowest)
    probes.sort()

    opening = track.retrograde(probes[0])
    found: list[tuple[int, bool]] = []
    for before, after in zip(probes, probes[1:]):
        now = track.retrograde(before)
        if track.retrograde(after) == now:
            continue
        while after - before > 1:
            middle = (before + after) // 2
            if track.retrograde(middle) == now:
                before = middle
            else:
                after = middle
        if after <= first:
            opening = not now
        elif after <= last:
            found.append((after, not now))
    return opening, found

def _body(name: str, track: _Track, first: int, last: int, moves: dict, samples: range) -> dict:
    offset = 180.0 if name in _OPPOSITE else 0.0

    def state(minute: int) -> dict:
        gate, line = track.gate_line(minute, offset)
        return {"gate": gate, "line": line}

    return {
        "name": name,
        **state(first),
        "retrograde": moves["retrograde"],
        "gate_from": _stamp(moves["gate_from"]),
        "changes": [{"at": _stamp(minute), **state(minute)} for minute in moves["changes"]],
        "turns": [{"at": _stamp(minute), "retrograde": back} for minute, back in moves["turns"]],
        "gate_until": _stamp(moves["gate_until"]),
        "next_gate": state(moves["gate_until"])["gate"],
        "line_until": _stamp(moves["line_until"]),
        "next_line": state(moves["line_until"])["line"],
        # Rounding can give 360.0, which is 0.0 again.
        "longitudes": [round((track.longitude(m) + offset) % 360.0, 4) % 360.0 for m in samples],
    }


def hd_timeline(start: datetime, end: datetime) -> dict:
    """Every change of gate and line of the 13 bodies between two moments.

    Both moments are timezone-aware, are cut to the minute and belong to the
    answer. The work grows with the length: about 600 changes a month, most of
    them the Moon's.

    Returns:
        A JSON-ready dict; every time is UTC, to the minute, ``...:00Z``:

        * ``from``, ``to``: the stretch covered, both minutes included.
        * ``bodies``: the 13 bodies in `HD_BODY_IDS` order, each with

          - ``gate``, ``line``, ``retrograde``: the state at ``from``, and
            ``gate_from``, when the body entered that gate;
          - ``changes``: ``at``, ``gate``, ``line`` for every from < at <= to;
          - ``turns``: ``at``, ``retrograde`` for every reversal of the motion;
          - ``gate_until``, ``next_gate``, ``line_until``, ``next_line``: the
            first changes after ``to``, as `hd_sky` gives them there;
          - ``longitudes``: positions for drawing, four decimals.

        * ``longitudes_from``, ``longitudes_step_minutes``: the grid of those
          positions. It reaches at least one step beyond the stretch on each side.
        * ``engine_version``.

    Raises:
        ValueError: a moment is naive, or `end` is before `start`.
        DateOutOfRangeError: outside the window the ephemeris is trusted for.
    """
    first, last = _to_minute(start), _to_minute(end)
    if last < first:
        raise ValueError("end is before start")
    step = LONGITUDE_STEP_MINUTES
    samples = range((first // step - 1) * step, (last // step + 2) * step + 1, step)

    tracks = {planet_id: _Track(planet_id) for planet_id in dict.fromkeys(HD_BODY_IDS.values())}
    moves = {}
    for planet_id, track in tracks.items():
        steady = planet_id in _STEADY
        retrograde, turns = _turns(track, first, last)
        moves[planet_id] = {
            "changes": _steady_changes(track, first, last, samples) if steady else _searched_changes(track, first, last),
            "retrograde": retrograde,
            "turns": turns,
            "gate_from": track.edge(first, HD_GATE_DEGREES, -1)[0],
            "gate_until": track.edge(last, HD_GATE_DEGREES, 1)[1],
            "line_until": track.edge(last, HD_LINE_DEGREES, 1)[1],
        }
    return {
        "from": _stamp(first),
        "to": _stamp(last),
        "bodies": [_body(name, tracks[pid], first, last, moves[pid], samples) for name, pid in HD_BODY_IDS.items()],
        "longitudes_from": _stamp(samples[0]),
        "longitudes_step_minutes": step,
        "engine_version": ENGINE_VERSION,
    }


def cut_timeline(parts: Sequence[dict], start: datetime, end: datetime) -> dict:
    """`hd_timeline(start, end)` put together from stretches computed before.

    `parts` are answers of `hd_timeline` that follow one another, each starting
    in the minute the one before it ends, and cover `start` and `end`. Nothing
    is computed here, so whole months can be kept and any stretch cut from them.
    """
    first, last = _stamp(_to_minute(start)), _stamp(_to_minute(end))
    # Stamps have one length and one zone, so their order is the order of time.
    touching = all(a["to"] == b["from"] for a, b in zip(parts, parts[1:]))
    if not parts or not touching or not parts[0]["from"] <= first <= last <= parts[-1]["to"]:
        raise ValueError("the parts do not cover the stretch")

    step = LONGITUDE_STEP_MINUTES
    low, high = _to_minute(start) // step - 1, _to_minute(end) // step + 2

    def cut(pieces: Sequence[dict]) -> dict:
        now = {key: pieces[0][key] for key in ("gate", "line", "retrograde", "gate_from")}
        changes = [change for piece in pieces for change in piece["changes"]]
        inside = [change for change in changes if first < change["at"] <= last]
        for change in changes:
            if change["at"] > first:
                break
            if change["gate"] != now["gate"]:
                now["gate_from"] = change["at"]
            now |= {"gate": change["gate"], "line": change["line"]}
        turns = [turn for piece in pieces for turn in piece["turns"]]
        for turn in turns:
            if turn["at"] <= first:
                now["retrograde"] = turn["retrograde"]

        final = (inside or [now])[-1]["gate"]
        after = [change for change in changes if change["at"] > last]
        gate_end = next((change for change in after if change["gate"] != final), None)
        closing = pieces[-1]
        longitudes = {}
        for part, piece in zip(parts, pieces, strict=True):
            begin = _to_minute(datetime.fromisoformat(part["longitudes_from"])) // step
            longitudes |= dict(enumerate(piece["longitudes"], begin))
        return {
            "name": closing["name"],
            "gate": now["gate"],
            "line": now["line"],
            "retrograde": now["retrograde"],
            "gate_from": now["gate_from"],
            "changes": inside,
            "turns": [turn for turn in turns if first < turn["at"] <= last],
            "gate_until": gate_end["at"] if gate_end else closing["gate_until"],
            "next_gate": gate_end["gate"] if gate_end else closing["next_gate"],
            "line_until": after[0]["at"] if after else closing["line_until"],
            "next_line": after[0]["line"] if after else closing["next_line"],
            "longitudes": [longitudes[k] for k in range(low, high + 1)],
        }

    return {
        "from": first,
        "to": last,
        "bodies": [cut(pieces) for pieces in zip(*(part["bodies"] for part in parts), strict=True)],
        "longitudes_from": _stamp(low * step),
        "longitudes_step_minutes": step,
        "engine_version": parts[-1]["engine_version"],
    }


__all__ = ["LONGITUDE_STEP_MINUTES", "cut_timeline", "hd_timeline"]
