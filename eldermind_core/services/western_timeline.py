"""The Western sky over a stretch of time: every change of sign and every turn of the motion.

`western_sky` answers for one minute. This module lists, for each body, all the
minutes in which it enters another sign or turns back, with positions dense
enough to draw any moment between them, so that a page can move the sky back
and forth without asking again. The same grid and the same rules as
`hd_timeline`:

    the state in minute m is the last change with `at` <= m, or the opening
    state when there is none.

A change is listed when from < at <= to, so two stretches that share a border
are put together by joining their lists.
"""

from __future__ import annotations

from datetime import datetime

from eldermind_core import ENGINE_VERSION
from eldermind_core.services.hd_sky import _stamp, _to_minute
from eldermind_core.services.hd_timeline import LONGITUDE_STEP_MINUTES, _turns
from eldermind_core.services.western_chart import _body_longitude, _place, _SignTrack, bodies_now


def _moves(track: _SignTrack, first: int, last: int) -> dict:
    changes = []
    minute = track.sign_edge(first, 1)[1]
    while minute <= last:
        changes.append(minute)
        minute = track.sign_edge(minute, 1)[1]
    retrograde, turns = _turns(track, first, last)
    return {
        "since": track.sign_edge(first, -1)[0],
        "changes": changes,
        "until": minute,
        "retrograde": retrograde,
        "turns": turns,
    }


def _body(name: str, track: _SignTrack, first: int, moves: dict, samples: range) -> dict:
    def sign(minute: int) -> str:
        return _place(_body_longitude(name, track.longitude(minute)))["sign"]

    return {
        "name": name,
        "sign": sign(first),
        "retrograde": moves["retrograde"],
        "sign_from": _stamp(moves["since"]),
        "changes": [{"at": _stamp(minute), "sign": sign(minute)} for minute in moves["changes"]],
        "turns": [{"at": _stamp(minute), "retrograde": back} for minute, back in moves["turns"]],
        "sign_until": _stamp(moves["until"]),
        "next_sign": sign(moves["until"]),
        # Rounding can give 360.0, which is 0.0 again.
        "longitudes": [round(_body_longitude(name, track.longitude(m)), 4) % 360.0 for m in samples],
    }


def western_timeline(start: datetime, end: datetime) -> dict:
    """Every change of sign of the bodies of `western_sky` between two moments.

    Both moments are timezone-aware, are cut to the minute and belong to the
    answer.

    Returns:
        A JSON-ready dict; every time is UTC, to the minute, ``...:00Z``:

        * ``from``, ``to``: the stretch covered, both minutes included.
        * ``bodies``: as in `western_sky` (without Chiron when its file is not there), each with

          - ``sign``, ``retrograde``: the state at ``from``, and ``sign_from``,
            when the body entered that sign;
          - ``changes``: ``at``, ``sign`` for every from < at <= to;
          - ``turns``: ``at``, ``retrograde`` for every reversal of the motion;
          - ``sign_until``, ``next_sign``: the first change after ``to``;
          - ``longitudes``: positions, four decimals.

        * ``longitudes_from``, ``longitudes_step_minutes``: the grid of those
          positions. It reaches at least one step beyond the stretch on each
          side; a cubic through the four nearest ones stays within 2 seconds of arc.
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
    ids = bodies_now()
    tracks = {pid: _SignTrack(pid) for pid in dict.fromkeys(ids.values())}
    moves = {pid: _moves(track, first, last) for pid, track in tracks.items()}
    return {
        "from": _stamp(first),
        "to": _stamp(last),
        "bodies": [_body(name, tracks[pid], first, moves[pid], samples) for name, pid in ids.items()],
        "longitudes_from": _stamp(samples[0]),
        "longitudes_step_minutes": step,
        "engine_version": ENGINE_VERSION,
    }


__all__ = ["western_timeline"]
