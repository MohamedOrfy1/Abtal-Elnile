"""The public site (build step 14): home, athlete search, profiles, competitions, rankings and
records, server-rendered and enhanced with HTMX (ADR-004).

Every page is "an HTML page of the same shape" as its ``/v1`` endpoint, rendered from the same
public_api service call (API contracts), so the site and the API can never disagree. Arabic is
the default (right to left); ``?lang=en`` switches to English. The language lives in the URL,
not a cookie, so Cloudflare can cache every page for everyone (``Cache-Control`` and an ETag on
each). No accounts in v1: there is nothing to sign in to and nothing to follow.
"""

from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, date, datetime
from typing import Annotated, Literal
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from fastapi import APIRouter, Query, Request
from fastapi.responses import RedirectResponse, Response

from abtal.modules.public_api import service as public
from abtal.platform.http.caching import cached_html
from abtal.platform.unit_of_work import unit_of_work
from abtal.web.console import TEMPLATES, is_htmx
from abtal.web.i18n import Translator, parse_lang

router = APIRouter(include_in_schema=False)

MINUTE, FIVE_MINUTES, TEN_MINUTES = 60, 300, 600
PAGE = 24
COUNTED = 100  # results counted for an athlete's numbers (shown as 100+ beyond)


def _today() -> date:
    return datetime.now(UTC).date()


def _translator(request: Request) -> Translator:
    return Translator(parse_lang(request.query_params.get("lang")))


def _linker(t: Translator) -> Callable[..., str]:
    """Links that keep the page's language: ``link("/athletes", q="Nour")``."""

    def link(path: str, **params: object) -> str:
        query = {k: str(v) for k, v in params.items() if v not in (None, "")}
        if t.lang == "en":
            query["lang"] = "en"
        return f"{path}?{urlencode(query)}" if query else path

    return link


def _page(
    request: Request,
    name: str,
    *,
    max_age_s: int,
    status_code: int = 200,
    **context: object,
) -> Response:
    t = _translator(request)
    html = TEMPLATES.get_template(name).render(
        t=t,
        link=_linker(t),
        path=request.url.path,
        request=request,
        today=_today(),
        **context,
    )
    if status_code != 200:  # noqa: PLR2004
        return Response(html, status_code=status_code, media_type="text/html; charset=utf-8")
    return cached_html(request, html.encode(), max_age_s=max_age_s)


def _not_found(request: Request) -> Response:
    return _page(request, "site/not_found.html", max_age_s=MINUTE, status_code=404)


def _moved(request: Request, old: str, new: str) -> RedirectResponse:
    path = request.url.path.replace(f"/athletes/{old}", f"/athletes/{new}", 1)
    query = f"?{request.url.query}" if request.url.query else ""
    return RedirectResponse(path + query, status_code=301)


# ---------------------------------------------------------------- home


@router.get("/")
async def home(request: Request) -> Response:
    t = _translator(request)
    sports = public.sports(request.app.state.plugins, t.lang)
    async with unit_of_work(request.app.state.database) as uow:
        latest = await public.competition_list(
            uow, t.lang, sport=None, level=None, country=None, limit=6, after=None
        )
    try:
        athletes = (
            await public.search_athletes(
                request.app.state.meili,
                t.lang,
                query="",
                sport=None,
                gender=None,
                governorate=None,
                club=None,
                limit=1,
                cursor=None,
            )
        ).estimated_total
    except public.SearchDownError:
        athletes = None
    return _page(
        request,
        "site/home.html",
        max_age_s=MINUTE,
        active="home",
        sports=sports.items,
        latest=latest.items,
        athlete_count=athletes,
    )


# ---------------------------------------------------------------- athletes


@router.get("/athletes")
async def athletes(
    *,
    request: Request,
    q: Annotated[str, Query(max_length=100)] = "",
    sport: str | None = None,
    gender: Literal["m", "f"] | None = None,
    cursor: str | None = None,
) -> Response:
    t = _translator(request)
    try:
        found = await public.search_athletes(
            request.app.state.meili,
            t.lang,
            query=q,
            sport=sport or None,
            gender=gender,
            governorate=None,
            club=None,
            limit=PAGE,
            cursor=cursor,
        )
        down = False
    except public.SearchDownError:
        found, down = None, True
    sports = public.sports(request.app.state.plugins, t.lang).items
    return _page(
        request,
        "site/_hits.html" if is_htmx(request) else "site/athletes.html",
        max_age_s=MINUTE,
        active="athletes",
        found=found,
        down=down,
        q=q,
        sport=sport or "",
        gender=gender or "",
        sports=sports,
    )


@router.get("/athletes/{slug}")
async def athlete(request: Request, slug: str) -> Response:
    t = _translator(request)
    try:
        async with unit_of_work(request.app.state.database) as uow:
            profile = await public.athlete_profile(uow, slug, t.lang, _today())
            career = await public.athlete_results(
                uow, slug, t.lang, sport=None, level=None, limit=COUNTED, after=None
            )
    except public.NotFoundError:
        return _not_found(request)
    except public.MovedError as moved:
        return _moved(request, slug, moved.slug)
    titles = sum(1 for r in career.items if r.rank == 1)
    best = min((r.rank for r in profile.rankings), default=None)
    return _page(
        request,
        "site/athlete.html",
        max_age_s=FIVE_MINUTES,
        active="athletes",
        athlete=profile,
        best_rank=best,
        titles=titles,
        result_count=len(career.items),
        more_than=career.next_cursor is not None,
        updated=max((r.published_at for r in profile.latest_results), default=None),
    )


@router.get("/athletes/{slug}/results")
async def athlete_results(request: Request, slug: str, cursor: UUID | None = None) -> Response:
    t = _translator(request)
    try:
        async with unit_of_work(request.app.state.database) as uow:
            profile = await public.athlete_profile(uow, slug, t.lang, _today())
            page = await public.athlete_results(
                uow, slug, t.lang, sport=None, level=None, limit=PAGE, after=cursor
            )
    except public.NotFoundError:
        return _not_found(request)
    except public.MovedError as moved:
        return _moved(request, slug, moved.slug)
    return _page(
        request,
        "site/athlete_results.html",
        max_age_s=FIVE_MINUTES,
        active="athletes",
        athlete=profile,
        page=page,
    )


# ---------------------------------------------------------------- competitions


@router.get("/competitions")
async def competitions(
    request: Request, sport: str | None = None, cursor: UUID | None = None
) -> Response:
    t = _translator(request)
    async with unit_of_work(request.app.state.database) as uow:
        page = await public.competition_list(
            uow, t.lang, sport=sport or None, level=None, country=None, limit=PAGE, after=cursor
        )
    return _page(
        request,
        "site/competitions.html",
        max_age_s=FIVE_MINUTES,
        active="competitions",
        page=page,
        sport=sport or "",
        sports=public.sports(request.app.state.plugins, t.lang).items,
    )


@router.get("/competitions/{competition_id}")
async def competition(request: Request, competition_id: UUID) -> Response:
    t = _translator(request)
    try:
        async with unit_of_work(request.app.state.database) as uow:
            detail = await public.competition_detail(uow, competition_id, t.lang)
            placings = [
                await public.event_results(uow, event.id, t.lang) for event in detail.events
            ]
    except public.NotFoundError:
        return _not_found(request)
    return _page(
        request,
        "site/competition.html",
        max_age_s=FIVE_MINUTES,
        active="competitions",
        competition=detail,
        placings=placings,
        titles=sum(1 for p in placings for r in p.items if r.rank == 1),
        sources=_sources(r.source_url for p in placings for r in p.items),
        names=_names(request, t, detail.sport),
    )


def _sources(urls: Iterable[str | None], most: int = 3) -> list[tuple[str, str]]:
    """The distinct sites results came from, as (host, a link to one of their pages)."""
    found: dict[str, str] = {}
    for url in urls:
        if not url:
            continue
        host = urlsplit(url).netloc
        if host and host not in found:
            found[host] = url
    return list(found.items())[:most]


# ---------------------------------------------------------------- rankings and records


def _names(request: Request, t: Translator, sport_key: str) -> Mapping[str, str]:
    """Discipline and category names by key, in the page's language."""
    for sport in public.sports(request.app.state.plugins, t.lang).items:
        if sport.key == sport_key:
            disciplines = {d.key: d.display_name for d in sport.disciplines}
            return disciplines | {c.key: c.display_name for c in sport.categories}
    return {}


@router.get("/rankings")
async def rankings_home(request: Request) -> Response:
    t = _translator(request)
    first = public.sports(request.app.state.plugins, t.lang).items[0]
    return RedirectResponse(_linker(t)(f"/rankings/{first.key}"), status_code=303)


@router.get("/rankings/{sport}")
async def rankings_of_sport(
    *,
    request: Request,
    sport: str,
    discipline: str | None = None,
    category: str | None = None,
    season: str | None = None,
) -> Response:
    """The sport's first senior ranking, or the one the picker form asks for."""
    t = _translator(request)
    sports = public.sports(request.app.state.plugins, t.lang).items
    found = next((s for s in sports if s.key == sport), None)
    if found is None:
        return _not_found(request)
    senior = next((c for c in found.categories if c.age_group == "senior"), found.categories[0])
    target = f"/rankings/{sport}/{discipline or found.disciplines[0].key}/{category or senior.key}"
    return RedirectResponse(_linker(t)(target, season=season), status_code=303)


@router.get("/rankings/{sport}/{discipline}/{category}")
async def ranking(
    request: Request, sport: str, discipline: str, category: str, season: str | None = None
) -> Response:
    t = _translator(request)
    try:
        async with unit_of_work(request.app.state.database) as uow:
            found = await public.ranking(
                uow,
                request.app.state.plugins,
                t.lang,
                sport_key=sport,
                discipline=discipline,
                category=category,
                season=season or None,
                today=_today(),
            )
    except public.NotFoundError:
        return _not_found(request)
    sports = public.sports(request.app.state.plugins, t.lang).items
    return _page(
        request,
        "site/ranking.html",
        max_age_s=TEN_MINUTES,
        active="rankings",
        ranking=found,
        sports=sports,
        sport=next(s for s in sports if s.key == sport),
        names=_names(request, t, sport),
        seasons=_recent_seasons(request, sport),
    )


def _recent_seasons(request: Request, sport_key: str, count: int = 5) -> list[str]:
    """The current season and the ones before it, by the sport's own season rule."""
    sport = request.app.state.plugins.sport(sport_key)
    today = _today()
    seasons: list[str] = []
    for years_back in range(count + 2):
        season = sport.season_of(date(today.year - years_back, today.month, min(today.day, 28)))
        if season not in seasons:
            seasons.append(season)
    return seasons[:count]


@router.get("/records")
async def records_home(request: Request) -> Response:
    """The first sport that holds national records (squash and fencing keep none)."""
    t = _translator(request)
    sports = public.sports(request.app.state.plugins, t.lang).items
    target = sports[0].key
    async with unit_of_work(request.app.state.database) as uow:
        for sport in sports:
            found = await public.records(
                uow, request.app.state.plugins, sport.key, t.lang, history=False
            )
            if found.items:
                target = sport.key
                break
    return RedirectResponse(_linker(t)(f"/records/{target}"), status_code=303)


@router.get("/records/{sport}")
async def records(request: Request, sport: str, history: bool = False) -> Response:
    t = _translator(request)
    try:
        async with unit_of_work(request.app.state.database) as uow:
            found = await public.records(
                uow, request.app.state.plugins, sport, t.lang, history=history
            )
    except public.NotFoundError:
        return _not_found(request)
    sports = public.sports(request.app.state.plugins, t.lang).items
    return _page(
        request,
        "site/records.html",
        max_age_s=TEN_MINUTES,
        active="records",
        records=found,
        sports=sports,
        sport=next(s for s in sports if s.key == sport),
        history=history,
        names=_names(request, t, sport),
    )
