"""The curator console's pages (build step 12): sign in through Keycloak, upload a CSV and follow
its batch, review the queue, match the athlete, verify or reject, and publish.

Pages call the module services, never the HTTP API, so the console and the API share every rule:
roles, four eyes, audit, outbox. Each action is a plain form that HTMX enhances: with HTMX the
server answers with the changed part of the page; without it, with a redirect to the full page
(post/redirect/get), so the console still works with JavaScript switched off.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Annotated, Any
from urllib.parse import urlencode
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
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import UnknownPluginError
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
    sport = console.plugins.sports.get(staged.sport_key)
    disciplines = {d.key: d for d in sport.disciplines} if sport else {}
    categories = {c.key: c for c in sport.categories} if sport else {}
    return {
        "staged": staged,
        "people": people,
        "discipline": disciplines.get(staged.discipline_key or ""),
        "category": categories.get(staged.category_key or ""),
    }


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
    allowed = {"matched", "verified", "rejected", "published"}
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
