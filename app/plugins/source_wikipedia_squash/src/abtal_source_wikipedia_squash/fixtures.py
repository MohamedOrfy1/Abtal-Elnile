"""Contract fixtures (``abtal.sports.testkit``): a saved season page and what it must parse into.

The page is the December 2025 calendar of "2025–26 PSA Squash Tour", unchanged (see
``pages/README.md`` for its license). Its 23 Egyptian placings below were checked by hand against
the table: names, flags, columns, dates and draws.
"""

from datetime import UTC, date, datetime
from importlib.resources import files

from abtal.sports.contracts import (
    AthleteIn,
    CompetitionLevel,
    EventIn,
    EventRound,
    RawDocument,
    StagedResultIn,
)
from abtal.sports.testkit import ParseCase, SourceFixtures
from abtal_source_wikipedia_squash import season_url

PAGE_URL = season_url(2025)
REVISION = (
    "https://en.wikipedia.org/w/index.php?title=2025%E2%80%9326_PSA_Squash_Tour&oldid=1388677315"
)
DECEMBER_2025 = RawDocument(
    url=PAGE_URL,
    status=200,
    content_type="text/html; charset=utf-8",
    body=files(__package__).joinpath("pages", "2025-26_PSA_Squash_Tour.december.html").read_bytes(),
    fetched_at=datetime(2026, 12, 10, 9, 0, tzinfo=UTC),
)

# The draws: their article (the tournament's reference), name, last day and place.
_DRAWS = {
    "HCL-SRFI_India_Tour": ("HCL Squash Indian Tour #4", date(2025, 12, 5), "Chennai", "India"),
    "Hong_Kong_Open_(squash)": (
        "Milwaukee Hong Kong Open",
        date(2025, 12, 7),
        "Hong Kong",
        "China",
    ),
    "Madeira_International": ("Madeira International", date(2025, 12, 7), "Caniço", "Portugal"),
    "Fountain_Tire_ESC_Winter_Open": (
        "Fountain Tire ESC Winter Open",
        date(2025, 12, 7),
        "Edmonton",
        "Canada",
    ),
    "Charlotte_Squash_Club_Challenger": (
        "Charlotte Squash Club Challenger",
        date(2025, 12, 7),
        "Charlotte",
        "United States",
    ),
    "Effat_&_Hafez_Cairo_Int._Squash_Base_2": (
        "Effat & Hafez Cairo Int. Squash Base 2",
        date(2025, 12, 31),
        "Nasr City",
        "Egypt",
    ),
}
_RANKS = {"W": 1, "F": 2, "SF": 3, "QF": 5}
# Each draw's tier, as its tournament cell names it ("Men: Challenger 15").
_TIERS = {
    ("HCL-SRFI_India_Tour", "senior_men"): "challenger_15",
    ("HCL-SRFI_India_Tour", "senior_women"): "challenger_15",
    ("Hong_Kong_Open_(squash)", "senior_men"): "platinum",
    ("Hong_Kong_Open_(squash)", "senior_women"): "platinum",
    ("Madeira_International", "senior_women"): "challenger_6",
    ("Fountain_Tire_ESC_Winter_Open", "senior_women"): "challenger_6",
    ("Charlotte_Squash_Club_Challenger", "senior_men"): "challenger_3",
    ("Effat_&_Hafez_Cairo_Int._Squash_Base_2", "senior_men"): "challenger_9",
}

# (draw, category, placement, name, article): in page order. No article: a red link or plain text.
_PLACINGS = (
    ("HCL-SRFI_India_Tour", "senior_men", "F", "Adam Hawal", None),
    ("HCL-SRFI_India_Tour", "senior_men", "QF", "Ibrahim Elkabbani", "Ibrahim_Elkabbani"),
    ("HCL-SRFI_India_Tour", "senior_women", "QF", "Nardine Garas", "Nardine_Garas"),
    ("Hong_Kong_Open_(squash)", "senior_men", "W", "Mostafa Asal", "Mostafa_Asal"),
    ("Hong_Kong_Open_(squash)", "senior_men", "F", "Youssef Ibrahim", "Youssef_Ibrahim"),
    ("Hong_Kong_Open_(squash)", "senior_men", "QF", "Marwan El Shorbagy", "Marwan_El_Shorbagy"),
    ("Hong_Kong_Open_(squash)", "senior_women", "W", "Nour El Sherbini", "Nour_El_Sherbini"),
    ("Hong_Kong_Open_(squash)", "senior_women", "SF", "Hania El Hammamy", "Hania_El_Hammamy"),
    ("Hong_Kong_Open_(squash)", "senior_women", "QF", "Amina Orfi", "Amina_Orfi"),
    ("Madeira_International", "senior_women", "W", "Farida Walid", None),
    ("Madeira_International", "senior_women", "F", "Menna Walid", None),
    ("Madeira_International", "senior_women", "SF", "Rana Ismail", "Rana_Ismail"),
    ("Fountain_Tire_ESC_Winter_Open", "senior_women", "QF", "Rouqaia Othman", None),
    ("Charlotte_Squash_Club_Challenger", "senior_men", "W", "Ali El Toukhy", None),
    ("Charlotte_Squash_Club_Challenger", "senior_men", "SF", "Mohamed Nawar", None),
    ("Charlotte_Squash_Club_Challenger", "senior_men", "QF", "Abdelaziz Hegazy", None),
    ("Effat_&_Hafez_Cairo_Int._Squash_Base_2", "senior_men", "W", "Yassin Shohdy", None),
    ("Effat_&_Hafez_Cairo_Int._Squash_Base_2", "senior_men", "F", "Ziad Ibrahim", None),
    ("Effat_&_Hafez_Cairo_Int._Squash_Base_2", "senior_men", "SF", "Marwan Assal", None),
    ("Effat_&_Hafez_Cairo_Int._Squash_Base_2", "senior_men", "SF", "Seif Tamer", None),
    ("Effat_&_Hafez_Cairo_Int._Squash_Base_2", "senior_men", "QF", "Eiad Daoud", None),
    ("Effat_&_Hafez_Cairo_Int._Squash_Base_2", "senior_men", "QF", "Marwan Tamer", None),
    ("Effat_&_Hafez_Cairo_Int._Squash_Base_2", "senior_men", "QF", "Aly Ezzat", None),
)


def _expected(
    draw: str, category: str, placement: str, name: str, article: str | None
) -> StagedResultIn:
    competition, last_day, city, country = _DRAWS[draw]
    athlete_ref = article or name.replace(" ", "_")
    return StagedResultIn(
        external_key=f"wikipedia_squash:{last_day.isoformat()}:{draw}:{category}:{athlete_ref}",
        source_url=REVISION,
        event=EventIn(
            competition_name_en=competition,
            event_date=last_day,
            discipline="singles",
            category=category,
            city=city,
            country=country,
            competition_level=CompetitionLevel.WORLD,
            round=EventRound.DRAW,
        ),
        athlete=AthleteIn(
            name_en=name, nation="EGY", external_id=f"enwiki:{article}" if article else None
        ),
        rank=_RANKS[placement],
        payload={"placement_round": placement, "tier": _TIERS[draw, category]},
        schema_version=2,
    )


FIXTURES = SourceFixtures(
    source="wikipedia_squash",
    since=date(2025, 8, 1),
    until=date(2026, 7, 31),  # the 2025–26 season: one page
    pages={PAGE_URL: DECEMBER_2025},
    parse_cases=(
        ParseCase(
            "the December 2025 calendar",
            DECEMBER_2025,
            tuple(_expected(*placing) for placing in _PLACINGS),
        ),
    ),
)
