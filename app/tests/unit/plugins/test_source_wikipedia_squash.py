"""The Wikipedia squash source: which season pages it plans, and how it reads them.

The contract suite parses a real saved page; these tests use small hand-written pages for the
cases that page doesn't have.
"""

from datetime import UTC, date, datetime

import pytest

from abtal.sports.contracts import RawDocument, StagedResultIn
from abtal_source_wikipedia_squash import plugin, season_title, season_url
from abtal_source_wikipedia_squash.season_page import NotASeasonPageError, tier_of

pytestmark = pytest.mark.unit

HEADER = (
    "<tr><th>Tournament</th><th>Date</th><th>Champion</th><th>Runner-Up</th>"
    "<th>Semifinalists</th><th>Quarterfinalists</th></tr>"
)


def flag(country: str) -> str:
    return (
        f'<span class="flagicon"><span><a href="https://en.wikipedia.org/wiki/{country}" '
        f'title="{country}"><img alt="{country}"></a></span></span> '
    )


def player(name: str, country: str = "Egypt", href: str | None = None) -> str:
    link = href if href is not None else f"https://en.wikipedia.org/wiki/{name.replace(' ', '_')}"
    return f'{flag(country)}<a href="{link}">{name}</a>'


def tournament(
    name: str,
    *draws: str,
    rowspan: int = 1,
    place: str = "Cairo, Egypt",
    tiers: tuple[str, ...] = (),
) -> str:
    named = tiers or ("Challenger 3",) * len(draws)
    labels = "".join(
        f"<br><i><b>{draw}</b></i>: {tier}" for draw, tier in zip(draws, named, strict=True)
    )
    span = f' rowspan="{rowspan}"' if rowspan > 1 else ""
    return f"<td{span}><b>{name}</b><br>{flag('Egypt')}{place}{labels}</td>"


def row(*cells: str) -> str:
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


def page(*rows: str, head: str = '<script>RLCONF={"wgRevisionId":42};</script>') -> RawDocument:
    html = (
        f"<!DOCTYPE html><html><head>{head}</head><body>"
        f'<table class="wikitable">{HEADER}{"".join(rows)}</table></body></html>'
    )
    return RawDocument(
        season_url(2025), 200, "text/html", html.encode(), datetime(2026, 12, 10, tzinfo=UTC)
    )


def parsed(doc: RawDocument) -> list[StagedResultIn]:
    found = list(plugin.parse(doc))
    assert all(isinstance(item, StagedResultIn) for item in found)
    return [item for item in found if isinstance(item, StagedResultIn)]


# ---------------------------------------------------------------- planning


def test_plans_one_page_per_season_in_the_window() -> None:
    tasks = list(plugin.plan(date(2025, 12, 1), date(2026, 12, 10)))

    assert [task.url for task in tasks] == [
        "https://en.wikipedia.org/wiki/2025%E2%80%9326_PSA_Squash_Tour",
        "https://en.wikipedia.org/wiki/2026%E2%80%9327_PSA_Squash_Tour",
    ]
    assert [task.external_id for task in tasks] == ["2025-2026", "2026-2027"]


@pytest.mark.parametrize(
    ("day", "season"),
    [(date(2025, 7, 31), "2024–25 PSA Squash Tour"), (date(2025, 8, 1), "2025–26 PSA Squash Tour")],
)
def test_a_season_starts_in_august(day: date, season: str) -> None:
    [task] = plugin.plan(day, day)

    assert task.url == season_url(int(season[:4]))
    assert season_title(int(season[:4])) == season


def test_the_tour_had_another_name_before_2024() -> None:
    assert season_title(2023) == "2023–24 PSA World Tour"
    assert season_title(2024) == "2024–25 PSA Squash Tour"


def test_seasons_before_2022_are_not_planned() -> None:
    tasks = list(plugin.plan(date(2015, 1, 1), date(2023, 1, 1)))

    assert [task.external_id for task in tasks] == ["2022-2023"]
    assert list(plugin.plan(date(2015, 1, 1), date(2019, 1, 1))) == []


# ---------------------------------------------------------------- reading a draw


def test_each_egyptian_placing_is_a_result_and_others_are_left_out() -> None:
    doc = page(
        "<tr>"
        + tournament("Cairo Open", "Men")
        + "<td>1–7 December</td>"
        + f"<td>{player('Mostafa Asal')}<br>11–6, 11–8<br><i>(25th PSA title)</i></td>"
        + f"<td>{player('Paul Coll', 'New Zealand')}</td>"
        + f"<td>{player('Karim Gawad')}<br>{player('Diego Elias', 'Peru')}</td>"
        + "<td>TBC</td></tr>"
    )

    found = parsed(doc)

    assert [(r.athlete.name_en, r.payload["placement_round"], r.rank) for r in found] == [
        ("Mostafa Asal", "W", 1),
        ("Karim Gawad", "SF", 3),
    ]
    first = found[0]
    assert first.external_key == "wikipedia_squash:2025-12-07:Cairo_Open:senior_men:Mostafa_Asal"
    assert first.source_url == (
        "https://en.wikipedia.org/w/index.php?title=2025%E2%80%9326_PSA_Squash_Tour&oldid=42"
    )
    assert (first.event.city, first.event.country, first.event.category) == (
        "Cairo",
        "Egypt",
        "senior_men",
    )
    assert first.athlete.external_id == "enwiki:Mostafa_Asal"


def test_a_tournament_with_two_draws_spans_two_rows() -> None:
    doc = page(
        "<tr>"
        + tournament("Hong Kong Open", "Men", "Women", rowspan=2)
        + '<td rowspan="2">1–7 December</td>'
        + f"<td>{player('Mostafa Asal')}</td><td></td><td></td><td></td></tr>",
        row(player("Nour El Sherbini"), "", "", ""),
    )

    found = parsed(doc)

    assert [(r.athlete.name_en, r.event.category, r.event.event_date) for r in found] == [
        ("Mostafa Asal", "senior_men", date(2025, 12, 7)),
        ("Nour El Sherbini", "senior_women", date(2025, 12, 7)),
    ]


@pytest.mark.parametrize(
    ("label", "tier"),
    [
        ("World Events – Platinum", "platinum"),
        ("PSA World Tour Gold", "gold"),
        ("World Tour – Silver", "silver"),
        ("Bronze", "bronze"),
        ("Copper", "copper"),
        ("PSA World Championship", "world_championship"),
        ("World Championships", "world_championship"),
        ("PSA World Tour Finals", "world_tour_finals"),
        ("World Tour Finals", "world_tour_finals"),
        ("PSA Squash Tour Finals", "world_tour_finals"),
        ("World Events – Diamond", "diamond"),
        ("World Tour Platinum", "platinum"),
        ("World Tour Bronze", "bronze"),
        ("WSF & PSA Satellite", "satellite"),
        ("Challenger 5", "challenger_5"),
        ("Invitational", None),
        ("Challenger 15", "challenger_15"),
        ("Challenger Tour 30", "challenger_30"),
        ("challenger3", "challenger_3"),
        ("Challenger 0", None),
        ("Exhibition", None),
        ("", None),
    ],
)
def test_tier_labels(label: str, tier: str | None) -> None:
    assert tier_of(label) == tier


def test_each_draw_carries_its_own_tier() -> None:
    doc = page(
        "<tr>"
        + tournament(
            "Madeira International",
            "Men",
            "Women",
            rowspan=2,
            tiers=("Challenger 15", "Challenger 6"),
        )
        + '<td rowspan="2">1–7 December</td>'
        + f"<td>{player('Ali Farag')}</td><td></td><td></td><td></td></tr>",
        row(player("Farida Walid"), "", "", ""),
    )

    found = parsed(doc)

    assert [(r.event.category, r.payload, r.schema_version) for r in found] == [
        ("senior_men", {"placement_round": "W", "tier": "challenger_15"}, 2),
        ("senior_women", {"placement_round": "W", "tier": "challenger_6"}, 2),
    ]


@pytest.mark.parametrize(
    ("name", "label", "category"),
    [
        ("Men's Mozart Open", "Women", "senior_men"),
        ("Women's Paraguay Open", "Men", "senior_women"),
        ("Women’s Open", "Men", "senior_women"),
        ("Mens Open", "Women", "senior_women"),
    ],
)
def test_a_tournament_named_for_one_draw_overrides_a_wrong_label(
    name: str, label: str, category: str
) -> None:
    doc = page(
        "<tr>"
        + tournament(name, label, tiers=("Challenger 6",))
        + "<td>1–7 December</td>"
        + f"<td>{player('Khaled Labib')}</td><td></td><td></td><td></td></tr>"
    )

    [found] = parsed(doc)

    assert found.event.category == category
    assert found.external_key.endswith(f":{category}:Khaled_Labib")
    assert found.payload == {"placement_round": "W", "tier": "challenger_6"}


def test_an_unknown_tier_is_left_out() -> None:
    doc = page(
        "<tr>"
        + tournament("Odd Open", "Men", tiers=("Exhibition",))
        + "<td>1–7 December</td>"
        + f"<td>{player('Mostafa Asal')}</td><td></td><td></td><td></td></tr>"
    )

    [found] = parsed(doc)

    assert found.payload == {"placement_round": "W"}
    assert found.schema_version == 2


def test_a_draw_without_a_label_is_skipped() -> None:
    doc = page(
        "<tr>"
        + tournament("Mystery Open", "Men", rowspan=2)
        + '<td rowspan="2">1–7 December</td>'
        + f"<td>{player('Mostafa Asal')}</td><td></td><td></td><td></td></tr>",
        row(player("Nour El Sherbini"), "", "", ""),
    )

    assert [r.athlete.name_en for r in parsed(doc)] == ["Mostafa Asal"]


@pytest.mark.parametrize(
    ("written", "last_day"),
    [
        ("28 November – 4 December", date(2025, 12, 4)),
        ("26–31 January", date(2026, 1, 31)),
        ("30 Dec – 4 Jan", date(2026, 1, 4)),
        ("1–7 June 2026", date(2026, 6, 7)),
    ],
)
def test_the_last_day_is_placed_in_the_seasons_year(written: str, last_day: date) -> None:
    doc = page("<tr>" + tournament("Open", "Women") + f"<td>{written}</td>" + row_cells())

    [result] = parsed(doc)

    assert result.event.event_date == last_day


def row_cells() -> str:
    return f"<td>{player('Nouran Gohar')}</td><td></td><td></td><td></td></tr>"


@pytest.mark.parametrize("written", ["TBC", "31 February", "5 Smarch"])
def test_a_draw_without_a_usable_date_is_skipped(written: str) -> None:
    doc = page("<tr>" + tournament("Open", "Women") + f"<td>{written}</td>" + row_cells())

    assert parsed(doc) == []


def test_red_links_and_plain_names_have_no_athlete_id() -> None:
    red = "https://en.wikipedia.org/wiki/Adam_Hawal?action=edit&redlink=1"
    doc = page(
        "<tr>"
        + tournament("Open", "Men")
        + "<td>1–4 December</td>"
        + f"<td>{player('Adam Hawal', href=red)}</td>"
        + f"<td>{flag('Egypt')}Yassin Shohdy</td>"
        + f"<td>{player('Ali Farag', href='/wiki/Ali_Farag')}</td><td></td></tr>"
    )

    found = parsed(doc)

    assert [(r.athlete.name_en, r.athlete.external_id) for r in found] == [
        ("Adam Hawal", None),
        ("Yassin Shohdy", None),
        ("Ali Farag", "enwiki:Ali_Farag"),  # older, non-Parsoid links work too
    ]
    assert found[1].external_key.endswith(":Yassin_Shohdy")


def test_a_tournament_without_a_link_is_named_by_its_bold_text() -> None:
    doc = page(
        "<tr>"
        + tournament("QSF No.6", "Men", place="Doha, Qatar")
        + "<td>1–4 December</td>"
        + row_cells()
    )

    [result] = parsed(doc)

    assert result.event.competition_name_en == "QSF No.6"
    assert ":QSF_No.6:" in result.external_key
    assert (result.event.city, result.event.country) == ("Doha", "Qatar")


def test_a_linked_tournament_is_referenced_by_its_article() -> None:
    linked = (
        '<td><b><a href="https://en.wikipedia.org/wiki/Hong_Kong_Open_(squash)">Milwaukee Hong'
        f" Kong Open</a></b><br>{flag('Hong Kong')}Hong Kong<br><i><b>Women</b></i>: Platinum</td>"
    )
    doc = page("<tr>" + linked + "<td>1–7 December</td>" + row_cells())

    [result] = parsed(doc)

    assert result.event.competition_name_en == "Milwaukee Hong Kong Open"
    assert ":Hong_Kong_Open_(squash):" in result.external_key
    assert (result.event.city, result.event.country) == ("Hong Kong", None)


# ---------------------------------------------------------------- the page


def test_the_revision_link_also_comes_from_parsoid_html() -> None:
    parsoid = '<html about="https://en.wikipedia.org/wiki/Special:Redirect/revision/77">'
    doc = page("<tr>" + tournament("Open", "Men") + "<td>1–4 December</td>" + row_cells(), head="")
    doc = RawDocument(
        doc.url, 200, "text/html", doc.body.replace(b"<html>", parsoid.encode()), doc.fetched_at
    )

    [result] = parsed(doc)

    assert result.source_url.endswith("&oldid=77")


def test_without_a_revision_the_page_itself_is_the_source() -> None:
    doc = page("<tr>" + tournament("Open", "Men") + "<td>1–4 December</td>" + row_cells(), head="")

    [result] = parsed(doc)

    assert result.source_url == season_url(2025)


def test_a_page_that_is_not_a_season_page_is_refused() -> None:
    doc = page(row_cells())
    other = RawDocument(
        "https://en.wikipedia.org/wiki/Squash_(sport)", 200, "text/html", doc.body, doc.fetched_at
    )

    with pytest.raises(NotASeasonPageError, match="not a PSA season page"):
        parsed(other)


def test_a_season_page_without_calendar_tables_is_refused() -> None:
    doc = RawDocument(
        season_url(2025),
        200,
        "text/html",
        b"<html><body><p>Moved</p></body></html>",
        datetime.now(UTC),
    )

    with pytest.raises(NotASeasonPageError, match="layout"):
        parsed(doc)


def test_fetching_goes_through_the_client_it_is_given() -> None:
    asked: list[str] = []

    class Client:
        def get(self, url: str) -> RawDocument:
            asked.append(url)
            return page()

    [task] = plugin.plan(date(2025, 9, 1), date(2025, 9, 1))
    plugin.fetch(task, Client())

    assert asked == [season_url(2025)]
