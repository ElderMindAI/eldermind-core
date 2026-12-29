"""Vimshottari Dasha calculation (D5).

Derives the 120-year Vimshottari planetary-period timeline from the natal
Moon's sidereal longitude (its Nakshatra). Produces the birth-Mahadasha
balance, the full Mahadasha sequence with Antardashas, and the period active
on a chosen reference date (used to feed Module 9 — the Life Timeline).
"""

from datetime import date, datetime, timedelta, timezone
from itertools import cycle
from typing import Final

from eldermind_core.core.config import NAKSHATRA_DEGREES
from eldermind_core.core.reference import resolve_reference_date

# Vimshottari sequence of lords and their period lengths in years (sum = 120).
VIMSHOTTARI_ORDER: Final[list[str]] = [
    "Ketu", "Venus", "Sun", "Moon", "Mars", "Rahu", "Jupiter", "Saturn", "Mercury",
]
VIMSHOTTARI_YEARS: Final[dict[str, float]] = {
    "Ketu": 7.0,
    "Venus": 20.0,
    "Sun": 6.0,
    "Moon": 10.0,
    "Mars": 7.0,
    "Rahu": 18.0,
    "Jupiter": 16.0,
    "Saturn": 19.0,
    "Mercury": 17.0,
}
VIMSHOTTARI_TOTAL_YEARS: Final[float] = 120.0

# Sidereal solar year length used to convert Dasha years into calendar days.
DAYS_PER_YEAR: Final[float] = 365.25

# Nakshatra names indexed 0..26 (mirrors eldermind_core.core.config.NAKSHATRA_NAMES order).
from eldermind_core.core.config import NAKSHATRA_NAMES  # noqa: E402

# Avakahada Chakra mappings derived from the natal Moon's Nakshatra.
NAKSHATRA_GANA: Final[dict[str, str]] = {
    "Ashwini": "Deva",
    "Bharani": "Manushya",
    "Krittika": "Rakshasa",
    "Rohini": "Manushya",
    "Mrigashira": "Deva",
    "Ardra": "Manushya",
    "Punarvasu": "Deva",
    "Pushya": "Deva",
    "Ashlesha": "Rakshasa",
    "Magha": "Rakshasa",
    "Purva Phalguni": "Manushya",
    "Uttara Phalguni": "Manushya",
    "Hasta": "Deva",
    "Chitra": "Rakshasa",
    "Swati": "Deva",
    "Vishakha": "Rakshasa",
    "Anuradha": "Deva",
    "Jyeshtha": "Rakshasa",
    "Mula": "Rakshasa",
    "Purva Ashadha": "Manushya",
    "Uttara Ashadha": "Manushya",
    "Shravana": "Deva",
    "Dhanishta": "Rakshasa",
    "Shatabhisha": "Rakshasa",
    "Purva Bhadrapada": "Manushya",
    "Uttara Bhadrapada": "Manushya",
    "Revati": "Deva",
}

NAKSHATRA_YONI: Final[dict[str, str]] = {
    "Ashwini": "Koń",
    "Bharani": "Słoń",
    "Krittika": "Owca",
    "Rohini": "Wąż",
    "Mrigashira": "Wąż",
    "Ardra": "Pies",
    "Punarvasu": "Kot",
    "Pushya": "Owca",
    "Ashlesha": "Kot",
    "Magha": "Szczur",
    "Purva Phalguni": "Szczur",
    "Uttara Phalguni": "Krowa",
    "Hasta": "Bawół",
    "Chitra": "Tygrys",
    "Swati": "Bawół",
    "Vishakha": "Tygrys",
    "Anuradha": "Jeleń",
    "Jyeshtha": "Jeleń",
    "Mula": "Pies",
    "Purva Ashadha": "Małpa",
    "Uttara Ashadha": "Nakula",
    "Shravana": "Małpa",
    "Dhanishta": "Lew",
    "Shatabhisha": "Koń",
    "Purva Bhadrapada": "Lew",
    "Uttara Bhadrapada": "Krowa",
    "Revati": "Słoń",
}

# Nine nakshatras to each nadi, counted 1-2-3-3-2-1 from Ashwini. Until 1.4.1 the
# last three broke the pattern: Purva Bhadrapada was Pitta and Uttara Bhadrapada Kapha.
NAKSHATRA_NADI: Final[dict[str, str]] = {
    "Ashwini": "Vata",
    "Bharani": "Pitta",
    "Krittika": "Kapha",
    "Rohini": "Kapha",
    "Mrigashira": "Pitta",
    "Ardra": "Vata",
    "Punarvasu": "Vata",
    "Pushya": "Pitta",
    "Ashlesha": "Kapha",
    "Magha": "Kapha",
    "Purva Phalguni": "Pitta",
    "Uttara Phalguni": "Vata",
    "Hasta": "Vata",
    "Chitra": "Pitta",
    "Swati": "Kapha",
    "Vishakha": "Kapha",
    "Anuradha": "Pitta",
    "Jyeshtha": "Vata",
    "Mula": "Vata",
    "Purva Ashadha": "Pitta",
    "Uttara Ashadha": "Kapha",
    "Shravana": "Kapha",
    "Dhanishta": "Pitta",
    "Shatabhisha": "Vata",
    "Purva Bhadrapada": "Vata",
    "Uttara Bhadrapada": "Pitta",
    "Revati": "Kapha",
}

# Varna comes from the Moon's sidereal sign, not its Nakshatra: in the
# Avakahada Chakra the water signs are Brahmin, fire Kshatriya, earth Vaishya
# and air Shudra (the convention Indian kundli software prints). The
# per-Nakshatra caste table is a different, Kuta-matching attribute.
SIGN_VARNA: Final[dict[str, str]] = {
    "Cancer": "Brahmin", "Scorpio": "Brahmin", "Pisces": "Brahmin",
    "Aries": "Kshatriya", "Leo": "Kshatriya", "Sagittarius": "Kshatriya",
    "Taurus": "Vaishya", "Virgo": "Vaishya", "Capricorn": "Vaishya",
    "Gemini": "Shudra", "Libra": "Shudra", "Aquarius": "Shudra",
}


def compute_avakahada_chakra(nakshatra_name: str, moon_sign: str) -> dict:
    """Return the Avakahada Chakra attributes for the natal Moon.

    The Avakahada Chakra is a compact Vedic fingerprint of the natal Moon's
    lunar mansion. It is used by Module 5 (Jyotish) to ground the reading in
    concrete, traditional attributes rather than letting the model guess them.
    Gana, Yoni and Nadi follow the Nakshatra; Varna follows the sidereal
    sign (`moon_sign`).
    """
    if nakshatra_name not in NAKSHATRA_NAMES:
        raise ValueError(f"Unknown Nakshatra: {nakshatra_name!r}")
    if moon_sign not in SIGN_VARNA:
        raise ValueError(f"Unknown sign: {moon_sign!r}")

    return {
        "nakshatra": nakshatra_name,
        "gana": NAKSHATRA_GANA[nakshatra_name],
        "yoni": NAKSHATRA_YONI[nakshatra_name],
        "nadi": NAKSHATRA_NADI[nakshatra_name],
        "varna": SIGN_VARNA[moon_sign],
    }


def _order_from(lord: str) -> list[str]:
    """Return the Vimshottari lord order cycled to start at ``lord``."""
    start = VIMSHOTTARI_ORDER.index(lord)
    return [VIMSHOTTARI_ORDER[(start + i) % 9] for i in range(9)]


def birth_period(moon_sidereal_longitude: float) -> tuple[int, float]:
    """The nakshatra of the natal Moon (0..26) and how many years of its lord's period are over at birth."""
    normalized = moon_sidereal_longitude % 360.0
    index = int(normalized // NAKSHATRA_DEGREES) % 27
    whole = VIMSHOTTARI_YEARS[VIMSHOTTARI_ORDER[index % 9]]
    return index, (normalized % NAKSHATRA_DEGREES) / NAKSHATRA_DEGREES * whole


def dasha_course(lord: str, elapsed_years: float, lifespan_years: float = 100.0) -> list[dict]:
    """The Mahadashas that begin up to `lifespan_years` after the birth, each with its nine Antardashas.

    Everything is in Dasha years from the beginning of the period the birth fell
    in, so the birth itself stands at `elapsed_years`. There are no dates here:
    `dasha_date` turns a year into one, once, at the very end. Adding each period
    to the date of the one before drops a part of a day at every step. The report
    did that until 1.4.3: its Mahadashas began up to four days early, its
    Antardashas up to nine, and days were missing before the next Mahadasha.
    """
    course: list[dict] = []
    begins = 0.0
    for maha in cycle(_order_from(lord)):
        if begins - elapsed_years >= lifespan_years:
            break
        years = VIMSHOTTARI_YEARS[maha]
        antardashas, at = [], begins
        for antar in _order_from(maha):
            until = at + years * VIMSHOTTARI_YEARS[antar] / VIMSHOTTARI_TOTAL_YEARS
            antardashas.append({"lord": antar, "begins": at, "ends": until})
            at = until
        antardashas[-1]["ends"] = begins + years
        course.append({"lord": maha, "begins": begins, "ends": begins + years, "antardashas": antardashas})
        begins += years
    return course


def dasha_date(birth: datetime, years: float) -> date:
    """The date `years` Dasha years after the moment of `birth`, on the calendar of its time zone."""
    moment = birth.astimezone(timezone.utc) + timedelta(days=years * DAYS_PER_YEAR)
    return moment.astimezone(birth.tzinfo).date()


def compute_vimshottari_dasha(
    moon_sidereal_longitude: float,
    birth_dt: datetime,
    reference_date: date | None = None,
    *,
    lifespan_years: float = 100.0,
) -> dict:
    """Compute the Vimshottari Dasha timeline from the natal Moon.

    Args:
        moon_sidereal_longitude: Sidereal (Lahiri) longitude of the Moon in degrees.
        birth_dt: Moment of birth with its time zone. The dates are the ones of
            that zone: pass the clock of the birth place, not UTC.
        reference_date: Date at which to report the active period. Defaults to
            today; a date before the birth counts as the day of birth.
        lifespan_years: How far ahead to project the Mahadasha sequence.

    Returns:
        Dictionary matching the ``VimshottariDasha`` schema. What ended before the
        birth is left out, and the period under way at birth starts on that day.
    """
    if birth_dt.tzinfo is None:
        raise ValueError("the birth needs a time zone")
    birth_date = birth_dt.date()
    nak_index, elapsed = birth_period(moon_sidereal_longitude)
    birth_lord = VIMSHOTTARI_ORDER[nak_index % 9]
    # Not `whole - elapsed`: the fourth decimal is often a tie, and the same sum in
    # another order would move it.
    fraction_elapsed = (moon_sidereal_longitude % 360.0 - nak_index * NAKSHATRA_DEGREES) / NAKSHATRA_DEGREES
    balance_years = (1.0 - fraction_elapsed) * VIMSHOTTARI_YEARS[birth_lord]

    def dated(period: dict) -> dict:
        start, end = (dasha_date(birth_dt, period[edge] - elapsed) for edge in ("begins", "ends"))
        return {"lord": period["lord"], "start": start, "end": end}

    timeline = [
        {**dated(maha), "antardashas": [dated(a) for a in maha["antardashas"] if a["ends"] > elapsed]}
        for maha in dasha_course(birth_lord, elapsed, lifespan_years)
    ]
    timeline[0]["start"] = timeline[0]["antardashas"][0]["start"] = birth_date

    return {
        "moon_nakshatra": NAKSHATRA_NAMES[nak_index],
        "moon_nakshatra_lord": birth_lord,
        "balance_at_birth": {
            "lord": birth_lord,
            "years_remaining": round(balance_years, 4),
        },
        "current": _find_current(timeline, max(resolve_reference_date(reference_date), birth_date)),
        "timeline": timeline,
    }


def _find_current(mahadashas: list[dict], reference_date: date) -> dict:
    """Return the Mahadasha (with only its active Antardasha) at a given date."""
    for maha in mahadashas:
        if maha["start"] <= reference_date < maha["end"]:
            active_antar = [
                a for a in maha["antardashas"]
                if a["start"] <= reference_date < a["end"]
            ]
            return {
                "lord": maha["lord"],
                "start": maha["start"],
                "end": maha["end"],
                "antardashas": active_antar,
            }
    # Reference date beyond the projected horizon: return the last Mahadasha.
    last = mahadashas[-1]
    return {
        "lord": last["lord"],
        "start": last["start"],
        "end": last["end"],
        "antardashas": [],
    }
