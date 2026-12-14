"""The public API's reads: published data, assembled from the athletes, competitions and
rankings services (public_api is the top module layer: it calls them, nothing calls it).

Every function takes the language for ``display_name`` and returns a read model from the domain.
"""

from datetime import date
from uuid import UUID

from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import service as competitions
from abtal.modules.public_api.domain import (
    AffiliationOut,
    AthleteProfile,
    AthleteRankingOut,
    AthleteRef,
    AthleteSearchPage,
    AthleteSummary,
    CategoryOut,
    CompetitionDetail,
    CompetitionOut,
    CompetitionPage,
    CompetitionRef,
    DisciplineOut,
    EventRef,
    EventResults,
    Lang,
    Named,
    PerformanceOut,
    RankingOut,
    RankingRowOut,
    RecordHeld,
    RecordList,
    RecordOut,
    ResultOut,
    ResultPage,
    SportList,
    SportOut,
    display,
    public_birth_year,
)
from abtal.modules.rankings import service as rankings
from abtal.modules.search import service as search
from abtal.platform.unit_of_work import UnitOfWork
from abtal.sports.contracts import JsonObject, Performance
from abtal.sports.registry import PluginRegistry

LATEST_RESULTS = 10  # on a profile; the rest are at /results


class NotFoundError(Exception):
    """Nothing public at that address."""


class SearchDownError(Exception):
    """Search can't answer right now (Meilisearch unreachable)."""


class MovedError(Exception):
    """The athlete was merged into another: their old address redirects (FR-3)."""

    def __init__(self, slug: str) -> None:
        self.slug = slug
        super().__init__(f"merged into {slug}")


# ---------------------------------------------------------------- sports


def sports(plugins: PluginRegistry, lang: Lang) -> SportList:
    items = []
    for key, sport in sorted(plugins.sports.items()):
        name_ar, name_en = competitions.sport_name(key)
        items.append(
            SportOut(
                key=key,
                name_ar=name_ar,
                name_en=name_en,
                display_name=display(name_ar, name_en, lang),
                disciplines=[
                    DisciplineOut(
                        key=d.key,
                        name_ar=d.name_ar,
                        name_en=d.name_en,
                        display_name=display(d.name_ar, d.name_en, lang),
                    )
                    for d in sport.disciplines
                ],
                categories=[
                    CategoryOut(
                        key=c.key,
                        name_ar=c.name_ar,
                        name_en=c.name_en,
                        display_name=display(c.name_ar, c.name_en, lang),
                        gender=c.gender.value,
                        age_group=c.age_group,
                    )
                    for c in sport.categories
                ],
                current_schema_version=sport.current_schema_version,
                schema_versions=sorted(sport.schemas),
                has_matches=bool(sport.match_schemas),
            )
        )
    return SportList(items=items)


def schema(plugins: PluginRegistry, sport_key: str, version: int, kind: str) -> JsonObject:
    sport = plugins.sports.get(sport_key)
    if sport is None:
        raise NotFoundError(f"no sport {sport_key!r}")
    schemas = sport.schemas if kind == "result" else (sport.match_schemas or {})
    found = schemas.get(version)
    if found is None:
        raise NotFoundError(f"{sport_key} has no {kind} schema version {version}")
    return found


# ---------------------------------------------------------------- shared pieces


class _Refs:
    """Athlete and competition references, each fetched once per request."""

    def __init__(self, uow: UnitOfWork, lang: Lang) -> None:
        self.uow = uow
        self.lang = lang
        self._athletes: dict[UUID, AthleteRef] = {}
        self._competitions: dict[UUID, CompetitionRef] = {}
        self._categories: dict[UUID, str] = {}

    async def athlete(self, athlete_id: UUID) -> AthleteRef:
        if athlete_id not in self._athletes:
            found = await athletes.get_athlete(self.uow, athlete_id)
            self._athletes[athlete_id] = athlete_ref(found, self.lang)
        return self._athletes[athlete_id]

    async def competition(self, competition_id: UUID) -> CompetitionRef:
        if competition_id not in self._competitions:
            found = await competitions.get_competition(self.uow, competition_id)
            self._competitions[competition_id] = competition_ref(found, self.lang)
        return self._competitions[competition_id]

    async def event(self, found: competitions.Event) -> EventRef:
        if found.category_id not in self._categories:
            key = await competitions.category_key_of(self.uow, found.category_id)
            self._categories[found.category_id] = key
        return EventRef(
            id=found.id,
            event_date=found.event_date,
            discipline=found.discipline_key,
            category=self._categories[found.category_id],
            round=found.round.value,
        )

    async def result(
        self,
        found: competitions.Result,
        event: competitions.Event,
        competition_id: UUID | None = None,
    ) -> ResultOut:
        return ResultOut(
            id=found.id,
            status=found.status.value,
            athlete=await self.athlete(found.athlete_id),
            competition=await self.competition(competition_id or event.competition_id),
            event=await self.event(event),
            sport=event.sport_key,
            rank=found.rank,
            performance=performance(found.performance),
            payload=found.payload,
            schema_version=found.schema_version,
            source_url=await competitions.source_url_of(self.uow, found.source_document_id),
            supersedes=found.supersedes_id,
            superseded_by=await competitions.superseded_by(self.uow, found.id),
            retraction_reason=found.retraction_reason,
            published_at=found.published_at,
        )


def athlete_ref(found: athletes.Athlete, lang: Lang) -> AthleteRef:
    names = found.names
    return AthleteRef(
        id=found.id,
        slug=found.slug,
        name_ar=names.full_ar,
        name_en=names.full_en,
        display_name=display(names.full_ar, names.full_en, lang),
    )


def competition_ref(found: competitions.Competition, lang: Lang) -> CompetitionRef:
    return CompetitionRef(
        id=found.id,
        name_ar=found.name_ar,
        name_en=found.name_en,
        display_name=display(found.name_ar, found.name_en, lang),
        level=found.level.value,
        country=found.country,
    )


def performance(value: Performance | None) -> PerformanceOut | None:
    return PerformanceOut(value=value.value, unit=value.unit) if value is not None else None


def _competition_out(found: competitions.Competition, lang: Lang) -> CompetitionOut:
    return CompetitionOut(
        **competition_ref(found, lang).model_dump(),
        sport=found.sport_key,
        start_date=found.start_date,
        end_date=found.end_date,
        city=found.city,
    )


# ---------------------------------------------------------------- athletes


async def _public_athlete(uow: UnitOfWork, slug: str) -> athletes.Athlete:
    try:
        found = await athletes.get_athlete_by_slug(uow, slug)
    except athletes.AthleteNotFoundError as exc:
        raise NotFoundError(f"no athlete {slug!r}") from exc
    if found.status is athletes.AthleteStatus.MERGED and found.merged_into_id is not None:
        into = await athletes.get_athlete(uow, found.merged_into_id)
        raise MovedError(into.slug)
    return found


async def athlete_profile(uow: UnitOfWork, slug: str, lang: Lang, today: date) -> AthleteProfile:
    found = await _public_athlete(uow, slug)
    refs = _Refs(uow, lang)
    results = await competitions.athlete_results(uow, found.id)
    latest = [await refs.result(r, e, c.id) for r, e, c in results[:LATEST_RESULTS]]
    clubs = await athletes.current_affiliations(uow, found.id, today)
    ranked = await rankings.athlete_rankings(uow, found.id)
    held = await rankings.athlete_records(uow, found.id)
    return AthleteProfile(
        **athlete_ref(found, lang).model_dump(),
        gender=found.gender.value,
        birth_year=public_birth_year(found.birth_date, today),
        governorate=found.governorate,
        sports=sorted({e.sport_key for _r, e, _c in results} | {a.sport_key for a, _o in clubs}),
        current_affiliations=[
            AffiliationOut(
                organization=Named(
                    name_ar=org.name_ar,
                    name_en=org.name_en,
                    display_name=display(org.name_ar, org.name_en, lang),
                ),
                organization_type=org.type.value,
                sport=item.sport_key,
                since=item.valid_from,
            )
            for item, org in clubs
        ],
        latest_results=latest,
        rankings=[
            AthleteRankingOut(
                sport=r.key.sport,
                discipline=r.key.discipline,
                category=r.key.category,
                season=r.key.season,
                rank=r.rank,
            )
            for r in ranked
        ],
        records=[
            RecordHeld(
                sport=key.sport,
                discipline=key.discipline,
                category=key.category,
                condition=key.condition,
                result_id=row.result_id,
                performance=PerformanceOut(value=row.performance.value, unit=row.performance.unit),
                set_on=row.set_on,
            )
            for key, row in held
        ],
    )


async def athlete_results(
    uow: UnitOfWork,
    slug: str,
    lang: Lang,
    *,
    sport: str | None,
    level: str | None,
    limit: int,
    after: UUID | None,
) -> ResultPage:
    """Newest first. Filters by sport and level; the cursor is the last result's ID."""
    found = await _public_athlete(uow, slug)
    refs = _Refs(uow, lang)
    rows = [
        (r, e, c)
        for r, e, c in await competitions.athlete_results(uow, found.id)
        if (sport is None or e.sport_key == sport) and (level is None or c.level.value == level)
    ]
    if after is not None:
        ids = [r.id for r, _e, _c in rows]
        rows = rows[ids.index(after) + 1 :] if after in ids else []
    page = rows[:limit]
    items = [await refs.result(r, e, c.id) for r, e, c in page]
    more = len(rows) > limit
    return ResultPage(items=items, next_cursor=str(page[-1][0].id) if more and page else None)


# ---------------------------------------------------------------- competitions and events


async def competition_list(
    uow: UnitOfWork,
    lang: Lang,
    *,
    sport: str | None,
    level: str | None,
    country: str | None,
    limit: int,
    after: UUID | None,
) -> CompetitionPage:
    found = await competitions.list_competitions(
        uow,
        sport_key=sport,
        level=competitions.CompetitionLevel(level) if level else None,
        country=country,
        limit=limit,
        after=after,
    )
    return CompetitionPage(
        items=[_competition_out(c, lang) for c in found],
        next_cursor=str(found[-1].id) if len(found) == limit else None,
    )


async def competition_detail(
    uow: UnitOfWork, competition_id: UUID, lang: Lang
) -> CompetitionDetail:
    try:
        found = await competitions.get_competition(uow, competition_id)
    except competitions.CompetitionNotFoundError as exc:
        raise NotFoundError(str(exc)) from exc
    refs = _Refs(uow, lang)
    events = [await refs.event(e) for e in await competitions.events_of(uow, competition_id)]
    return CompetitionDetail(**_competition_out(found, lang).model_dump(), events=events)


async def event_results(uow: UnitOfWork, event_id: UUID, lang: Lang) -> EventResults:
    try:
        event = await competitions.get_event(uow, event_id)
    except competitions.EventNotFoundError as exc:
        raise NotFoundError(str(exc)) from exc
    refs = _Refs(uow, lang)
    return EventResults(
        event=await refs.event(event),
        competition=await refs.competition(event.competition_id),
        items=[
            await refs.result(r, event) for r in await competitions.event_results(uow, event_id)
        ],
    )


async def result_detail(uow: UnitOfWork, result_id: UUID, lang: Lang) -> ResultOut:
    """Any published result, and also superseded or retracted ones: the correction chain stays
    public (``supersedes``, ``superseded_by``), so a link to an old result still explains itself."""
    found = await competitions.get_result(uow, result_id)
    if found is None:
        raise NotFoundError(f"no result {result_id}")
    event = await competitions.get_event(uow, found.event_id)
    return await _Refs(uow, lang).result(found, event)


# ---------------------------------------------------------------- rankings and records


async def ranking(
    uow: UnitOfWork,
    plugins: PluginRegistry,
    lang: Lang,
    *,
    sport_key: str,
    discipline: str,
    category: str,
    season: str | None,
    today: date,
) -> RankingOut:
    sport = plugins.sports.get(sport_key)
    if sport is None:
        raise NotFoundError(f"no sport {sport_key!r}")
    if discipline not in {d.key for d in sport.disciplines}:
        raise NotFoundError(f"{sport_key} has no discipline {discipline!r}")
    if category not in {c.key for c in sport.categories}:
        raise NotFoundError(f"{sport_key} has no category {category!r}")
    key = rankings.RankingKey(sport_key, discipline, category, season or sport.season_of(today))
    rows = await rankings.ranking(uow, key)
    refs = _Refs(uow, lang)
    return RankingOut(
        sport=key.sport,
        discipline=key.discipline,
        category=key.category,
        season=key.season,
        computed_at=max((r.computed_at for r in rows), default=None),
        items=[
            RankingRowOut(
                rank=r.rank,
                athlete=await refs.athlete(r.athlete_id),
                performance=PerformanceOut(value=r.performance.value, unit=r.performance.unit),
                best_result_id=r.best_result_id,
            )
            for r in rows
        ],
    )


async def records(
    uow: UnitOfWork, plugins: PluginRegistry, sport_key: str, lang: Lang, *, history: bool
) -> RecordList:
    if sport_key not in plugins.sports:
        raise NotFoundError(f"no sport {sport_key!r}")
    refs = _Refs(uow, lang)
    return RecordList(
        sport=sport_key,
        items=[
            RecordOut(
                discipline=key.discipline,
                category=key.category,
                condition=key.condition,
                current=row.is_current,
                athlete=await refs.athlete(row.athlete_id),
                performance=PerformanceOut(value=row.performance.value, unit=row.performance.unit),
                set_on=row.set_on,
                result_id=row.result_id,
            )
            for key, row in await rankings.sport_records(uow, sport_key, include_history=history)
        ],
    )


# ---------------------------------------------------------------- search


async def search_athletes(
    meili: search.MeiliClient,
    lang: Lang,
    *,
    query: str,
    sport: str | None,
    gender: str | None,
    governorate: str | None,
    club: UUID | None,
    limit: int,
    cursor: str | None,
    age_group: str | None = None,
) -> AthleteSearchPage:
    """Athletes by name in Arabic or English (any common spelling) and the filters. The cursor
    is the next result's position."""
    offset = int(cursor) if cursor and cursor.isdigit() else 0
    try:
        hits, total = await search.search_athletes(
            meili,
            query,
            sport=sport,
            gender=gender,
            governorate=governorate,
            club_id=club,
            age_group=age_group,
            limit=limit,
            offset=offset,
        )
    except search.SearchUnavailableError as exc:
        raise SearchDownError(str(exc)) from exc
    following = offset + len(hits)
    return AthleteSearchPage(
        items=[
            AthleteSummary(
                id=hit.id,
                slug=hit.slug,
                name_ar=hit.name_ar,
                name_en=hit.name_en,
                display_name=display(hit.name_ar, hit.name_en, lang),
                gender=hit.gender,
                sports=list(hit.sports),
            )
            for hit in hits
        ],
        estimated_total=total,
        next_cursor=str(following) if len(hits) == limit and following < total else None,
    )
