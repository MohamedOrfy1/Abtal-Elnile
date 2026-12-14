"""The athletes and competitions domain rules, without a database."""

from datetime import date
from uuid import UUID

import pytest

from abtal.modules.athletes.domain import (
    GOVERNORATES,
    Affiliation,
    AthleteNames,
    InvalidAthleteError,
    NameLang,
    OrganizationType,
    base_slug,
    check_birth_date,
    check_country,
    check_governorate,
    check_names,
    check_period,
)
from abtal.modules.competitions.domain import (
    Competition,
    CompetitionLevel,
    InvalidCompetitionError,
    NewCompetition,
    check_event_date,
    check_new_competition,
)

pytestmark = pytest.mark.unit

TODAY = date(2026, 12, 10)
ATHLETE_ID = UUID("0193f1c2-7b4e-7a10-9c3d-2f5e8a1b6c70")


def test_full_names_need_both_given_and_family_name() -> None:
    names = AthleteNames(given_ar="مريم", family_ar="عادل", given_en="Mariam")

    assert names.full_ar == "مريم عادل"
    assert names.full_en is None
    assert names.full_names() == [("مريم عادل", NameLang.AR)]


def test_names_are_cleaned_of_extra_spaces_and_blank_parts() -> None:
    cleaned = AthleteNames("  مريم ", "عادل", " Mariam  Nour ", "   ").cleaned()

    assert cleaned == AthleteNames("مريم", "عادل", "Mariam Nour", None)


def test_an_athlete_needs_a_full_name_in_one_language() -> None:
    check_names(AthleteNames(given_en="Mariam", family_en="Adel"))
    with pytest.raises(InvalidAthleteError, match="names"):
        check_names(AthleteNames(given_en="Mariam", family_ar="عادل"))


def test_slugs_come_from_the_english_name_or_the_id() -> None:
    assert (
        base_slug(AthleteNames(given_en="Ziad", family_en="El-Sissy"), ATHLETE_ID)
        == "ziad-el-sissy"
    )
    assert base_slug(AthleteNames("زياد", "السيسي"), ATHLETE_ID) == "athlete-8a1b6c70"


@pytest.mark.parametrize("birth_date", [date(1899, 12, 31), date(2026, 12, 11)])
def test_implausible_birth_dates(birth_date: date) -> None:
    with pytest.raises(InvalidAthleteError, match="birth_date"):
        check_birth_date(birth_date, TODAY)


def test_plausible_or_missing_birth_dates() -> None:
    check_birth_date(None, TODAY)
    check_birth_date(TODAY, TODAY)


def test_governorates_are_the_27_keys() -> None:
    assert len(GOVERNORATES) == 27
    check_governorate("kafr_el_sheikh")
    check_governorate(None)
    with pytest.raises(InvalidAthleteError, match="governorate"):
        check_governorate("Kafr El Sheikh")


def test_periods_and_country_codes() -> None:
    check_period(date(2020, 1, 1), None)
    with pytest.raises(InvalidAthleteError, match="valid_to"):
        check_period(date(2020, 1, 1), date(2020, 1, 1))
    check_country("EGY")
    for bad in ("EG", "egy", "EG1"):
        with pytest.raises(InvalidAthleteError, match="country"):
            check_country(bad)


def _competition(start: date, end: date) -> Competition:
    return Competition(
        ATHLETE_ID, "squash", None, "Open", CompetitionLevel.NATIONAL, start, end, None, "EGY"
    )


def test_events_fall_within_their_competition() -> None:
    open_ = _competition(date(2026, 3, 1), date(2026, 3, 5))

    check_event_date(open_, date(2026, 3, 1))
    check_event_date(open_, date(2026, 3, 5))
    with pytest.raises(InvalidCompetitionError, match="outside the competition"):
        check_event_date(open_, date(2026, 3, 6))


def test_a_one_day_competition_is_fine() -> None:
    check_new_competition(
        NewCompetition("squash", "Open", CompetitionLevel.LOCAL, date(2026, 1, 1), date(2026, 1, 1))
    )


# ---------------------------------------------------------------- merging


def test_a_merge_fills_a_language_the_survivor_lacks() -> None:
    survivor = AthleteNames(given_en="Farida", family_en="Osman")
    duplicate = AthleteNames("فريدة", "عثمان", "Fareeda", "Osman")

    assert survivor.filled_from(duplicate) == AthleteNames("فريدة", "عثمان", "Farida", "Osman")
    assert duplicate.filled_from(survivor) == duplicate  # nothing lacking: nothing taken


def _club(start: date, end: date | None, sport: str = "swimming") -> Affiliation:
    return Affiliation(ATHLETE_ID, ATHLETE_ID, ATHLETE_ID, OrganizationType.CLUB, sport, start, end)


@pytest.mark.parametrize(
    ("other", "clashes"),
    [
        (_club(date(2020, 1, 1), date(2022, 1, 1)), True),  # overlaps
        (_club(date(2023, 1, 1), None), True),  # both current
        (_club(date(2015, 1, 1), date(2021, 1, 1)), False),  # ends the day ours starts
        (_club(date(2020, 1, 1), None, sport="fencing"), False),  # another sport
    ],
)
def test_two_clubs_at_once_for_one_sport_clash(other: Affiliation, clashes: bool) -> None:
    ours = _club(date(2021, 1, 1), None)

    assert ours.clashes_with(other) is clashes
    assert other.clashes_with(ours) is clashes
