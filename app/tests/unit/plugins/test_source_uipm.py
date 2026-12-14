"""The UIPM source's parts the saved pages don't reach: eliminations, non-finishers, other
layouts, names written family-first, age groups from tabs and titles, and the plan's window."""

from datetime import UTC, date, datetime

import pytest

from abtal.sports.contracts import EventRound, FetchTask, RawDocument, StagedResultIn
from abtal.sports.registry import load_registry
from abtal_source_uipm import FIRST_DAY, SITE, plugin
from abtal_source_uipm.event_page import category_of, display_name, milliseconds, round_of
from abtal_source_uipm.past_events import worth_reading

pytestmark = pytest.mark.unit

HEADER = """
<article class="uipm-highlighted-event"><h1>{title}</h1>
<div class="field--name-field-city"><div class="field__item">Cairo</div></div>
<div class="field--name-field-location"><div class="field__item">EGY</div></div>
<time datetime="2026-04-08T00:00:00+00:00">08 Apr 2026</time></article>
"""
TABLE = """
<div class="table-wrapper" data-id="{tab}"><table><thead><tr>
<th>Pos</th><th>Name</th><th>Nation</th><th>Total</th><th colspan="3">Fencing</th>
<th colspan="3">{second}</th><th colspan="3">Swimming</th><th colspan="4">Laser Run</th>
<th>HCP</th><th>PWR PTS</th></tr></thead><tbody>
<tr><td colspan="4"></td><td>pts</td><td>pos</td><td>wins</td><td>pts</td><td>pos</td><td>time</td>
<td>pts</td><td>pos</td><td>time</td><td>pts</td><td>pos</td><td>time</td><td>SR</td><td></td>
<td></td></tr>
{rows}
</tbody></table></div>
"""


def row(pos: str, name: str, flag: str, total: str, obstacle: tuple[str, str, str]) -> str:
    cells = [
        pos,
        f'<a href="/athlete/{name.lower().replace(" ", "-")}">{name}</a>',
        f'<div class="flag-icon flag-iso2-h15-{flag}"></div><span>Nation</span>',
        total,
        "220", "3", "19",
        *obstacle,
        "327", "3", "00:54.75",
        "671", "1", "10:29.93",
        "", "7", "60",
    ]  # fmt: skip
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


def page(*rows: str, title: str = "UIPM 2026 Pentathlon World Cup", tab: str = "Men|Final",
         second: str = "Obstacle") -> RawDocument:  # fmt: skip
    html = HEADER.format(title=title) + TABLE.format(tab=tab, second=second, rows="".join(rows))
    return RawDocument(
        f"{SITE}/event/test-event",
        200,
        "text/html",
        html.encode(),
        datetime(2026, 4, 9, tzinfo=UTC),
    )


def parsed(doc: RawDocument) -> list[StagedResultIn]:
    items = list(plugin.parse(doc))
    assert all(isinstance(item, StagedResultIn) for item in items)
    return [item for item in items if isinstance(item, StagedResultIn)]


SPORT = load_registry().sport("pentathlon")


def test_an_eliminated_discipline_scores_nothing_and_the_result_still_adds_up() -> None:
    [result] = parsed(page(row("36", "SAMY Ali", "eg", "1218", ("EL", "EL", "00:00.00"))))

    assert result.payload["obstacle"] == {"points": 0, "status": "eliminated"}
    assert result.payload["status"] == "ok"
    assert SPORT.validate(result.payload, result.schema_version, "individual") == []


def test_a_non_finisher_has_its_status_and_no_rank() -> None:
    [result] = parsed(page(row("DNF", "SAMY Ali", "eg", "", ("367", "10", "00:26.08"))))

    assert (result.rank, result.payload["status"], result.payload["total_points"]) == (
        None,
        "dnf",
        0,
    )


def test_only_egyptians_are_staged() -> None:
    assert parsed(page(row("1", "BELAUD Valentin", "fr", "1592", ("368", "9", "00:25.95")))) == []


def test_the_riding_format_is_schema_v2() -> None:
    [result] = parsed(page(row("1", "SAMY Ali", "eg", "1585", ("300", "1", "")), second="Riding"))

    assert result.schema_version == 2
    assert result.payload["riding"] == {"points": 300}


def test_a_layout_without_a_known_format_is_skipped() -> None:
    assert (
        parsed(page(row("1", "SAMY Ali", "eg", "1585", ("10", "1", "")), second="Shooting")) == []
    )


@pytest.mark.parametrize(
    "tab", ["Mixed Relay|Final", "Men Relay|Final", "Men|Ranking Round", "Seniors|Final"]
)
def test_relays_unknown_rounds_and_tabs_without_a_gender_are_skipped(tab: str) -> None:
    assert parsed(page(row("1", "SAMY Ali", "eg", "1585", ("367", "1", "")), tab=tab)) == []


def test_a_page_without_an_event_header_holds_nothing() -> None:
    doc = RawDocument(f"{SITE}/event/x", 200, "text/html", b"<p>Moved</p>", datetime.now(UTC))

    assert list(plugin.parse(doc)) == []


def test_pages_other_than_lists_and_events_hold_nothing() -> None:
    doc = RawDocument(f"{SITE}/news/x", 200, "text/html", b"<p>News</p>", datetime.now(UTC))

    assert list(plugin.parse(doc)) == []


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("MOHAMED Moutaz", "Moutaz Mohamed"),
        ("EL ASHQAR Mohamed", "Mohamed El Ashqar"),
        ("ELGENDY Mohamed Adel", "Mohamed Adel Elgendy"),
        ("ABDEL-RAHMAN Omar", "Omar Abdel-Rahman"),
        ("Ahmed Elgendy", "Ahmed Elgendy"),  # not family-first: left as written
    ],
)
def test_family_first_names_are_turned_round(written: str, expected: str) -> None:
    assert display_name(written) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [("00:25.95", 25_950), ("10:29.93", 629_930), ("1:02:03.4", 3_723_400), ("00:00", None),
     ("EL", None), ("", None)],
)  # fmt: skip
def test_times_become_milliseconds(text: str, expected: int | None) -> None:
    assert milliseconds(text) == expected


@pytest.mark.parametrize(
    ("group", "title", "expected"),
    [
        ("Men", "UIPM 2026 Pentathlon World Cup", "senior_men"),
        ("Women", "UIPM 2026 Pentathlon World Cup", "senior_women"),
        ("Women", "2026 AMPC U19 Asian Championships", "youth_women"),
        ("Men", "UIPM 2026 Junior World Championships", "junior_men"),
        ("Junior Men", "2026 Baltic Cup for Seniors, Juniors, U19, U17, U15", "junior_men"),
        ("U19 Women", "2026 Baltic Cup for Seniors, Juniors, U19, U17, U15", "youth_women"),
        ("Men", "2026 Baltic Cup for Seniors, Juniors, U19, U17, U15", None),  # which age?
        ("U17 Men", "2026 Baltic Cup for Seniors, Juniors, U19, U17, U15", None),
        ("Men", "2026 South American U17 Championships", None),
        ("Mixed Relay", "UIPM 2026 Pentathlon World Cup", None),
    ],
)
def test_categories_come_from_the_tab_or_a_title_naming_one_age_group(
    group: str, title: str, expected: str | None
) -> None:
    assert category_of(group, title) == expected


@pytest.mark.parametrize(
    ("session", "expected"),
    [("Qualifications A", EventRound.HEAT), ("Semi-final B", EventRound.SEMI),
     ("Final", EventRound.FINAL), ("Fencing Ranking Round", None)],
)  # fmt: skip
def test_rounds(session: str, expected: EventRound | None) -> None:
    assert round_of(session) == expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("UIPM 2026 Pentathlon World Cup", True),
        ("2026 European Cup for Junior, U19, U17 & U15", True),
        ("2026 AMPC U17 Asian Championships", False),
        ("2026 South American U15 Championships", False),
        ("UIPM 2026 Masters World Championships", False),
        ("UIPM Para Tetrathlon World Ranking series 1", False),
    ],
)
def test_events_for_age_groups_the_sport_lacks_are_not_read(title: str, expected: bool) -> None:
    assert worth_reading(title) is expected


def test_the_plan_reads_one_list_from_the_obstacle_format_on() -> None:
    [task] = plugin.plan(date(2020, 1, 1), date(2026, 5, 31))

    assert task == FetchTask(task.url, "past-events")
    assert "01+Jan+2025" in task.url
    assert "31+May+2026" in task.url
    assert list(plugin.plan(date(2020, 1, 1), FIRST_DAY.replace(year=2024))) == []
