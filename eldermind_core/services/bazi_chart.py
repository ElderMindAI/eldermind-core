"""BaZi of the live calculator: one birth with a known hour, or one whole day.

`bazi.py` serves the report. This module gives the calculator what the report
does not have: the time the day and hour pillars were read from next to the
wall clock, the clock times between which the hour pillar holds, the second
possible chart close to a boundary, the luck pillars of both directions, and a
day without a known hour. Every number both of them have is the same.

Rules that hold everywhere below:

* A pillar is compact: ``hanzi``, ``stem`` (the engine's English name, "Wu"),
  ``branch`` (the animal, "Dragon"), ``god`` (the Ten God of the stem, an English
  key of `bazi.TEN_GOD_PL`, None for the stem of the day, which is the Day Master)
  and ``hidden``, the hidden stems with their gods. Element and polarity follow
  from the names, so they are not repeated.
* A stamp is the local clock: ``time`` is the first whole minute with the new
  value, ``exact`` the second, with the UTC offset, ``utc`` the same in UTC.
* No hour is ever assumed.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Final, Iterable

import swisseph as swe

from eldermind_core.services.bazi import (
    _DAYS_PER_YEAR,
    BRANCH_ELEMENTS,
    ELEMENTS,
    HEAVENLY_STEMS_ENGLISH,
    HEAVENLY_STEMS_HANZI,
    HIDDEN_STEMS,
    TEN_GODS,
    ZODIAC_ANIMALS,
    _compute_da_yun,
    _jie_julian_day,
    _na_yin,
    _start_age_from_jie,
    _useful_god,
    _utc_of,
    bazi_year,
    four_pillars,
    month_pillar_hanzi,
    pillar_time,
    year_pillar_hanzi,
)
from eldermind_core.services.day_variants import (
    _bisect,
    _Day,
    _minute_label,
    _stamp,
    _warnings,
)
from eldermind_core.services.ephemeris import _assert_valid_timezone, _utc_to_julian_day_ut
from eldermind_core.services.western_chart import _cut

PILLARS: Final[tuple[str, ...]] = ("year", "month", "day", "hour")
GENDERS: Final[tuple[str, ...]] = ("female", "male")

#: A birth this close to a change may belong to the other pillar: hours are
#: written down rounded, to five minutes and often to more.
NEAR_MINUTES: Final[int] = 10
#: The moment of a solar term is exact, but many calculators change the month
#: and the year with the calendar day, so the neighbourhood deserves a word.
NEAR_TERM_MINUTES: Final[int] = 24 * 60

#: Longer than any hour of the Sun, shorter than two.
_PAST_ONE_HOUR: Final[int] = 2 * 3600 + 60
#: Half of what an hour pillar lasts. A solar term may fall into the same step;
#: `_cut` finds both, because no pillar comes back within a step.
_GRID_SECONDS: Final[int] = 3600


# --- the pieces --------------------------------------------------------------------


def _stem(hanzi: str) -> str:
    return HEAVENLY_STEMS_ENGLISH[HEAVENLY_STEMS_HANZI.index(hanzi)]


def _pillar(hanzi: str, day_master: str, is_day: bool = False) -> dict:
    gods = TEN_GODS[HEAVENLY_STEMS_HANZI.index(day_master)]
    return {
        "hanzi": hanzi,
        "stem": _stem(hanzi[0]),
        "branch": ZODIAC_ANIMALS[hanzi[1]],
        "god": None if is_day else gods[HEAVENLY_STEMS_HANZI.index(hanzi[0])],
        "hidden": [
            {"stem": _stem(hidden), "god": gods[HEAVENLY_STEMS_HANZI.index(hidden)]}
            for hidden in HIDDEN_STEMS[hanzi[1]]
        ],
    }


def _counts(pillars: Iterable[str]) -> dict[str, int]:
    counts = {"Wood": 0, "Fire": 0, "Earth": 0, "Metal": 0, "Water": 0}
    for hanzi in pillars:
        counts[ELEMENTS[_stem(hanzi[0])]] += 1
        counts[BRANCH_ELEMENTS[hanzi[1]]] += 1
    return counts


def _reading(four: tuple[str, str, str, str]) -> dict:
    """Four pillars as the calculator shows them: gods, elements, Day Master, Na Yin."""
    day_master = four[2][0]
    counts = _counts(four)
    useful = _useful_god(counts, ELEMENTS[_stem(day_master)])
    return {
        "pillars": {name: _pillar(hanzi, day_master, name == "day") for name, hanzi in zip(PILLARS, four)},
        "day_master": _stem(day_master),
        "na_yin": _na_yin(four[2]),
        "elements": {
            "counts": counts,
            "strength": useful["day_master_strength"],
            "useful": useful["useful_element"],
        },
    }


def _luck(year: str, month: str, day_master: str, day: date, span: tuple[float, float], gender: str | None) -> list:
    """The eight luck pillars, for the given gender or for each of them.

    `span` are the first and the last possible moments of birth (Julian Days
    UT), equal when the hour is known. A day of difference moves the start by
    four months, so ages and dates have a ``first`` and a ``last``.
    """
    found = []
    for who in (gender,) if gender else GENDERS:
        ends = [
            _compute_da_yun(
                month_pillar_hanzi=month,
                year_stem_english=_stem(year[0]),
                day_master_hanzi=day_master,
                gender=who,
                birth_day=day.day,
                julian_day_ut=jd,
            )
            for jd in span
        ]
        ends.sort(key=lambda end: end["start_age_precise"])  # backwards the later birth starts later

        def dates(years: int) -> dict:
            first, last = (
                day + timedelta(days=(end["start_age_precise"] + years) * _DAYS_PER_YEAR) for end in ends
            )
            return {"first": first.isoformat(), "last": last.isoformat()}

        found.append(
            {
                "gender": who,
                "direction": ends[0]["direction"],
                "start_age": {"first": ends[0]["start_age_precise"], "last": ends[1]["start_age_precise"]},
                "pillars": [
                    {
                        **_pillar(first["hanzi"], day_master),
                        "age": {"first": first["start_age"], "last": last["start_age"]},
                        "start": dates(index * 10),
                        "end": dates((index + 1) * 10),
                    }
                    for index, (first, last) in enumerate(zip(ends[0]["pillars"], ends[1]["pillars"]))
                ],
            }
        )
    return found


def _shift(local: datetime, jd_ut: float, longitude: float) -> dict:
    """How far the true solar time is from the wall clock, and why (minutes).

    ``clock_offset`` is what the clock is ahead of UT, summer hour included;
    ``longitude`` four minutes a degree; ``equation_of_time`` the Sun's own part.
    """
    used, _ = pillar_time(local, jd_ut, longitude)
    offset = (local.utcoffset() or timedelta(0)).total_seconds() / 60.0
    return {
        # Down, as the seconds of the solar time are dropped: 09:20 -> 08:42 is 38.
        "shift_minutes": int((used - local.replace(tzinfo=None)) // timedelta(minutes=1)),
        "parts": {
            "clock_offset": round(offset, 1),
            "longitude": round(longitude * 4.0, 1),
            "equation_of_time": round(float(swe.time_equ(jd_ut)) * 1440.0, 1),
        },
    }


# --- a birth with a known hour --------------------------------------------------------


class _Birth:
    """The clock of one birth: seconds from it to local stamps and pillars."""

    def __init__(self, local: datetime, longitude: float) -> None:
        self.local = local
        self.utc = local.astimezone(timezone.utc)
        self.longitude = longitude

    def four(self, second: int) -> tuple[str, str, str, str]:
        moment = self.utc + timedelta(seconds=second)
        return four_pillars(
            moment.astimezone(self.local.tzinfo), _utc_to_julian_day_ut(moment), self.longitude
        )

    def stamp(self, second: int) -> dict:
        moment = self.utc + timedelta(seconds=second)
        local = moment.astimezone(self.local.tzinfo)
        return {"time": _minute_label(local), "exact": local.isoformat(), "utc": moment.isoformat()}


def _whole_minutes(seconds: int) -> int:
    """Minutes from the birth to the first whole minute of the new pillar."""
    return -((-seconds) // 60)


def bazi_chart(local: datetime, longitude: float, gender: str | None = None) -> dict:
    """The chart of one birth.

    Args:
        local: The wall clock of the birth place, with its time zone.
        longitude: Decimal degrees, east positive.
        gender: ``female`` or ``male``; None gives the luck pillars of both.

    Returns:
        A JSON-ready dict:

        * ``time``: ``kind`` (``true_solar``), ``clock`` and ``used`` (to the
          minute), ``shift_minutes`` with its ``parts``, and ``hour``, the
          stamps between which the hour pillar holds.
        * ``bazi_year``: the year whose Li Chun came last.
        * ``pillars``, ``day_master``, ``na_yin``, ``elements``.
        * ``near``: changes close to the birth, the closest first. ``changes``
          names the pillars that differ on the other side, ``at`` is when,
          ``minutes`` how far (negative: before the birth). ``possible`` is
          true within `NEAR_MINUTES`; further away only a solar term is listed,
          up to `NEAR_TERM_MINUTES`. The rest is the whole chart of the other side.
        * ``luck``: see `_luck`.
    """
    if local.tzinfo is None:
        raise ValueError("the birth needs a time zone")
    birth = _Birth(local, longitude)
    jd = _utc_to_julian_day_ut(birth.utc)
    now = birth.four(0)
    used, kind = pillar_time(local, jd, longitude)

    def same_hour(second: int) -> bool:
        return birth.four(second)[2:] == now[2:]

    # The first second of this hour pillar and the first one after it.
    began, ended = _bisect(same_hour, -_PAST_ONE_HOUR, 0), _bisect(same_hour, 0, _PAST_ONE_HOUR)

    near = []
    for change, beyond in ((began, began - 1), (ended, ended)):
        minutes = _whole_minutes(change)
        if abs(minutes) <= NEAR_MINUTES:
            near.append((minutes, birth.stamp(change), (*now[:2], *birth.four(beyond)[2:])))
    for forward in (False, True):
        term = _jie_julian_day(jd, forward)
        seconds = round((_utc_of(term) - birth.utc).total_seconds())
        minutes = _whole_minutes(seconds)
        if abs(minutes) <= NEAR_TERM_MINUTES:
            beyond = term + (1 if forward else -1) / 1440.0
            other = (year_pillar_hanzi(beyond), month_pillar_hanzi(beyond), *now[2:])
            near.append((minutes, birth.stamp(seconds), other))
    near.sort(key=lambda entry: abs(entry[0]))

    return {
        "time": {
            "kind": kind,
            "clock": local.replace(tzinfo=None).isoformat(timespec="minutes"),
            "used": used.isoformat(timespec="minutes"),
            **_shift(local, jd, longitude),
            "hour": {"start": birth.stamp(began), "end": birth.stamp(ended)},
        },
        "bazi_year": bazi_year(jd),
        **_reading(now),
        "near": [
            {
                "changes": [name for name, ours, theirs in zip(PILLARS, now, other) if ours != theirs],
                "at": at,
                "minutes": minutes,
                "possible": abs(minutes) <= NEAR_MINUTES,
                **_reading(other),
            }
            for minutes, at, other in near
        ],
        "luck": [
            {**entry, "born": None} for entry in _luck(now[0], now[1], now[2][0], local.date(), (jd, jd), gender)
        ],
    }


# --- a birth without the hour ------------------------------------------------------------


def _longest(segments: list[dict], part: slice) -> tuple[str, ...]:
    """The value of `part` of the four pillars that holds for most of the day."""
    seconds: dict[tuple[str, ...], int] = {}
    for segment in segments:
        key = segment["value"][part]
        seconds[key] = seconds.get(key, 0) + segment["seconds"]
    return max(seconds, key=lambda key: seconds[key])


def _common(values: Iterable[str]) -> str | None:
    found = set(values)
    return found.pop() if len(found) == 1 else None


def bazi_day(day: date, timezone_name: str, longitude: float, gender: str | None = None) -> dict:
    """What a birth on `day` can give when the hour is not known.

    No hour is assumed. The hour pillar is None and the other three are those
    that hold for most of the day: the day pillar changes once in every day, at
    23:00 of the Sun, which on the clock is close to midnight; the month and the
    year only on the day of a solar term. ``day`` has everything that is possible.

    Returns:
        A JSON-ready dict with the keys of `bazi_chart`, and:

        * ``time``: ``clock``, ``used`` and ``hour`` are None; ``shift_minutes``
          and ``parts`` are those of the beginning of the day.
        * ``elements``: the counts of six characters; ``strength`` and
          ``useful`` only when they are the same at every hour, else None.
        * ``near``: empty, ``day.changes`` says it instead.
        * ``luck``: as with an hour, but ``born`` holds the ``start`` and ``end``
          of the part of the day an entry is for, when a solar term splits it.
        * ``day``: ``start``, ``end``, ``seconds``; ``changes`` of the year, month
          and day pillars, with ``at``, ``from`` and ``to``; ``hours``, every chart
          the day can give, in order, with the times it holds. Usually thirteen:
          the hour the day begins with comes back at its end, with another
          day pillar.
        * ``warnings``: a clock change, local mean time.
    """
    _assert_valid_timezone(timezone_name)
    ctx = _Day(day, timezone_name, "human")

    def four(second: int) -> tuple[str, str, str, str]:
        return four_pillars(ctx.local(second), _utc_to_julian_day_ut(ctx.utc(second)), longitude)

    last = ctx.seconds - 1
    segments = _cut(ctx, four, [*range(0, last, _GRID_SECONDS), last])
    three = (*_longest(segments, slice(0, 2)), *_longest(segments, slice(2, 3)))
    hours = [
        {"start": s["start"], "end": s["end"], "seconds": s["seconds"], **_reading(s["value"])} for s in segments
    ]

    changes = []
    for before, after in zip(segments, segments[1:]):
        moved = [i for i in range(3) if before["value"][i] != after["value"][i]]
        if moved:
            changes.append(
                {
                    "changes": [PILLARS[i] for i in moved],
                    "at": after["start"],
                    "from": {PILLARS[i]: before["value"][i] for i in moved},
                    "to": {PILLARS[i]: after["value"][i] for i in moved},
                }
            )

    # The luck pillars step from the month, so a solar term gives two courses.
    parts: list[list[dict]] = []
    for segment in segments:
        if parts and parts[-1][-1]["value"][:2] == segment["value"][:2]:
            parts[-1].append(segment)
        else:
            parts.append([segment])
    luck = []
    for part in parts:
        begin, end = part[0]["start"], part[-1]["end"]
        span = tuple(
            _utc_to_julian_day_ut(ctx.utc(second)) for second in (begin["second_of_day"], end["second_of_day"] - 1)
        )
        year, month = part[0]["value"][:2]
        born = {"start": begin, "end": end} if len(parts) > 1 else None
        luck += [{**entry, "born": born} for entry in _luck(year, month, three[2][0], day, span, gender)]

    middle = ctx.seconds // 2
    start_jd = _utc_to_julian_day_ut(ctx.utc(0))
    _, kind = pillar_time(ctx.local(0), start_jd, longitude)
    years = {year_pillar_hanzi(jd): bazi_year(jd) for jd in (_utc_to_julian_day_ut(ctx.utc(s)) for s in (0, middle, last))}
    return {
        "time": {
            "kind": kind,
            "clock": None,
            "used": None,
            **_shift(ctx.local(0), start_jd, longitude),
            "hour": None,
        },
        "bazi_year": years[three[0]],
        "pillars": {
            **{name: _pillar(hanzi, three[2][0], name == "day") for name, hanzi in zip(PILLARS, three)},
            "hour": None,
        },
        "day_master": _stem(three[2][0]),
        "na_yin": _na_yin(three[2]),
        "elements": {
            "counts": _counts(three),
            "strength": _common(h["elements"]["strength"] for h in hours),
            "useful": _common(h["elements"]["useful"] for h in hours),
        },
        "near": [],
        "luck": luck,
        "day": {
            "start": _stamp(ctx, 0),
            "end": _stamp(ctx, ctx.seconds),
            "seconds": ctx.seconds,
            "changes": changes,
            "hours": hours,
        },
        "warnings": _warnings(ctx, timezone_name),
    }


__all__ = ["GENDERS", "NEAR_MINUTES", "NEAR_TERM_MINUTES", "PILLARS", "bazi_chart", "bazi_day"]
