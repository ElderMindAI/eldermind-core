"""The Western chart of the live calculator: one moment, one birth, one whole day.

`ephemeris.py` serves the report. This module gives the calculator what the
report does not have: the mean Lilith, Chiron, the direction of the true node
read from the ephemeris, the balance of elements as data, the time each body
spends in its sign, and a day without a known hour. Every number both of them
have is the same.

Fourteen bodies, in the order of `BODY_IDS`. The node is the true one and is
called ``NorthNode`` / ``SouthNode``, as in the Human Design calculator. Lilith
is the mean apogee of the Moon. Chiron needs a data file (`eldermind_core.ephe`)
and is left out when it is not there.

Rules that hold everywhere below:

* A sign, a degree and a house are read from the longitude rounded to six
  decimals, so they never disagree with the longitude next to them.
* Aspects are those of the report: five, within 8 degrees, between all bodies
  except the South Node, and from each of them to the Ascendant and the
  Midheaven. Lilith and Chiron are the only additions.
* The draconic zodiac starts at the true North Node: every longitude minus the
  node's. Houses and aspects do not change with it, so they are not repeated.
"""

from __future__ import annotations

from datetime import date, datetime
from itertools import combinations
from typing import Callable, Final, Iterable

import swisseph as swe

from eldermind_core import ENGINE_VERSION
from eldermind_core.core.config import (
    ASPECT_DEFINITIONS,
    DEFAULT_ORB_DEGREES,
    HOUSE_SYSTEM_CODES,
    PLANET_IDS,
    ZODIAC_SIGNS,
)
from eldermind_core.core.errors import HouseSystemUnavailableError
from eldermind_core.ephe import chiron_available
from eldermind_core.services.day_variants import _bisect, _Day
from eldermind_core.services.day_variants import _stamp as _day_stamp
from eldermind_core.services.day_variants import _warnings as _day_warnings
from eldermind_core.services.ephemeris import (
    ANGLE_NAMES,
    _aspect_between,
    _assert_valid_timezone,
    _utc_to_julian_day_ut,
    _which_house,
    compute_houses,
    compute_vedic_whole_sign_houses,
)
from eldermind_core.services.hd_sky import _MOTION, _Motion, _stamp, _to_minute, _Track
from eldermind_core.services.transits import separation

#: The planets counted in the balance of elements, as in the report.
PLANETS: Final[tuple[str, ...]] = tuple(name for name in PLANET_IDS if name != "TrueNode")

BODY_IDS: Final[dict[str, int]] = {
    **{name: PLANET_IDS[name] for name in PLANETS},
    "NorthNode": PLANET_IDS["TrueNode"],
    "SouthNode": PLANET_IDS["TrueNode"],
    "Lilith": swe.MEAN_APOG,
    "Chiron": swe.CHIRON,
}

ELEMENTS: Final[tuple[str, ...]] = ("Fire", "Earth", "Air", "Water")
QUALITIES: Final[tuple[str, ...]] = ("Cardinal", "Fixed", "Mutable")

_ASPECT_ANGLES: Final[dict[str, float]] = {entry["name"]: float(entry["angle"]) for entry in ASPECT_DEFINITIONS}

_SECONDS_PER_HOUR: Final[int] = 3600

# Speeds measured 1899-2101 like those of `hd_sky`. Lilith never turns; Chiron
# turns twice a year, at least 128 days apart.
_SIGN_MOTION: Final[dict[int, _Motion]] = {
    **_MOTION,
    swe.MEAN_APOG: _Motion(0.115, 2 * 1440),
    swe.CHIRON: _Motion(0.15, 4 * 1440),
}


def bodies_now() -> dict[str, int]:
    """The bodies that can be computed here: all of them, or all but Chiron."""
    if chiron_available():
        return dict(BODY_IDS)
    return {name: pid for name, pid in BODY_IDS.items() if name != "Chiron"}


def _longitude(jd_ut: float, planet_id: int) -> float:
    result, _ = swe.calc_ut(jd_ut, planet_id, 0)
    return float(result[0]) % 360.0


def _speed(jd_ut: float, planet_id: int) -> float:
    """Degrees a day from the ephemeris itself.

    `compute_planet_position` takes the difference of two places two seconds
    apart, and the true node trembles by more than it travels in that time.
    """
    return float(swe.calc_ut(jd_ut, planet_id, swe.FLG_SPEED)[0][3])


def _body_longitude(name: str, longitude: float) -> float:
    longitude = round(longitude, 6)
    return round((longitude + 180.0) % 360.0, 6) if name == "SouthNode" else longitude % 360.0


def _place(longitude: float) -> dict:
    longitude = round(longitude % 360.0, 6) % 360.0
    index = int(longitude // 30.0)
    return {
        "longitude": longitude,
        "sign": ZODIAC_SIGNS[index],
        "degree_in_sign": round(longitude - index * 30.0, 6),
    }


_NO_PLACE: Final[dict] = {"longitude": None, "sign": None, "degree_in_sign": None}


def _aspect_pairs(names: Iterable[str], axes: Iterable[str] = ()) -> list[tuple[str, str]]:
    aspected = [name for name in names if name != "SouthNode"]
    return [*combinations(aspected, 2), *((name, axis) for name in aspected for axis in axes)]


def _aspects(longitudes: dict[str, float], axes: dict[str, float] | None = None) -> list[dict]:
    """Aspects of the bodies to each other and to the axes, the closest first."""
    axes = axes or {}
    points = {**longitudes, **axes}
    found = []
    for first, second in _aspect_pairs(longitudes, axes):
        aspect = _aspect_between(points[first], points[second], DEFAULT_ORB_DEGREES)
        if aspect is not None:
            found.append({"body_1": first, "body_2": second, "aspect": aspect[0], "orb": round(aspect[1], 3)})
    return sorted(found, key=lambda entry: entry["orb"])


def _element_quality(sign: str) -> dict:
    index = ZODIAC_SIGNS.index(sign)
    return {"element": ELEMENTS[index % 4], "quality": QUALITIES[index % 3]}


def _balance(signs: dict[str, str | None], ascendant: str | None = None) -> dict:
    """The ten planets by element and quality; the Ascendant beside them, not counted.

    ``unknown`` lists the planets whose sign is None: they change it on that day.
    """
    elements: dict[str, list[str]] = {name: [] for name in ELEMENTS}
    qualities: dict[str, list[str]] = {name: [] for name in QUALITIES}
    unknown = []
    for planet in PLANETS:
        sign = signs[planet]
        if sign is None:
            unknown.append(planet)
            continue
        found = _element_quality(sign)
        elements[found["element"]].append(planet)
        qualities[found["quality"]].append(planet)
    return {
        "elements": elements,
        "qualities": qualities,
        "ascendant": _element_quality(ascendant) if ascendant else None,
        "unknown": unknown,
    }


# --- a birth with a known hour -------------------------------------------------


def _polar_warning(latitude: float) -> dict:
    return {
        "code": "POLAR_LATITUDE",
        "message": (
            f"Latitude {latitude:.2f} is beyond the polar circle: Placidus houses are undefined there, "
            "so whole-sign houses are used. The Ascendant can move backwards and jump by half the zodiac."
        ),
    }


def _houses(jd_ut: float, latitude: float, longitude: float, house_system: str) -> tuple[str, dict, list[dict], bool]:
    """(system used, axis longitudes, cusps, beyond the polar circle)."""
    if house_system not in HOUSE_SYSTEM_CODES:
        raise HouseSystemUnavailableError(f"Unknown house system {house_system!r}.")
    # Placidus is always asked for: refusing is how the ephemeris says that this
    # place is beyond the polar circle.
    polar = False
    try:
        ascendant, midheaven, cusps = compute_houses(jd_ut, latitude, longitude)
    except HouseSystemUnavailableError:
        polar, house_system = True, "whole_sign"
    if house_system != "placidus":
        ascendant, midheaven, _ = compute_houses(jd_ut, latitude, longitude, house_system=house_system)
        # From the sign shown for the Ascendant, so the first house cannot be
        # another one when the Ascendant stands on the very edge (at a pole).
        cusps = compute_vedic_whole_sign_houses(_place(ascendant["longitude"])["sign"])
    axes = {ANGLE_NAMES[0]: ascendant["longitude"] % 360.0, ANGLE_NAMES[1]: midheaven["longitude"] % 360.0}
    cusps = [{"house_number": c["house_number"], "longitude": c["longitude"] % 360.0} for c in cusps]
    return house_system, axes, cusps, polar


def _axes(axes: dict[str, float], shift: float = 0.0) -> dict:
    ascendant, midheaven = (axes[name] - shift for name in ANGLE_NAMES)
    return {
        "ascendant": _place(ascendant),
        "midheaven": _place(midheaven),
        "descendant": _place(ascendant + 180.0),
        "imum_coeli": _place(midheaven + 180.0),
    }


def western_chart(jd_ut: float, latitude: float, longitude: float, house_system: str = "placidus") -> dict:
    """The chart of one moment and place.

    Args:
        jd_ut: Julian Day in Universal Time.
        latitude, longitude: decimal degrees, north and east positive.
        house_system: ``placidus`` or ``whole_sign``. Beyond the polar circles
            the houses are always whole-sign, with a ``POLAR_LATITUDE`` warning.

    Returns:
        A JSON-ready dict:

        * ``house_system``: the one actually used.
        * ``axes``: ``ascendant``, ``midheaven``, ``descendant``, ``imum_coeli``,
          each with ``longitude``, ``sign`` and ``degree_in_sign``.
        * ``houses``: twelve cusps.
        * ``bodies``: the same three fields, ``speed`` (degrees a day),
          ``retrograde`` and ``house``.
        * ``aspects``: ``body_1``, ``body_2`` (also ``Ascendant`` and
          ``Midheaven``), ``aspect``, ``orb``; the closest first.
        * ``balance``: the ten planets by element and by quality.
        * ``draconic``: ``node_longitude`` (how far the zodiac is turned), the
          axes and the bodies in the draconic zodiac.
        * ``warnings``.
    """
    used, axes, cusps, polar = _houses(jd_ut, latitude, longitude, house_system)
    ids = bodies_now()
    places = {name: _body_longitude(name, _longitude(jd_ut, pid)) for name, pid in ids.items()}
    speeds = {pid: _speed(jd_ut, pid) for pid in dict.fromkeys(ids.values())}
    bodies = [
        {
            "name": name,
            **_place(places[name]),
            "speed": round(speeds[pid], 6),
            "retrograde": speeds[pid] < 0.0,
            "house": _which_house(places[name], cusps),
        }
        for name, pid in ids.items()
    ]
    node = places["NorthNode"]
    signs = {body["name"]: body["sign"] for body in bodies}
    return {
        "house_system": used,
        "axes": _axes(axes),
        "houses": [{"house": c["house_number"], **_place(c["longitude"])} for c in cusps],
        "bodies": bodies,
        "aspects": _aspects(places, axes),
        "balance": _balance(signs, _place(axes[ANGLE_NAMES[0]])["sign"]),
        "draconic": {
            "node_longitude": node,
            "axes": _axes(axes, node),
            "bodies": [{"name": name, **_place(places[name] - node)} for name in ids],
        },
        "warnings": [_polar_warning(latitude)] if polar else [],
    }


# --- a birth without the hour --------------------------------------------------


class _DaySky:
    """Longitudes at a second of one local day, computed once each."""

    def __init__(self, ctx: _Day, ids: dict[str, int]) -> None:
        self.ctx = ctx
        self.ids = ids
        self._jd: dict[int, float] = {}
        self._longitudes: dict[tuple[int, int], float] = {}

    def jd(self, second: int) -> float:
        found = self._jd.get(second)
        if found is None:
            found = self._jd[second] = _utc_to_julian_day_ut(self.ctx.utc(second))
        return found

    def tropical(self, second: int, name: str) -> float:
        key = (second, self.ids[name])
        found = self._longitudes.get(key)
        if found is None:
            found = self._longitudes[key] = _longitude(self.jd(second), self.ids[name])
        return _body_longitude(name, found)

    def draconic(self, second: int, name: str) -> float:
        return self.tropical(second, name) - self.tropical(second, "NorthNode")


def _cut(ctx: _Day, value: Callable[[int], object], grid: list[int]) -> list[dict]:
    """The day cut where `value` changes: ``value``, ``start``, ``end``, ``seconds``."""
    cuts = [(0, value(0))]
    for low, high in zip(grid, grid[1:]):
        target = value(high)
        while cuts[-1][1] != target:
            moment = _bisect(value, max(low, cuts[-1][0]), high)
            cuts.append((moment, value(moment)))
    ends = [second for second, _ in cuts[1:]] + [ctx.seconds]
    return [
        {"value": found, "start": _day_stamp(ctx, begin), "end": _day_stamp(ctx, end), "seconds": end - begin}
        for (begin, found), end in zip(cuts, ends)
    ]


def _named(segments: list[dict], name: str) -> list[dict]:
    return [{name: s["value"], "start": s["start"], "end": s["end"], "seconds": s["seconds"]} for s in segments]


def _ascendant_signs(ctx: _Day, latitude: float, longitude: float) -> list[dict]:
    """The rising sign through the day, looked at every minute.

    Read from the whole-sign call, the only one that answers at every latitude;
    the Ascendant itself does not depend on the house system.
    """

    def sign(second: int) -> str:
        jd = _utc_to_julian_day_ut(ctx.utc(second))
        _, axes = swe.houses_ex(jd, latitude, longitude, HOUSE_SYSTEM_CODES["whole_sign"], 0)
        return _place(float(axes[0]))["sign"]

    last = ctx.seconds - 1
    return _named(_cut(ctx, sign, [*range(0, last, 60), last]), "sign")


def western_day(day: date, timezone_name: str, latitude: float, longitude: float) -> dict:
    """What is certain about a birth on `day` when the hour is not known.

    No hour is assumed. There is no Ascendant, no house and no axis. Every body
    has a ``day``: where it stands when the local day begins (``from``) and ends
    (``to``) and the ``signs`` it passes, with the time of each change. The
    Moon has nothing else, because half a sign lies between its two ends. The
    others also have the place of the middle of the day, which is at most half
    a day of their motion away (the Sun half a degree, Mercury a little over
    one).

    Returns:
        A JSON-ready dict with the keys of `western_chart`, and:

        * ``house_system``, ``axes``, ``houses``: None.
        * ``bodies`` and ``draconic.bodies``: with ``day`` as above.
        * ``aspects``: every aspect in force at any time of the day. ``hours`` is
          None when it lasts all day, else the times it is in force. ``orb`` is
          the one of the middle of the day and None for the Moon.
        * ``balance.unknown``: the planets that change sign on this day.
        * ``day``: its ``start``, ``end``, ``seconds`` and ``ascendant``, the
          rising sign with the time of every change.
    """
    _assert_valid_timezone(timezone_name)
    ctx = _Day(day, timezone_name, "human")
    ids = bodies_now()
    sky = _DaySky(ctx, ids)
    middle, last = ctx.seconds // 2, ctx.seconds - 1
    # One hour is far less than any body stays in a sign or an aspect; only the
    # trembling node can turn back within it, by a few seconds of arc.
    grid = [*range(0, last, _SECONDS_PER_HOUR), last]

    def in_zodiac(name: str, longitude_at: Callable[[int, str], float]) -> dict:
        signs = _cut(ctx, lambda second: _place(longitude_at(second, name))["sign"], grid)
        return {
            "name": name,
            **(_NO_PLACE if name == "Moon" else _place(longitude_at(middle, name))),
            "day": {
                "from": _place(longitude_at(0, name)),
                "to": _place(longitude_at(ctx.seconds, name)),
                "signs": _named(signs, "sign"),
            },
        }

    bodies = []
    for name, pid in ids.items():
        body = in_zodiac(name, sky.tropical)
        speed = _speed(sky.jd(middle), pid)
        around = body.pop("day")
        bodies.append(
            {
                **body,
                "speed": None if name == "Moon" else round(speed, 6),
                "retrograde": speed < 0.0,
                "house": None,
                "day": around,
            }
        )

    aspects = []
    for first, second in _aspect_pairs(ids):

        def aspect_at(moment: int, first: str = first, second: str = second) -> str | None:
            found = _aspect_between(sky.tropical(moment, first), sky.tropical(moment, second), DEFAULT_ORB_DEGREES)
            return found[0] if found else None

        segments = _cut(ctx, aspect_at, grid)
        for aspect in dict.fromkeys(s["value"] for s in segments if s["value"]):
            hours = [s for s in segments if s["value"] == aspect]
            orb = None
            if "Moon" not in (first, second):
                apart = separation(sky.tropical(middle, first), sky.tropical(middle, second))
                orb = round(abs(apart - _ASPECT_ANGLES[aspect]), 3)
            aspects.append(
                {
                    "body_1": first,
                    "body_2": second,
                    "aspect": aspect,
                    "orb": orb,
                    "hours": None
                    if len(segments) == 1
                    else [{k: s[k] for k in ("start", "end", "seconds")} for s in hours],
                }
            )
    aspects.sort(key=lambda entry: (entry["orb"] is None, entry["orb"] or 0.0))

    signs = {b["name"]: b["day"]["signs"][0]["sign"] if len(b["day"]["signs"]) == 1 else None for b in bodies}
    polar = False
    try:
        compute_houses(sky.jd(middle), latitude, longitude)
    except HouseSystemUnavailableError:
        polar = True
    return {
        "house_system": None,
        "axes": None,
        "houses": None,
        "bodies": bodies,
        "aspects": aspects,
        "balance": _balance(signs),
        "draconic": {
            "node_longitude": sky.tropical(middle, "NorthNode"),
            "axes": None,
            "bodies": [in_zodiac(name, sky.draconic) for name in ids],
        },
        "day": {
            "start": ctx.local(0).isoformat(),
            "end": ctx.local(ctx.seconds).isoformat(),
            "seconds": ctx.seconds,
            "ascendant": _ascendant_signs(ctx, latitude, longitude),
        },
        "warnings": [*_day_warnings(ctx, timezone_name), *([_polar_warning(latitude)] if polar else [])],
    }


# --- the sky at a moment --------------------------------------------------------


class _SignTrack(_Track):
    """One body on the grid of whole UTC minutes, watched for changes of sign."""

    def __init__(self, planet_id: int) -> None:
        self.planet_id = planet_id
        self.motion = _SIGN_MOTION[planet_id]
        self._longitudes: dict[int, float] = {}
        self._speeds: dict[int, float] = {}

    def sign(self, minute: int) -> int:
        return int(round(self.longitude(minute), 6) % 360.0 // 30.0)

    def sign_edge(self, minute: int, direction: int) -> tuple[int, int]:
        """The last minute of the present stay in the sign and the one outside it.

        `edge` of the gates, for signs: far from the edge it jumps by the time
        the body needs at top speed, near it it walks in short steps and looks
        at the turning point between them. Without a limit, because Pluto stays
        in one sign for up to thirty years.
        """
        sign, step = self.sign(minute), self.motion.step_minutes
        inside, outside = minute, None
        while outside is None:
            into = self.longitude(inside) % 30.0
            jump = max(step, int(min(into, 30.0 - into) / self.motion.top_speed * 1440))
            probe = inside + direction * jump
            if self.sign(probe) != sign:
                outside = probe
            elif jump == step and self._advances(inside) != self._advances(probe):
                turn = self._turning_minute(min(inside, probe), max(inside, probe))
                if self.sign(turn) != sign:
                    outside = turn
            if outside is None:
                inside = probe
        while abs(outside - inside) > 1:
            middle = (inside + outside) // 2
            if self.sign(middle) == sign:
                inside = middle
            else:
                outside = middle
        return inside, outside


def western_sky(moment: datetime) -> dict:
    """The Western sky at `moment` (timezone-aware, cut to the minute), without a place.

    Returns:
        A JSON-ready dict; every time is UTC, to the minute, ``...:00Z``:

        * ``at``: the minute the sky is computed for.
        * ``bodies``: as in `western_chart` without ``house``, and with
          ``sign_from``, ``sign_until`` and ``next_sign``. The body is in its
          sign exactly when ``sign_from <= m < sign_until``. The next sign is
          read from the sky: in retrograde motion it is the previous one.
        * ``aspects`` and ``balance``: as in `western_chart`, without the axes.
        * ``next_change_at``: the first minute any body is in another sign.
        * ``engine_version``.

    Raises:
        ValueError: `moment` is naive.
        DateOutOfRangeError: outside the window the ephemeris is trusted for.
    """
    minute = _to_minute(moment)
    ids = bodies_now()
    tracks = {pid: _SignTrack(pid) for pid in dict.fromkeys(ids.values())}
    stays = {pid: (track.sign_edge(minute, -1)[0], track.sign_edge(minute, 1)[1]) for pid, track in tracks.items()}
    places = {name: _body_longitude(name, tracks[pid].longitude(minute)) for name, pid in ids.items()}
    bodies = []
    for name, pid in ids.items():
        track, (since, until) = tracks[pid], stays[pid]
        bodies.append(
            {
                "name": name,
                **_place(places[name]),
                "speed": round(track.speed(minute), 6),
                "retrograde": track.retrograde(minute),
                "sign_from": _stamp(since),
                "sign_until": _stamp(until),
                "next_sign": _place(_body_longitude(name, track.longitude(until)))["sign"],
            }
        )
    return {
        "at": _stamp(minute),
        "bodies": bodies,
        "aspects": _aspects(places),
        "balance": _balance({body["name"]: body["sign"] for body in bodies}),
        "next_change_at": _stamp(min(until for _, until in stays.values())),
        "engine_version": ENGINE_VERSION,
    }


__all__ = ["BODY_IDS", "ELEMENTS", "PLANETS", "QUALITIES", "bodies_now", "western_chart", "western_day", "western_sky"]
