"""Changes of sign over a stretch of time, checked against the sky of single minutes."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import pytest

from eldermind_core.core.errors import DateOutOfRangeError
from eldermind_core.services.hd_timeline import _between
from eldermind_core.services.western_chart import western_sky
from eldermind_core.services.western_timeline import western_timeline

UTC = timezone.utc
MINUTE = timedelta(minutes=1)


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)


def parse(stamp: str) -> datetime:
    assert stamp.endswith(":00Z")
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


def replay(timeline: dict, body: dict, moment: datetime) -> dict:
    """The state of a body in a minute, as the frontend reads it from the lists."""
    now = {"sign": body["sign"], "sign_from": body["sign_from"], "retrograde": body["retrograde"]}
    later = [c for c in body["changes"] if parse(c["at"]) > moment]
    for change in body["changes"][: len(body["changes"]) - len(later)]:
        now |= {"sign": change["sign"], "sign_from": change["at"]}
    for turn in body["turns"]:
        if parse(turn["at"]) <= moment:
            now["retrograde"] = turn["retrograde"]
    end = later[0] if later else {"at": body["sign_until"], "sign": body["next_sign"]}
    place = (moment - parse(timeline["longitudes_from"])) / timedelta(minutes=timeline["longitudes_step_minutes"])
    k = int(place)
    near = body["longitudes"][k]
    around = [near + (body["longitudes"][k + i] - near + 180.0) % 360.0 - 180.0 for i in (-1, 0, 1, 2)]
    return now | {"sign_until": end["at"], "next_sign": end["sign"], "longitude": _between(*around, place - k) % 360.0}


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (utc(2027, 1, 1), utc(2027, 2, 1)),
        # Mercury enters Aquarius for less than eight hours on 4 January 1970.
        (utc(1970, 1, 1), utc(1970, 2, 1)),
        # Pluto between Capricorn and Aquarius, one of its five crossings.
        (utc(2024, 9, 1), utc(2024, 10, 1)),
    ],
)
def test_any_minute_is_the_sky_of_that_minute(start: datetime, end: datetime) -> None:
    timeline = western_timeline(start, end)
    minutes = int((end - start) / MINUTE)
    chosen = [0, minutes, *random.Random(4).sample(range(minutes), 12)]
    # And the minute of every change and the one before it, except the Moon's many.
    for body in timeline["bodies"]:
        if body["name"] != "Moon":
            for change in [*body["changes"], *body["turns"]][:4]:
                at = int((parse(change["at"]) - start) / MINUTE)
                chosen += [at, at - 1]
    for minute in sorted(set(chosen)):
        moment = start + minute * MINUTE
        sky = western_sky(moment)
        assert [b["name"] for b in timeline["bodies"]] == [b["name"] for b in sky["bodies"]]
        for body, expected in zip(timeline["bodies"], sky["bodies"], strict=True):
            found = replay(timeline, body, moment)
            for key in ("sign", "sign_from", "sign_until", "next_sign", "retrograde"):
                assert found[key] == expected[key], (body["name"], key, moment)
            apart = (found["longitude"] - expected["longitude"] + 180.0) % 360.0 - 180.0
            assert abs(apart) * 3600 < 2.5, (body["name"], moment)


def test_two_stretches_join_without_a_gap() -> None:
    whole = western_timeline(utc(2027, 1, 1), utc(2027, 3, 1))
    first, second = (
        western_timeline(utc(2027, 1, 1), utc(2027, 2, 1)),
        western_timeline(utc(2027, 2, 1), utc(2027, 3, 1)),
    )
    assert first["to"] == second["from"]
    for a, b, both in zip(first["bodies"], second["bodies"], whole["bodies"], strict=True):
        assert a["changes"] + b["changes"] == both["changes"]
        assert a["turns"] + b["turns"] == both["turns"]
        assert (a["sign_from"], b["sign_until"], b["next_sign"]) == (
            both["sign_from"],
            both["sign_until"],
            both["next_sign"],
        )


def test_bad_moments() -> None:
    with pytest.raises(ValueError):
        western_timeline(datetime(2027, 1, 1), utc(2027, 1, 2))
    with pytest.raises(ValueError):
        western_timeline(utc(2027, 1, 2), utc(2027, 1, 1))
    with pytest.raises(DateOutOfRangeError):
        western_timeline(utc(1500, 1, 1), utc(1500, 1, 2))
