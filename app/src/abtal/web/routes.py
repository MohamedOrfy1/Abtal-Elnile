"""The curator console's pages (build step 12): sign in through Keycloak, upload a CSV and follow
its batch, review the queue, match the athlete, verify or reject, and publish.

Pages call the module services, never the HTTP API, so the console and the API share every rule:
roles, four eyes, audit, outbox. Each action is a plain form that HTMX enhances: with HTMX the
server answers with the changed part of the page; without it, with a redirect to the full page
(post/redirect/get), so the console still works with JavaScript switched off.
"""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import date
from typing import Annotated, Any
from urllib.parse import quote, urlencode
from uuid import UUID

import structlog
from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import service as competitions
from abtal.modules.curation import service as curation
from abtal.platform.auth import InvalidTokenError, KeysUnavailableError, Role
from abtal.platform.oidc import OidcError, pkce_pair
from abtal.platform.sessions import BrowserSession, PendingSignIn, new_token
from abtal.platform.unit_of_work import UnitOfWork, unit_of_work
from abtal.sports.contracts import CompetitionLevel, EventRound, JsonObject
from abtal.sports.registry import UnknownPluginError
from abtal.sports.schemas import payload_from_row, row_from_payload
from abtal.web.console import (
    HOME,
    LANG_COOKIE,
    SESSION_COOKIE,
    Console,
    CurrentConsole,
    is_htmx,
    oidc_of,
    render,
    safe_next,
    set_session_cookie,
    settings_of,
    store_of,
    translator,
)
from abtal.web.i18n import parse_lang

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/console", include_in_schema=False)

PAGE_SIZE = 25

# Domain errors as (status, message key); the API maps the same errors to the same statuses.
_ERRORS: tuple[tuple[type[Exception], int, str], ...] = (
    (curation.SelfVerificationError, 403, "self-verification"),
    (curation.NotAllowedError, 403, "role-required"),
    (curation.BatchNotFoundError, 404, "not-found"),
    (curation.StagedResultNotFoundError, 404, "not-found"),
    (athletes.AthleteNotFoundError, 404, "not-found"),
    (competitions.ResultNotFoundError, 404, "not-found"),
    (curation.InvalidInputError, 422, "invalid-input"),
    (athletes.InvalidAthleteError, 422, "invalid-athlete"),
    (competitions.InvalidResultError, 422, "invalid-result"),
    (competitions.InvalidCompetitionError, 422, "invalid-competition"),
    (competitions.UnknownInCatalogError, 422, "unknown-in-catalog"),
    (UnknownPluginError, 422, "unknown-sport"),
    (curation.InvalidTransitionError, 409, "invalid-transition"),
    (competitions.ResultNotPublishedError, 409, "invalid-transition"),
    (curation.NotReadyError, 409, "not-ready"),
    (athletes.AthleteMergedError, 409, "athlete-merged"),
    (athletes.ExternalIdTakenError, 409, "external-id-taken"),
)
_HANDLED = (
    curation.CurationError,
    athletes.AthletesError,
    competitions.CompetitionsError,
    UnknownPluginError,
)


class ActionFailedError(Exception):
    def __init__(self, status_code: int, key: str, detail: str) -> None:
        self.status_code = status_code
        self.key = key
        self.detail = detail


def error_of(exc: Exception) -> ActionFailedError:
    for kind, status_code, key in _ERRORS:
        if isinstance(exc, kind):
            return ActionFailedError(status_code, key, str(exc))
    return ActionFailedError(422, "invalid-input", str(exc))


@contextmanager
def _as_action_errors() -> Iterator[None]:
    try:
        yield
    except _HANDLED as exc:
        raise error_of(exc) from exc


# ---------------------------------------------------------------- signing in and out


@router.get("")
async def home() -> RedirectResponse:
    return RedirectResponse(HOME, status_code=303)


@router.get("/sign-in")
async def sign_in(request: Request, next: str | None = None) -> RedirectResponse:
    state = new_token()
    verifier, challenge = pkce_pair()
    await store_of(request).save_pending(state, PendingSignIn(verifier, safe_next(next)))
    url = oidc_of(request).authorization_url(state=state, code_challenge=challenge)
    return RedirectResponse(url, status_code=303)


@router.get("/auth/callback")
async def auth_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> Response:
    t = translator(request)
    pending = await store_of(request).take_pending(state) if state else None
    if error or code is None or pending is None:
        logger.info("console.sign_in_failed", reason=error or "missing code or unknown state")
        return render(request, "message.html", t=t, status_code=400, message_key="auth.failed")
    try:
        tokens = await oidc_of(request).exchange_code(code, pending.code_verifier)
        principal = await request.app.state.token_verifier.verify(tokens.access_token)
    except (OidcError, InvalidTokenError, KeysUnavailableError) as exc:
        logger.warning("console.sign_in_failed", reason=str(exc))
        return render(request, "message.html", t=t, status_code=400, message_key="auth.failed")
    if not principal.has(Role.CURATOR):
        return render(
            request,
            "message.html",
            t=t,
            status_code=403,
            message_key="auth.no_role",
            show_sign_in=False,
        )
    session_id = new_token()
    session = BrowserSession(
        subject=principal.subject,
        username=principal.username,
        access_token=tokens.access_token,
        access_expires_at=tokens.expires_at,
        refresh_token=tokens.refresh_token,
        id_token=tokens.id_token,
        csrf_token=new_token(),
    )
    settings = settings_of(request)
    await store_of(request).save(session_id, session, settings.session_ttl_s)
    logger.info("console.signed_in", subject=principal.subject)
    response = RedirectResponse(pending.next_path, status_code=303)
    set_session_cookie(response, settings, session_id)
    return response


@router.post("/sign-out")
async def sign_out(console: CurrentConsole) -> Response:
    request = console.request
    session_id = request.cookies.get(SESSION_COOKIE)
    if session_id:
        await store_of(request).delete(session_id)
    after = f"{console.settings.public_url.rstrip('/')}/console/signed-out"
    url = oidc_of(request).logout_url(id_token=console.session.id_token, after=after)
    response = RedirectResponse(url, status_code=303)
    response.delete_cookie(SESSION_COOKIE, path="/console")
    return response


@router.get("/signed-out")
async def signed_out(request: Request) -> HTMLResponse:
    return render(request, "message.html", t=translator(request), message_key="auth.signed_out")


@router.get("/language/{lang}")
async def language(lang: str, next: str | None = None) -> RedirectResponse:
    response = RedirectResponse(safe_next(next), status_code=303)
    response.set_cookie(
        LANG_COOKIE, parse_lang(lang), max_age=365 * 86400, path="/", samesite="lax"
    )
    return response


# ---------------------------------------------------------------- upload and batches


@router.get("/upload")
async def upload_page(console: CurrentConsole) -> HTMLResponse:
    return console.render("upload.html", sports=sorted(console.plugins.sports))


@router.get("/templates/{sport}.csv")
async def csv_template(console: CurrentConsole, sport: str) -> Response:
    try:
        content = curation.sport_template(console.plugins, sport)
    except UnknownPluginError:
        return console.render("message.html", status_code=404, message_key="error.unknown-sport")
    return Response(
        content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{sport}-template.csv"'},
    )


@router.post("/batches")
async def upload(
    console: CurrentConsole,
    sport: Annotated[str, Form()],
    file: Annotated[UploadFile, File()],
) -> Response:
    content = await file.read(console.settings.csv_max_bytes + 1)
    try:
        with _as_action_errors():
            async with unit_of_work(console.database) as uow:
                batch = await curation.receive_csv(
                    uow,
                    console.plugins,
                    sport_key=sport,
                    filename=file.filename,
                    content=content,
                    principal=console.principal,
                    max_bytes=console.settings.csv_max_bytes,
                )
    except ActionFailedError as failure:
        return console.render(
            "upload.html",
            status_code=failure.status_code,
            sports=sorted(console.plugins.sports),
            failure=failure,
        )
    return RedirectResponse(f"/console/batches/{batch.id}", status_code=303)


@router.get("/batches/{batch_id}")
async def batch_page(console: CurrentConsole, batch_id: UUID) -> HTMLResponse:
    try:
        with _as_action_errors():
            async with unit_of_work(console.database) as uow:
                batch = await curation.get_batch(uow, batch_id, console.principal)
    except ActionFailedError as failure:
        return console.render("message.html", status_code=failure.status_code, failure=failure)
    name = "_batch.html" if is_htmx(console.request) else "batch.html"
    return console.render(name, batch=batch)


# ---------------------------------------------------------------- the review queue


def _filters(
    review_status: str | None,
    match_status: str | None,
    sport: str | None,
    batch: UUID | None,
    source: str | None = None,
) -> curation.StagedFilter:
    review = curation.ReviewStatus(review_status) if review_status else None
    match = curation.MatchStatus(match_status) if match_status else None
    return curation.StagedFilter(batch, review, match, sport or None, source or None)


def _queue_query(filters: curation.StagedFilter, **extra: str) -> str:
    params = {
        "review_status": filters.review_status.value if filters.review_status else "",
        "match_status": filters.match_status.value if filters.match_status else "",
        "sport": filters.sport_key or "",
        "batch": str(filters.batch_id) if filters.batch_id else "",
        "source": filters.athlete_external_id or "",
        **extra,
    }
    return urlencode({k: v for k, v in params.items() if v})


async def _queue(
    console: Console,
    filters: curation.StagedFilter,
    cursor: UUID | None,
    *,
    published: list[curation.PublishOutcome] | None = None,
    bulk_matched: curation.BulkMatchOutcome | None = None,
    approved: curation.ApprovalOutcome | None = None,
    failure: ActionFailedError | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    async with unit_of_work(console.database) as uow:
        items = await curation.list_staged(
            uow, filters, console.principal, limit=PAGE_SIZE, after=cursor
        )
    next_cursor = str(items[-1].id) if len(items) == PAGE_SIZE else None
    name = "_queue.html" if is_htmx(console.request) else "queue.html"
    return console.render(
        name,
        status_code=status_code,
        items=items,
        filters=filters,
        sports=sorted(console.plugins.sports),
        review_statuses=list(curation.ReviewStatus),
        match_statuses=list(curation.MatchStatus),
        next_query=_queue_query(filters, cursor=next_cursor) if next_cursor else None,
        first_query=_queue_query(filters) if cursor else None,
        published=published,
        bulk_matched=bulk_matched,
        approved=approved,
        max_approval=curation.MAX_APPROVAL,
        source_query=lambda external_id: urlencode({"source": external_id}),
        failure=failure,
    )


@router.get("/queue")
async def queue(
    *,
    console: CurrentConsole,
    review_status: Annotated[str | None, Query()] = None,
    match_status: Annotated[str | None, Query()] = None,
    sport: Annotated[str | None, Query()] = None,
    batch: Annotated[str | None, Query()] = None,
    source: Annotated[str | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
) -> HTMLResponse:
    try:
        filters = _filters(review_status or None, match_status or None, sport, _uuid(batch), source)
    except ValueError:
        filters = curation.StagedFilter()
    return await _queue(console, filters, _uuid(cursor))


@router.post("/publications")
async def publish_selected(
    console: CurrentConsole,
    staged_result_ids: Annotated[list[UUID] | None, Form()] = None,
    review_status: Annotated[str | None, Form()] = None,
    sport: Annotated[str | None, Form()] = None,
    batch: Annotated[str | None, Form()] = None,
) -> HTMLResponse:
    filters = _filters(review_status or None, None, sport, _uuid(batch))
    try:
        with _as_action_errors():
            outcomes = await curation.publish(
                console.database, console.plugins, staged_result_ids or [], console.principal
            )
    except ActionFailedError as failure:
        return await _queue(
            console, filters, None, failure=failure, status_code=failure.status_code
        )
    return await _queue(console, filters, None, published=outcomes)


# ---------------------------------------------------------------- bulk actions (build step 15d)


@router.post("/bulk/athletes")
async def create_athletes_from_source_ids(
    console: CurrentConsole,
    sport: Annotated[str | None, Form()] = None,
    batch: Annotated[str | None, Form()] = None,
    source: Annotated[str | None, Form()] = None,
) -> HTMLResponse:
    filters = _filters(None, None, sport, _uuid(batch), source)
    try:
        with _as_action_errors():
            outcome = await curation.create_athletes_from_source_ids(
                console.database, console.plugins, filters, console.principal
            )
    except ActionFailedError as failure:
        return await _queue(
            console, filters, None, failure=failure, status_code=failure.status_code
        )
    return await _queue(console, filters, None, bulk_matched=outcome)


@router.post("/bulk/approvals")
async def approve_all(
    console: CurrentConsole,
    sport: Annotated[str | None, Form()] = None,
    batch: Annotated[str | None, Form()] = None,
    source: Annotated[str | None, Form()] = None,
) -> HTMLResponse:
    filters = _filters(None, None, sport, _uuid(batch), source)
    try:
        with _as_action_errors():
            outcome = await curation.approve_all(
                console.database, console.plugins, filters, console.principal
            )
    except ActionFailedError as failure:
        return await _queue(
            console, filters, None, failure=failure, status_code=failure.status_code
        )
    return await _queue(console, filters, None, approved=outcome)


@router.get("/bulk/names")
async def name_groups_page(
    *,
    console: CurrentConsole,
    sport: Annotated[str | None, Query()] = None,
    batch: Annotated[str | None, Query()] = None,
    all: Annotated[str | None, Query()] = None,
) -> HTMLResponse:
    filters = _filters(None, None, sport, _uuid(batch))
    return await _name_groups(console, filters, choose_all=bool(all))


@router.post("/bulk/names")
async def create_athletes_from_names(
    console: CurrentConsole,
    keys: Annotated[list[str] | None, Form()] = None,
    sport: Annotated[str | None, Form()] = None,
    batch: Annotated[str | None, Form()] = None,
) -> HTMLResponse:
    filters = _filters(None, None, sport, _uuid(batch))
    if not keys:
        return await _name_groups(console, filters, none_chosen=True, status_code=422)
    try:
        with _as_action_errors():
            outcome = await curation.create_athletes_from_names(
                console.database, console.plugins, filters, keys, console.principal
            )
    except ActionFailedError as failure:
        return await _name_groups(
            console, filters, failure=failure, status_code=failure.status_code
        )
    return await _name_groups(console, filters, outcome=outcome)


async def _name_groups(
    console: Console,
    filters: curation.StagedFilter,
    *,
    choose_all: bool = False,
    none_chosen: bool = False,
    outcome: curation.BulkMatchOutcome | None = None,
    failure: ActionFailedError | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    groups: list[curation.NameGroup] = []
    try:
        with _as_action_errors():
            groups = await curation.name_groups(
                console.database, console.plugins, filters, console.principal
            )
    except ActionFailedError as refused:
        failure = failure or refused
        status_code = refused.status_code
    return console.render(
        "bulk_names.html",
        status_code=status_code,
        groups=groups,
        filters=filters,
        sports=sorted(console.plugins.sports),
        scope_query=_queue_query(filters),
        choose_all=choose_all,
        none_chosen=none_chosen,
        outcome=outcome,
        failure=failure,
    )


def _uuid(value: str | None) -> UUID | None:
    try:
        return UUID(value) if value else None
    except ValueError:
        return None


# ---------------------------------------------------------------- one staged result


async def _staged_view(console: Console, staged_id: UUID) -> dict[str, Any]:
    async with unit_of_work(console.database) as uow:
        staged = await curation.get_staged(uow, staged_id, console.principal)
        people: dict[UUID, athletes.Athlete] = {}
        wanted = [c.athlete_id for c in staged.candidates]
        if staged.athlete_id is not None:
            wanted.append(staged.athlete_id)
        for athlete_id in wanted:
            try:
                people[athlete_id] = await athletes.get_athlete(uow, athlete_id)
            except athletes.AthleteNotFoundError:
                continue
        current = await _current_result(uow, staged.result_id)
    sport = console.plugins.sports.get(staged.sport_key)
    disciplines = {d.key: d for d in sport.disciplines} if sport else {}
    categories = {c.key: c for c in sport.categories} if sport else {}
    mapping = sport.csv_mapping() if sport else None
    # Sport fields are edited in the CSV template's shape, so only payloads of its schema version.
    columns = mapping.columns if mapping else ()
    editable = mapping is not None and mapping.schema_version == staged.schema_version
    return {
        "staged": staged,
        "people": people,
        "discipline": disciplines.get(staged.discipline_key or ""),
        "category": categories.get(staged.category_key or ""),
        "disciplines": list(disciplines.values()),
        "categories": list(categories.values()),
        "levels": list(CompetitionLevel),
        "rounds": list(EventRound),
        "columns": columns if editable else (),
        "sport_values": row_from_payload(mapping, staged.payload) if mapping and editable else {},
        "current": current,
        "current_values": (
            row_from_payload(mapping, current.payload)
            if mapping and current and mapping.schema_version == current.schema_version
            else {}
        ),
    }


async def _current_result(uow: UnitOfWork, result_id: UUID | None) -> competitions.Result | None:
    """The latest version of a published result: corrections form a chain from the first."""
    found = await competitions.get_result(uow, result_id) if result_id else None
    while found is not None and (newer := await competitions.superseded_by(uow, found.id)):
        found = await competitions.get_result(uow, newer)
    return found


async def _staged_response(
    console: Console,
    staged_id: UUID,
    *,
    done: str | None = None,
    failure: ActionFailedError | None = None,
    status_code: int = 200,
    form: dict[str, str] | None = None,
) -> HTMLResponse:
    try:
        with _as_action_errors():
            view = await _staged_view(console, staged_id)
    except ActionFailedError as missing:
        return console.render("message.html", status_code=missing.status_code, failure=missing)
    name = "_staged.html" if is_htmx(console.request) else "staged.html"
    return console.render(
        name, status_code=status_code, done=done, failure=failure, form=form or {}, **view
    )


@router.get("/staged/{staged_id}")
async def staged_page(
    console: CurrentConsole, staged_id: UUID, done: str | None = None
) -> HTMLResponse:
    allowed = {
        "matched", "verified", "rejected", "published", "entered", "edited", "corrected",
        "retracted",
    }  # fmt: skip
    return await _staged_response(console, staged_id, done=done if done in allowed else None)


async def _after_action(
    console: Console,
    staged_id: UUID,
    done: str,
    failure: ActionFailedError | None,
    form: dict[str, str] | None = None,
) -> Response:
    if failure is not None:
        return await _staged_response(
            console, staged_id, failure=failure, status_code=failure.status_code, form=form
        )
    if is_htmx(console.request):
        return await _staged_response(console, staged_id, done=done)
    return RedirectResponse(f"/console/staged/{staged_id}?done={done}", status_code=303)


@router.post("/staged/{staged_id}/match")
async def confirm_athlete(
    console: CurrentConsole, staged_id: UUID, athlete_id: Annotated[UUID, Form()]
) -> Response:
    failure = None
    try:
        with _as_action_errors():
            async with unit_of_work(console.database) as uow:
                await curation.confirm_athlete(uow, staged_id, athlete_id, console.principal)
    except ActionFailedError as exc:
        failure = exc
    return await _after_action(console, staged_id, "matched", failure)


@router.post("/staged/{staged_id}/new-athlete")
async def create_athlete(
    *,
    console: CurrentConsole,
    staged_id: UUID,
    gender: Annotated[str, Form()],
    given_name_ar: Annotated[str, Form()] = "",
    family_name_ar: Annotated[str, Form()] = "",
    given_name_en: Annotated[str, Form()] = "",
    family_name_en: Annotated[str, Form()] = "",
    birth_date: Annotated[str, Form()] = "",
) -> Response:
    form = {
        "given_name_ar": given_name_ar,
        "family_name_ar": family_name_ar,
        "given_name_en": given_name_en,
        "family_name_en": family_name_en,
        "gender": gender,
        "birth_date": birth_date,
    }
    failure = None
    try:
        new = athletes.NewAthlete(
            athletes.AthleteNames(
                given_name_ar.strip() or None,
                family_name_ar.strip() or None,
                given_name_en.strip() or None,
                family_name_en.strip() or None,
            ),
            athletes.AthleteGender(gender),
            date.fromisoformat(birth_date) if birth_date else None,
        )
        with _as_action_errors():
            async with unit_of_work(console.database) as uow:
                await curation.create_athlete_for(uow, staged_id, new, console.principal)
    except ValueError as exc:  # an unknown gender or a malformed date
        failure = ActionFailedError(422, "invalid-athlete", str(exc))
    except ActionFailedError as exc:
        failure = exc
    return await _after_action(console, staged_id, "matched", failure, form)


@router.post("/staged/{staged_id}/verify")
async def verify(console: CurrentConsole, staged_id: UUID) -> Response:
    failure = None
    try:
        with _as_action_errors():
            async with unit_of_work(console.database) as uow:
                await curation.verify(uow, staged_id, console.principal)
    except ActionFailedError as exc:
        failure = exc
    return await _after_action(console, staged_id, "verified", failure)


@router.post("/staged/{staged_id}/reject")
async def reject(
    console: CurrentConsole, staged_id: UUID, reason: Annotated[str, Form()] = ""
) -> Response:
    failure = None
    try:
        with _as_action_errors():
            async with unit_of_work(console.database) as uow:
                await curation.reject(uow, staged_id, reason, console.principal)
    except ActionFailedError as exc:
        failure = exc
    return await _after_action(console, staged_id, "rejected", failure, {"reason": reason})


@router.post("/staged/{staged_id}/publish")
async def publish_one(console: CurrentConsole, staged_id: UUID) -> Response:
    failure = None
    try:
        with _as_action_errors():
            [outcome] = await curation.publish(
                console.database, console.plugins, [staged_id], console.principal
            )
        if outcome.error is not None:
            failure = error_of(outcome.error)
    except ActionFailedError as exc:
        failure = exc
    return await _after_action(console, staged_id, "published", failure)


# ---------------------------------------------------------------- fixing, entering, correcting


def _sport_payload(console: Console, sport_key: str, values: Mapping[str, str]) -> JsonObject:
    """The payload the sport fields of a form describe; ``ActionFailedError`` when they don't."""
    mapping = console.plugins.sport(sport_key).csv_mapping()
    payload, issues = payload_from_row(mapping, values)
    if issues:
        detail = "; ".join(f"{i.pointer}: {i.message}" for i in issues)
        raise ActionFailedError(422, "invalid-result", detail)
    return payload


async def _form(console: Console) -> dict[str, str]:
    form = await console.request.form()
    return {k: v for k, v in form.items() if isinstance(v, str) and k != "csrf_token"}


@router.post("/staged/{staged_id}/edit")
async def edit_staged(console: CurrentConsole, staged_id: UUID) -> Response:
    form = await _form(console)
    failure = None
    try:
        with _as_action_errors():
            async with unit_of_work(console.database) as uow:
                staged = await curation.get_staged(uow, staged_id, console.principal)
                sport_fields = [c.name for c in console.plugins.sport(staged.sport_key)
                                .csv_mapping().columns]  # fmt: skip
                payload = (
                    _sport_payload(console, staged.sport_key, form)
                    if any(name in form for name in sport_fields)
                    else None
                )
                edit = curation.StagedEdit(
                    source_url=form.get("source_url") or None,
                    competition_name_en=form.get("competition_name_en") or None,
                    competition_name_ar=form.get("competition_name_ar") or None,
                    competition_level=CompetitionLevel(form["competition_level"])
                    if form.get("competition_level")
                    else None,
                    event_date=date.fromisoformat(form["event_date"])
                    if form.get("event_date")
                    else None,
                    discipline_key=form.get("discipline") or None,
                    category_key=form.get("category") or None,
                    round=EventRound(form["round"]) if form.get("round") else None,
                    rank=int(form["rank"]) if form.get("rank") else None,
                    payload=payload,
                )
                await curation.edit_staged(uow, console.plugins, staged_id, edit, console.principal)
    except ValueError as exc:  # a malformed date, rank or choice
        failure = ActionFailedError(422, "invalid-input", str(exc))
    except ActionFailedError as exc:
        failure = exc
    return await _after_action(console, staged_id, "edited", failure, form)


@router.post("/staged/{staged_id}/correct")
async def correct_result(console: CurrentConsole, staged_id: UUID) -> Response:
    form = await _form(console)
    failure = None
    try:
        with _as_action_errors():
            async with unit_of_work(console.database) as uow:
                staged = await curation.get_staged(uow, staged_id, console.principal)
                current = await _current_result(uow, staged.result_id)
                if current is None:
                    raise curation.NotReadyError("the staged result isn't published")
                correction = competitions.ResultCorrection(
                    int(form["rank"]) if form.get("rank") else None,
                    _sport_payload(console, staged.sport_key, form),
                )
                await curation.correct_result(
                    uow,
                    console.plugins,
                    current.id,
                    correction=correction,
                    reason=form.get("reason", ""),
                    principal=console.principal,
                )
    except ValueError as exc:
        failure = ActionFailedError(422, "invalid-input", str(exc))
    except ActionFailedError as exc:
        failure = exc
    return await _after_action(console, staged_id, "corrected", failure, form)


@router.post("/staged/{staged_id}/retract")
async def retract_result(
    console: CurrentConsole, staged_id: UUID, reason: Annotated[str, Form()] = ""
) -> Response:
    failure = None
    try:
        with _as_action_errors():
            async with unit_of_work(console.database) as uow:
                staged = await curation.get_staged(uow, staged_id, console.principal)
                current = await _current_result(uow, staged.result_id)
                if current is None:
                    raise curation.NotReadyError("the staged result isn't published")
                await curation.retract_result(
                    uow, console.plugins, current.id, reason, console.principal
                )
    except ActionFailedError as exc:
        failure = exc
    return await _after_action(console, staged_id, "retracted", failure, {"reason": reason})


@router.get("/enter")
async def enter_page(console: CurrentConsole, sport: str | None = None) -> HTMLResponse:
    return _enter_form(console, sport)


def _enter_form(
    console: Console,
    sport_key: str | None,
    *,
    form: Mapping[str, str] | None = None,
    errors: Mapping[str, str] | None = None,
    failure: ActionFailedError | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    sports = sorted(console.plugins.sports)
    key = sport_key if sport_key and sport_key in console.plugins.sports else sports[0]
    sport = console.plugins.sport(key)
    return console.render(
        "enter.html",
        status_code=status_code,
        sports=sports,
        sport=key,
        disciplines=sport.disciplines,
        categories=sport.categories,
        columns=sport.csv_mapping().columns,
        levels=list(CompetitionLevel),
        rounds=list(EventRound),
        form=form or {},
        errors=errors or {},
        failure=failure,
    )


@router.post("/enter")
async def enter_result(console: CurrentConsole) -> Response:
    form = await _form(console)
    sport = form.pop("sport", "")
    try:
        async with unit_of_work(console.database) as uow:
            staged = await curation.enter_result(
                uow, console.plugins, sport_key=sport, row=form, principal=console.principal
            )
    except curation.InvalidEntryError as refused:
        errors = {_field_of(i.pointer): i.message for i in refused.issues}
        return _enter_form(console, sport, form=form, errors=errors, status_code=422)
    except _HANDLED as exc:
        failure = error_of(exc)
        return _enter_form(
            console, sport, form=form, failure=failure, status_code=failure.status_code
        )
    return RedirectResponse(f"/console/staged/{staged.id}?done=entered", status_code=303)


def _field_of(pointer: str) -> str:
    """The form field a problem's pointer names: "/payload/fencing/points" -> "fencing.points"."""
    parts = pointer.strip("/").split("/")
    return ".".join(parts[1:]) if parts[0] == "payload" else parts[0]


# ---------------------------------------------------------------- athletes and the audit log


async def _athlete_page(
    console: Console,
    slug: str,
    *,
    done: str | None = None,
    failure: ActionFailedError | None = None,
    form: Mapping[str, str] | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    try:
        with _as_action_errors():
            async with unit_of_work(console.database) as uow:
                athlete = await athletes.get_athlete_by_slug(uow, slug)
                survivor = (
                    await athletes.get_athlete(uow, athlete.merged_into_id)
                    if athlete.merged_into_id
                    else None
                )
                aliases = await athletes.alias_names(uow, athlete.id)
    except ActionFailedError as missing:
        return console.render("message.html", status_code=missing.status_code, failure=missing)
    return console.render(
        "athlete.html",
        status_code=status_code,
        athlete=athlete,
        survivor=survivor,
        aliases=aliases,
        governorates=sorted(athletes.GOVERNORATES),
        done=done,
        failure=failure,
        form=form or {},
    )


@router.get("/athletes")
async def find_athlete(console: CurrentConsole, slug: str = "") -> Response:
    """Open an athlete by the slug in their public address (/athletes/<slug>)."""
    slug = slug.strip().rstrip("/").rsplit("/", 1)[-1]
    if slug:
        return RedirectResponse(f"/console/athletes/{quote(slug)}", status_code=303)
    return console.render("athlete_find.html")


@router.get("/athletes/{slug}")
async def athlete_page(console: CurrentConsole, slug: str, done: str | None = None) -> HTMLResponse:
    allowed = {"edited", "alias_added", "merged"}
    return await _athlete_page(console, slug, done=done if done in allowed else None)


async def _after_athlete_action(
    console: Console,
    slug: str,
    done: str,
    failure: ActionFailedError | None,
    form: Mapping[str, str],
) -> Response:
    if failure is not None:
        return await _athlete_page(
            console, slug, failure=failure, form=form, status_code=failure.status_code
        )
    return RedirectResponse(f"/console/athletes/{quote(slug)}?done={done}", status_code=303)


@router.post("/athletes/{slug}/edit")
async def edit_athlete(console: CurrentConsole, slug: str) -> Response:
    form = await _form(console)
    failure = None
    try:
        names = athletes.AthleteNames(
            form.get("given_name_ar") or None,
            form.get("family_name_ar") or None,
            form.get("given_name_en") or None,
            form.get("family_name_en") or None,
        )
        changes = athletes.AthleteChanges(
            names=names,
            gender=athletes.AthleteGender(form.get("gender", "")),
            birth_date=date.fromisoformat(form["birth_date"]) if form.get("birth_date") else None,
            governorate=form.get("governorate") or None,
        )
        with _as_action_errors():
            async with unit_of_work(console.database) as uow:
                found = await athletes.get_athlete_by_slug(uow, slug)
                await curation.edit_athlete(uow, found.id, changes, principal=console.principal)
    except ValueError as exc:
        failure = ActionFailedError(422, "invalid-athlete", str(exc))
    except ActionFailedError as exc:
        failure = exc
    return await _after_athlete_action(console, slug, "edited", failure, form)


@router.post("/athletes/{slug}/alias")
async def add_alias(console: CurrentConsole, slug: str) -> Response:
    form = await _form(console)
    failure = None
    try:
        lang = athletes.NameLang(form.get("lang", ""))
        with _as_action_errors():
            async with unit_of_work(console.database) as uow:
                found = await athletes.get_athlete_by_slug(uow, slug)
                await curation.edit_athlete(
                    uow,
                    found.id,
                    athletes.AthleteChanges(),
                    aliases=[(form.get("name", ""), lang)],
                    principal=console.principal,
                )
    except ValueError as exc:
        failure = ActionFailedError(422, "invalid-input", str(exc))
    except ActionFailedError as exc:
        failure = exc
    return await _after_athlete_action(console, slug, "alias_added", failure, form)


@router.post("/athletes/{slug}/merge")
async def merge_athlete(console: CurrentConsole, slug: str) -> Response:
    form = await _form(console)
    failure = None
    into = form.get("into", "").strip().rstrip("/").rsplit("/", 1)[-1]
    try:
        with _as_action_errors():
            async with unit_of_work(console.database) as uow:
                duplicate = await athletes.get_athlete_by_slug(uow, slug)
                survivor = await athletes.get_athlete_by_slug(uow, into)
                await curation.merge_athletes(
                    uow,
                    console.plugins,
                    duplicate.id,
                    survivor.id,
                    reason=form.get("reason", ""),
                    principal=console.principal,
                )
    except ActionFailedError as exc:
        failure = exc
    if failure is None:
        return RedirectResponse(f"/console/athletes/{quote(into)}?done=merged", status_code=303)
    return await _after_athlete_action(console, slug, "merged", failure, form)


AUDIT_PAGE = 50


@router.get("/audit")
async def audit_page(
    *,
    console: CurrentConsole,
    entity_type: str = "",
    entity_id: str = "",
    actor: str = "",
    cursor: str = "",
) -> HTMLResponse:
    filters = curation.AuditFilter(entity_type or None, entity_id or None, actor or None)
    before = int(cursor) if cursor.isdigit() else None
    try:
        with _as_action_errors():
            async with unit_of_work(console.database) as uow:
                entries = await curation.read_audit(
                    uow, filters, console.principal, limit=AUDIT_PAGE, before=before
                )
    except ActionFailedError as failure:
        return console.render("message.html", status_code=failure.status_code, failure=failure)
    query = {"entity_type": entity_type, "entity_id": entity_id, "actor": actor}
    following = (
        urlencode({**{k: v for k, v in query.items() if v}, "cursor": entries[-1].id})
        if len(entries) == AUDIT_PAGE
        else None
    )
    return console.render("audit.html", entries=entries, filters=query, next_query=following)
