"""The curation rules without a database: reading uploads, drafting rows through a real sport
plug-in, scoring athlete matches, and who may do what to a staged result."""

from dataclasses import replace
from datetime import date
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from abtal.modules.curation.domain import (
    POSSIBLE_MATCH,
    TOP_SUGGESTION,
    AthleteFields,
    BirthDateCheck,
    EventRound,
    InvalidInputError,
    InvalidTransitionError,
    MatchStatus,
    NotReadyError,
    ReviewStatus,
    SelfVerificationError,
    SkipReason,
    StagedEdit,
    StagedResult,
    adapter_subject,
    approval_skip_reason,
    check_can_match,
    check_can_publish,
    check_can_reject,
    check_can_verify,
    compare_birth_dates,
    draft_rows,
    draft_source_item,
    edited,
    external_key,
    match_score,
    read_csv,
    source_item_problem,
    split_name,
)
from abtal.sports.contracts import (
    AthleteIn,
    CompetitionLevel,
    EventIn,
    StagedMatchIn,
    StagedResultIn,
    ValidationIssue,
)
from abtal.sports.registry import load_registry

pytestmark = pytest.mark.unit

SQUASH = load_registry().sport("squash")
HEADER = (
    "source_ref,source_url,competition_name_en,event_date,discipline,category,rank,"
    "athlete_name_en,athlete_birth_date,placement_round,matches_won"
)
GOOD = (
    "r1,https://egsquash.example/2026/nats,National Championships 2026,2026-10-14,"
    "singles,senior_women,1,Nour Samy,2001-03-04,W,5"
)


def rows(*lines: str, header: str = HEADER) -> list[dict[str, str]]:
    return read_csv("\n".join((header, *lines)).encode())[1]


# ---------------------------------------------------------------- reading the file


def test_a_csv_with_a_byte_order_mark_reads_fine() -> None:
    header, found = read_csv(("﻿" + HEADER + "\n" + GOOD).encode())

    assert header[0] == "source_ref"
    assert found[0]["athlete_name_en"] == "Nour Samy"


@pytest.mark.parametrize(
    ("content", "message"),
    [
        pytest.param(b"\xff\xfe" + HEADER.encode("utf-16-le"), "not UTF-8", id="utf-16"),
        pytest.param(b"", "empty", id="empty"),
        pytest.param(b"source_ref,rank\nr1,1", "missing competition_name_en", id="missing"),
        pytest.param((HEADER + ",rank").encode(), "repeats rank", id="repeated"),
    ],
)
def test_files_the_worker_could_never_read_are_refused(content: bytes, message: str) -> None:
    with pytest.raises(InvalidInputError, match=message):
        read_csv(content)


# ---------------------------------------------------------------- drafting rows


def test_a_good_row_becomes_a_clean_draft() -> None:
    [draft], skipped = draft_rows(rows(GOOD), SQUASH)

    assert skipped == []
    assert draft.issues == ()
    assert (draft.row_number, draft.source_ref, draft.rank) == (2, "r1", 1)
    assert draft.payload == {"placement_round": "W", "matches_won": 5}
    assert draft.athlete == AthleteFields(name_en="Nour Samy", birth_date=date(2001, 3, 4))
    assert (draft.competition_level, draft.round) == (CompetitionLevel.NATIONAL, EventRound.FINAL)
    assert external_key("squash", draft.source_ref) == "csv:squash:r1"


def test_every_problem_in_a_row_is_listed_with_its_column() -> None:
    bad = "r1,,National Championships 2026,14/10/2026,doubles,senior_kids,0,,,QQ,"

    [draft], _ = draft_rows(rows(bad), SQUASH)

    assert {issue.pointer for issue in draft.issues} == {
        "/source_url",
        "/event_date",
        "/discipline",
        "/category",
        "/rank",
        "/athlete_name_en",
        "/payload/placement_round",
    }


def test_the_sports_own_rules_check_the_payload() -> None:
    lost_in_qf_but_won_five = GOOD.replace(",W,5", ",QF,5")

    [draft], _ = draft_rows(rows(lost_in_qf_but_won_five), SQUASH)

    assert [issue.pointer for issue in draft.issues] == ["/payload/matches_won"]


def test_rows_without_a_ref_or_repeating_one_are_skipped() -> None:
    drafts, skipped = draft_rows(rows(GOOD, GOOD, GOOD.replace("r1,", ",", 1)), SQUASH)

    assert [d.row_number for d in drafts] == [2]
    assert [(s.row_number, s.issues[0].message) for s in skipped] == [
        (3, "repeats row 2's source_ref 'r1'"),
        (4, "is required"),
    ]


def test_optional_columns_are_read_when_given() -> None:
    header = HEADER + ",competition_level,round,athlete_external_id,athlete_name_ar"
    line = GOOD + ",World,draw,uipm:EGY-0042,نور سامي"

    [draft], _ = draft_rows(rows(line, header=header), SQUASH)

    assert draft.issues == ()
    assert (draft.competition_level, draft.round) == (CompetitionLevel.WORLD, EventRound.DRAW)
    assert (draft.athlete.external_id, draft.athlete.name_ar) == ("uipm:EGY-0042", "نور سامي")


def test_bad_optional_values_are_problems_not_guesses() -> None:
    header = HEADER + ",competition_level,round,athlete_external_id"
    line = GOOD + ",olympic,repechage,EGY-0042"

    [draft], _ = draft_rows(rows(line, header=header), SQUASH)

    assert [i.pointer for i in draft.issues] == [
        "/athlete_external_id",
        "/competition_level",
        "/round",
    ]


def test_an_uploaded_source_file_is_not_supported_yet() -> None:
    header = HEADER.replace("source_url", "source_file")
    line = GOOD.replace("https://egsquash.example/2026/nats", "nats.pdf")

    [draft], _ = draft_rows(rows(line, header=header), SQUASH)

    assert draft.issues == (
        ValidationIssue(
            "/source_url", "uploaded source files are not supported yet: give the source_url"
        ),
    )


# ---------------------------------------------------------------- items from a source adapter

PERMALINK = "https://en.wikipedia.org/w/index.php?title=2025%E2%80%9326_PSA_Squash_Tour&oldid=1"
ASAL = AthleteIn(name_en="Mostafa  Asal", nation="EGY", external_id="enwiki:Mostafa_Asal")
HONG_KONG = EventIn(
    "Milwaukee Hong Kong Open",
    date(2025, 12, 7),
    "singles",
    "senior_men",
    city="Hong Kong",
    country="China",
    competition_level=CompetitionLevel.WORLD,
    round=EventRound.DRAW,
)
WON = StagedResultIn(
    "wikipedia_squash:2025-12-07:Hong_Kong_Open_(squash):senior_men:Mostafa_Asal",
    PERMALINK,
    HONG_KONG,
    ASAL,
    1,
    {"placement_round": "W"},
    1,
)


def test_a_good_source_item_becomes_a_clean_draft() -> None:
    draft = draft_source_item(3, WON, SQUASH)

    assert draft.issues == ()
    assert (draft.row_number, draft.source_ref, draft.source_url) == (
        3,
        WON.external_key,
        PERMALINK,
    )
    assert (draft.competition_level, draft.round) == (CompetitionLevel.WORLD, EventRound.DRAW)
    assert (draft.discipline_key, draft.category_key, draft.event_date) == (
        "singles",
        "senior_men",
        date(2025, 12, 7),
    )
    assert draft.athlete == AthleteFields(name_en="Mostafa Asal", external_id="enwiki:Mostafa_Asal")


def test_every_problem_in_a_source_item_is_listed() -> None:
    broken = replace(
        WON,
        source_url="en.wikipedia.org/wiki/X",
        event=replace(HONG_KONG, competition_name_en="  ", category="doubles"),
        athlete=AthleteIn(nation="EGY", external_id="Mostafa Asal"),
        rank=0,
        payload={"placement_round": "R128"},
    )

    pointers = {issue.pointer for issue in draft_source_item(1, broken, SQUASH).issues}

    assert pointers == {
        "/source_url",
        "/competition_name_en",
        "/category",
        "/athlete_external_id",
        "/athlete_name_en",
        "/rank",
        "/payload/placement_round",
    }


def test_an_unknown_discipline_still_gets_the_schema_checked() -> None:
    odd = replace(WON, event=replace(HONG_KONG, discipline="doubles"), payload={})

    pointers = {issue.pointer for issue in draft_source_item(1, odd, SQUASH).issues}

    assert pointers == {"/discipline", "/payload"}


def test_an_unknown_schema_version_is_a_problem() -> None:
    odd = replace(WON, event=replace(HONG_KONG, discipline="doubles"), schema_version=9)

    issues = draft_source_item(1, odd, SQUASH).issues

    assert ValidationIssue("/payload", "unknown schema version 9") in issues


def test_items_that_can_never_be_staged() -> None:
    match = StagedMatchIn(
        "wikipedia_squash:m1", PERMALINK, HONG_KONG, "F", 1, (ASAL, ASAL), 1, {}, 1
    )
    foreign = replace(WON, athlete=replace(ASAL, nation="NZL"))
    stray = replace(WON, external_key="csv:squash:r1")

    assert source_item_problem("wikipedia_squash", WON) is None
    assert source_item_problem("wikipedia_squash", match) == ValidationIssue(
        "", "matches are not staged yet: they arrive with head-to-heads"
    )
    problem = source_item_problem("wikipedia_squash", foreign)
    assert problem is not None
    assert problem.pointer == "/athlete/nation"
    problem = source_item_problem("wikipedia_squash", stray)
    assert problem is not None
    assert problem.pointer == "/external_key"


def test_an_adapter_enters_rows_under_its_own_name() -> None:
    assert adapter_subject("wikipedia_squash") == "adapter:wikipedia_squash"


# ---------------------------------------------------------------- matching


@pytest.mark.parametrize(
    ("similarity", "birth", "expected"),
    [
        (1.0, BirthDateCheck.SAME, 1.0),
        (1.0, BirthDateCheck.UNKNOWN, 0.85),  # names alone: top suggestion, never confirmed
        (1.0, BirthDateCheck.DIFFERENT, 0.7),  # same name, different person? only possible
        (0.6, BirthDateCheck.SAME, 0.72),
        (0.6, BirthDateCheck.UNKNOWN, 0.57),  # not suggested
    ],
)
def test_match_scores(similarity: float, birth: BirthDateCheck, expected: float) -> None:
    assert match_score(similarity, birth) == expected


def test_the_thresholds_follow_the_domain_model() -> None:
    assert (TOP_SUGGESTION, POSSIBLE_MATCH) == (0.85, 0.6)


@given(st.floats(0, 1), st.floats(0, 1), st.sampled_from(BirthDateCheck))
def test_a_more_similar_name_never_scores_lower(a: float, b: float, birth: BirthDateCheck) -> None:
    low, high = sorted((a, b))

    assert 0 <= match_score(low, birth) <= match_score(high, birth) <= 1


def test_birth_dates_compare_only_when_both_are_known() -> None:
    assert compare_birth_dates(None, date(2001, 3, 4)) is BirthDateCheck.UNKNOWN
    assert compare_birth_dates(date(2001, 3, 4), date(2001, 3, 4)) is BirthDateCheck.SAME
    assert compare_birth_dates(date(2001, 3, 4), date(2001, 4, 3)) is BirthDateCheck.DIFFERENT


# ---------------------------------------------------------------- review rules

STAGED = StagedResult(
    id=UUID("0193f1c4-0000-7000-8000-000000000001"),
    batch_id=UUID("0193f1c4-0000-7000-8000-000000000002"),
    external_key="csv:squash:r1",
    row_number=2,
    sport_key="squash",
    source_url="https://egsquash.example/2026/nats",
    competition_name_en="National Championships 2026",
    competition_name_ar=None,
    competition_level=CompetitionLevel.NATIONAL,
    event_date=date(2026, 10, 14),
    discipline_key="singles",
    category_key="senior_women",
    round=EventRound.FINAL,
    athlete=AthleteFields(name_en="Nour Samy"),
    rank=1,
    payload={"placement_round": "W"},
    schema_version=1,
    validation_errors=(),
    match_status=MatchStatus.CONFIRMED,
    athlete_id=UUID("0193f1c4-0000-7000-8000-000000000003"),
    review_status=ReviewStatus.PENDING,
    entered_by="kc-curator",
    verified_by=None,
    rejection_reason=None,
    result_id=None,
)


def test_a_clean_matched_row_can_be_verified_by_someone_else() -> None:
    check_can_verify(STAGED, "kc-editor")


def test_nobody_verifies_their_own_entry() -> None:
    with pytest.raises(SelfVerificationError, match="Another editor must verify it"):
        check_can_verify(STAGED, "kc-curator")


@pytest.mark.parametrize(
    "changes",
    [
        {"validation_errors": (ValidationIssue("/rank", "is required"),)},
        {"match_status": MatchStatus.SUGGESTED, "athlete_id": None},
    ],
)
def test_rows_with_problems_or_no_athlete_are_not_ready(changes: dict[str, object]) -> None:
    with pytest.raises(NotReadyError):
        check_can_verify(replace(STAGED, **changes), "kc-editor")  # type: ignore[arg-type]


def test_only_pending_rows_are_matched_or_verified() -> None:
    verified = replace(STAGED, review_status=ReviewStatus.VERIFIED, verified_by="kc-editor")

    with pytest.raises(InvalidTransitionError):
        check_can_match(verified)
    with pytest.raises(InvalidTransitionError):
        check_can_verify(verified, "kc-editor-2")
    check_can_publish(verified)
    check_can_reject(verified)


def test_published_and_rejected_rows_are_final() -> None:
    for status in (ReviewStatus.PUBLISHED, ReviewStatus.REJECTED):
        final = replace(STAGED, review_status=status)
        with pytest.raises(InvalidTransitionError):
            check_can_reject(final)
        with pytest.raises(InvalidTransitionError):
            check_can_publish(final)


# ---------------------------------------------------------------- bulk curation


@pytest.mark.parametrize(
    ("changes", "editor", "expected"),
    [
        ({}, "kc-editor", None),
        ({}, "kc-curator", SkipReason.ENTERED_BY_YOU),
        (
            {"validation_errors": (ValidationIssue("/rank", "is required"),)},
            "kc-editor",
            SkipReason.HAS_PROBLEMS,
        ),
        (
            {"match_status": MatchStatus.SUGGESTED, "athlete_id": None},
            "kc-editor",
            SkipReason.NO_ATHLETE,
        ),
        (
            {"review_status": ReviewStatus.VERIFIED, "verified_by": "kc-editor-2"},
            "kc-curator",
            None,
        ),
    ],
    ids=["ready", "own entry", "problems", "no athlete", "verified: publish only"],
)
def test_approve_all_skips_what_verifying_one_row_would_refuse(
    changes: dict[str, object], editor: str, expected: SkipReason | None
) -> None:
    staged = replace(STAGED, **changes)  # type: ignore[arg-type]
    assert approval_skip_reason(staged, editor) is expected


@given(
    entered_by=st.sampled_from(["kc-curator", "kc-editor"]),
    edited_by=st.sampled_from([(), ("kc-editor",), ("kc-curator", "kc-other")]),
    has_problems=st.booleans(),
    match=st.sampled_from(list(MatchStatus)),
)
def test_approve_all_and_verify_agree_on_every_pending_row(
    entered_by: str, edited_by: tuple[str, ...], has_problems: bool, match: MatchStatus
) -> None:
    staged = replace(
        STAGED,
        entered_by=entered_by,
        edited_by=edited_by,
        match_status=match,
        validation_errors=(ValidationIssue("", "bad"),) if has_problems else (),
    )
    try:
        check_can_verify(staged, "kc-editor")
    except (SelfVerificationError, NotReadyError):
        verifiable = False
    else:
        verifiable = True
    assert (approval_skip_reason(staged, "kc-editor") is None) is verifiable


@pytest.mark.parametrize(
    ("full", "expected"),
    [
        ("Nour El Sherbini", ("Nour", "El Sherbini")),
        ("  Ali   Farag ", ("Ali", "Farag")),
        ("نور الشربيني", ("نور", "الشربيني")),
        ("Salah", None),
        ("", None),
        (None, None),
    ],
)
def test_a_full_name_splits_into_given_and_family(
    full: str | None, expected: tuple[str, str] | None
) -> None:
    assert split_name(full) == expected


# ---------------------------------------------------------------- editing a staged result

SQUASH = load_registry().sport("squash")


def test_an_edit_changes_only_the_fields_given_and_records_the_editor() -> None:
    after = edited(STAGED, StagedEdit(rank=2, competition_name_en="  Open  2026 "), SQUASH, "kc-ed")

    assert (after.rank, after.competition_name_en) == (2, "Open 2026")
    assert after.event_date == STAGED.event_date
    assert after.edited_by == ("kc-ed",)
    assert edited(after, StagedEdit(rank=3), SQUASH, "kc-ed").edited_by == ("kc-ed",)


def test_an_edit_finds_the_rows_problems_again_but_keeps_the_athletes() -> None:
    athlete_issue = ValidationIssue("/athlete_external_id", "is not like source:id")
    staged = replace(STAGED, validation_errors=(athlete_issue,))

    after = edited(staged, StagedEdit(discipline_key="doubles", rank=0), SQUASH, "kc-ed")

    assert [i.pointer for i in after.validation_errors] == [
        "/athlete_external_id",
        "/discipline",
        "/rank",
    ]


def test_an_empty_edit_is_refused() -> None:
    with pytest.raises(InvalidInputError):
        edited(STAGED, StagedEdit(), SQUASH, "kc-ed")
