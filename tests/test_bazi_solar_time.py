"""BaZi day and hour pillars from true solar time (ENGINE_VERSION 1.4.0).

Invented births only; eldermind-core is public. The four dates of
`test_the_same_pillars_as_other_calculators` were read on 2026-12-28 from
masterseanchan.com, bazicalc.app, pcbz.iwzwh.com, miniwebtool.com and
openfate.ai with solar time on (the BZ-0 note in the calculators' plan).
"""

from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import cnlunar
import pytest
import swisseph as swe

from eldermind_core.detail import apply_detail
from eldermind_core.profile import Subject, compute_profile
from eldermind_core.services.bazi import (
    compute_bazi,
    day_hour_pillars,
    four_pillars,
    pillar_time,
    true_solar_time,
)
from eldermind_core.services.ephemeris import _utc_to_julian_day_ut, compute_julian_day_ut

WARSAW = 21.01


def _bazi(day: date, clock: time, zone: str = "Europe/Warsaw", longitude: float | None = WARSAW, **more) -> dict:
    jd = compute_julian_day_ut(day, clock, zone)[0]
    return compute_bazi(day, clock, julian_day_ut=jd, longitude=longitude, **more)


def _day_hour(result: dict) -> tuple[str, str]:
    return result["day_pillar"]["hanzi"], result["hour_pillar"]["hanzi"]


# --- the solar time itself ---------------------------------------------------


def test_solar_time_is_the_hour_angle_of_the_sun() -> None:
    """Twelve hours plus the Sun's distance from the meridian, by another route.

    The right side never uses the equation of time: the sidereal time of the
    meridian and the right ascension of the Sun, both from Swiss Ephemeris.
    """
    rnd = random.Random(20261228)
    for _ in range(400):
        moment = datetime(1900, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=rnd.randrange(200 * 365 * 1440))
        longitude = rnd.uniform(-180.0, 180.0)
        jd = _utc_to_julian_day_ut(moment)
        armc = swe.houses_ex(jd, 0.0, longitude, b"P", 0)[1][2]
        right_ascension = swe.calc_ut(jd, swe.SUN, swe.FLG_EQUATORIAL)[0][0]
        expected = ((armc - right_ascension) / 15.0 + 12.0) % 24.0
        solar = true_solar_time(jd, longitude)
        got = solar.hour + solar.minute / 60 + (solar.second + solar.microsecond / 1e6) / 3600
        difference = (got - expected + 12.0) % 24.0 - 12.0
        assert abs(difference) * 3600 < 2, (moment, longitude, got, expected)


@pytest.mark.parametrize(
    ("day", "clock", "solar", "day_pillar", "hour_pillar"),
    [
        (date(1988, 6, 21), time(9, 20), "1988-06-21T08:42", "丁未", "甲辰"),
        (date(1999, 6, 9), time(9, 45), "1999-06-09T09:09", "壬辰", "乙巳"),
        (date(2001, 7, 27), time(23, 39), "2001-07-27T22:56", "辛卯", "己亥"),
        (date(1990, 1, 15), time(12, 0), "1990-01-15T12:14", "庚辰", "壬午"),  # winter, all agree
    ],
)
def test_the_same_pillars_as_other_calculators(
    day: date, clock: time, solar: str, day_pillar: str, hour_pillar: str
) -> None:
    result = _bazi(day, clock)
    assert result["pillar_time"] == {"kind": "true_solar", "datetime": solar}
    assert _day_hour(result) == (day_pillar, hour_pillar)


def test_one_clock_two_towns() -> None:
    """9:20 on the clock is another hour of the Sun at each end of Poland."""
    west = _bazi(date(1988, 6, 21), time(9, 20), longitude=14.55)  # Szczecin
    east = _bazi(date(1988, 6, 21), time(9, 20), longitude=22.77)  # Przemysl
    assert [r["pillar_time"]["datetime"][-5:] for r in (west, east)] == ["08:16", "08:49"]
    # Half past eleven: still the 巳 hour in the west, already 午 in the east.
    west, east = (_bazi(date(1988, 6, 21), time(11, 50), longitude=x) for x in (14.55, 22.77))
    assert [r["hour_pillar"]["branch"]["hanzi"] for r in (west, east)] == ["巳", "午"]


# --- the pillars of a given time ----------------------------------------------


def test_direct_count_equals_cnlunar() -> None:
    """The cycle counted here and cnlunar's, over three centuries and both sides of 23:00."""
    rnd = random.Random(7)
    moments = [datetime(1800, 1, 1) + timedelta(minutes=rnd.randrange(299 * 365 * 1440)) for _ in range(3000)]
    moments += [datetime(2020, 2, 28, hour, minute) for hour in range(24) for minute in (0, 59)]
    for moment in moments:
        lunar = cnlunar.Lunar(moment, godType="8char")
        assert day_hour_pillars(moment) == (lunar.day8Char, lunar.twohour8Char), moment


def test_the_day_changes_at_23_with_the_rat_hour() -> None:
    before, after = day_hour_pillars(datetime(2020, 5, 5, 22, 59, 59)), day_hour_pillars(datetime(2020, 5, 5, 23, 0))
    assert (before[1][1], after[1][1]) == ("亥", "子")
    assert before[0] != after[0]
    # Midnight changes nothing.
    assert after == day_hour_pillars(datetime(2020, 5, 6, 0, 59))


def test_dates_after_2100_have_pillars() -> None:
    """cnlunar's tables end in 2100 and it raised an error; the engine accepts dates to 2200."""
    result = _bazi(date(2150, 6, 1), time(12, 0))
    assert len(result["day_pillar"]["hanzi"]) == len(result["hour_pillar"]["hanzi"]) == 2


# --- the calendar date -----------------------------------------------------------


@pytest.mark.parametrize(
    ("zone", "longitude", "day"),
    [
        ("Pacific/Kiritimati", -157.4, date(2005, 3, 10)),  # UTC+14 at a western longitude
        ("Pacific/Apia", -171.77, date(2011, 6, 10)),  # Samoa while it lived east of the date line
        ("Pacific/Apia", -171.77, date(2012, 6, 10)),  # and after it crossed it
        ("Pacific/Fiji", 178.44, date(2005, 3, 10)),
        ("Asia/Kashgar", 75.99, date(1990, 3, 10)),
        ("Europe/Madrid", -8.41, date(1990, 7, 10)),
    ],
)
def test_the_date_is_the_one_people_lived_by(zone: str, longitude: float, day: date) -> None:
    result = _bazi(day, time(12, 0), zone, longitude)
    assert result["pillar_time"]["datetime"][:10] == day.isoformat()
    expected = cnlunar.Lunar(datetime.combine(day, time(12, 0)), godType="8char").day8Char
    assert result["day_pillar"]["hanzi"] == expected


# --- births without a place --------------------------------------------------------


def test_without_a_place_the_summer_hour_is_taken_off() -> None:
    summer = _bazi(date(1988, 6, 21), time(9, 20), longitude=None, timezone_name="Europe/Warsaw")
    assert summer["pillar_time"] == {"kind": "standard", "datetime": "1988-06-21T08:20"}
    assert _day_hour(summer) == ("丁未", "甲辰")
    winter = _bazi(date(1990, 1, 15), time(12, 0), longitude=None, timezone_name="Europe/Warsaw")
    assert winter["pillar_time"] == {"kind": "standard", "datetime": "1990-01-15T12:00"}


def test_the_summer_hour_can_take_the_birth_to_the_day_before() -> None:
    result = _bazi(date(1988, 6, 21), time(0, 30), longitude=None, timezone_name="Europe/Warsaw")
    assert result["pillar_time"]["datetime"] == "1988-06-20T23:30"
    assert _day_hour(result)[0] == "丁未"  # 23:30 already belongs to the 21st


def test_standard_time_of_an_hour_the_clocks_repeated() -> None:
    """27 October 2019, 02:30 in Warsaw, first and second time: 01:30 and 02:30 of standard time."""
    zone = ZoneInfo("Europe/Warsaw")
    found = []
    for fold in (0, 1):
        local = datetime(2019, 10, 27, 2, 30, tzinfo=zone, fold=fold)
        jd = _utc_to_julian_day_ut(local.astimezone(timezone.utc))
        result = compute_bazi(local.date(), local.time(), julian_day_ut=jd, timezone_name="Europe/Warsaw")
        found.append(result["pillar_time"]["datetime"][-5:])
    assert found == ["01:30", "02:30"]


def test_standard_time_in_warsaw_through_its_history() -> None:
    """The zone's flag is right for Warsaw, also under occupation (summer time all year round)."""
    zone = ZoneInfo("Europe/Warsaw")
    for local, standard in [
        (datetime(1912, 7, 1, 12, 0), "12:00"),  # Warsaw mean time
        (datetime(1919, 6, 1, 12, 0), "11:00"),  # Eastern European Summer Time
        (datetime(1921, 6, 1, 12, 0), "12:00"),
        (datetime(1941, 1, 15, 12, 0), "11:00"),
        (datetime(1957, 7, 1, 12, 0), "11:00"),
        (datetime(1970, 7, 1, 12, 0), "12:00"),  # Poland without summer time
    ]:
        aware = local.replace(tzinfo=zone)
        used, kind = pillar_time(aware, _utc_to_julian_day_ut(aware.astimezone(timezone.utc)))
        assert (used.strftime("%H:%M"), kind) == (standard, "standard"), local


def test_with_neither_place_nor_zone_the_clock_is_used_and_named() -> None:
    result = compute_bazi(date(1988, 6, 21), time(9, 20))
    assert result["pillar_time"] == {"kind": "clock", "datetime": "1988-06-21T09:20"}
    assert _day_hour(result) == ("丁未", "乙巳")


def test_a_longitude_without_the_moment_is_refused() -> None:
    with pytest.raises(ValueError, match="julian_day_ut"):
        compute_bazi(date(1988, 6, 21), time(9, 20), longitude=WARSAW)


# --- what does not move --------------------------------------------------------------


def test_year_month_and_the_course_of_da_yun_do_not_depend_on_the_clock_used() -> None:
    rnd = random.Random(3)
    moved = 0
    for _ in range(300):
        day = date(1950, 1, 1) + timedelta(days=rnd.randrange(75 * 365))
        clock = time(rnd.randrange(24), rnd.randrange(60))
        jd = compute_julian_day_ut(day, clock, "Europe/Warsaw")[0]
        old = compute_bazi(day, clock, gender="female", julian_day_ut=jd, reference_date=date(2026, 12, 28))
        new = compute_bazi(
            day, clock, gender="female", julian_day_ut=jd, reference_date=date(2026, 12, 28), longitude=WARSAW
        )
        for key in ("year_pillar", "month_pillar"):
            assert old[key]["hanzi"] == new[key]["hanzi"]
        for key in ("da_yun_direction", "da_yun_start_age", "da_yun_start_age_precise"):
            assert old[key] == new[key]
        course = ("hanzi", "start_age", "end_age", "start_year", "end_year", "is_current")
        assert [[p[k] for k in course] for p in old["da_yun"]] == [[p[k] for k in course] for p in new["da_yun"]]
        moved += _day_hour(old) != _day_hour(new)
    assert 40 < moved < 110  # BZ-0: 23% of moments


# --- the callers -----------------------------------------------------------------------


def test_the_profile_uses_the_place_and_says_so() -> None:
    subject = Subject(
        birth_date=date(1988, 6, 21), birth_time=time(9, 20), latitude=52.23, longitude=WARSAW, timezone="Europe/Warsaw"
    )
    bazi = compute_profile(subject, ["bazi"]).systems["bazi"]
    assert bazi["pillar_time"] == {"kind": "true_solar", "datetime": "1988-06-21T08:42"}
    assert _day_hour(bazi) == ("丁未", "甲辰")
    assert apply_detail({"bazi": bazi}, "summary")["bazi"]["pillar_time"] == bazi["pillar_time"]


def test_four_pillars_and_compute_bazi_are_one() -> None:
    day, clock = date(2001, 7, 27), time(23, 39)
    jd = compute_julian_day_ut(day, clock, "Europe/Warsaw")[0]
    result = compute_bazi(day, clock, julian_day_ut=jd, longitude=WARSAW)
    names = ("year", "month", "day", "hour")
    assert four_pillars(datetime.combine(day, clock), jd, WARSAW) == tuple(result[f"{n}_pillar"]["hanzi"] for n in names)
