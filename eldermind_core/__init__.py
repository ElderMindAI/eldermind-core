"""Eldermind Core — deterministic esoteric calculation engine.

Pure computation only: no LLM calls, no database, no HTTP framework, no PDF
rendering. Everything here is a function of its arguments, which is what makes
the results cacheable and the API contract testable.

Consumers:
  * `Backend Calculator Engine` — the report product
  * `eldermind-astro-api`      — the public REST + MCP service

`ENGINE_VERSION` is part of every cache key and is returned in the
`X-Engine-Version` response header. Bump it whenever a change moves a number.
"""

from __future__ import annotations

__version__ = "1.0.0"

#: Version of the calculation semantics, not of the packaging. Two builds with
#: the same ENGINE_VERSION must produce byte-identical results for identical
#: inputs — the golden tests enforce this.
#: 1.0.1 (2026-10-23): BaZi Ten Gods derived from the five-element cycles —
#: the old hand-written table had 32 of 100 cells wrong.
#: 1.0.2 (2026-10-29): Da Yun starts from the pillar next to the month pillar
#: (it repeated the month pillar, shifting every decade by one) and its
#: starting age comes from the Jie solar terms instead of a 3/4-year guess.
#: 1.0.3 (2026-11-02): Avakahada Varna from the Moon's sidereal sign (water
#: Brahmin, fire Kshatriya, earth Vaishya, air Shudra), not a per-Nakshatra table.
#: 1.0.4 (2026-11-02): facts the report used to leave to the model — Nakshatra,
#: pada and lord of every Vedic body (Ketu added), houses from the Lagna and the
#: Moon, drishti, yogas and doshas with their conditions, the panchanga, every
#: Sade-Sati window of the life, Da Yun calendar years, and the bridges of a
#: split Human Design definition. No existing number moved.
#: 1.0.5 (2026-11-02): transit windows dated at the minute of each pass instead
#: of the noon of the nearest day in orb (a hit past the end of the scan was
#: clamped to its last day, one before the start to its first), every pass of a
#: retrograde loop listed, stations short of the degree marked `exact: false`,
#: one ingress per sign entered; aspects of the transits in force on the
#: reference day and the Jupiter/Saturn returns (`services/transits.py`);
#: navamsa sign of every pada, natal house of every draconic point.
#: 1.0.7 (2026-11-17): BaZi year pillar from Li Chun (the Sun at 315°, to the
#: moment in UT) instead of the Chinese New Year, which put it out of step with
#: the month pillar for births between the two; the Da Yun direction, element
#: count and Useful God follow the corrected year. The whole-day variants use
#: the same function (`bazi.four_pillars`).
#: 1.0.8 (2026-11-17): BaZi month pillar from the Jie to the moment in UT
#: (the Sun at 315° + 30°k), its stem by 五虎遁 from the year stem. cnlunar
#: opened the month at local midnight of the Beijing date of the Jie: for
#: births in Poland up to ~18 h early or ~7 h late, about 1% of all births.
#: The Da Yun pillars, which step from the month pillar, follow it.
#: 1.1.0 (2026-11-27): the full Matrix of Destiny — `octagram` (8 vertices,
#: two inner points per ray), `heart_points`, `love_money`, the 0-80 `age_ring`
#: (64 points every 1.25 years by recursive midpoint), `current_point` and
#: `next_point`. `timeline.decades` now reads the ring vertex reached at each
#: age (20 top, 30 top-right, 40 right, 50 bottom-right, 60 bottom); it used
#: to map right/bottom/left/center/top, which no standard chart does — every
#: decade value moves. `lines.relationship` is kept unchanged but deprecated
#: in favour of `love_money` (listed under `matrix.deprecated`).
#: Also in 1.1.0 (2026-11-28, before any deploy): Gene Keys EQ comes from the
#: Personality (natal) Mars and Core Wound/Vocation from the Design
#: (pre-natal) Mars, as the Gene Keys FAQ lists them; the two sources were
#: swapped, so EQ and Core/Vocation exchange their key.line for everyone
#: whose two Mars differ. The other nine spheres are unchanged.
#: Also in 1.1.0 (2026-11-28, before any deploy): the draconic
#: `degree_in_sign` is truncated instead of rounded, so 29°40' Capricorn is
#: "Capricorn 29°" (it was "Capricorn 0°") and 8°40' is 8° (it was 9°);
#: the sign and `draconic_longitude` are unchanged. The `detail="summary"`
#: projection shows the draconic Sun and Moon at their real position in the
#: sign, from `draconic_longitude`, truncated to hundredths ("Capricorn
#: 29.67°"); it used to print the whole degree as "29.00°".
#: 1.2.0 (2026-12-27): Matrix of Destiny — `destinies` (sky, earth, personal,
#: male, female, social, spiritual, planetary) and the `chakras` table (seven
#: rows and column totals); new function `compute_couple_matrix` for two
#: people. No existing number moved.
#: 1.2.1 (2026-12-28): year windows for a birth day without an hour —
#: `exact_from` is the first day the aspect is exact to some moment of the
#: birth day. It was the middle between the found moment and the last sample
#: before the stretch: days late, for a slow planet up to seven weeks, and for
#: a stretch shorter than a day sometimes one day early.
#: `exact_to` and every window with a known birth time are unchanged.
#: Also in 1.2.1 (2026-12-28, before any deploy): the year windows look at
#: Mercury every 12 hours instead of every noon, so a conjunction that begins
#: and ends between two noons is found (about 1 in 170 was lost).
#: 1.3.0 was never released: the diagonals written under that number came in 1.4.2.
#: 1.4.0 (2026-12-28): BaZi day and hour pillars from the true solar time of
#: the birth place (UT, longitude, equation of time), the day changing at 23:00
#: of that time; they followed the wall clock, summer hour included. Without a
#: place: standard time. In Poland this moves the hour pillar for 23% of the
#: moments of 1950-2025 and the day pillar, so the Day Master, for 2%. The year,
#: the month and the pillars, direction and starting age of Da Yun do not move.
#: New field `pillar_time`: the time used and its kind. Day and hour are now
#: counted directly instead of through cnlunar (same results; cnlunar failed on
#: dates after 2100).
#: 1.4.1 (2026-12-28): Avakahada Nadi of Purva Bhadrapada (Vata, was Pitta) and
#: Uttara Bhadrapada (Pitta, was Kapha), the classical nine nakshatras to each
#: nadi. Moves `nadi` for a Moon in one of these two, about 7% of births.
#: 1.4.2 (2026-12-29): Matrix of Destiny — the inner points of the four
#: diagonal rays (`octagram.top_left`, `top_right`, `bottom_right`,
#: `bottom_left`: `in1` and `in2`) are counted from the ancestral center (the
#: sum of the four diagonal vertices) instead of `center`, as the author of
#: the method does. They move for 89.5% of birth dates. The ancestral center
#: is a new field, `ancestral_center`. Vertices, straight rays, karmic tail,
#: heart, love and money, destinies, chakras and the age ring are unchanged.
#: 1.4.3 (2026-12-29): Matrix of Destiny — the names of two arcana change
#: places: 8 is "Sprawiedliwość" (Justice) and 11 "Siła" (Strength), as in the
#: sources of the method; they were the other way round. No number moves. The
#: tarot deck of the Decan Card keeps VIII Strength and XI Justice
#: (`decan_constants.py`): that is the numbering of the cards.
#: 1.4.4 (2026-12-29): Vimshottari — the periods are counted from the moment
#: of birth and turned into dates once, at the end, on the calendar of the birth
#: place. Each one used to be added to the date of the one before, in UT, which
#: dropped a part of a day at every step. Nearly all dates move later: ends of
#: Mahadashas by up to 5 days, starts of Antardashas by up to 10; a few come a day
#: or two earlier. The 3-5 days without an Antardasha before the end of every
#: Mahadasha are gone. The Antardasha under way at birth, and `current` while it
#: is in the first Mahadasha, start on the birth date instead of before it. Lords,
#: their order and `years_remaining` do not move. The calculator (`vedic_chart`)
#: counted like this from the start; both now use `dasha_course`.
ENGINE_VERSION = "1.4.4"

__all__ = ["ENGINE_VERSION", "__version__"]
