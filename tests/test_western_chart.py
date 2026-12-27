"""The calculator's Western chart, checked against the report engine and itself.

Known hour: every number the report also has must be equal. Unknown hour: the
day is walked in ten-minute steps and compared with the chart of each moment.
Sky: every stay in a sign is checked at both ends to the minute. Invented dates.
"""

from __future__ import annotations

import json
import random
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pytest
import swisseph as swe

from eldermind_core import ENGINE_VERSION
from eldermind_core.core.config import PLANET_IDS, ZODIAC_SIGNS
from eldermind_core.core.errors import DateOutOfRangeError, HouseSystemUnavailableError
from eldermind_core.ephe import chiron_available
from eldermind_core.services import western_chart as module
from eldermind_core.services.ephemeris import (
    attach_houses_to_planets,
    compute_all_planets,
    compute_angle_aspects,
    compute_draconic_chart,
    compute_houses,
    compute_julian_day_ut,
    compute_planet_position,
    compute_western_aspects,
)
from eldermind_core.services.hd_sky import hd_sky
from eldermind_core.services.western_chart import BODY_IDS, PLANETS, western_chart, western_day, western_sky

UTC = timezone.utc
MINUTE = timedelta(minutes=1)
KRAKOW = (50.0619, 19.9369)
TROMSO = (69.6496, 18.9560)

BIRTHS = [
    (date(1912, 2, 29), time(4, 10), "Europe/Berlin", 52.52, 13.405),
    (date(1948, 7, 19), time(23, 55), "Europe/Warsaw", *KRAKOW),
    (date(1967, 11, 5), time(6, 0), "Australia/Sydney", -33.8688, 151.2093),
    (date(1979, 5, 21), time(12, 34), "America/New_York", 40.7128, -74.006),
    (date(2001, 2, 3), time(14, 30), "Europe/Warsaw", *KRAKOW),
    (date(2020, 12, 21), time(18, 20), "Asia/Kolkata", 28.6139, 77.209),
]

#: The names of the report engine for the two nodes and the calculator's one.
_NAMES = {"TrueNode": "NorthNode"}


def named(body: str) -> str:
    return _NAMES.get(body, body)


def by_name(entries: list[dict]) -> dict[str, dict]:
    return {entry["name"]: entry for entry in entries}


def jd_of(moment: datetime) -> float:
    return swe.julday(moment.year, moment.month, moment.day, moment.hour + moment.minute / 60 + moment.second / 3600)


def parse(stamp: str) -> datetime:
    assert stamp.endswith(":00Z")
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


# --- a known hour: the same numbers as the report --------------------------------


@pytest.mark.parametrize("birth", BIRTHS, ids=lambda b: b[0].isoformat())
@pytest.mark.parametrize("system", ["placidus", "whole_sign"])
def test_every_number_of_the_report_is_the_same(birth: tuple, system: str) -> None:
    day, hour, zone, latitude, longitude = birth
    jd, _ = compute_julian_day_ut(day, hour, zone)
    chart = western_chart(jd, latitude, longitude, system)
    ascendant, midheaven, houses = compute_houses(jd, latitude, longitude, house_system=system)
    planets = attach_houses_to_planets(compute_all_planets(jd), houses)

    assert (chart["house_system"], chart["warnings"]) == (system, [])
    for key, expected in (("ascendant", ascendant), ("midheaven", midheaven)):
        assert chart["axes"][key] == {k: expected[k] for k in ("longitude", "sign", "degree_in_sign")}
    for key, opposite in (("descendant", "ascendant"), ("imum_coeli", "midheaven")):
        apart = (chart["axes"][key]["longitude"] - chart["axes"][opposite]["longitude"]) % 360.0
        assert apart == pytest.approx(180.0, abs=1e-6)
    assert [(h["house"], h["longitude"], h["sign"]) for h in chart["houses"]] == [
        (h["house_number"], h["longitude"], h["sign"]) for h in houses
    ]

    bodies = by_name(chart["bodies"])
    for planet in planets:
        ours = bodies[named(planet["name"])]
        assert (ours["longitude"], ours["sign"], ours["house"]) == (
            planet["longitude"], planet["sign"], planet["house_number"],
        )  # fmt: skip
        assert ours["degree_in_sign"] == pytest.approx(planet["degree_in_sign"], abs=2e-6)
        if planet["name"] != "TrueNode":  # the report's direction of the node is a known mistake
            assert ours["retrograde"] == planet["is_retrograde"]

    report = compute_western_aspects(planets) + compute_angle_aspects(planets, ascendant, midheaven)
    expected = {(named(a["planet_1"]), named(a["planet_2"]), a["aspect"], a["orb_variance"]) for a in report}
    ours = {(a["body_1"], a["body_2"], a["aspect"], a["orb"]) for a in chart["aspects"]}
    added = {a for a in ours if {a[0], a[1]} & {"Lilith", "Chiron"}}
    assert ours - added == expected
    assert [a["orb"] for a in chart["aspects"]] == sorted(a["orb"] for a in chart["aspects"])
    assert not {"SouthNode"} & {a[0] for a in ours} | {"SouthNode"} & {a[1] for a in ours}

    draconic = compute_draconic_chart(jd)
    assert chart["draconic"]["node_longitude"] == draconic["north_node_longitude"]
    shifted = by_name(chart["draconic"]["bodies"])
    for point in draconic["planets"]:
        ours = shifted[named(point["name"])]
        assert ours["longitude"] == pytest.approx(point["draconic_longitude"], abs=2e-6)
        assert (ours["sign"], int(ours["degree_in_sign"])) == (point["sign"], point["degree_in_sign"])


def test_shape_of_a_chart() -> None:
    jd, _ = compute_julian_day_ut(*BIRTHS[4][:3])
    chart = western_chart(jd, *KRAKOW)
    json.dumps(chart)
    assert list(chart) == [
        "house_system", "axes", "houses", "bodies", "aspects", "balance", "draconic", "warnings",
    ]  # fmt: skip
    names = [name for name in BODY_IDS if name != "Chiron" or chiron_available()]
    assert [b["name"] for b in chart["bodies"]] == [b["name"] for b in chart["draconic"]["bodies"]] == names
    for body in chart["bodies"]:
        assert list(body) == ["name", "longitude", "sign", "degree_in_sign", "speed", "retrograde", "house"]
    draconic = by_name(chart["draconic"]["bodies"])
    assert (draconic["NorthNode"]["longitude"], draconic["NorthNode"]["sign"]) == (0.0, "Aries")
    assert (draconic["SouthNode"]["longitude"], draconic["SouthNode"]["sign"]) == (180.0, "Libra")


def test_balance_counts_ten_planets_and_shows_the_ascendant_beside() -> None:
    jd, _ = compute_julian_day_ut(*BIRTHS[4][:3])
    chart = western_chart(jd, *KRAKOW)
    signs = {b["name"]: b["sign"] for b in chart["bodies"]}
    elements = {"Fire": "Aries Leo Sagittarius", "Earth": "Taurus Virgo Capricorn", "Air": "Gemini Libra Aquarius",
                "Water": "Cancer Scorpio Pisces"}  # fmt: skip
    qualities = {"Cardinal": "Aries Cancer Libra Capricorn", "Fixed": "Taurus Leo Scorpio Aquarius",
                 "Mutable": "Gemini Virgo Sagittarius Pisces"}  # fmt: skip
    for key, table in (("elements", elements), ("qualities", qualities)):
        assert chart["balance"][key] == {
            name: [planet for planet in PLANETS if signs[planet] in group.split()] for name, group in table.items()
        }
    assert (len(PLANETS), chart["balance"]["unknown"]) == (10, [])
    assert (chart["axes"]["ascendant"]["sign"], chart["balance"]["ascendant"]) == (
        "Cancer", {"element": "Water", "quality": "Cardinal"},
    )  # fmt: skip


def test_direction_of_the_node_is_read_from_the_ephemeris() -> None:
    """Against the way it really goes in the next and previous quarter of an hour."""
    wrong_in_the_report = 0
    generator = random.Random(20261227)
    checked = 0
    for _ in range(300):
        jd = generator.uniform(2415020.5, 2488069.5)
        node = by_name(western_chart(jd, *KRAKOW)["bodies"])["NorthNode"]
        around = [swe.calc_ut(jd + step / 96.0, swe.TRUE_NODE, 0)[0][0] for step in (-1, 1)]
        travelled = (around[1] - around[0] + 180.0) % 360.0 - 180.0
        if abs(travelled) < 2e-5:
            continue  # turning just now
        checked += 1
        assert node["retrograde"] == (travelled < 0.0), jd
        reported = compute_planet_position(jd, "TrueNode", PLANET_IDS["TrueNode"])["is_retrograde"]
        wrong_in_the_report += reported != node["retrograde"]
    assert checked > 280
    assert wrong_in_the_report > 0  # when this fails, the report has been repaired: use one function


def test_lilith_is_the_mean_apogee_of_the_moon() -> None:
    """Mean perigee by Chapront (Meeus, Astronomical Algorithms, 47.7) plus half a circle.

    That one is counted along the orbit; on the ecliptic, tilted by 5.15
    degrees, it differs by up to 0.12 degrees.
    """
    for jd in range(2415021, 2488069, 1999):
        t = (jd - 2451545.0) / 36525.0
        apogee = (83.3532465 + 4069.0137287 * t - 0.0103200 * t * t - t**3 / 80053.0 + 180.0) % 360.0
        lilith = by_name(western_chart(float(jd), *KRAKOW)["bodies"])["Lilith"]
        assert abs((lilith["longitude"] - apogee + 180.0) % 360.0 - 180.0) < 0.125
        assert lilith["speed"] == pytest.approx(0.1114, abs=0.001) and not lilith["retrograde"]


# --- ten charts of astro.com --------------------------------------------------------

#: Invented births, computed on 2026-12-27 by the test page of the Swiss
#: Ephemeris on astro.com (version 3, JPL DE441). Longitudes in degrees.
ASTRO_COM = json.loads((Path(__file__).parent / "reference" / "western_astro_com.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("theirs", ASTRO_COM, ids=lambda c: f"{c['place']}-{c['utc'][:10]}")
def test_ten_charts_agree_with_astro_com(theirs: dict) -> None:
    chart = western_chart(jd_of(parse(theirs["utc"])), theirs["latitude"], theirs["longitude"])
    assert chart["house_system"] == theirs["house_system"]
    bodies = by_name(chart["bodies"])
    wanted = {name: at for name, at in theirs["bodies"].items() if name in bodies}
    assert len(wanted) == (13 if chiron_available() else 12)
    pairs = [(name, bodies[name]["longitude"], at) for name, at in wanted.items()]
    pairs += [(key, chart["axes"][key]["longitude"], theirs[key]) for key in ("ascendant", "midheaven")]
    pairs += [(h["house"], h["longitude"], at) for h, at in zip(chart["houses"], theirs["houses"], strict=True)]
    for name, ours, at in pairs:
        # The true node hangs on the theory of the Moon: ours is Moshier's.
        limit = 30.0 if name == "NorthNode" else 1.0
        assert abs((ours - at + 180.0) % 360.0 - 180.0) * 3600.0 < limit, name
    assert {n for n in wanted if bodies[n]["retrograde"]} == {n for n in theirs["retrograde"] if n in wanted}


# --- beyond the polar circles ------------------------------------------------------


@pytest.mark.parametrize("asked", ["placidus", "whole_sign"])
@pytest.mark.parametrize("place", [TROMSO, (-77.8419, 166.6863), (90.0, 0.0), (-90.0, 0.0)])
def test_polar_births_always_get_whole_signs_and_a_warning(asked: str, place: tuple[float, float]) -> None:
    jd, _ = compute_julian_day_ut(date(1988, 6, 21), time(3, 15), "UTC")
    chart = western_chart(jd, *place, asked)
    assert chart["house_system"] == "whole_sign"
    assert [w["code"] for w in chart["warnings"]] == ["POLAR_LATITUDE"]
    assert [h["longitude"] % 30.0 for h in chart["houses"]] == [0.0] * 12
    assert chart["houses"][0]["sign"] == chart["axes"]["ascendant"]["sign"]


def test_placidus_lasts_up_to_the_polar_circle() -> None:
    jd, _ = compute_julian_day_ut(date(1988, 6, 21), time(3, 15), "UTC")
    circle = 90.0 - swe.calc_ut(jd, swe.ECL_NUT, 0)[0][0]
    for sign in (1, -1):
        assert western_chart(jd, sign * (circle - 0.001), 20.0)["house_system"] == "placidus"
        assert western_chart(jd, sign * (circle + 0.001), 20.0)["house_system"] == "whole_sign"


def test_unknown_house_system_is_refused() -> None:
    with pytest.raises(HouseSystemUnavailableError):
        western_chart(2451943.0625, *KRAKOW, "koch")


# --- an unknown hour ----------------------------------------------------------------


DAYS = [
    (date(2001, 2, 3), "Europe/Warsaw", *KRAKOW, 24),
    (date(1994, 9, 25), "Europe/Warsaw", *KRAKOW, 25),  # clocks went back
    (date(1994, 3, 27), "Europe/Warsaw", *KRAKOW, 23),
    (date(2024, 3, 20), "America/New_York", 40.7128, -74.006, 24),  # the Sun enters Aries on the 19th, 23:06
    (date(2024, 3, 19), "America/New_York", 40.7128, -74.006, 24),
    (date(1971, 6, 30), "Europe/Oslo", *TROMSO, 24),
]


def segment_at(segments: list[dict], second: int) -> dict:
    found = [s for s in segments if s["start"]["second_of_day"] <= second < s["start"]["second_of_day"] + s["seconds"]]
    assert len(found) == 1
    return found[0]


def assert_covers_the_day(segments: list[dict], seconds: int) -> None:
    assert segments[0]["start"]["second_of_day"] == 0
    assert segments[-1]["end"]["second_of_day"] == seconds == sum(s["seconds"] for s in segments)
    for left, right in zip(segments, segments[1:]):
        assert left["end"] == right["start"] and left["sign"] != right["sign"]


@pytest.mark.parametrize("case", DAYS, ids=lambda c: f"{c[0]}-{c[1].split('/')[1]}")
def test_a_day_agrees_with_the_chart_of_every_ten_minutes(case: tuple) -> None:
    day, zone, latitude, longitude, hours = case
    found = western_day(day, zone, latitude, longitude)
    json.dumps(found)
    seconds = found["day"]["seconds"]
    assert seconds == hours * 3600
    start = datetime.fromisoformat(found["day"]["start"]).astimezone(UTC)
    layers = {"tropical": by_name(found["bodies"]), "draconic": by_name(found["draconic"]["bodies"])}
    for layer in layers.values():
        for body in layer.values():
            assert_covers_the_day(body["day"]["signs"], seconds)
    assert_covers_the_day(found["day"]["ascendant"], seconds)

    for second in [*range(0, seconds, 600), seconds - 1]:
        chart = western_chart(jd_of(start + timedelta(seconds=second)), latitude, longitude)
        charts = {"tropical": chart["bodies"], "draconic": chart["draconic"]["bodies"]}
        for key, bodies in charts.items():
            for body in bodies:
                assert segment_at(layers[key][body["name"]]["day"]["signs"], second)["sign"] == body["sign"]
        assert segment_at(found["day"]["ascendant"], second)["sign"] == chart["axes"]["ascendant"]["sign"]
        in_force = {
            (a["body_1"], a["body_2"], a["aspect"])
            for a in found["aspects"]
            if a["hours"] is None
            or any(0 <= second - h["start"]["second_of_day"] < h["seconds"] for h in a["hours"])
        }
        assert in_force == {
            (a["body_1"], a["body_2"], a["aspect"])
            for a in chart["aspects"]
            if a["body_2"] not in ("Ascendant", "Midheaven")
        }


def test_shape_of_a_day_without_an_hour() -> None:
    found = western_day(date(2001, 2, 3), "Europe/Warsaw", *KRAKOW)
    chart = western_chart(2451943.0625, *KRAKOW)
    assert set(chart) < set(found) and set(found) - set(chart) == {"day"}
    assert [found[k] for k in ("house_system", "axes", "houses")] == [None] * 3
    assert found["draconic"]["axes"] is None and found["balance"]["ascendant"] is None
    bodies = by_name(found["bodies"])
    moon = bodies["Moon"]
    assert [moon[k] for k in ("longitude", "sign", "degree_in_sign", "speed", "house")] == [None] * 5
    assert by_name(found["draconic"]["bodies"])["Moon"]["longitude"] is None
    # 11.9 to 15.4 degrees a day, whatever the day.
    assert 11.7 < (moon["day"]["to"]["longitude"] - moon["day"]["from"]["longitude"]) % 360.0 < 15.5
    # Everything else has the place of the middle of the local day.
    middle = by_name(western_chart(jd_of(datetime(2001, 2, 3, 11, tzinfo=UTC)), *KRAKOW)["bodies"])
    for name, body in bodies.items():
        if name != "Moon":
            assert {k: body[k] for k in ("longitude", "sign", "speed", "retrograde")} == {
                k: middle[name][k] for k in ("longitude", "sign", "speed", "retrograde")
            }
    for aspect in found["aspects"]:
        assert (aspect["orb"] is None) == ("Moon" in (aspect["body_1"], aspect["body_2"]))


def test_a_planet_that_changes_sign_that_day_is_left_out_of_the_balance() -> None:
    found = western_day(date(2024, 3, 19), "America/New_York", 40.7128, -74.006)
    sun = by_name(found["bodies"])["Sun"]["day"]["signs"]
    # The equinox of 2024: 20 March, 03:06 UT.
    assert [(s["sign"], s["start"]["time"]) for s in sun] == [("Pisces", "00:00"), ("Aries", "23:07")]
    balance = found["balance"]
    assert "Sun" in balance["unknown"]
    counted = [name for names in balance["elements"].values() for name in names]
    assert sorted(counted + balance["unknown"]) == sorted(PLANETS)


def test_a_day_beyond_the_polar_circle_and_a_day_the_clocks_change() -> None:
    polar = western_day(date(1971, 6, 30), "Europe/Oslo", *TROMSO)
    assert [w["code"] for w in polar["warnings"]] == ["POLAR_LATITUDE"]
    change = western_day(date(1994, 9, 25), "Europe/Warsaw", *KRAKOW)
    assert [w["code"] for w in change["warnings"]] == ["CLOCK_CHANGE"]


# --- the sky --------------------------------------------------------------------------


def sign_seen(body: str, moment: datetime) -> str:
    """The sign from the plain ephemeris, without the search under test."""
    longitude = swe.calc_ut(jd_of(moment), BODY_IDS[body], 0)[0][0]
    longitude = round(longitude + (180.0 if body == "SouthNode" else 0.0), 6) % 360.0
    return ZODIAC_SIGNS[int(longitude // 30.0)]


@pytest.mark.parametrize(
    "at",
    [
        datetime(1900, 1, 1, tzinfo=UTC),
        datetime(1914, 5, 27, 4, 0, tzinfo=UTC),  # Pluto enters Cancer for a quarter of a century
        datetime(1938, 2, 1, tzinfo=UTC),
        datetime(1970, 1, 3, 20, 0, tzinfo=UTC),  # Mercury is about to look into Aquarius
        datetime(1970, 1, 4, 8, 0, tzinfo=UTC),  # for less than eight hours
        datetime(2016, 12, 19, 10, 0, tzinfo=UTC),  # Mercury turns
        datetime(2023, 5, 2, 12, 0, tzinfo=UTC),  # Pluto in Aquarius for eleven weeks
        datetime(2024, 9, 5, 23, 59, tzinfo=UTC),  # and back in Capricorn for eleven more
        datetime(2026, 7, 26, 12, 0, tzinfo=UTC),  # the node leaves Pisces
        datetime(2061, 8, 8, 8, 8, tzinfo=UTC),
        datetime(2100, 12, 31, 23, 59, tzinfo=UTC),
    ],
    ids=lambda m: m.date().isoformat(),
)
def test_every_stay_in_a_sign_is_right_to_the_minute(at: datetime) -> None:
    sky = western_sky(at)
    assert sky["at"] == at.strftime("%Y-%m-%dT%H:%M:00Z")
    generator = random.Random(at.isoformat())
    for body in sky["bodies"]:
        name, sign = body["name"], body["sign"]
        since, until = parse(body["sign_from"]), parse(body["sign_until"])
        assert since <= at < until
        assert sign_seen(name, since) == sign != sign_seen(name, since - MINUTE), name
        assert sign_seen(name, until - MINUTE) == sign != sign_seen(name, until), name
        assert body["next_sign"] == sign_seen(name, until)
        # Unbroken in between: a planet can step out and come back.
        minutes = int((until - since) / MINUTE)
        moments = {since + MINUTE * (minutes * i // 400) for i in range(400)}
        moments |= {since + MINUTE * generator.randrange(minutes) for _ in range(100)}
        assert {sign_seen(name, moment) for moment in moments} == {sign}, name
    assert sky["next_change_at"] == min(body["sign_until"] for body in sky["bodies"])


@pytest.mark.parametrize("step_hours", [6, 24, 48])
def test_a_visit_shorter_than_the_step_is_not_missed(monkeypatch: pytest.MonkeyPatch, step_hours: int) -> None:
    """The shortest visit of a planet to a sign in 1900-2100, looked for in ever longer steps."""
    usual = module._SIGN_MOTION[swe.MERCURY]
    monkeypatch.setitem(module._SIGN_MOTION, swe.MERCURY, replace(usual, step_minutes=step_hours * 60))
    mercury = by_name(western_sky(datetime(1970, 1, 1, tzinfo=UTC))["bodies"])["Mercury"]
    assert (mercury["sign"], mercury["next_sign"]) == ("Capricorn", "Aquarius")
    until = parse(mercury["sign_until"])
    assert until.date() == date(1970, 1, 4)
    assert sign_seen("Mercury", until) == "Aquarius" and sign_seen("Mercury", until + timedelta(hours=8)) == "Capricorn"


def test_pluto_steps_back_into_the_sign_it_left() -> None:
    pluto = by_name(western_sky(datetime(2023, 5, 2, 12, 0, tzinfo=UTC))["bodies"])["Pluto"]
    assert (pluto["sign"], pluto["retrograde"], pluto["next_sign"]) == ("Aquarius", True, "Capricorn")
    assert (pluto["sign_from"][:10], pluto["sign_until"][:10]) == ("2023-03-23", "2023-06-11")


def test_sky_agrees_with_a_chart_and_with_the_human_design_sky() -> None:
    at = datetime(2026, 12, 27, 18, 7, 42, tzinfo=UTC)
    sky = western_sky(at)
    json.dumps(sky)
    assert list(sky) == ["at", "bodies", "aspects", "balance", "next_change_at", "engine_version"]
    assert (sky["at"], sky["engine_version"]) == ("2026-12-27T18:07:00Z", ENGINE_VERSION)
    chart = western_chart(jd_of(at.replace(second=0)), *KRAKOW)
    for body, same in zip(sky["bodies"], chart["bodies"], strict=True):
        assert {k: body[k] for k in ("name", "longitude", "sign", "degree_in_sign", "speed", "retrograde")} == {
            k: same[k] for k in ("name", "longitude", "sign", "degree_in_sign", "speed", "retrograde")
        }
    assert sky["aspects"] == [a for a in chart["aspects"] if a["body_2"] not in ("Ascendant", "Midheaven")]
    design = by_name(hd_sky(at)["bodies"])
    for body in sky["bodies"]:
        if body["name"] in design:
            assert (body["longitude"], body["retrograde"]) == (
                design[body["name"]]["longitude"], design[body["name"]]["retrograde"],
            )  # fmt: skip


def test_the_sky_of_astro_com() -> None:
    """"Current planets" on astro.com for 27 December 2026, 18:07 UT, cut to the minute of arc."""
    seen = {
        b["name"]: (int(b["degree_in_sign"]), int(b["degree_in_sign"] * 60) % 60, b["retrograde"])
        for b in western_sky(datetime(2026, 12, 27, 18, 7, tzinfo=UTC))["bodies"]
    }
    expected = {
        "Sun": (5, 59, False), "Moon": (27, 33, False), "Mercury": (3, 8, False), "Mars": (9, 17, False),
        "Jupiter": (26, 40, True), "Saturn": (8, 11, False), "Uranus": (2, 26, True), "Neptune": (1, 40, False),
        "Pluto": (4, 13, False),
    }  # fmt: skip
    if chiron_available():
        expected["Chiron"] = (26, 18, True)
    assert {name: seen[name] for name in expected} == expected


def test_the_sky_needs_a_zone_and_a_date_in_range() -> None:
    with pytest.raises(ValueError):
        western_sky(datetime(2026, 12, 27))
    with pytest.raises(DateOutOfRangeError):
        western_sky(datetime(2201, 1, 1, tzinfo=UTC))
