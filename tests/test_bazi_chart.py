"""The BaZi calculator's chart and day, checked against the report's `compute_bazi`.

Invented births only; eldermind-core is public. The oracle for a day without
an hour is `compute_bazi` called for every minute of it.
"""

from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

import pytest

from eldermind_core.services.bazi import TEN_GOD_PL, compute_bazi
from eldermind_core.services.bazi_chart import NEAR_MINUTES, PILLARS, bazi_chart, bazi_day
from eldermind_core.services.ephemeris import _utc_to_julian_day_ut

ZONE, LONGITUDE = "Europe/Warsaw", 21.01
WARSAW = ZoneInfo(ZONE)
TODAY = date(2026, 12, 28)


def _report(local: datetime, longitude: float = LONGITUDE, gender: str | None = None) -> dict:
    jd = _utc_to_julian_day_ut(local.astimezone(timezone.utc))
    return compute_bazi(
        local.date(), local.time(), gender=gender, julian_day_ut=jd, reference_date=TODAY, longitude=longitude
    )


def _four(result: dict) -> list[str]:
    """The four hanzi pairs of a report's result, or of a chart here."""
    if "pillars" in result:
        return [result["pillars"][name]["hanzi"] for name in PILLARS]
    return [result[f"{name}_pillar"]["hanzi"] for name in PILLARS]


def _some_births(count: int, seed: int) -> list[datetime]:
    rnd = random.Random(seed)
    first = datetime(1930, 1, 1, tzinfo=timezone.utc)
    return [(first + timedelta(minutes=rnd.randrange(95 * 365 * 1440))).astimezone(WARSAW) for _ in range(count)]


def _same_reading(chart: dict, report: dict) -> None:
    assert _four(chart) == _four(report)
    for name in PILLARS:
        ours, theirs = chart["pillars"][name], report[f"{name}_pillar"]
        assert (ours["stem"], ours["branch"]) == (theirs["stem"]["english"], theirs["branch"]["animal"])
        if name == "day":
            assert ours["god"] is None  # the Day Master itself
        else:
            assert TEN_GOD_PL[ours["god"]] == theirs["ten_gods"]["stem_ten_god"]
        assert [(h["stem"], TEN_GOD_PL[h["god"]]) for h in ours["hidden"]] == [
            (h["stem"]["english"], h["ten_god"]) for h in theirs["ten_gods"]["hidden_stems_ten_gods"]
        ]
    assert chart["day_master"] == report["day_master"]["english"]
    assert chart["na_yin"] == report["na_yin"]
    assert chart["elements"] == {
        "counts": report["element_count"],
        "strength": report["useful_god"]["day_master_strength"],
        "useful": report["useful_god"]["useful_element"],
    }


# --- a known hour ----------------------------------------------------------------------


def test_the_chart_is_the_one_of_the_report() -> None:
    for local in _some_births(150, 1):
        chart = bazi_chart(local, LONGITUDE)
        report = _report(local)
        _same_reading(chart, report)
        assert (chart["time"]["kind"], chart["time"]["used"]) == tuple(report["pillar_time"].values())


@pytest.mark.parametrize("gender", ["female", "male"])
def test_the_luck_pillars_are_the_ones_of_the_report(gender: str) -> None:
    for local in _some_births(60, 2):
        report = _report(local, gender=gender)
        (luck,) = bazi_chart(local, LONGITUDE, gender)["luck"]
        assert (luck["gender"], luck["direction"], luck["born"]) == (gender, report["da_yun_direction"], None)
        assert luck["start_age"] == dict.fromkeys(("first", "last"), report["da_yun_start_age_precise"])
        for ours, theirs in zip(luck["pillars"], report["da_yun"], strict=True):
            assert ours["hanzi"] == theirs["hanzi"]
            assert ours["age"] == {"first": theirs["start_age"], "last": theirs["start_age"]}
            assert TEN_GOD_PL[ours["god"]] == theirs["ten_gods"]["stem_ten_god"]
            for end, year in (("start", "start_year"), ("end", "end_year")):
                assert ours[end]["first"] == ours[end]["last"]
                assert ours[end]["first"][:4] == str(theirs[year])


def test_without_a_gender_both_directions_come() -> None:
    local = datetime(1988, 6, 21, 9, 20, tzinfo=WARSAW)
    both = bazi_chart(local, LONGITUDE)["luck"]
    assert [(e["gender"], e["direction"]) for e in both] == [("female", "backward"), ("male", "forward")]
    assert both == [bazi_chart(local, LONGITUDE, g)["luck"][0] for g in ("female", "male")]


def test_the_time_is_explained() -> None:
    found = bazi_chart(datetime(1988, 6, 21, 9, 20, tzinfo=WARSAW), LONGITUDE)["time"]
    assert (found["clock"], found["used"], found["shift_minutes"]) == ("1988-06-21T09:20", "1988-06-21T08:42", -38)
    parts = found["parts"]
    assert parts == {"clock_offset": 120.0, "longitude": 84.0, "equation_of_time": -1.8}
    assert (found["hour"]["start"]["time"], found["hour"]["end"]["time"]) == ("07:38", "09:38")


def test_the_parts_add_up_to_the_shift() -> None:
    for local in _some_births(200, 3):
        found = bazi_chart(local, LONGITUDE)["time"]
        total = found["parts"]["longitude"] + found["parts"]["equation_of_time"] - found["parts"]["clock_offset"]
        assert found["shift_minutes"] - 0.2 <= total < found["shift_minutes"] + 1.2
        clock, used = (datetime.fromisoformat(found[key]) for key in ("clock", "used"))
        assert used - clock == timedelta(minutes=found["shift_minutes"])


def test_the_hour_pillar_holds_exactly_between_its_stamps() -> None:
    for local in _some_births(60, 4):
        chart = bazi_chart(local, LONGITUDE)
        hour = chart["time"]["hour"]
        start, end = (datetime.fromisoformat(hour[key]["utc"]).astimezone(WARSAW) for key in ("start", "end"))
        assert start <= local < end
        assert abs((end - start).total_seconds() - 7200) < 5  # the Sun's day is not quite 24 hours
        second = timedelta(seconds=1)
        inside = [_four(_report(moment))[2:] for moment in (start, end - second)]
        outside = [_four(_report(moment))[2:] for moment in (start - second, end)]
        assert inside == [_four(chart)[2:]] * 2
        assert all(pair != _four(chart)[2:] for pair in outside)


def _minute(local: datetime, minutes: int) -> datetime:
    return (local.astimezone(timezone.utc) + timedelta(minutes=minutes)).astimezone(local.tzinfo)


def test_near_a_boundary_the_other_chart_is_the_one_across_it() -> None:
    """`at` is the first whole minute of the new pillar: that minute has it, the one before does not."""
    met = {"hour": 0, "day": 0, "month": 0, "year": 0}
    births = _some_births(500, 5)
    # Li Chun 2024 is at 09:27:08 in Warsaw; the clock at 23:43 on 27 July 2001 is 23:00 of the Sun.
    births += [datetime(2024, 2, 4, 9, minute, tzinfo=WARSAW) for minute in range(20, 38)]
    births += [datetime(2001, 7, 27, 23, minute, tzinfo=WARSAW) for minute in range(34, 54)]
    for local in births:
        chart = bazi_chart(local, LONGITUDE)
        distances = [abs(n["minutes"]) for n in chart["near"]]
        assert distances == sorted(distances)
        for near in chart["near"]:
            assert near["possible"] == (abs(near["minutes"]) <= NEAR_MINUTES)
            assert near["changes"] and near["changes"] == [
                name for name, a, b in zip(PILLARS, _four(chart), _four(near)) if a != b
            ]
            for name in near["changes"]:
                met[name] += 1
            minutes = near["minutes"]
            assert _minute(local, minutes).strftime("%H:%M") == near["at"]["time"]
            across = _report(_minute(local, minutes if minutes > 0 else minutes - 1))
            ours_there = _report(_minute(local, minutes - 1 if minutes > 0 else minutes))
            for name in near["changes"]:
                index = PILLARS.index(name)
                assert _four(across)[index] == _four(near)[index]
                assert _four(ours_there)[index] == _four(chart)[index]
            if near["possible"] and len(chart["near"]) == 1:
                _same_reading(near, across)
    assert all(count >= 15 for count in met.values()), met


def test_far_from_every_boundary_nothing_is_near() -> None:
    assert bazi_chart(datetime(1988, 6, 21, 8, 40, tzinfo=WARSAW), LONGITUDE)["near"] == []


def test_a_birth_needs_its_zone() -> None:
    with pytest.raises(ValueError, match="time zone"):
        bazi_chart(datetime(1988, 6, 21, 9, 20), LONGITUDE)


# --- a day without the hour ------------------------------------------------------------

# Each picked for what it exercises: an ordinary summer day; Li Chun, when the
# year, the month and the day all change; the longest day of autumn; Barcelona
# on such a day, where 23:00 of the Sun comes twice, so three day pillars are
# possible; Kashgar, two hours behind its clock; Kiritimati beyond the date line.
DAYS = {
    "summer": (date(1988, 6, 21), ZONE, LONGITUDE),
    "li_chun": (date(2024, 2, 4), ZONE, LONGITUDE),
    "fall_back": (date(2019, 10, 27), ZONE, LONGITUDE),
    "barcelona": (date(2019, 10, 27), "Europe/Madrid", 2.17),
    "kashgar": (date(1990, 3, 10), "Asia/Shanghai", 75.99),
    "kiritimati": (date(2005, 3, 10), "Pacific/Kiritimati", -157.4),
}


@lru_cache(maxsize=None)
def _day(name: str) -> dict:
    return bazi_day(*DAYS[name])


def _minutes_of(name: str) -> list[datetime]:
    day, zone_name, _ = DAYS[name]
    zone = ZoneInfo(zone_name)
    start = datetime.combine(day, time(0, 0), tzinfo=zone).astimezone(timezone.utc)
    moments = ((start + timedelta(minutes=m)).astimezone(zone) for m in range(26 * 60))
    return [moment for moment in moments if moment.date() == day]


@pytest.mark.parametrize("name", DAYS)
def test_every_minute_of_the_day_has_its_chart(name: str) -> None:
    found, longitude = _day(name), DAYS[name][2]
    hours = found["day"]["hours"]
    assert hours[0]["start"]["second_of_day"] == 0
    assert hours[-1]["end"]["second_of_day"] == found["day"]["seconds"]
    assert all(before["end"] == after["start"] for before, after in zip(hours, hours[1:]))
    checked = set()
    for minute, local in enumerate(_minutes_of(name)):
        index = next(i for i, h in enumerate(hours) if minute * 60 < h["end"]["second_of_day"])
        report = _report(local, longitude)
        assert _four(hours[index]) == _four(report), local
        if index not in checked:
            _same_reading(hours[index], report)
            checked.add(index)
    assert len(checked) == len(hours)


@pytest.mark.parametrize(
    ("name", "hours", "changes"),
    [
        ("summer", 13, [(["day"], "23:38")]),
        ("li_chun", 14, [(["year", "month"], "09:28"), (["day"], "22:50")]),
        ("fall_back", 13, [(["day"], "22:20")]),
        ("barcelona", 14, [(["day"], "00:36"), (["day"], "23:36")]),
        ("kashgar", 13, [(["day"], "02:07")]),
        ("kiritimati", 13, [(["day"], "23:40")]),
    ],
)
def test_what_changes_and_when(name: str, hours: int, changes: list) -> None:
    found = _day(name)["day"]
    assert len(found["hours"]) == hours
    assert [(c["changes"], c["at"]["time"]) for c in found["changes"]] == changes
    assert len({h["pillars"]["hour"]["branch"] for h in found["hours"]}) == 12


def test_the_three_pillars_are_those_of_most_of_the_day() -> None:
    li_chun = _day("li_chun")
    assert [li_chun["pillars"][name]["hanzi"] for name in PILLARS[:3]] == ["甲辰", "丙寅", "戊戌"]
    assert (li_chun["bazi_year"], li_chun["pillars"]["hour"]) == (2024, None)
    # The day begins and ends with the pillar of its neighbours; the one between holds for a day.
    barcelona = _day("barcelona")
    middle = _report(datetime(2019, 10, 27, 12, 0, tzinfo=ZoneInfo("Europe/Madrid")), 2.17)
    assert barcelona["pillars"]["day"]["hanzi"] == middle["day_pillar"]["hanzi"]


@pytest.mark.parametrize("name", DAYS)
def test_only_what_is_the_same_at_every_hour_is_said_outright(name: str) -> None:
    found = _day(name)
    assert sum(found["elements"]["counts"].values()) == 6
    for key in ("strength", "useful"):
        possible = {h["elements"][key] for h in found["day"]["hours"]}
        assert found["elements"][key] == (possible.pop() if len(possible) == 1 else None)
    assert found["near"] == []
    assert [found["time"][key] for key in ("clock", "used", "hour")] == [None] * 3


@pytest.mark.parametrize("name", ["summer", "li_chun"])
def test_luck_covers_every_birth_of_the_day(name: str) -> None:
    found = _day(name)
    for local in _minutes_of(name)[::7]:
        for gender in ("female", "male"):
            report = _report(local, gender=gender)
            fits = [
                e
                for e in found["luck"]
                if e["gender"] == gender
                and (
                    e["born"] is None
                    or datetime.fromisoformat(e["born"]["start"]["utc"])
                    <= local
                    < datetime.fromisoformat(e["born"]["end"]["utc"])
                )
            ]
            assert len(fits) == 1
            entry = fits[0]
            assert entry["direction"] == report["da_yun_direction"]
            assert entry["start_age"]["first"] <= report["da_yun_start_age_precise"] <= entry["start_age"]["last"]
            assert [p["hanzi"] for p in entry["pillars"]] == [p["hanzi"] for p in report["da_yun"]]
            for ours, theirs in zip(entry["pillars"], report["da_yun"]):
                assert ours["age"]["first"] <= theirs["start_age"] <= ours["age"]["last"]
                assert int(ours["start"]["first"][:4]) <= theirs["start_year"] <= int(ours["start"]["last"][:4])


def test_a_solar_term_gives_two_courses_of_luck() -> None:
    entries = _day("li_chun")["luck"]
    assert [(e["gender"], e["direction"], e["born"]["start"]["time"]) for e in entries] == [
        ("female", "forward", "00:00"),
        ("male", "backward", "00:00"),
        ("female", "backward", "09:28"),
        ("male", "forward", "09:28"),
    ]
    assert len(bazi_day(*DAYS["li_chun"], gender="male")["luck"]) == 2
    assert [e["born"] for e in _day("summer")["luck"]] == [None, None]


def test_the_warnings_of_the_day() -> None:
    assert [w["code"] for w in _day("fall_back")["warnings"]] == ["CLOCK_CHANGE"]
    assert [w["code"] for w in bazi_day(date(1908, 5, 14), ZONE, LONGITUDE)["warnings"]] == ["LOCAL_MEAN_TIME"]
    assert _day("summer")["warnings"] == []
