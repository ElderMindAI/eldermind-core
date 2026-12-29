"""Destinies, chakras and the couple matrix (engine 1.2.0).

The expected numbers were read off the calculator of the method's author
(matricaladini.site, copy of 2026-05-21) for three invented dates and two
pairs of them.
"""

import itertools
import random
from datetime import date, timedelta

import pytest

from eldermind_core.services.matrix_destiny import (
    CHAKRA_ORDER,
    DIAGONAL_VERTICES,
    OCTAGRAM_ORDER,
    TAROT_ARCANA,
    compute_couple_matrix,
    compute_matrix_of_destiny,
)

DATE_1 = date(1984, 3, 17)
DATE_2 = date(1996, 11, 28)
DATE_3 = date(2003, 8, 6)
REFERENCE = date(2026, 12, 27)

DESTINY_KEYS = ("sky", "earth", "personal", "male", "female", "social", "spiritual", "planetary")


def _destinies(chart: dict) -> tuple[int, ...]:
    return tuple(chart["destinies"][key]["value"] for key in DESTINY_KEYS)


def _chakra_cells(chart: dict) -> list[tuple[int, int, int]]:
    return [(row["sky"], row["earth"], row["sum"]) for row in chart["chakras"]["rows"]]


# --- destinies ------------------------------------------------------------

@pytest.mark.parametrize(
    ("birth", "expected"),
    [
        (DATE_1, (9, 12, 21, 3, 12, 15, 9, 6)),
        (DATE_2, (21, 17, 11, 11, 11, 22, 6, 10)),
        (DATE_3, (9, 11, 20, 20, 20, 4, 6, 10)),
    ],
)
def test_destinies_match_the_author(birth: date, expected: tuple[int, ...]) -> None:
    chart = compute_matrix_of_destiny(birth, REFERENCE)
    assert _destinies(chart) == expected
    assert tuple(chart["destinies"]) == DESTINY_KEYS
    for entry in chart["destinies"].values():
        assert entry["name"] == TAROT_ARCANA[entry["value"]]


def test_personal_destiny_is_the_old_field() -> None:
    for offset in range(0, 27000, 97):
        chart = compute_matrix_of_destiny(date(1950, 1, 1) + timedelta(days=offset), REFERENCE)
        assert chart["destinies"]["personal"]["value"] == chart["personal_destiny_40"]


# --- chakras --------------------------------------------------------------

def test_chakras_match_the_author() -> None:
    chart = compute_matrix_of_destiny(DATE_1, REFERENCE)
    assert [row["key"] for row in chart["chakras"]["rows"]] == list(CHAKRA_ORDER)
    assert _chakra_cells(chart) == [
        (3, 17, 20), (18, 10, 10), (15, 11, 8), (9, 5, 14), (12, 12, 6), (18, 7, 7), (6, 22, 10),
    ]
    assert chart["chakras"]["total"] == {"sky": 9, "earth": 12, "sum": 12}


@pytest.mark.parametrize(
    ("birth", "total"), [(DATE_2, (15, 13, 1)), (DATE_3, (9, 7, 16))]
)
def test_chakra_total_adds_its_own_column(birth: date, total: tuple[int, int, int]) -> None:
    """15 + 13 = 28 -> 10, but the author's third total is 1: the column is what is summed."""
    chart = compute_matrix_of_destiny(birth, REFERENCE)
    assert tuple(chart["chakras"]["total"].values()) == total


# --- couple ---------------------------------------------------------------

def test_couple_matches_the_author_first_pair() -> None:
    couple = compute_couple_matrix(DATE_1, DATE_2)
    assert couple["core"] == {"top": 14, "left": 9, "right": 11, "bottom": 16, "center": 5}
    octagram = couple["octagram"]
    assert [octagram[key]["value"] for key in OCTAGRAM_ORDER] == [9, 5, 14, 7, 11, 9, 16, 7]
    straight = {key: (octagram[key]["in1"], octagram[key]["in2"]) for key in ("top", "left", "bottom", "right")}
    assert straight == {"top": (6, 10), "left": (14, 5), "bottom": (10, 12), "right": (18, 7)}
    diagonal = {key: (octagram[key]["in1"], octagram[key]["in2"]) for key in DIAGONAL_VERTICES}
    assert diagonal == {"top_left": (20, 15), "top_right": (6, 17), "bottom_right": (10, 19), "bottom_left": (6, 17)}
    assert couple["ancestral_center"]["value"] == 19  # 6 + 13, not the 10 of the couple's corners
    assert couple["heart_points"] == {"left": 10, "top": 15}
    assert couple["love_money"] == {"love": 13, "mid": 19, "money": 17}
    assert _destinies(couple)[2] == 5
    assert _destinies(couple)[5:] == (10, 15, 7)
    assert [cell[:2] for cell in _chakra_cells(couple)] == [
        (14, 9), (6, 14), (10, 5), (15, 10), (5, 5), (12, 7), (16, 11),
    ]
    assert couple["chakras"]["total"]["sky"] == 15
    assert couple["chakras"]["total"]["earth"] == 7


def test_couple_matches_the_author_second_pair() -> None:
    """The center is 22 (11 + 11), not the 13 a chart rebuilt from the corners gives."""
    couple = compute_couple_matrix(DATE_2, DATE_3)
    assert couple["core"] == {"top": 19, "left": 16, "right": 12, "bottom": 11, "center": 22}
    octagram = couple["octagram"]
    diagonal = {key: (octagram[key]["in1"], octagram[key]["in2"]) for key in DIAGONAL_VERTICES}
    assert diagonal == {"top_left": (15, 7), "top_right": (7, 21), "bottom_right": (9, 13), "bottom_left": (8, 17)}
    assert couple["ancestral_center"]["value"] == 17
    assert couple["heart_points"] == {"left": 15, "top": 9}
    assert couple["love_money"] == {"love": 10, "mid": 4, "money": 11}
    assert couple["lines"]["karmic_tail"] == [11, 6, 8]
    assert _destinies(couple)[2] == 13
    assert _destinies(couple)[5:] == (8, 21, 11)


def test_couple_is_symmetric_and_in_range() -> None:
    rng = random.Random(20261227)
    days = (date(2100, 12, 31) - date(1900, 1, 1)).days
    for _ in range(500):
        a, b = (date(1900, 1, 1) + timedelta(days=rng.randint(0, days)) for _ in range(2))
        couple = compute_couple_matrix(a, b)
        assert couple == compute_couple_matrix(b, a)
        octagram = couple["octagram"]
        numbers = [octagram[k][f] for k in OCTAGRAM_ORDER for f in ("value", "in1", "in2")]
        numbers += [*couple["core"].values(), *couple["heart_points"].values()]
        numbers += [*couple["love_money"].values(), *_destinies(couple)]
        numbers += list(itertools.chain.from_iterable(_chakra_cells(couple)))
        assert all(1 <= number <= 22 for number in numbers)


def test_couple_has_no_age_ring() -> None:
    """Two people reach each age on different dates, so there is nothing to date."""
    assert not {"age_ring", "current_point", "timeline"} & set(compute_couple_matrix(DATE_1, DATE_2))


# --- closed sets ----------------------------------------------------------

def test_there_are_26_karmic_tails() -> None:
    """Every day of 1900-2100. The calculator has one description per tail."""
    from eldermind_core.services.matrix_destiny import _compute_core, _compute_octagram

    tails = set()
    for year, month, day in itertools.product(range(1900, 2101), range(1, 13), range(1, 32)):
        try:
            birth = date(year, month, day)
        except ValueError:
            continue
        core = _compute_core(birth)
        bottom = _compute_octagram(core)["bottom"]
        tails.add((bottom["value"], bottom["in2"], bottom["in1"]))
    assert len(tails) == 26
