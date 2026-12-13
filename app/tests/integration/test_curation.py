"""The curation slice against real Postgres: CSV upload → staging with match suggestions →
match → verify → publish → ``result.published.v1``, plus the rules no reviewer can skip."""

from datetime import date
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import repository as competitions_repo
from abtal.modules.competitions import service as competitions
from abtal.modules.curation import repository as curation_repo
from abtal.modules.curation import service as curation
from abtal.modules.curation.api.consumers import CsvImportConsumer
from abtal.modules.curation.domain import (
    Batch,
    BatchStatus,
    InvalidInputError,
    InvalidTransitionError,
    MatchStatus,
    NotAllowedError,
    NotReadyError,
    ReviewStatus,
    SelfVerificationError,
    StagedFilter,
    StagedResult,
)
from abtal.platform.auth import Principal, Role
from abtal.platform.db import Database
from abtal.platform.events import Actor, EventEnvelope, new_event
from abtal.platform.outbox import envelope_from_row, outbox
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import PluginRegistry, build_registry, load_registry
from tests.contract.events.contracts import assert_matches_contract

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CURATOR = Principal("kc-curator", "curator", frozenset({Role.CURATOR}))
EDITOR = Principal("kc-editor", "editor", frozenset({Role.EDITOR, Role.CURATOR}))
OTHER_EDITOR = Principal("kc-editor-2", "editor2", frozenset({Role.EDITOR, Role.CURATOR}))

HEADER = (
    "source_ref,source_url,competition_name_en,competition_level,event_date,discipline,category,"
    "rank,athlete_name_en,athlete_birth_date,athlete_external_id,placement_round,matches_won"
)
SOURCE = "https://egsquash.example/2026/nationals"
NOUR = f"r1,{SOURCE},National Championships 2026,national,2026-10-14,singles,senior_women,1,Nour Samy,2001-03-04,,W,5"  # noqa: E501
HANIA = f"r2,{SOURCE},National Championships 2026,national,2026-10-14,singles,senior_women,2,Hania Fawzy,,,F,4"  # noqa: E501
BAD = f"r3,{SOURCE},National Championships 2026,national,2026-10-14,singles,senior_women,3,Salma Adel,,,QF,5"  # noqa: E501


def csv(*rows: str) -> bytes:
    return "\n".join((HEADER, *rows)).encode()


@pytest.fixture
def plugins() -> PluginRegistry:
    return load_registry()


@pytest.fixture
async def catalog(db: Database, plugins: PluginRegistry) -> None:
    async with unit_of_work(db) as uow:
        await competitions.sync_catalog(uow, plugins)


@pytest.fixture
async def nour(db: Database, catalog: None) -> UUID:
    """An athlete already on the platform, whom the import should recognise."""
    new = athletes.NewAthlete(
        athletes.AthleteNames(given_en="Nour", family_en="Samy"),
        athletes.AthleteGender.WOMEN,
        date(2001, 3, 4),
    )
    async with unit_of_work(db) as uow:
        return (await athletes.register_athlete(uow, new, Actor.system("test"))).id


async def upload(
    db: Database, plugins: PluginRegistry, content: bytes, principal: Principal = CURATOR
) -> Batch:
    async with unit_of_work(db) as uow:
        return await curation.receive_csv(
            uow,
            plugins,
            sport_key="squash",
            filename="nationals.csv",
            content=content,
            principal=principal,
            max_bytes=1_000_000,
        )


async def stage(db: Database, plugins: PluginRegistry, batch_id: UUID) -> Batch:
    async with unit_of_work(db) as uow:
        return await curation.stage_batch(uow, plugins, batch_id)


async def imported(
    db: Database, plugins: PluginRegistry, *rows: str, by: Principal = CURATOR
) -> list[StagedResult]:
    batch = await upload(db, plugins, csv(*rows), by)
    await stage(db, plugins, batch.id)
    async with unit_of_work(db) as uow:
        return await curation.list_staged(uow, StagedFilter(batch_id=batch.id), by, limit=100)


async def events(db: Database) -> list[EventEnvelope]:
    async with db.engine.connect() as connection:
        rows = (await connection.execute(select(outbox).order_by(outbox.c.id))).mappings().all()
    found = [envelope_from_row(row) for row in rows]
    for event in found:
        assert_matches_contract(event)
    return found


async def ready_to_publish(db: Database, plugins: PluginRegistry, nour: UUID) -> StagedResult:
    [row] = await imported(db, plugins, NOUR)
    async with unit_of_work(db) as uow:
        await curation.confirm_athlete(uow, row.id, nour, CURATOR)
    async with unit_of_work(db) as uow:
        return await curation.verify(uow, row.id, EDITOR)


# ---------------------------------------------------------------- CSV import


async def test_an_upload_is_stored_and_handed_to_the_worker(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    batch = await upload(db, plugins, csv(NOUR))

    [event] = await events(db)
    assert batch.status is BatchStatus.RECEIVED
    assert (event.event_type, event.payload) == (
        "ingestion.batch_uploaded.v1",
        {"batch_id": str(batch.id), "source_key": "csv", "sport_key": "squash"},
    )
    assert event.actor == Actor(type="user", id="kc-curator", role="curator")
    async with unit_of_work(db) as uow:
        [entry] = await curation_repo.audit_entries(uow.session, "ingestion_batch", batch.id)
    assert entry["action"] == "ingestion_batch.created"


@pytest.mark.parametrize(
    ("content", "sport", "field"),
    [
        (b"source_ref,rank\nr1,1", "squash", "file"),
        (csv(NOUR), "chess", "sport"),
        (b"x" * 2_000_000, "squash", "file"),
    ],
)
async def test_unusable_uploads_are_refused_at_once(
    db: Database,
    plugins: PluginRegistry,
    catalog: None,
    *,
    content: bytes,
    sport: str,
    field: str,
) -> None:
    with pytest.raises(InvalidInputError) as refused:
        async with unit_of_work(db) as uow:
            await curation.receive_csv(
                uow,
                plugins,
                sport_key=sport,
                filename="x.csv",
                content=content,
                principal=CURATOR,
                max_bytes=1_000_000,
            )

    assert refused.value.field == field
    assert await events(db) == []


async def test_the_worker_stages_every_row_with_suggestions_and_problems(
    db: Database, plugins: PluginRegistry, nour: UUID
) -> None:
    batch = await upload(db, plugins, csv(NOUR, HANIA, BAD, NOUR.replace("2001-03-04", "")))
    uploaded = (await events(db))[-1]
    async with unit_of_work(db) as uow:
        await CsvImportConsumer(plugins).handle(uploaded, uow)

    async with unit_of_work(db) as uow:
        report = await curation.get_batch(uow, batch.id, CURATOR)
        rows = await curation.list_staged(uow, StagedFilter(batch_id=batch.id), CURATOR, limit=10)
    by_ref = {row.external_key: row for row in rows}
    assert (report.status, report.row_count, report.staged_count) == (BatchStatus.STAGED, 4, 3)
    assert (report.invalid_count, report.duplicate_count) == (2, 0)
    assert [(s.row_number, s.issues[0].pointer) for s in report.skipped] == [(5, "/source_ref")]

    known = by_ref["csv:squash:r1"]
    assert known.match_status is MatchStatus.SUGGESTED
    assert [(c.athlete_id, c.score) for c in known.candidates] == [(nour, 1.0)]
    assert known.entered_by == "kc-curator"
    assert by_ref["csv:squash:r2"].match_status is MatchStatus.UNMATCHED
    assert [i.pointer for i in by_ref["csv:squash:r3"].validation_errors] == [
        "/payload/matches_won"
    ]
    completed = (await events(db))[-1]
    assert (completed.event_type, completed.payload["staged"], completed.payload["failed"]) == (
        "ingestion.batch_completed.v1",
        3,
        2,
    )


async def test_staging_twice_or_uploading_again_never_duplicates(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    first = await upload(db, plugins, csv(NOUR, HANIA))
    await stage(db, plugins, first.id)
    again = await stage(db, plugins, first.id)  # a redelivered event
    second = await upload(db, plugins, csv(NOUR, HANIA, BAD))
    report = await stage(db, plugins, second.id)

    assert again.staged_count == 2
    assert (report.staged_count, report.duplicate_count) == (1, 2)
    async with unit_of_work(db) as uow:
        everything = await curation.list_staged(uow, StagedFilter(), CURATOR, limit=100)
    assert len(everything) == 3


async def test_a_batch_whose_sport_is_gone_fails_cleanly(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    batch = await upload(db, plugins, csv(NOUR))

    report = await stage(db, build_registry(), batch.id)

    assert report.status is BatchStatus.FAILED
    assert "squash" in (report.error or "")
    assert (await events(db))[-1].payload == {
        "batch_id": str(batch.id),
        "source_key": "csv",
        "staged": 0,
        "failed": 0,
    }


async def test_a_linked_source_id_confirms_the_athlete(
    db: Database, plugins: PluginRegistry, nour: UUID
) -> None:
    async with unit_of_work(db) as uow:
        await athletes.link_external_id(uow, nour, "uipm", "EGY-0042")

    [row] = await imported(db, plugins, HANIA.replace(",,,F,", ",,uipm:EGY-0042,F,"))

    assert (row.match_status, row.athlete_id) == (MatchStatus.CONFIRMED, nour)


# ---------------------------------------------------------------- the whole slice


async def test_from_csv_to_a_published_result(
    db: Database, plugins: PluginRegistry, nour: UUID
) -> None:
    verified = await ready_to_publish(db, plugins, nour)

    [outcome] = await curation.publish(db, plugins, [verified.id], EDITOR)

    assert outcome.published
    async with unit_of_work(db) as uow:
        staged = await curation.get_staged(uow, verified.id, EDITOR)
        result = await competitions.get_result(uow, outcome.result_id)  # type: ignore[arg-type]
        trail = await curation_repo.audit_entries(uow.session, "staged_result", verified.id)
    assert result is not None
    assert (staged.review_status, staged.result_id) == (ReviewStatus.PUBLISHED, result.id)
    assert (result.athlete_id, result.rank, result.published_by) == (nour, 1, "kc-editor")
    assert result.performance is not None
    assert result.performance.value == 1
    assert [entry["action"] for entry in trail] == [
        "staged_result.matched",
        "staged_result.verified",
        "staged_result.published",
    ]

    published = [e for e in await events(db) if e.event_type == "result.published.v1"]
    assert [e.payload for e in published] == [
        {
            "result_id": str(result.id),
            "competition_event_id": str(result.event_id),
            "sport_key": "squash",
            "athlete_ids": [str(nour)],
            "ranking_keys": [
                {
                    "sport": "squash",
                    "discipline": "singles",
                    "category": "senior_women",
                    "season": "2026",
                }
            ],
        }
    ]
    assert published[0].actor == Actor(type="user", id="kc-editor", role="editor")


async def test_confirming_keeps_the_sources_spelling_for_next_time(
    db: Database, plugins: PluginRegistry, nour: UUID
) -> None:
    [row] = await imported(db, plugins, HANIA.replace("Hania Fawzy", "Nour Samey"))

    async with unit_of_work(db) as uow:
        await curation.confirm_athlete(uow, row.id, nour, CURATOR)
    async with db.engine.connect() as connection:
        aliases = await connection.scalars(
            text("SELECT normalized || ' (' || kind || ')' FROM athlete_alias ORDER BY 1")
        )

    assert list(aliases) == ["nour samey (source)", "nour samy (spelling)"]


async def test_a_curator_can_create_the_athlete_from_a_row(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    [row] = await imported(db, plugins, HANIA.replace(",,,F,", ",,uipm:EGY-0077,F,"))
    new = athletes.NewAthlete(
        athletes.AthleteNames(given_en="Hania", family_en="Fawzy"), athletes.AthleteGender.WOMEN
    )

    async with unit_of_work(db) as uow:
        matched = await curation.create_athlete_for(uow, row.id, new, CURATOR)
    async with unit_of_work(db) as uow:
        owner = await athletes.athlete_by_external_id(uow, "uipm", "EGY-0077")

    assert matched.match_status is MatchStatus.NEW
    assert owner == matched.athlete_id


async def test_results_of_one_competition_share_it(
    db: Database, plugins: PluginRegistry, nour: UUID
) -> None:
    later = (
        NOUR.replace("r1,", "r9,")
        .replace("2026-10-14", "2026-10-16")
        .replace("senior_women", "u19_girls")
    )
    rows = await imported(db, plugins, NOUR, later)
    for row in rows:
        async with unit_of_work(db) as uow:
            await curation.confirm_athlete(uow, row.id, nour, CURATOR)
        async with unit_of_work(db) as uow:
            await curation.verify(uow, row.id, EDITOR)

    outcomes = await curation.publish(db, plugins, [row.id for row in rows], EDITOR)

    assert all(outcome.published for outcome in outcomes)
    async with db.engine.connect() as connection:
        found = (await connection.execute(select(competitions_repo.competition))).mappings().all()
        event_count = len((await connection.execute(select(competitions_repo.event))).all())
    assert [(c["start_date"], c["end_date"]) for c in found] == [
        (date(2026, 10, 14), date(2026, 10, 16))
    ]
    assert event_count == 2


# ---------------------------------------------------------------- rules nobody can skip


async def test_nobody_verifies_their_own_upload(
    db: Database, plugins: PluginRegistry, nour: UUID
) -> None:
    [row] = await imported(db, plugins, NOUR, by=EDITOR)
    async with unit_of_work(db) as uow:
        await curation.confirm_athlete(uow, row.id, nour, EDITOR)

    with pytest.raises(SelfVerificationError):
        async with unit_of_work(db) as uow:
            await curation.verify(uow, row.id, EDITOR)
    with pytest.raises(IntegrityError, match="four_eyes"):
        async with db.engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE staged_result SET review_status = 'verified', verified_by = entered_by"
                )
            )
    async with unit_of_work(db) as uow:
        assert (await curation.verify(uow, row.id, OTHER_EDITOR)).verified_by == "kc-editor-2"


async def test_curators_cannot_verify_reject_or_publish(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    [row] = await imported(db, plugins, NOUR)

    with pytest.raises(NotAllowedError, match="editor"):
        async with unit_of_work(db) as uow:
            await curation.verify(uow, row.id, CURATOR)
    with pytest.raises(NotAllowedError, match="editor"):
        async with unit_of_work(db) as uow:
            await curation.reject(uow, row.id, "wrong", CURATOR)
    with pytest.raises(NotAllowedError):
        await curation.publish(db, plugins, [row.id], CURATOR)


async def test_rows_must_be_clean_and_matched_before_verification(
    db: Database, plugins: PluginRegistry, nour: UUID
) -> None:
    unmatched, invalid = await imported(db, plugins, HANIA, BAD)
    async with unit_of_work(db) as uow:
        await curation.confirm_athlete(uow, invalid.id, nour, CURATOR)

    for row in (unmatched, invalid):
        with pytest.raises(NotReadyError):
            async with unit_of_work(db) as uow:
                await curation.verify(uow, row.id, EDITOR)


async def test_each_publication_succeeds_or_fails_on_its_own(
    db: Database, plugins: PluginRegistry, nour: UUID
) -> None:
    verified = await ready_to_publish(db, plugins, nour)
    [pending] = await imported(db, plugins, HANIA)

    outcomes = await curation.publish(db, plugins, [pending.id, verified.id, pending.id], EDITOR)
    again = await curation.publish(db, plugins, [verified.id], EDITOR)

    assert [o.published for o in outcomes] == [False, True]  # repeated IDs count once
    assert isinstance(outcomes[0].error, InvalidTransitionError)
    assert isinstance(again[0].error, InvalidTransitionError)
    assert len([e for e in await events(db) if e.event_type == "result.published.v1"]) == 1


async def test_a_rejection_needs_a_reason_and_is_final(
    db: Database, plugins: PluginRegistry, nour: UUID
) -> None:
    [row] = await imported(db, plugins, NOUR)

    with pytest.raises(InvalidInputError, match="reason"):
        async with unit_of_work(db) as uow:
            await curation.reject(uow, row.id, "   ", EDITOR)
    async with unit_of_work(db) as uow:
        rejected = await curation.reject(uow, row.id, "Wrong  draw", EDITOR)
    with pytest.raises(InvalidTransitionError):
        async with unit_of_work(db) as uow:
            await curation.confirm_athlete(uow, row.id, nour, CURATOR)

    assert (rejected.review_status, rejected.rejection_reason) == (
        ReviewStatus.REJECTED,
        "Wrong draw",
    )


async def test_a_published_result_never_changes(
    db: Database, plugins: PluginRegistry, nour: UUID
) -> None:
    verified = await ready_to_publish(db, plugins, nour)
    [outcome] = await curation.publish(db, plugins, [verified.id], EDITOR)
    where = {"id": outcome.result_id}

    with pytest.raises(IntegrityError, match="cannot change"):
        async with db.engine.begin() as connection:
            await connection.execute(text("UPDATE result SET rank = 2 WHERE id = :id"), where)
    async with db.engine.begin() as connection:  # retracting is a status change: allowed
        await connection.execute(
            text("UPDATE result SET status = 'retracted', retraction_reason = 'x' WHERE id = :id"),
            where,
        )
    with pytest.raises(IntegrityError, match="already retracted"):
        async with db.engine.begin() as connection:
            await connection.execute(
                text("UPDATE result SET status = 'published' WHERE id = :id"), where
            )


async def test_the_audit_log_only_grows(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    await upload(db, plugins, csv(NOUR))

    for statement in ("UPDATE audit_log SET action = 'nothing'", "DELETE FROM audit_log"):
        with pytest.raises(IntegrityError, match="append-only"):
            async with db.engine.begin() as connection:
                await connection.execute(text(statement))


async def test_the_csv_import_consumer_listens_for_uploads(plugins: PluginRegistry) -> None:
    consumer = CsvImportConsumer(plugins)
    event: Any = new_event(curation.BATCH_UPLOADED, {"batch_id": "x"}, Actor.system("t"))

    assert consumer.name == "csv_import"
    assert consumer.bindings == (event.event_type,)


# ---------------------------------------------------------------- matching by source ID


def _row(ref: str, day: int, name: str, external_id: str, round_: str = "W") -> str:
    return (
        f"{ref},{SOURCE},Open {day},world,2026-10-{day:02d},singles,senior_men,1,"
        f"{name},,{external_id},{round_},"
    )


async def test_matching_one_row_matches_the_source_athletes_other_waiting_rows(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    rows = await imported(
        db,
        plugins,
        _row("a1", 1, "Mostafa Asal", "enwiki:Mostafa_Asal"),
        _row("a2", 2, "Mostafa Asal", "enwiki:Mostafa_Asal"),
        _row("a3", 3, "M. Asal", "enwiki:Mostafa_Asal", "F"),
        _row("f1", 4, "Ali Farag", "enwiki:Ali_Farag"),
        _row("x1", 5, "Mostafa Asal", ""),  # the same name, but no source ID: left alone
    )
    first, *_ = rows
    new = athletes.NewAthlete(
        athletes.AthleteNames(given_en="Mostafa", family_en="Asal"), athletes.AthleteGender.MEN
    )

    async with unit_of_work(db) as uow:
        matched = await curation.create_athlete_for(uow, first.id, new, CURATOR)

    async with unit_of_work(db) as uow:
        after = {
            s.external_key.rsplit(":", 1)[1]: s
            for s in await curation.list_staged(uow, StagedFilter(), CURATOR, limit=100)
        }
        audits = {
            ref: await curation_repo.audit_entries(uow.session, "staged_result", after[ref].id)
            for ref in ("a2", "a3")
        }
    assert matched.match_status is MatchStatus.NEW
    for ref in ("a2", "a3"):
        assert (after[ref].match_status, after[ref].athlete_id) == (
            MatchStatus.CONFIRMED,
            matched.athlete_id,
        )
    assert after["f1"].athlete_id is None
    assert after["x1"].athlete_id is None
    for entries in audits.values():
        [entry] = entries
        assert entry["action"] == "staged_result.matched_by_source_id"
        assert entry["actor"]["id"] == CURATOR.subject


async def test_reviewed_rows_are_not_matched_again(
    db: Database, plugins: PluginRegistry, catalog: None, nour: UUID
) -> None:
    rows = await imported(
        db,
        plugins,
        _row("a1", 1, "Mostafa Asal", "enwiki:Mostafa_Asal"),
        _row("a2", 2, "Mostafa Asal", "enwiki:Mostafa_Asal"),
    )
    async with unit_of_work(db) as uow:
        await curation.reject(uow, rows[1].id, "not on the page", EDITOR)
    async with unit_of_work(db) as uow:
        await curation.confirm_athlete(uow, rows[0].id, nour, CURATOR)

    async with unit_of_work(db) as uow:
        rejected = await curation.get_staged(uow, rows[1].id, CURATOR)
    assert rejected.athlete_id is None
