"""Contract fixtures (``abtal.sports.testkit``): two saved UIPM pages and what they must parse into.

- The past-events list for pentathlon from 1 March to 31 May 2026, first page: the events worth
  reading and the next page. Skipped: the U17 and U15 championships and a para-tetrathlon event.
- The Cairo World Cup of April 2026, with four of its eleven results tables (men's qualification
  A, semi-final A and final; the women's final). Its 15 Egyptian rows below were checked by hand
  against the tables: positions, names, totals, and each discipline's points, wins and times.

See ``pages/README.md`` for where the excerpts come from.
"""

from datetime import UTC, date, datetime
from importlib.resources import files

from abtal.sports.contracts import (
    AthleteIn,
    CompetitionLevel,
    EventIn,
    EventRound,
    FetchTask,
    RawDocument,
    StagedResultIn,
)
from abtal.sports.testkit import ParseCase, SourceFixtures
from abtal_source_uipm import SITE, past_events_url

_PAGES = files(__package__).joinpath("pages")
_FETCHED = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)

LIST_URL = (
    f"{SITE}/past-events?field_subsport=Pentathlon"
    "&field_start_end_date_value%5Bdate%5D=01%20Mar%202026"
    "&field_start_end_date_value2%5Bdate%5D=31%20May%202026"
)
SPRING_2026 = RawDocument(
    url=LIST_URL,
    status=200,
    content_type="text/html; charset=utf-8",
    body=_PAGES.joinpath("past-events.2026-03-01.2026-05-31.excerpt.html").read_bytes(),
    fetched_at=_FETCHED,
)
CAIRO_URL = f"{SITE}/event/uipm-2026-pentathlon-world-cup-1"
CAIRO_2026 = RawDocument(
    url=CAIRO_URL,
    status=200,
    content_type="text/html; charset=utf-8",
    body=_PAGES.joinpath("uipm-2026-pentathlon-world-cup-1.excerpt.html").read_bytes(),
    fetched_at=_FETCHED,
)


def _event(slug: str) -> FetchTask:
    return FetchTask(f"{SITE}/event/{slug}", "event", external_id=slug)


_LINKS = (
    _event("polish-open-championships-u19"),
    _event("uipm-2026-pentathlon-world-cup-0"),
    _event("2026-ampc-u19-asian-championships-0"),
    _event("2026-european-cup-junior-u19-u17-u15"),
    _event("2026-south-american-u19-championships"),
    _event("uipm-2026-pentathlon-world-cup-1"),
    FetchTask(f"{LIST_URL}&page=1", "past-events"),
)

_ROUNDS = {
    "qualifications-a": EventRound.HEAT,
    "semi-final-a": EventRound.SEMI,
    "final": EventRound.FINAL,
}

type _Row = tuple[
    str, str, int, str, str, int, tuple[int, int], tuple[int, int], tuple[int, int], tuple[int, int]
]


# (category, session, position, athlete page, name, total, fencing pts and wins,
#  obstacle pts and time, swimming pts and time, laser run pts and time): in page order.
_ROWS: tuple[_Row, ...] = (
    ("senior_men", "qualifications-a", 2, "moutaz-mohamed-0", "Moutaz Mohamed", 1585,
     (220, 19), (367, 26_080), (327, 54_750), (671, 629_930)),
    ("senior_men", "qualifications-a", 4, "moustafa-abouamer", "Moustafa Abouamer", 1560,
     (210, 17), (380, 21_790), (314, 57_350), (656, 644_750)),
    ("senior_men", "qualifications-a", 26, "ziad-hetta", "Ziad Hetta", 1502,
     (210, 17), (365, 26_820), (281, 63_830), (646, 654_520)),
    ("senior_men", "qualifications-a", 27, "mohamed-adel-elgendy", "Mohamed Adel Elgendy", 1492,
     (210, 17), (307, 46_210), (311, 57_940), (664, 636_680)),
    ("senior_men", "semi-final-a", 1, "moutaz-mohamed-0", "Moutaz Mohamed", 1561,
     (210, 16), (371, 24_980), (325, 55_130), (655, 645_970)),
    ("senior_men", "semi-final-a", 5, "moustafa-abouamer", "Moustafa Abouamer", 1547,
     (204, 14), (381, 21_390), (309, 58_250), (653, 647_610)),
    ("senior_men", "semi-final-a", 14, "ahmed-abdelhamed", "Ahmed Abdelhamed", 1517,
     (224, 18), (364, 27_130), (297, 60_610), (632, 668_840)),
    ("senior_men", "final", 1, "moutaz-mohamed-0", "Moutaz Mohamed", 1608,
     (208, 16), (373, 24_040), (327, 54_740), (700, 600_230)),
    ("senior_men", "final", 9, "moustafa-abouamer", "Moustafa Abouamer", 1565,
     (206, 14), (383, 20_860), (305, 59_100), (671, 629_360)),
    ("senior_men", "final", 11, "mohamed-el-ashqar", "Mohamed El Ashqar", 1564,
     (210, 18), (383, 20_800), (327, 54_700), (644, 656_480)),
    ("senior_men", "final", 12, "mohamed-hassan-1", "Mohamed Hassan", 1558,
     (216, 21), (378, 22_550), (305, 59_040), (659, 641_870)),
    ("senior_women", "final", 8, "ganah-elgindy", "Ganah Elgindy", 1431,
     (228, 20), (337, 36_090), (254, 69_260), (612, 688_610)),
    ("senior_women", "final", 11, "zeina-amer", "Zeina Amer", 1427,
     (212, 17), (353, 30_800), (268, 66_400), (594, 706_910)),
    ("senior_women", "final", 14, "jana-attia", "Jana Attia", 1410,
     (236, 20), (347, 32_780), (272, 65_600), (555, 745_420)),
    ("senior_women", "final", 16, "salma-abdelmaksoud", "Salma Abdelmaksoud", 1396,
     (230, 20), (313, 44_190), (286, 62_940), (567, 733_710)),
)  # fmt: skip


def _expected(row: _Row) -> StagedResultIn:
    category, session, position, athlete, name, total, fencing, obstacle, swimming, laser_run = row
    return StagedResultIn(
        external_key=f"uipm:uipm-2026-pentathlon-world-cup-1:{category}:{session}:{athlete}",
        source_url=CAIRO_URL,
        event=EventIn(
            competition_name_en="UIPM 2026 Pentathlon World Cup, Cairo",
            event_date=date(2026, 4, 8),
            discipline="individual",
            category=category,
            city="Cairo",
            country="EGY",
            competition_level=CompetitionLevel.WORLD,
            round=_ROUNDS[session],
        ),
        athlete=AthleteIn(name_en=name, nation="EGY", external_id=f"uipm:{athlete}"),
        rank=position,
        payload={
            "status": "ok",
            "total_points": total,
            "fencing": {"points": fencing[0], "victories": fencing[1]},
            "obstacle": {"points": obstacle[0], "time_ms": obstacle[1]},
            "swimming": {"points": swimming[0], "time_ms": swimming[1]},
            "laser_run": {"points": laser_run[0], "time_ms": laser_run[1]},
        },
        schema_version=3,
    )


FIXTURES = SourceFixtures(
    source="uipm",
    since=date(2026, 3, 1),
    until=date(2026, 5, 31),
    pages={past_events_url(date(2026, 3, 1), date(2026, 5, 31)): SPRING_2026},
    parse_cases=(
        ParseCase("the past-events list, spring 2026", SPRING_2026, _LINKS),
        ParseCase(
            "the Cairo World Cup, April 2026",
            CAIRO_2026,
            tuple(_expected(row) for row in _ROWS),
        ),
    ),
)
