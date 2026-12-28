"""The Vedic chart of the live calculator: one birth with a known hour, or one whole day.

`ephemeris.compute_vedic_chart` serves the report. This module gives the
calculator what the report does not have: when the Moon entered and leaves its
nakshatra, what changes within minutes of the birth, Dasha dates counted from
the moment of birth, and a day without a known hour. The positions, nakshatras,
yogas, karakas and Sade-Sati windows are those of the report, from the same
functions; Lahiri ayanamsa, whole-sign houses, the true node.

Rules that hold everywhere below:

* Nine grahas in the order of `GRAHAS`. Rahu is the true lunar node and Ketu
  stands opposite; Uranus, Neptune and Pluto are not grahas and are left out.
* The 108 padas divide the zodiac without a remainder: nine to a sign, four to a
  nakshatra, one to a navamsa sign. So the sign, the nakshatra, the pada and the
  navamsa of a place all follow from one number and never disagree.
* A stamp is the local clock: ``time`` is the first whole minute with the new
  value, ``exact`` the second, with the UTC offset, ``utc`` the same in UTC.
* Nothing depends on the day of asking. Which Dasha or Sade-Sati is running now
  is read by comparing a date with the periods.
* No hour is ever assumed.
"""

from __future__ import annotations

import copy
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Callable, Final

import swisseph as swe

from eldermind_core.core.config import NAKSHATRA_DEGREES, NAKSHATRA_NAMES, PLANET_IDS, ZODIAC_SIGNS
from eldermind_core.core.reference import MAX_SUPPORTED_DATE, MIN_SUPPORTED_DATE, assert_date_in_range
from eldermind_core.services.bazi_chart import _whole_minutes
from eldermind_core.services.day_variants import _bisect, _Day, _minute_label, _stamp, _warnings
from eldermind_core.services.ephemeris import (
    _apply_ayanamsa_mode,
    _assert_valid_timezone,
    _utc_to_julian_day_ut,
    compute_houses,
)
from eldermind_core.services.panchanga import _elongation, compute_panchanga, tithi_from_elongation
from eldermind_core.services.sade_sati import LIFESPAN_YEARS, _lifetime_cycles
from eldermind_core.services.vedic_dasha import (
    DAYS_PER_YEAR,
    NAKSHATRA_GANA,
    NAKSHATRA_NADI,
    NAKSHATRA_YONI,
    SIGN_VARNA,
    VIMSHOTTARI_ORDER,
    VIMSHOTTARI_TOTAL_YEARS,
    VIMSHOTTARI_YEARS,
    _order_from,
)
from eldermind_core.services.vedic_yogas import (
    CHARA_KARAKAS,
    CLASSICAL_PLANETS,
    DEBILITATION_SIGNS,
    _dignity,
    compute_chara_karakas,
    compute_yogas,
    house_from,
)
from eldermind_core.services.western_chart import _cut, _speed

GRAHAS: Final[tuple[str, ...]] = ("Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn", "Rahu", "Ketu")
_IDS: Final[dict[str, int]] = {
    name: PLANET_IDS["TrueNode" if name in ("Rahu", "Ketu") else name] for name in GRAHAS
}

#: A birth this close to a change may belong to the other side: hours are
#: written down rounded, to five minutes and often to more.
NEAR_MINUTES: Final[int] = 10

#: How far ahead the Mahadashas are listed, as in the report.
_DASHA_YEARS: Final[float] = 100.0

#: Longer than the Moon ever takes for a nakshatra or a tithi (27 h), and for a
#: sign (62 h), and too short for it to come back to the one it left.
_PAST_A_STAR: Final[int] = 30 * 3600
_PAST_A_SIGN: Final[int] = 66 * 3600

#: The fastest value watched through a day is the pada of the Moon, five hours.
_GRID_SECONDS: Final[int] = 3600

#: What a yoga carries besides its name and planets.
_YOGA_FLAGS: Final[dict[str, tuple[str, ...]]] = {
    "Kemadruma": ("cancelled",),
    "Mangal Dosha": ("from_lagna", "from_moon", "from_venus"),
}


# --- places -----------------------------------------------------------------------


def _pada_of(longitude: float) -> int:
    """Which of the 108 padas a sidereal longitude is in, 0 at the beginning of Aries."""
    return int(longitude * 3.0 // 10.0) % 108


def _star(pada: int) -> dict:
    """Everything that follows from the pada: sign, nakshatra with its lord, quarter, navamsa."""
    nakshatra = pada // 4
    return {
        "sign": ZODIAC_SIGNS[pada // 9],
        "nakshatra": NAKSHATRA_NAMES[nakshatra],
        "lord": VIMSHOTTARI_ORDER[nakshatra % 9],
        "pada": pada % 4 + 1,
        "navamsa": ZODIAC_SIGNS[pada % 12],
    }


_STAR_FIELDS: Final[tuple[str, ...]] = ("sign", "nakshatra", "lord", "pada", "navamsa")


def _degree(longitude: float) -> float:
    return round(longitude % 30.0, 6)


def _graha_dignity(name: str, sign: str) -> str | None:
    if sign == DEBILITATION_SIGNS.get(name):
        return "debilitated"
    found = _dignity(name, sign)
    return "own" if found == "own sign" else found


class _Sky:
    """Sidereal longitudes at a moment, rounded as in the report. One ephemeris call each."""

    def __init__(self) -> None:
        # The mode belongs to the thread that computes, so it is set where the work is done.
        _apply_ayanamsa_mode()
        self._found: dict[tuple[float, int], float] = {}

    def longitude(self, jd_ut: float, name: str) -> float:
        key = (jd_ut, _IDS[name])
        found = self._found.get(key)
        if found is None:
            result, _ = swe.calc_ut(jd_ut, key[1], swe.FLG_SIDEREAL)
            found = self._found[key] = round(float(result[0]) % 360.0, 6) % 360.0
        return round((found + 180.0) % 360.0, 6) if name == "Ketu" else found

    def places(self, jd_ut: float) -> dict[str, float]:
        return {name: self.longitude(jd_ut, name) for name in GRAHAS}


def _for_rules(places: dict[str, float]) -> list[dict]:
    """The positions in the form the rules of the report read."""
    names = {**{name: name for name in CLASSICAL_PLANETS}, "Rahu": "TrueNode"}
    return [
        {"name": theirs, "longitude": places[ours], "sign": ZODIAC_SIGNS[int(places[ours] // 30.0)]}
        for ours, theirs in names.items()
    ]


# --- yogas ------------------------------------------------------------------------


def _yogas(places: dict[str, float], lagna: str) -> list[dict]:
    """The yogas in force, in the order of the report, without the sentence that explains them."""
    return [
        {"name": y["name"], "planets": y["planets"], **{flag: y[flag] for flag in _YOGA_FLAGS.get(y["name"], ())}}
        for y in compute_yogas(_for_rules(places), {"sign": lagna})
        if y["present"]
    ]


def _yogas_of_any_hour(skies: list[dict[str, float]]) -> list[dict]:
    """The yogas in force at every moment of `skies` whatever sign is rising.

    Trying all twelve Lagnas leaves out what is counted from the Lagna and keeps
    a yoga that already holds from the Moon or from Venus. A flag that depends on
    the hour is None.
    """
    certain: dict[tuple, dict] | None = None
    for places in skies:
        for lagna in ZODIAC_SIGNS:
            # Amala adds the planets seen from the Lagna to those seen from the
            # Moon; every other yoga is another one when its planets are others.
            here = {
                (y["name"], None if y["name"] == "Amala" else tuple(y["planets"])): y
                for y in _yogas(places, lagna)
            }
            if certain is None:
                certain = here
                continue
            for key in list(certain):
                if key not in here:
                    del certain[key]
                    continue
                kept, other = certain[key], here[key]
                kept["planets"] = [planet for planet in kept["planets"] if planet in other["planets"]]
                for flag in _YOGA_FLAGS.get(key[0], ()):
                    if kept[flag] != other[flag]:
                        kept[flag] = None
    return [y for y in (certain or {}).values() if y["planets"] or y["name"] == "Kemadruma"]


# --- the Moon, the Dasha and Sade-Sati ----------------------------------------------


def _moon_star(nakshatra: str) -> dict:
    return {
        "nakshatra": nakshatra,
        "lord": VIMSHOTTARI_ORDER[NAKSHATRA_NAMES.index(nakshatra) % 9],
        "gana": NAKSHATRA_GANA[nakshatra],
        "yoni": NAKSHATRA_YONI[nakshatra],
        "nadi": NAKSHATRA_NADI[nakshatra],
    }


def _dasha(ends: list[tuple[datetime, float]], born: dict | None, speed: float | None) -> dict:
    """The Mahadashas from birth on.

    `ends` are the first and the last possible moment of birth in one nakshatra,
    each with the longitude of the Moon; the same one twice when the hour is
    known. A later birth is further in the nakshatra, so all its periods come
    earlier: every date has a ``first`` and a ``last``.

    The periods are counted from the moment of birth and only then turned into
    dates of the local calendar. `compute_vimshottari_dasha` drops the hours at
    every step, which puts its Antardashas up to nine days earlier.
    """
    zone = ends[0][0].tzinfo
    lord = VIMSHOTTARI_ORDER[int(ends[0][1] // NAKSHATRA_DEGREES) % 9]
    whole = VIMSHOTTARI_YEARS[lord]
    elapsed = [(moon % NAKSHATRA_DEGREES) / NAKSHATRA_DEGREES * whole for _, moon in ends]

    def day_of(years: float, end: int) -> date:
        """The date `years` after the beginning of the period the birth fell in."""
        moment = ends[end][0].astimezone(timezone.utc) + timedelta(days=(years - elapsed[end]) * DAYS_PER_YEAR)
        return moment.astimezone(zone).date()

    def span(years: float) -> dict:
        dates = sorted(day_of(years, end) for end in (0, 1))
        return {"first": dates[0].isoformat(), "last": dates[1].isoformat()}

    birth = ends[0][0].date()
    known = ends[0] == ends[1]
    periods = []
    begins = 0.0
    for maha in _order_from(lord):
        if begins - max(elapsed) >= _DASHA_YEARS:
            break
        years = VIMSHOTTARI_YEARS[maha]
        antardashas = None
        if known:
            antardashas, at = [], begins
            for antar in _order_from(maha):
                until = at + years * VIMSHOTTARI_YEARS[antar] / VIMSHOTTARI_TOTAL_YEARS
                # What ended before the birth is no part of this life.
                if until > elapsed[0]:
                    antardashas.append(
                        {
                            "lord": antar,
                            "start": max(day_of(at, 0), birth).isoformat(),
                            "end": day_of(until, 0).isoformat(),
                        }
                    )
                at = until
        periods.append(
            {
                "lord": maha,
                "start": span(begins) if periods else {"first": birth.isoformat(), "last": birth.isoformat()},
                "end": span(begins + years),
                "antardashas": antardashas,
            }
        )
        begins += years
    left = sorted(round(whole - part, 2) for part in elapsed)
    return {
        "born": born,
        "nakshatra": NAKSHATRA_NAMES[int(ends[0][1] // NAKSHATRA_DEGREES)],
        "lord": lord,
        "remaining_years": {"first": left[0], "last": left[1]},
        "days_per_minute": None
        if speed is None
        else round(speed / NAKSHATRA_DEGREES * whole * DAYS_PER_YEAR / 1440.0, 1),
        "periods": periods,
    }


@lru_cache(maxsize=len(ZODIAC_SIGNS))
def _sade_sati_windows(sign: str) -> list[dict]:
    """Every window of a Moon sign that a supported birth can see, the oldest first.

    They depend on Saturn alone, so they are found once for everybody with the
    Moon in `sign`: a third of a second, and no birth is kept.
    """
    years = MAX_SUPPORTED_DATE.year + 1 - MIN_SUPPORTED_DATE.year + LIFESPAN_YEARS
    found = _lifetime_cycles(
        ZODIAC_SIGNS.index(sign), MIN_SUPPORTED_DATE, "", "inactive", MIN_SUPPORTED_DATE, years
    )
    return [
        {"start": w["start_date"], "end": w["end_date"], "final_end": w["final_end_date"], "phases": w["phases"]}
        for w in found
    ]


def _sade_sati(sign: str, day: date, born: dict | None) -> dict:
    """The windows of the life, as in the report: from the one under way at birth to `LIFESPAN_YEARS`."""
    first, last = day.isoformat(), (day + timedelta(days=LIFESPAN_YEARS * 365.25)).isoformat()
    cycles = [w for w in _sade_sati_windows(sign) if w["end"] >= first and w["start"] <= last]
    return {"born": born, "moon_sign": sign, "cycles": copy.deepcopy(cycles)}


_MOON_DAYS: Final[tuple[str, ...]] = (
    "elongation", "days_since_new_moon", "days_to_new_moon", "days_since_full_moon", "days_to_full_moon",
)  # fmt: skip


def _tithi(number: int) -> dict:
    found = tithi_from_elongation((number - 1) * 12.0 + 6.0)
    return {"number": number, "name": found["tithi_name"], "paksha": found["paksha"]}


def _tithi_number(jd_ut: float) -> int:
    return tithi_from_elongation(_elongation(jd_ut))["tithi_number"]


# --- a birth with a known hour --------------------------------------------------------


class _Birth:
    """The clock of one birth: seconds from it to Julian Days and local stamps."""

    def __init__(self, local: datetime) -> None:
        self.local = local
        self.utc = local.astimezone(timezone.utc)

    def jd(self, second: int) -> float:
        return _utc_to_julian_day_ut(self.utc + timedelta(seconds=second))

    def stamp(self, second: int) -> dict:
        moment = self.utc + timedelta(seconds=second)
        local = moment.astimezone(self.local.tzinfo)
        return {"time": _minute_label(local), "exact": local.isoformat(), "utc": moment.isoformat()}

    def stay(self, value: Callable[[int], object], reach: int) -> dict:
        """When the present value began and when it ends."""
        now = value(0)
        began = _bisect(lambda second: value(second) == now, -reach, 0)
        ended = _bisect(lambda second: value(second) == now, 0, reach)
        return {"start": self.stamp(began), "end": self.stamp(ended), "seconds": ended - began}


def _lagna(jd_ut: float, latitude: float, longitude: float) -> float:
    ascendant, _, _ = compute_houses(jd_ut, latitude, longitude, sidereal=True, house_system="whole_sign")
    return ascendant["longitude"] % 360.0


def _ayanamsa(jd_ut: float) -> dict:
    return {"name": "Lahiri", "degrees": round(float(swe.get_ayanamsa(jd_ut)), 6)}


def vedic_chart(local: datetime, latitude: float, longitude: float) -> dict:
    """The chart of one birth.

    Args:
        local: The wall clock of the birth place, with its time zone.
        latitude, longitude: Decimal degrees, north and east positive.

    Returns:
        A JSON-ready dict:

        * ``ayanamsa``: ``name`` and ``degrees`` at the birth.
        * ``lagna``: ``longitude``, ``degree_in_sign``, ``sign``, ``nakshatra``,
          ``lord`` (of the nakshatra), ``pada`` and ``navamsa``, its sign in D9.
        * ``grahas``: nine, with the same fields and ``retrograde``, ``dignity``
          (``exalted``, ``own``, ``debilitated`` or None), ``house`` from the
          Lagna, ``house_from_moon`` and ``navamsa_house``, the house in D9.
        * ``moon``: ``nakshatras`` with gana, yoni and nadi and ``signs`` with
          varna; one entry each, with the time the Moon entered and leaves it.
        * ``dasha``: one course, see `_dasha`.
        * ``sade_sati``: one entry, the windows of the life.
        * ``panchanga``: ``tithis`` (one, with its times), the elongation and the
          days to and from the new and the full Moon.
        * ``yogas``: only those in force. ``karakas``: the seven, Atmakaraka first.
        * ``near``: what changes within `NEAR_MINUTES` of the birth (``lagna``,
          ``nakshatra``, ``moon_sign``), ``at`` when, ``minutes`` how far
          (negative: before the birth) and ``other``, the value on that side.
    """
    if local.tzinfo is None:
        raise ValueError("the birth needs a time zone")
    assert_date_in_range(local.date())
    birth, sky = _Birth(local), _Sky()
    jd = birth.jd(0)
    places = sky.places(jd)
    rising = _lagna(jd, latitude, longitude)
    lagna = _star(_pada_of(rising))
    moon = _star(_pada_of(places["Moon"]))

    grahas = []
    for name, place in places.items():
        star = _star(_pada_of(place))
        grahas.append(
            {
                "name": name,
                "longitude": place,
                "degree_in_sign": _degree(place),
                **star,
                "retrograde": _speed(jd, _IDS[name]) < 0.0,
                "dignity": _graha_dignity(name, star["sign"]),
                "house": house_from(star["sign"], lagna["sign"]),
                "house_from_moon": house_from(star["sign"], moon["sign"]),
                "navamsa_house": house_from(star["navamsa"], lagna["navamsa"]),
            }
        )

    def moon_field(field: str) -> Callable[[int], str]:
        return lambda second: _star(_pada_of(sky.longitude(birth.jd(second), "Moon")))[field]

    def rising_sign(second: int) -> str:
        return _star(_pada_of(_lagna(birth.jd(second), latitude, longitude)))["sign"]

    near = []
    watched = (("lagna", rising_sign), ("nakshatra", moon_field("nakshatra")), ("moon_sign", moon_field("sign")))
    reach = (NEAR_MINUTES + 1) * 60
    for what, value in watched:
        for before in (True, False):
            low, high = (-reach, 0) if before else (0, reach)
            if value(low) == value(high):
                continue
            # Before the birth the first second of the present value, after it the first of the next.
            change = _bisect(lambda second: value(second) == value(0), low, high)
            minutes = _whole_minutes(change)
            if abs(minutes) <= NEAR_MINUTES:
                other = value(change - 1 if before else change)
                near.append({"what": what, "at": birth.stamp(change), "minutes": minutes, "other": other})
    near.sort(key=lambda entry: abs(entry["minutes"]))

    panchanga = compute_panchanga(jd)
    tithi = birth.stay(lambda second: _tithi_number(birth.jd(second)), _PAST_A_STAR)
    moment = (local, places["Moon"])
    return {
        "ayanamsa": _ayanamsa(jd),
        "lagna": {"longitude": rising, "degree_in_sign": _degree(rising), **lagna},
        "grahas": grahas,
        "moon": {
            "nakshatras": [{**_moon_star(moon["nakshatra"]), **birth.stay(moon_field("nakshatra"), _PAST_A_STAR)}],
            "signs": [
                {
                    "sign": moon["sign"],
                    "varna": SIGN_VARNA[moon["sign"]],
                    **birth.stay(moon_field("sign"), _PAST_A_SIGN),
                }
            ],
        },
        "dasha": [_dasha([moment, moment], None, _speed(jd, _IDS["Moon"]))],
        "sade_sati": [_sade_sati(moon["sign"], local.date(), None)],
        "panchanga": {
            "tithis": [{**_tithi(panchanga["tithi_number"]), **tithi}],
            **{key: panchanga[key] for key in _MOON_DAYS},
        },
        "yogas": _yogas(places, lagna["sign"]),
        "karakas": [
            {"karaka": k["karaka"], "planet": k["planet"]} for k in compute_chara_karakas(_for_rules(places))
        ],
        "near": near,
    }


# --- a birth without the hour ------------------------------------------------------------


def _merged(stays: list[dict], field: str) -> list[dict]:
    """The stays of the Moon joined while `field` is the same: value, start, end, seconds."""
    joined: list[dict] = []
    for stay in stays:
        if joined and joined[-1]["value"] == stay[field]:
            joined[-1]["end"] = stay["end"]
            joined[-1]["seconds"] += stay["seconds"]
        else:
            joined.append({"value": stay[field], **{key: stay[key] for key in ("start", "end", "seconds")}})
    return joined


def _times(entry: dict) -> dict:
    return {key: entry[key] for key in ("start", "end", "seconds")}


def vedic_day(day: date, timezone_name: str) -> dict:
    """What a birth on `day` can give when the hour is not known.

    No hour is assumed, so there is no Lagna and no house, and the place on Earth
    matters only through its clock. The Moon changes its nakshatra on nearly every
    day and stays in one of two or three; everything that follows from it comes
    with the part of the day it is for (``born``).

    Returns:
        A JSON-ready dict with the keys of `vedic_chart`, and:

        * ``lagna``: None; ``near``: empty, the times are in the lists.
        * ``grahas``: ``sign``, ``nakshatra``, ``lord``, ``pada``, ``navamsa``,
          ``dignity`` and ``house_from_moon`` only when they hold all day, else
          None. ``longitude`` of the middle of the day, None for the Moon;
          ``house`` and ``navamsa_house`` None. ``day``: the longitudes at both
          ends and ``stays``, every pada passed with its times.
        * ``moon``, ``panchanga.tithis``: everything possible, in order, cut to
          the day. The elongation and the days to the new and the full Moon: None.
        * ``dasha``: a course for each nakshatra; its dates run over years, so
          there are no Antardashas. ``sade_sati``: an entry for each Moon sign.
        * ``yogas``: those in force at every hour, whatever sign is rising; a flag
          that depends on the hour is None. ``karakas``: ``planet`` None when it
          changes within the day.
        * ``day``: ``start``, ``end``, ``seconds``; ``warnings``: a clock change,
          local mean time.
    """
    _assert_valid_timezone(timezone_name)
    assert_date_in_range(day)
    ctx, sky = _Day(day, timezone_name, "human"), _Sky()
    last = ctx.seconds - 1
    grid = [*range(0, last, _GRID_SECONDS), last]

    def jd(second: int) -> float:
        return _utc_to_julian_day_ut(ctx.utc(second))

    def places(second: int) -> dict[str, float]:
        return sky.places(jd(second))

    middle_jd = jd(ctx.seconds // 2)
    middle = sky.places(middle_jd)
    begin, end = places(0), places(ctx.seconds)

    stays = {
        name: [
            {**_star(cut["value"]), **_times(cut)}
            for cut in _cut(ctx, lambda second, name=name: _pada_of(sky.longitude(jd(second), name)), grid)
        ]
        for name in GRAHAS
    }

    def certain(name: str, field: str) -> object:
        found = {stay[field] for stay in stays[name]}
        return found.pop() if len(found) == 1 else None

    moon_sign = certain("Moon", "sign")
    grahas = []
    for name in GRAHAS:
        star = {field: certain(name, field) for field in _STAR_FIELDS}
        sign = star["sign"]
        place = None if name == "Moon" else middle[name]
        grahas.append(
            {
                "name": name,
                "longitude": place,
                "degree_in_sign": None if place is None or sign is None else _degree(place),
                **star,
                "retrograde": _speed(middle_jd, _IDS[name]) < 0.0,
                "dignity": None if sign is None else _graha_dignity(name, sign),
                "house": None,
                "house_from_moon": house_from(sign, moon_sign) if sign and moon_sign else None,
                "navamsa_house": None,
                "day": {"from": begin[name], "to": end[name], "stays": stays[name]},
            }
        )

    nakshatras, signs = _merged(stays["Moon"], "nakshatra"), _merged(stays["Moon"], "sign")

    def born(parts: list[dict], part: dict) -> dict | None:
        return {"start": part["start"], "end": part["end"]} if len(parts) > 1 else None

    dasha = []
    for part in nakshatras:
        seconds = (part["start"]["second_of_day"], part["end"]["second_of_day"] - 1)
        ends = [(ctx.local(second), sky.longitude(jd(second), "Moon")) for second in seconds]
        dasha.append(_dasha(ends, born(nakshatras, part), None))

    def sides(second: int) -> tuple[bool, ...]:
        """On which side of the axis of the nodes each planet stands: Kala Sarpa reads it."""
        now = places(second)
        return tuple((now[name] - now["Rahu"]) % 360.0 < 180.0 for name in CLASSICAL_PLANETS)

    # The rules read signs, lords of nakshatras and the axis; the first two change
    # only together with a pada.
    cuts = [*_cut(ctx, sides, grid), *(stay for passed in stays.values() for stay in passed)]
    turns = {cut["start"]["second_of_day"] for cut in cuts}
    # A planet passes another by degree in one direction, so a rank that is the
    # same at both ends of an hour is the same all through it.
    ranks = [[k["planet"] for k in compute_chara_karakas(_for_rules(places(second)))] for second in grid]
    tithis = _cut(ctx, lambda second: _tithi_number(jd(second)), grid)
    return {
        "ayanamsa": _ayanamsa(middle_jd),
        "lagna": None,
        "grahas": grahas,
        "moon": {
            "nakshatras": [{**_moon_star(part["value"]), **_times(part)} for part in nakshatras],
            "signs": [{"sign": part["value"], "varna": SIGN_VARNA[part["value"]], **_times(part)} for part in signs],
        },
        "dasha": dasha,
        "sade_sati": [_sade_sati(part["value"], day, born(signs, part)) for part in signs],
        "panchanga": {
            "tithis": [{**_tithi(cut["value"]), **_times(cut)} for cut in tithis],
            **{key: None for key in _MOON_DAYS},
        },
        "yogas": _yogas_of_any_hour([places(second) for second in sorted(turns)]),
        "karakas": [
            {"karaka": karaka, "planet": of_rank.pop() if len(of_rank) == 1 else None}
            for karaka, of_rank in ((name, {rank[i] for rank in ranks}) for i, name in enumerate(CHARA_KARAKAS))
        ],
        "near": [],
        "day": {"start": _stamp(ctx, 0), "end": _stamp(ctx, ctx.seconds), "seconds": ctx.seconds},
        "warnings": _warnings(ctx, timezone_name),
    }


__all__ = ["GRAHAS", "NEAR_MINUTES", "vedic_chart", "vedic_day"]
