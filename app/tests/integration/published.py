"""Published data for the public API and public pages tests: built through the services, as
editors would publish it."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from uuid import UUID

from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import service as competitions
from abtal.modules.rankings import service as rankings
from abtal.platform.db import Database
from abtal.platform.events import Actor
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import PluginRegistry

EDITOR = Actor(type="user", id="kc-editor", role="editor")
THIS_SEASON = str(datetime.now(UTC).year)
TODAY = datetime.now(UTC).date()


@dataclass
class World:
    farida: athletes.Athlete  # an adult swimmer with a club, a ranking and a record
    jana: athletes.Athlete  # a minor
    old: competitions.Result  # Farida's first result, since corrected
    fixed: competitions.Result  # its correction
    retracted: competitions.Result
    event_id: UUID
    competition_id: UUID


async def _register(
    db: Database, given: tuple[str, str], family: tuple[str, str], born: date
) -> athletes.Athlete:
    new = athletes.NewAthlete(
        athletes.AthleteNames(given[0], family[0], given[1], family[1]),
        athletes.AthleteGender.WOMEN,
        born,
    )
    async with unit_of_work(db) as uow:
        return await athletes.register_athlete(uow, new, EDITOR)


async def _publish(  # noqa: PLR0917
    db: Database, plugins: PluginRegistry, athlete_id: UUID, time_ms: int, rank: int, on: date
) -> competitions.Result:
    async with unit_of_work(db) as uow:
        meet = await competitions.find_or_create_competition(
            uow,
            competitions.NewCompetition(
                "swimming",
                "National Championships",
                competitions.CompetitionLevel.NATIONAL,
                on,
                on,
                name_ar="بطولة الجمهورية",
                city="Cairo",
            ),
            EDITOR,
        )
        event = await competitions.find_or_create_event(
            uow,
            meet.id,
            competitions.NewEvent("100_free_lcm", "senior_women", competitions.Round.FINAL, on),
            EDITOR,
        )
        payload = {"status": "ok", "time_ms": time_ms, "pool_length_m": 50}
        return await competitions.publish_result(
            uow,
            plugins,
            competitions.NewResult(event.id, athlete_id, rank, payload, 1, "https://example.org/r"),
            EDITOR,
        )


async def build_world(db: Database, plugins: PluginRegistry) -> World:
    """Two swimmers (an adult and a minor), a corrected and a retracted result, a club, a
    ranking and a record: what the public API and the public pages are tested against."""
    async with unit_of_work(db) as uow:
        await competitions.sync_catalog(uow, plugins)
    farida = await _register(db, ("فريدة", "Farida"), ("كمال", "Kamal"), date(2000, 1, 15))
    jana = await _register(db, ("جنى", "Jana"), ("عادل", "Adel"), date(TODAY.year - 14, 6, 1))
    on = date(TODAY.year, 3, 1)
    old = await _publish(db, plugins, farida.id, 57_100, 2, on)
    await _publish(db, plugins, jana.id, 58_400, 3, on)
    retracted = await _publish(db, plugins, jana.id, 59_000, 4, on)
    async with unit_of_work(db) as uow:
        fixed = await competitions.correct_result(
            uow,
            plugins,
            old.id,
            competitions.ResultCorrection(
                1, {"status": "ok", "time_ms": 56_900, "pool_length_m": 50}
            ),
            EDITOR,
        )
        await competitions.retract_result(uow, plugins, retracted.id, "wrong swimmer", EDITOR)
        club = await athletes.register_organization(
            uow, athletes.OrganizationType.CLUB, "نادي سموحة", "Smouha SC"
        )
        await athletes.add_affiliation(
            uow,
            farida.id,
            organization_id=club.id,
            sport_key="swimming",
            valid_from=date(2020, 9, 1),
            valid_to=None,
            actor=EDITOR,
        )
        meet = await competitions.get_event(uow, old.event_id)
    key = rankings.RankingKey("swimming", "100_free_lcm", "senior_women", THIS_SEASON)
    async with unit_of_work(db) as uow:
        await rankings.rebuild_ranking(uow, plugins, key)
        await rankings.rebuild_records(
            uow, plugins, rankings.RecordKey("swimming", "100_free_lcm", "senior_women")
        )
    return World(farida, jana, old, fixed, retracted, old.event_id, meet.competition_id)
