"""The Vedic chart of the calculator (WE-1): one birth, one day, other calculators.

Invented births only. The report (`compute_vedic_chart`) is the first reference:
both must say the same about one person. The second are two calculators we do not
control, in `reference/vedic_other_calculators.json`.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from random import Random
from zoneinfo import ZoneInfo

import pytest

from eldermind_core.core.config import NAKSHATRA_DEGREES, ZODIAC_SIGNS
from eldermind_core.core.errors import DateOutOfRangeError
from eldermind_core.services.ephemeris import _longitude_to_nakshatra, _utc_to_julian_day_ut, compute_vedic_chart
from eldermind_core.services.vedic_chart import (
    GRAHAS,
    NEAR_MINUTES,
    _dasha,
    _graha_dignity,
    _pada_of,
    _star,
    vedic_chart,
    vedic_day,
)
from eldermind_core.services.vedic_dasha import compute_vimshottari_dasha
from eldermind_core.services.vedic_yogas import compute_yogas

WARSAW = ("Europe/Warsaw", 52.2297, 21.0122)
OTHERS = json.loads(
    (Path(__file__).parent / "reference" / "vedic_other_calculators.json").read_text(encoding="utf-8")
)["births"]


def _some_births(count: int, seed: int) -> list[tuple[datetime, float, float]]:
    rng = Random(seed)
    places = [
        WARSAW, ("Asia/Kolkata", 28.61, 77.21),
        ("America/New_York", 40.71, -74.01), ("Australia/Sydney", -33.87, 151.21),
    ]  # fmt: skip
    found = []
    for _ in range(count):
        zone, latitude, longitude = rng.choice(places)
        moment = datetime(1900, 1, 2, tzinfo=timezone.utc) + timedelta(minutes=rng.randrange(125 * 525960))
        found.append((moment.astimezone(ZoneInfo(zone)), latitude, longitude))
    return found


def _report(local: datetime, latitude: float, longitude: float) -> dict:
    utc = local.astimezone(timezone.utc)
    return compute_vedic_chart(
        _utc_to_julian_day_ut(utc), latitude, longitude, birth_dt=local, reference_date=date(2026, 7, 31)
    )


BIRTHS = _some_births(36, seed=7)


@lru_cache(maxsize=None)
def _both(number: int) -> tuple[dict, dict]:
    """The chart and the report of one of `BIRTHS`, computed once for all the tests that read them."""
    return vedic_chart(*BIRTHS[number]), _report(*BIRTHS[number])


# --- the same person as in the report ---------------------------------------------------


def test_the_padas_are_the_ones_of_the_report() -> None:
    rng = Random(3)
    for _ in range(20_000):
        longitude = round(rng.random() * 360.0, 6) % 360.0
        ours, theirs = _star(_pada_of(longitude)), _longitude_to_nakshatra(longitude)
        assert (ours["nakshatra"], ours["lord"], ours["pada"], ours["navamsa"]) == (
            theirs["nakshatra_name"], theirs["nakshatra_lord"], theirs["pada"], theirs["navamsa_sign"],
        )  # fmt: skip
        assert ours["sign"] == ZODIAC_SIGNS[int(longitude // 30)]


def test_the_places_and_the_houses_are_the_ones_of_the_report() -> None:
    for chart, report in map(_both, range(len(BIRTHS))):
        assert chart["ayanamsa"]["degrees"] == report["ayanamsa"]
        planets = {"Rahu" if p["name"] == "TrueNode" else p["name"]: p for p in report["planets"]}
        stars = {"Rahu" if p["name"] == "TrueNode" else p["name"]: p for p in report["nakshatras"]}
        assert [g["name"] for g in chart["grahas"]] == list(GRAHAS)
        for body in [{"name": "Ascendant", **chart["lagna"]}, *chart["grahas"]]:
            star = stars[body["name"]]
            assert body["longitude"] == pytest.approx(star["longitude"], abs=1e-9)
            for ours, theirs in (("sign", "sign"), ("nakshatra", "nakshatra_name"), ("lord", "nakshatra_lord"),
                                 ("pada", "pada"), ("navamsa", "navamsa_sign")):  # fmt: skip
                assert body[ours] == star[theirs]
            if body["name"] in planets:
                planet = planets[body["name"]]
                assert (body["house"], body["house_from_moon"]) == (planet["house_number"], planet["house_from_moon"])
                # The direction of the node in the report trembles (HD-6), so it is not compared.
                assert body["name"] == "Rahu" or body["retrograde"] == planet["is_retrograde"]
        # The report leaves the houses of D9 to its drawing (V-02): counted from the navamsa of the Lagna.
        first = ZODIAC_SIGNS.index(stars["Ascendant"]["navamsa_sign"])
        for graha in chart["grahas"]:
            place = ZODIAC_SIGNS.index(stars[graha["name"]]["navamsa_sign"])
            assert graha["navamsa_house"] == (place - first) % 12 + 1


def test_the_rest_is_the_one_of_the_report() -> None:
    for chart, report in map(_both, range(len(BIRTHS))):
        present = [y for y in report["yogas"] if y["present"]]
        assert [(y["name"], y["planets"]) for y in chart["yogas"]] == [(y["name"], y["planets"]) for y in present]
        for ours, theirs in zip(chart["yogas"], present):
            assert all(theirs[flag] == value for flag, value in ours.items())
        assert [k["planet"] for k in chart["karakas"]] == [k["planet"] for k in report["chara_karakas"]]

        moon, avakahada = chart["moon"], report["avakahada_chakra"]
        assert (len(moon["nakshatras"]), len(moon["signs"])) == (1, 1)
        found = {**moon["nakshatras"][0], **moon["signs"][0]}
        assert {key: found[key] for key in avakahada} == avakahada

        tithi = chart["panchanga"]["tithis"][0]
        assert (tithi["number"], tithi["name"], tithi["paksha"]) == tuple(
            report["panchanga"][key] for key in ("tithi_number", "tithi_name", "paksha")
        )
        assert all(chart["panchanga"][key] == report["panchanga"][key] for key in ("elongation", "days_to_full_moon"))


def test_the_windows_of_sade_sati_are_the_ones_of_the_report() -> None:
    names = (("start", "start_date"), ("end", "end_date"), ("final_end", "final_end_date"), ("phases", "phases"))
    for number, (local, _, _) in enumerate(BIRTHS):
        chart, whole = _both(number)
        entry, report = chart["sade_sati"][0], whole["sade_sati"]
        # The report takes the date in UT; near midnight that is the day before or after.
        if local.date() != local.astimezone(timezone.utc).date():
            continue
        assert entry["moon_sign"] == report["moon_sign"]
        assert entry["cycles"] == [{ours: c[theirs] for ours, theirs in names} for c in report["cycles"]]


def test_an_answer_can_be_changed_without_spoiling_the_next_one() -> None:
    first = vedic_chart(*BIRTHS[0])
    kept = json.dumps(first)
    first["sade_sati"][0]["cycles"][0]["phases"].clear()
    assert json.dumps(vedic_chart(*BIRTHS[0])) == kept


# --- the Dasha ---------------------------------------------------------------------------


def _periods_of_the_report(whole: dict) -> list[tuple]:
    return [
        (p["lord"], p["start"], p["end"], [(a["lord"], a["start"], a["end"]) for a in p["antardashas"]])
        for p in json.loads(json.dumps(whole["vimshottari_dasha"]["timeline"], default=date.isoformat))
    ]


def _periods_of_the_calculator(chart: dict) -> list[tuple]:
    return [
        (
            p["lord"], p["start"]["first"], p["end"]["first"],
            [(a["lord"], a["start"], a["end"]) for a in p["antardashas"]],
        )  # fmt: skip
        for p in chart["dasha"][0]["periods"]
    ]


def test_the_dasha_is_the_one_of_the_report() -> None:
    """The same lords and the same dates, to the day, also for births near midnight."""
    assert any(local.date() != local.astimezone(timezone.utc).date() for local, _, _ in BIRTHS)
    for chart, whole in map(_both, range(len(BIRTHS))):
        course, report = chart["dasha"][0], whole["vimshottari_dasha"]
        assert (course["nakshatra"], course["lord"]) == (report["moon_nakshatra"], report["moon_nakshatra_lord"])
        left = report["balance_at_birth"]["years_remaining"]
        assert course["remaining_years"]["first"] == pytest.approx(left, abs=0.006)
        assert _periods_of_the_calculator(chart) == _periods_of_the_report(whole)


def test_the_report_always_knows_the_antardasha_of_the_day() -> None:
    """`current` is the entry of the timeline the date falls in: no gap, no start before the birth."""
    for (local, _, _), (_, whole) in zip(BIRTHS, map(_both, range(len(BIRTHS)))):
        moon = next(p["longitude"] for p in whole["planets"] if p["name"] == "Moon")
        timeline = whole["vimshottari_dasha"]["timeline"]
        edges = [a[edge] for p in timeline for a in p["antardashas"] for edge in ("start", "end")][:-1]
        for day in {local.date(), *(edge - timedelta(days=late) for edge in edges for late in (0, 1))}:
            now = compute_vimshottari_dasha(moon, local, max(day, local.date()))["current"]
            maha = next(p for p in timeline if p["lord"] == now["lord"])
            assert (now["start"], now["end"]) == (maha["start"], maha["end"])
            assert len(now["antardashas"]) == 1 and now["antardashas"][0] in maha["antardashas"]


def test_the_dasha_of_the_report_needs_the_zone_and_keeps_to_the_life() -> None:
    local = datetime(1988, 6, 21, 23, 40, tzinfo=ZoneInfo("Europe/Warsaw"))
    with pytest.raises(ValueError):
        compute_vimshottari_dasha(100.0, local.replace(tzinfo=None))
    # Half an hour after midnight in Kolkata it is still the day before in UT.
    early = datetime(1988, 6, 21, 0, 30, tzinfo=ZoneInfo("Asia/Kolkata"))
    first = compute_vimshottari_dasha(100.0, early, date(1980, 1, 1))
    assert first["timeline"][0]["start"] == first["timeline"][0]["antardashas"][0]["start"] == date(1988, 6, 21)
    # A date before the birth is read as the day of birth.
    assert first["current"] == compute_vimshottari_dasha(100.0, early, date(1988, 6, 21))["current"]
    assert first["current"]["start"] == first["current"]["antardashas"][0]["start"] == date(1988, 6, 21)


def test_the_dasha_has_no_gaps() -> None:
    for local, latitude, longitude in BIRTHS:
        periods = vedic_chart(local, latitude, longitude)["dasha"][0]["periods"]
        assert periods[0]["start"]["first"] == periods[0]["antardashas"][0]["start"] == local.date().isoformat()
        for period in periods:
            assert period["start"]["first"] == period["start"]["last"]
            subs = period["antardashas"]
            assert (subs[0]["start"], subs[-1]["end"]) == (period["start"]["first"], period["end"]["first"])
            assert all(a["end"] == b["start"] for a, b in zip(subs, subs[1:]))
        assert all(a["end"] == b["start"] for a, b in zip(periods, periods[1:]))
        assert date.fromisoformat(periods[-1]["end"]["first"]) >= local.date() + timedelta(days=99 * 365)


def test_a_minute_moves_the_dasha_by_the_days_it_says() -> None:
    for local, latitude, longitude in BIRTHS[:20]:
        now = vedic_chart(local, latitude, longitude)["dasha"][0]
        later = vedic_chart(local + timedelta(minutes=10), latitude, longitude)["dasha"][0]
        if now["nakshatra"] == later["nakshatra"]:
            ends = (date.fromisoformat(d["periods"][3]["end"]["first"]) for d in (now, later))
            moved = next(ends) - next(ends)
            assert moved.days == pytest.approx(10 * now["days_per_minute"], abs=2)


# --- two other calculators ------------------------------------------------------------------


def _arcseconds(reading: str, sign: str) -> float:
    degrees, minutes, seconds = (int(number) for number in re.findall(r"\d+", reading))
    return (ZODIAC_SIGNS.index(sign) * 30 + degrees) * 3600 + minutes * 60 + seconds


def _other(name: str) -> tuple[dict, dict]:
    birth = OTHERS[name]
    local = datetime.fromisoformat(birth["local"]).replace(tzinfo=ZoneInfo(birth["timezone"]))
    return birth, vedic_chart(local, birth["latitude"], birth["longitude"])


@pytest.mark.parametrize("name", OTHERS)
def test_drikpanchang_puts_the_grahas_in_the_same_places(name: str) -> None:
    """Up to 48 seconds of arc: its ayanamsa is 24 larger and leaves the nutation in."""
    birth, chart = _other(name)
    for graha in chart["grahas"]:
        theirs = birth["drikpanchang"][graha["name"]]
        apart = graha["longitude"] * 3600 - _arcseconds(theirs["degree"], theirs["sign"])
        assert -5 <= apart <= 50, graha["name"]
        assert (graha["sign"], graha["nakshatra"], graha["pada"]) == tuple(
            theirs[key] for key in ("sign", "nakshatra", "pada")
        )


@pytest.mark.parametrize("name", OTHERS)
def test_drikpanchang_reads_the_lagna_a_few_seconds_away(name: str) -> None:
    """It leaves out what sidereal time gains with the longitude of the place, 0.657 s a degree.

    Sydney is 99 seconds of time off, New York 49 the other way. Moved by that
    time our Lagna is theirs; ours is the one of astro.com (`test_western_chart`).
    """
    birth, _ = _other(name)
    local = datetime.fromisoformat(birth["local"]).replace(tzinfo=ZoneInfo(birth["timezone"]))
    shift = timedelta(seconds=birth["longitude"] * 236.555 / 360.0)
    moved = vedic_chart(
        (local.astimezone(timezone.utc) + shift).astimezone(local.tzinfo), birth["latitude"], birth["longitude"]
    )["lagna"]
    theirs = birth["drikpanchang"]["Lagna"]
    assert abs(moved["longitude"] * 3600 - _arcseconds(theirs["degree"], theirs["sign"])) <= 60


@pytest.mark.parametrize("name", OTHERS)
def test_another_library_dates_the_same_periods(name: str) -> None:
    """Dates of ours are local, theirs in UT, and a second of arc of the Moon is a few hours."""
    birth, chart = _other(name)
    for ours, (lord, start, subs) in zip(chart["dasha"][0]["periods"], birth["jyotishganit"]):
        assert ours["lord"] == lord
        dates = {antar: date.fromisoformat(begins) for antar, begins in subs}
        for a in ours["antardashas"]:
            if a["start"] != birth["local"][:10]:
                assert abs((date.fromisoformat(a["start"]) - dates[a["lord"]]).days) <= 2


# --- when things change --------------------------------------------------------------------------


def test_the_moon_stays_exactly_between_its_stamps() -> None:
    for local, latitude, longitude in BIRTHS[:12]:
        chart = vedic_chart(local, latitude, longitude)
        entries = [
            (chart["moon"]["nakshatras"][0], lambda c: c["moon"]["nakshatras"][0]["nakshatra"]),
            (chart["moon"]["signs"][0], lambda c: c["moon"]["signs"][0]["sign"]),
            (chart["panchanga"]["tithis"][0], lambda c: c["panchanga"]["tithis"][0]["number"]),
        ]
        for entry, read in entries:
            start, end = (datetime.fromisoformat(entry[key]["exact"]) for key in ("start", "end"))
            assert start <= local < end and entry["seconds"] == (end - start).total_seconds()

            def at(moment: datetime, seconds: int = 0) -> object:
                moment = moment.astimezone(timezone.utc) + timedelta(seconds=seconds)
                return read(vedic_chart(moment.astimezone(local.tzinfo), latitude, longitude))

            assert at(start) == at(end, -1) == read(chart)
            assert at(start, -1) != read(chart) != at(end)


def test_what_is_near_is_what_changes_within_ten_minutes() -> None:
    reads = {
        "lagna": lambda c: c["lagna"]["sign"],
        "nakshatra": lambda c: c["moon"]["nakshatras"][0]["nakshatra"],
        "moon_sign": lambda c: c["moon"]["signs"][0]["sign"],
    }
    seen = set()
    for local, latitude, longitude in _some_births(80, seed=11):
        chart = vedic_chart(local, latitude, longitude)
        around = {
            minutes: vedic_chart(
                (local.astimezone(timezone.utc) + timedelta(minutes=minutes)).astimezone(local.tzinfo),
                latitude, longitude,
            )
            for minutes in (-NEAR_MINUTES, NEAR_MINUTES)
        }  # fmt: skip
        said = {(entry["what"], entry["minutes"] > 0): entry for entry in chart["near"]}
        for what, read in reads.items():
            for minutes, other in around.items():
                entry = said.get((what, minutes > 0))
                if read(other) != read(chart):
                    assert entry and entry["other"] == read(other) and abs(entry["minutes"]) <= NEAR_MINUTES
                    seen.add(what)
                else:
                    assert entry is None or abs(entry["minutes"]) == NEAR_MINUTES or entry["minutes"] == 0
    assert "lagna" in seen
    # The Moon changes once in a day or two, so the change is looked up, not waited for.
    chart = vedic_chart(*BIRTHS[0])
    for what, entry in (("nakshatra", chart["moon"]["nakshatras"][0]), ("moon_sign", chart["moon"]["signs"][0])):
        change = datetime.fromisoformat(entry["end"]["exact"])
        for minutes in (-4, 4):
            found = vedic_chart(change + timedelta(minutes=minutes), *BIRTHS[0][1:])["near"]
            assert [n["minutes"] for n in found if n["what"] == what] == [-minutes]


# --- a day without the hour ------------------------------------------------------------------------

DAYS = {
    "summer": (date(1988, 6, 21), WARSAW),
    "23 hours": (date(1994, 3, 27), WARSAW),
    "25 hours": (date(1994, 9, 25), WARSAW),
    "three nakshatras": (date(1980, 4, 16), WARSAW),
    "one nakshatra": (date(1980, 6, 21), WARSAW),
    # Kala Sarpa until the Moon crosses the axis of the nodes, after its last pada of the day.
    "axis crossed late": (date(1983, 7, 21), WARSAW),
    "far north": (date(1971, 6, 30), ("Europe/Oslo", 69.6496, 18.9560)),
    "date line": (date(2001, 1, 9), ("Pacific/Kiritimati", 1.87, -157.4)),
}
STEP = 40


@lru_cache(maxsize=None)
def _day(name: str) -> dict:
    day, (zone, _, _) = DAYS[name]
    return vedic_day(day, zone)


@lru_cache(maxsize=None)
def _charts_of(name: str) -> list[tuple[int, dict]]:
    """The chart of every `STEP`th minute of the day and of its last second."""
    day, (zone, latitude, longitude) = DAYS[name]
    start = datetime(day.year, day.month, day.day, tzinfo=ZoneInfo(zone)).astimezone(timezone.utc)
    seconds = _day(name)["day"]["seconds"]
    return [
        (second, vedic_chart((start + timedelta(seconds=second)).astimezone(ZoneInfo(zone)), latitude, longitude))
        for second in [*range(0, seconds, STEP * 60), seconds - 1]
    ]


def _at(parts: list[dict], second: int) -> dict:
    return next(p for p in parts if p["start"]["second_of_day"] <= second < p["end"]["second_of_day"])


@pytest.mark.parametrize("name", DAYS)
def test_every_minute_of_the_day_is_in_the_lists(name: str) -> None:
    day = _day(name)
    for second, chart in _charts_of(name):
        for graha, now in zip(day["grahas"], chart["grahas"]):
            stay = _at(graha["day"]["stays"], second)
            assert all(stay[key] == now[key] for key in ("sign", "nakshatra", "lord", "pada", "navamsa"))
            for key in ("sign", "nakshatra", "lord", "pada", "navamsa", "dignity", "house_from_moon"):
                assert graha[key] in (None, now[key])
        for part, key in (("nakshatras", "nakshatra"), ("signs", "sign")):
            ours, theirs = _at(day["moon"][part], second), chart["moon"][part][0]
            assert {k: v for k, v in ours.items() if k not in ("start", "end", "seconds")} == {
                k: v for k, v in theirs.items() if k not in ("start", "end", "seconds")
            }
        assert _at(day["panchanga"]["tithis"], second)["number"] == chart["panchanga"]["tithis"][0]["number"]


@pytest.mark.parametrize("name", DAYS)
def test_the_dasha_of_the_day_holds_every_birth_in_it(name: str) -> None:
    day = _day(name)
    parts = day["moon"]["nakshatras"]
    assert [c["nakshatra"] for c in day["dasha"]] == [p["nakshatra"] for p in parts]
    assert all((c["born"] is None) == (len(parts) == 1) for c in day["dasha"])
    for second, chart in _charts_of(name):
        course = day["dasha"][parts.index(_at(parts, second))]
        exact = chart["dasha"][0]
        assert course["lord"] == exact["lord"] and all(p["antardashas"] is None for p in course["periods"])
        left = course["remaining_years"]
        assert left["first"] <= exact["remaining_years"]["first"] <= left["last"]
        for possible, one in zip(course["periods"], exact["periods"]):
            assert possible["lord"] == one["lord"]
            for key in ("start", "end"):
                assert possible[key]["first"] <= one[key]["first"] <= possible[key]["last"]
        sign = _at(day["moon"]["signs"], second)
        windows = day["sade_sati"][day["moon"]["signs"].index(sign)]
        assert windows["moon_sign"] == sign["sign"] and windows["cycles"] == chart["sade_sati"][0]["cycles"]


#: Counted from the Lagna, so never certain without the hour.
_FROM_LAGNA = {
    "Ruchaka", "Bhadra", "Hamsa", "Malavya", "Sasa", "Harsha", "Sarala", "Vimala", "Subha Kartari", "Papa Kartari",
    "Dhana", "Dharma-Karmadhipati",
}  # fmt: skip


@pytest.mark.parametrize("name", DAYS)
def test_a_yoga_is_named_only_when_every_hour_has_it(name: str) -> None:
    day = _day(name)
    found = {(y["name"], tuple(y["planets"])): y for y in day["yogas"]}
    assert not _FROM_LAGNA & {y["name"] for y in day["yogas"]}
    everywhere: set | None = None
    for _, chart in _charts_of(name):
        here = {(y["name"], tuple(y["planets"])): y for y in chart["yogas"]}
        for (yoga, planets), entry in found.items():
            now = here.get((yoga, planets)) if yoga != "Amala" else next(y for y in chart["yogas"] if y["name"] == yoga)
            assert now and set(planets) <= set(now["planets"])
            assert all(entry[flag] in (None, now[flag]) for flag in entry if flag not in ("name", "planets"))
        everywhere = set(here) if everywhere is None else everywhere & set(here)
    # And nothing is left out: what every hour has without the Lagna is named.
    read_from_lagna = _FROM_LAGNA | {"Amala", "Neecha Bhanga", "Mangal Dosha"}
    assert {key for key in everywhere or set() if key[0] not in read_from_lagna} <= set(found)


def test_yogas_that_need_the_lagna_only_sometimes() -> None:
    """Mangal Dosha from the Moon or from Venus is certain; from the Lagna alone it is not."""
    seen = {True: 0, False: 0}
    for shift in range(0, 400, 9):
        day = date(1990, 1, 1) + timedelta(days=shift)
        found = [y for y in vedic_day(day, "Europe/Warsaw")["yogas"] if y["name"] == "Mangal Dosha"]
        start = datetime(day.year, day.month, day.day, tzinfo=ZoneInfo("Europe/Warsaw"))
        sure = []
        for hour in (0, 6, 12, 18, 23):
            chart = vedic_chart(start + timedelta(hours=hour), *WARSAW[1:])
            planets = [{**g, "name": "TrueNode" if g["name"] == "Rahu" else g["name"]} for g in chart["grahas"]]
            dosha = next(y for y in compute_yogas(planets, {"sign": "Aries"}) if y["name"] == "Mangal Dosha")
            sure.append(dosha["from_moon"] or dosha["from_venus"])
        if found:
            assert found[0]["from_lagna"] is None and all(sure)
        seen[bool(found)] += 1
    assert all(seen.values())


@pytest.mark.parametrize("name", DAYS)
def test_a_karaka_is_named_only_when_it_holds_all_day(name: str) -> None:
    day = _day(name)
    ranks = [[k["planet"] for k in chart["karakas"]] for _, chart in _charts_of(name)]
    for i, karaka in enumerate(day["karakas"]):
        possible = {rank[i] for rank in ranks}
        assert karaka["planet"] == (possible.pop() if len(possible) == 1 else None)


def test_nothing_is_assumed_about_the_hour() -> None:
    known, day = vedic_chart(*BIRTHS[0]), _day("summer")
    assert [key for key in day if key not in ("day", "warnings")] == list(known)
    assert day["lagna"] is None and day["near"] == []
    assert all(g["house"] is None and g["navamsa_house"] is None for g in day["grahas"])
    moon = day["grahas"][1]
    assert moon["longitude"] is None and moon["sign"] is None and moon["day"]["from"] < moon["day"]["to"]
    assert [len(_day(name)["dasha"]) for name in ("one nakshatra", "summer", "three nakshatras")] == [1, 2, 3]
    assert [_day(name)["day"]["seconds"] // 3600 for name in ("summer", "23 hours", "25 hours")] == [24, 23, 25]
    assert [w["code"] for w in _day("25 hours")["warnings"]] == ["CLOCK_CHANGE"]


# --- the edges -----------------------------------------------------------------------------------------


def test_a_birth_needs_its_zone_and_a_supported_date() -> None:
    with pytest.raises(ValueError):
        vedic_chart(datetime(1988, 6, 21, 9, 20), *WARSAW[1:])
    with pytest.raises(DateOutOfRangeError):
        vedic_chart(datetime(1799, 6, 21, 9, 20, tzinfo=timezone.utc), *WARSAW[1:])
    with pytest.raises(DateOutOfRangeError):
        vedic_day(date(2201, 1, 1), "Europe/Warsaw")


@pytest.mark.parametrize(
    ("graha", "sign", "dignity"),
    [
        ("Saturn", "Libra", "exalted"), ("Saturn", "Aries", "debilitated"), ("Saturn", "Aquarius", "own"),
        ("Jupiter", "Leo", None), ("Mercury", "Virgo", "exalted"), ("Mercury", "Gemini", "own"),
        ("Rahu", "Taurus", None), ("Ketu", "Scorpio", None),
    ],
)  # fmt: skip
def test_the_dignities(graha: str, sign: str, dignity: str | None) -> None:
    assert _graha_dignity(graha, sign) == dignity


def test_a_birth_at_the_beginning_of_a_nakshatra_has_the_whole_period_ahead() -> None:
    born = datetime(1990, 5, 5, 12, 0, tzinfo=timezone.utc)
    course = _dasha([(born, 0.0), (born, 0.0)], None, 13.2)
    assert (course["lord"], course["remaining_years"]) == ("Ketu", {"first": 7.0, "last": 7.0})
    assert len(course["periods"][0]["antardashas"]) == 9
    late = _dasha([(born, NAKSHATRA_DEGREES - 1e-6)] * 2, None, 13.2)
    assert (late["lord"], late["periods"][0]["end"]["first"]) == ("Ketu", "1990-05-05")
