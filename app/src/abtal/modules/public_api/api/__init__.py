"""The public API (``/v1``, API contracts: "Public API"): read-only, published data, no sign-in.

Every answer carries an ``ETag`` and a ``Cache-Control`` lifetime from the contracts' table, so
Cloudflare serves most traffic; ``If-None-Match`` gets a ``304``. Names come in both languages,
with ``display_name`` in the language of ``?lang=`` or ``Accept-Language`` (English by default).
Athlete search (``GET /v1/athletes?q=``) goes to Meilisearch (ADR-006); the rest reads Postgres.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import RedirectResponse

from abtal.modules.public_api import service as public
from abtal.modules.public_api.domain import (
    AthleteProfile,
    AthleteSearchPage,
    CompetitionDetail,
    CompetitionPage,
    EventResults,
    Lang,
    RankingOut,
    RecordList,
    ResultOut,
    ResultPage,
    SportList,
    pick_lang,
)
from abtal.modules.search import service as search
from abtal.platform.db import Database
from abtal.platform.http.caching import cached_json
from abtal.platform.http.problems import ProblemError
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import PluginRegistry

router = APIRouter(prefix="/v1", tags=["public"])

DEFAULT_PAGE, MAX_PAGE = 20, 100
MINUTE, HOUR, DAY = 60, 3600, 86400
FIVE_MINUTES, TEN_MINUTES = 300, 600

Level = Literal["local", "national", "continental", "world"]


def _database(request: Request) -> Database:
    database: Database = request.app.state.database
    return database


def _plugins(request: Request) -> PluginRegistry:
    plugins: PluginRegistry = request.app.state.plugins
    return plugins


def _meili(request: Request) -> search.MeiliClient:
    meili: search.MeiliClient = request.app.state.meili
    return meili


def _lang(
    lang: Annotated[Lang | None, Query(description="Language of display_name")] = None,
    accept_language: Annotated[str | None, Header()] = None,
) -> Lang:
    return pick_lang(lang, accept_language)


def _today() -> datetime:
    return datetime.now(UTC)


Db = Annotated[Database, Depends(_database)]
Plugins = Annotated[PluginRegistry, Depends(_plugins)]
Meili = Annotated[search.MeiliClient, Depends(_meili)]
Language = Annotated[Lang, Depends(_lang)]
Limit = Annotated[int, Query(ge=1, le=MAX_PAGE)]


@contextmanager
def _as_problems() -> Iterator[None]:
    try:
        yield
    except public.NotFoundError as exc:
        raise ProblemError(404, "not-found", "Not found", str(exc)) from exc
    except public.SearchDownError as exc:
        raise ProblemError(503, "search-unavailable", "Search is unavailable", str(exc)) from exc


# ---------------------------------------------------------------- sports


@router.get("/sports", response_model=SportList, summary="Sports, their disciplines and categories")
async def sports(request: Request, plugins: Plugins, lang: Language) -> Response:
    return cached_json(request, public.sports(plugins, lang), max_age_s=HOUR)


@router.get(
    "/sports/{sport}/schemas/{version}",
    summary="The JSON Schema of a sport's result or match payload",
    responses={200: {"content": {"application/json": {}}}},
)
async def sport_schema(
    request: Request,
    plugins: Plugins,
    sport: str,
    version: int,
    kind: Literal["result", "match"] = "result",
) -> Response:
    with _as_problems():
        found = public.schema(plugins, sport, version, kind)
    return cached_json(request, found, max_age_s=DAY)


# ---------------------------------------------------------------- athletes


@router.get(
    "/athletes",
    response_model=AthleteSearchPage,
    summary="Search athletes by name, in Arabic or English, with filters",
    responses={503: {"description": "Search is unavailable"}},
)
async def search_athletes(
    *,
    request: Request,
    meili: Meili,
    lang: Language,
    q: Annotated[str, Query(max_length=100, examples=["نور الشربيني", "Mohammed"])] = "",
    sport: str | None = None,
    gender: Literal["m", "f"] | None = None,
    governorate: str | None = None,
    club: UUID | None = None,
    age_group: Annotated[
        str | None,
        Query(
            description="Athletes with published results in a category of this age group",
            examples=["senior", "u19", "junior"],
        ),
    ] = None,
    limit: Limit = DEFAULT_PAGE,
    cursor: str | None = None,
) -> Response:
    with _as_problems():
        page = await public.search_athletes(
            meili,
            lang,
            query=q,
            sport=sport,
            gender=gender,
            governorate=governorate,
            club=club,
            age_group=age_group,
            limit=limit,
            cursor=cursor,
        )
    return cached_json(request, page, max_age_s=MINUTE)


def _moved(request: Request, slug: str, old: str) -> RedirectResponse:
    path = request.url.path.replace(f"/athletes/{old}", f"/athletes/{slug}", 1)
    query = f"?{request.url.query}" if request.url.query else ""
    return RedirectResponse(path + query, status_code=301)


@router.get(
    "/athletes/{slug}",
    response_model=AthleteProfile,
    summary="An athlete's profile: names, clubs, latest results, rankings, records",
    responses={301: {"description": "The athlete was merged into another"}},
)
async def athlete(request: Request, database: Db, lang: Language, slug: str) -> Response:
    try:
        with _as_problems():
            async with unit_of_work(database) as uow:
                profile = await public.athlete_profile(uow, slug, lang, _today().date())
    except public.MovedError as moved:
        return _moved(request, moved.slug, slug)
    return cached_json(request, profile, max_age_s=FIVE_MINUTES)


@router.get(
    "/athletes/{slug}/results",
    response_model=ResultPage,
    summary="An athlete's career results, newest first",
)
async def athlete_results(
    *,
    request: Request,
    database: Db,
    lang: Language,
    slug: str,
    sport: str | None = None,
    level: Level | None = None,
    limit: Limit = DEFAULT_PAGE,
    cursor: UUID | None = None,
) -> Response:
    try:
        with _as_problems():
            async with unit_of_work(database) as uow:
                page = await public.athlete_results(
                    uow, slug, lang, sport=sport, level=level, limit=limit, after=cursor
                )
    except public.MovedError as moved:
        return _moved(request, moved.slug, slug)
    return cached_json(request, page, max_age_s=FIVE_MINUTES)


# ---------------------------------------------------------------- competitions and results


@router.get("/competitions", response_model=CompetitionPage, summary="Competitions, newest first")
async def competitions(
    *,
    request: Request,
    database: Db,
    lang: Language,
    sport: str | None = None,
    level: Level | None = None,
    country: Annotated[str | None, Query(pattern="^[A-Z]{3}$", examples=["EGY"])] = None,
    limit: Limit = DEFAULT_PAGE,
    cursor: UUID | None = None,
) -> Response:
    async with unit_of_work(database) as uow:
        page = await public.competition_list(
            uow, lang, sport=sport, level=level, country=country, limit=limit, after=cursor
        )
    return cached_json(request, page, max_age_s=FIVE_MINUTES)


@router.get(
    "/competitions/{competition_id}",
    response_model=CompetitionDetail,
    summary="A competition with its events",
)
async def competition(
    request: Request, database: Db, lang: Language, competition_id: UUID
) -> Response:
    with _as_problems():
        async with unit_of_work(database) as uow:
            found = await public.competition_detail(uow, competition_id, lang)
    return cached_json(request, found, max_age_s=FIVE_MINUTES)


@router.get(
    "/events/{event_id}/results",
    response_model=EventResults,
    summary="The placings in an event, with each result's sport payload",
)
async def event_results(request: Request, database: Db, lang: Language, event_id: UUID) -> Response:
    with _as_problems():
        async with unit_of_work(database) as uow:
            found = await public.event_results(uow, event_id, lang)
    return cached_json(request, found, max_age_s=FIVE_MINUTES)


@router.get(
    "/results/{result_id}",
    response_model=ResultOut,
    summary="One result with its source and correction chain",
)
async def result(request: Request, database: Db, lang: Language, result_id: UUID) -> Response:
    with _as_problems():
        async with unit_of_work(database) as uow:
            found = await public.result_detail(uow, result_id, lang)
    return cached_json(request, found, max_age_s=HOUR)


# ---------------------------------------------------------------- rankings and records


@router.get(
    "/rankings/{sport}/{discipline}/{category}",
    response_model=RankingOut,
    summary="A national ranking for one season (default: the current one)",
)
async def ranking(
    *,
    request: Request,
    database: Db,
    plugins: Plugins,
    lang: Language,
    sport: str,
    discipline: str,
    category: str,
    season: str | None = None,
) -> Response:
    with _as_problems():
        async with unit_of_work(database) as uow:
            found = await public.ranking(
                uow,
                plugins,
                lang,
                sport_key=sport,
                discipline=discipline,
                category=category,
                season=season,
                today=_today().date(),
            )
    return cached_json(request, found, max_age_s=TEN_MINUTES)


@router.get(
    "/records/{sport}",
    response_model=RecordList,
    summary="A sport's current national records; include_history adds previous holders",
)
async def records(
    *,
    request: Request,
    database: Db,
    plugins: Plugins,
    lang: Language,
    sport: str,
    include_history: bool = False,
) -> Response:
    with _as_problems():
        async with unit_of_work(database) as uow:
            found = await public.records(uow, plugins, sport, lang, history=include_history)
    return cached_json(request, found, max_age_s=TEN_MINUTES)
