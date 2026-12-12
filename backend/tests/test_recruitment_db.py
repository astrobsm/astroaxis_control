"""Recruitment and onboarding, against a real PostgreSQL.

WHAT THIS FILE IS FOR, AND WHAT tests/test_recruitment.py IS FOR
----------------------------------------------------------------
test_recruitment.py reads the source and the pure functions: it proves the
answer columns are never named in a candidate-reachable path, that the
composite arithmetic is right, that the letters say what they must. It never
opens a database, so it cannot see a single thing about how the module
behaves once rows exist.

Everything in THIS file needs the database to be true:

  * a link that stops working when the vacancy closes
  * a token that cannot be replayed as a token of another kind
  * one candidate who cannot see another candidate's paper
  * a paper dealt once, so a refresh is not a reshuffle
  * a row that the database itself refuses to let anybody edit

Those are the properties that would actually hurt somebody if they broke,
and none of them can be checked by reading code.

RUNNING IT
----------
Needs TEST_DATABASE_URL pointing at a THROWAWAY database:

    TEST_DATABASE_URL=postgresql+asyncpg://user:pw@127.0.0.1:5432/x_test \\
      python -m pytest tests/test_recruitment_db.py

Without it every test here skips rather than touching anything real.

The migration is applied through tests/_migrations.py, which runs the actual
migration file rather than a copy of its SQL -- see that file for why
alembic itself cannot be imported from here.
"""
from __future__ import annotations

import os
import uuid
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from _migrations import apply_migration                     # noqa: E402
from app.services import handbook as hb                      # noqa: E402
from app.services import hiring                              # noqa: E402
from app.services import recruitment as svc                  # noqa: E402

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MIGRATION = "a7023456789z_recruitment.py"

# The recruitment tables reference users(id) and staff(id). Only the columns
# this module actually reads are created here: a test fixture that mirrors
# the whole application schema is a second schema to keep in step, and it
# would drift.
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255), full_name VARCHAR(255), role VARCHAR(64)
);
CREATE TABLE IF NOT EXISTS staff (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id VARCHAR(32) UNIQUE NOT NULL,
    first_name VARCHAR(100) NOT NULL,
    last_name VARCHAR(100) NOT NULL
);
"""

# Every table the migration creates, children before parents.
TABLES = (
    "policy_acknowledgements", "onboarding_packs",
    "test_answers", "test_attempts",
    "oral_scores", "interview_assessments",
    "interview_questions", "question_banks",
    "training_memos", "hiring_outcomes", "interview_invitations",
    "job_applications", "job_openings",
    "policy_documents", "recruitment_events",
)


class Actor:
    """Stands in for the authenticated user the services expect."""

    def __init__(self, uid, name="Ada Admin"):
        self.id = uid
        self.full_name = name
        self.username = name
        self.role = "admin"


@pytest_asyncio.fixture
async def db():
    eng = create_async_engine(TEST_DB, future=True)
    async with eng.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                await conn.execute(text(stmt))
        # Twice, deliberately. The recruitment migration is already applied
        # in production, so any future change to it will be re-run over a
        # live schema; a migration that is not safe to re-run is a migration
        # that fails the next time somebody deploys.
        await conn.run_sync(lambda c: apply_migration(c, MIGRATION))
        await conn.run_sync(lambda c: apply_migration(c, MIGRATION))

    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        await _clear(session)
        yield session
        await _clear(session)
    await eng.dispose()


async def _clear(session: AsyncSession):
    # TRUNCATE, not DELETE: policy_acknowledgements and recruitment_events
    # carry BEFORE UPDATE OR DELETE triggers that refuse a DELETE outright.
    # TRUNCATE does not fire them, which is exactly what a fixture wants and
    # exactly what application code must never be able to do -- nothing in
    # app/ issues a TRUNCATE.
    await session.execute(text(
        "TRUNCATE " + ", ".join(TABLES) + " CASCADE"))
    await session.execute(text(
        "DELETE FROM users WHERE email LIKE '%@rec.test'"))
    await session.execute(text(
        "DELETE FROM staff WHERE employee_id LIKE 'REC-%'"))
    await session.commit()


async def _user(session, name="Ada Admin", email=None):
    uid = uuid.uuid4()
    await session.execute(text(
        "INSERT INTO users (id, email, full_name, role)"
        " VALUES (:i, :e, :n, 'admin')"),
        {"i": str(uid), "e": email or f"{uid.hex[:8]}@rec.test", "n": name})
    await session.commit()
    return Actor(uid, name)


def _token(link: str) -> str:
    """The token is the last segment of the link, and the link is shown once."""
    return link.rsplit("/", 1)[-1]


async def _open_vacancy(session, user, *, category="production_operator",
                        **extra):
    """A published vacancy plus its apply token."""
    data = {"staff_category": category, "positions": 2,
            "closes_on": date.today() + timedelta(days=30)}
    data.update(extra)
    opening = await svc.create_opening(session, data=data, user=user)
    published = await svc.publish_opening(
        session, opening_id=opening["id"], user=user)
    return opening["id"], _token(published["link"])


async def _apply(session, apply_token, *, name="Chinedu Okafor",
                 phone="08031234567", **extra):
    data = {"full_name": name, "phone": phone,
            "highest_qualification": "bsc", "years_experience": 4}
    data.update(extra)
    result = await svc.submit_application(
        session, token=apply_token, data=data)
    return _token(result["link"])


async def _published_bank(session, user, opening_id, stage="written_mcq"):
    bank = await hiring.generate_bank(
        session, opening_id=opening_id, stage=stage, user=user)
    await hiring.publish_bank(session, bank_id=bank["id"], user=user)
    return bank["id"]


# ---------------------------------------------------------------------------
# The application link
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_draft_vacancy_has_no_link_at_all(db):
    user = await _user(db)
    opening = await svc.create_opening(
        db, data={"staff_category": "production_operator"}, user=user)
    assert "link" not in opening

    lookup = (await db.execute(text(
        "SELECT apply_token_lookup FROM job_openings WHERE id = :i"),
        {"i": str(opening["id"])})).scalar()
    # Nothing to leak before somebody decides to advertise.
    assert lookup is None


@pytest.mark.asyncio
async def test_the_apply_link_stops_working_when_the_vacancy_closes(db):
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user)

    resolved = await svc.resolve_apply_token(db, token)
    assert resolved["id"] == opening_id

    await svc.close_opening(db, opening_id=opening_id, user=user,
                            reason="Position filled")
    with pytest.raises(LookupError):
        await svc.resolve_apply_token(db, token)


@pytest.mark.asyncio
async def test_reissuing_the_link_kills_the_old_one(db):
    user = await _user(db)
    opening_id, first = await _open_vacancy(db, user)

    second = _token((await svc.reissue_apply_link(
        db, opening_id=opening_id, user=user))["link"])
    assert second != first

    # The replacement works and the original is dead. Anybody holding the
    # old link -- in a WhatsApp group that has already been forwarded on --
    # now gets a refusal, which is the point of reissuing.
    assert (await svc.resolve_apply_token(db, second))["id"] == opening_id
    with pytest.raises(LookupError):
        await svc.resolve_apply_token(db, first)


@pytest.mark.asyncio
async def test_an_apply_token_cannot_be_replayed_as_a_candidate_token(db):
    user = await _user(db)
    _, apply_token = await _open_vacancy(db, user)
    candidate_token = await _apply(db, apply_token)

    # Same random string, different purpose in the HMAC message, so neither
    # fingerprint matches the other table.
    with pytest.raises(LookupError):
        await hiring.resolve_candidate_token(db, apply_token)
    with pytest.raises(LookupError):
        await svc.resolve_apply_token(db, candidate_token)


@pytest.mark.asyncio
async def test_the_same_phone_cannot_apply_twice_for_one_vacancy(db):
    user = await _user(db)
    _, apply_token = await _open_vacancy(db, user)
    await _apply(db, apply_token, phone="0803 123 4567")

    with pytest.raises(ValueError) as exc:
        # Differently punctuated, same number.
        await _apply(db, apply_token, name="Chinedu O. Okafor",
                     phone="+234-803-123-4567")
    assert "twice" in str(exc.value).lower()


@pytest.mark.asyncio
async def test_the_same_phone_may_apply_for_a_different_vacancy(db):
    user = await _user(db)
    _, first = await _open_vacancy(db, user, category="production_operator")
    _, second = await _open_vacancy(db, user, category="sales_representative")
    await _apply(db, first, phone="08031234567")
    # The duplicate check is per vacancy. One person is allowed to want two
    # jobs.
    assert await _apply(db, second, phone="08031234567")


@pytest.mark.asyncio
async def test_an_application_is_refused_once_the_vacancy_is_closed(db):
    user = await _user(db)
    opening_id, apply_token = await _open_vacancy(db, user)
    await svc.close_opening(db, opening_id=opening_id, user=user,
                            reason="Filled")
    with pytest.raises(LookupError):
        await _apply(db, apply_token)


@pytest.mark.asyncio
async def test_the_candidate_token_is_never_stored_in_the_clear(db):
    user = await _user(db)
    _, apply_token = await _open_vacancy(db, user)
    candidate_token = await _apply(db, apply_token)

    stored = (await db.execute(text(
        "SELECT candidate_token_lookup FROM job_applications"))).scalar()
    assert stored and stored != candidate_token
    assert stored == svc.fingerprint(candidate_token, purpose="candidate")


# ---------------------------------------------------------------------------
# One candidate cannot see another
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_candidate_token_returns_only_that_candidate(db):
    user = await _user(db)
    _, apply_token = await _open_vacancy(db, user)
    mine = await _apply(db, apply_token, name="Chinedu Okafor",
                        phone="08031234567")
    theirs = await _apply(db, apply_token, name="Ngozi Eze",
                          phone="08039876543")

    home = await hiring.candidate_home(db, mine)
    flat = repr(home)
    assert "Chinedu Okafor" in flat
    assert "Ngozi Eze" not in flat
    assert theirs not in flat


@pytest.mark.asyncio
async def test_a_candidate_cannot_sit_another_vacancys_test(db):
    user = await _user(db)
    mine_id, mine_link = await _open_vacancy(
        db, user, category="production_operator")
    other_id, other_link = await _open_vacancy(
        db, user, category="sales_representative")
    mine = await _apply(db, mine_link, phone="08031234567")

    other_bank = await _published_bank(db, user, other_id)
    with pytest.raises(PermissionError):
        await hiring.start_attempt(db, token=mine, bank_id=other_bank)


# ---------------------------------------------------------------------------
# The written paper
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_an_unpublished_bank_cannot_be_served(db):
    user = await _user(db)
    opening_id, apply_token = await _open_vacancy(db, user)
    candidate = await _apply(db, apply_token)
    draft = await hiring.generate_bank(
        db, opening_id=opening_id, stage="written_mcq", user=user)

    # A bank arrives as a draft so the panel reads it before a candidate
    # does. Until somebody publishes it, it does not exist as far as a
    # candidate is concerned.
    with pytest.raises(LookupError):
        await hiring.start_attempt(db, token=candidate,
                                   bank_id=draft["bank_id"])


@pytest.mark.asyncio
async def test_the_paper_is_dealt_once_and_a_refresh_repeats_it(db):
    user = await _user(db)
    opening_id, apply_token = await _open_vacancy(db, user)
    candidate = await _apply(db, apply_token)
    bank_id = await _published_bank(db, user, opening_id)

    first = await hiring.start_attempt(db, token=candidate, bank_id=bank_id)
    second = await hiring.start_attempt(db, token=candidate, bank_id=bank_id)

    assert first["attempt_id"] == second["attempt_id"]
    # Same questions AND same order: a refresh must not deal a new hand,
    # or a candidate can reroll until the paper looks easier.
    assert ([q["id"] for q in first["questions"]]
            == [q["id"] for q in second["questions"]])


@pytest.mark.asyncio
async def test_the_served_paper_carries_no_answer_key(db):
    user = await _user(db)
    opening_id, apply_token = await _open_vacancy(db, user)
    candidate = await _apply(db, apply_token)
    bank_id = await _published_bank(db, user, opening_id)

    served = await hiring.start_attempt(db, token=candidate, bank_id=bank_id)
    assert served["questions"]
    for question in served["questions"]:
        for column in hiring.CONFIDENTIAL_COLUMNS:
            assert column not in question, (
                f"{column} reached the candidate's paper")
    # And not hidden further down the payload either.
    flat = repr(served)
    for column in hiring.CONFIDENTIAL_COLUMNS:
        assert column not in flat


@pytest.mark.asyncio
async def test_the_interviewers_paper_does_carry_the_answers(db):
    user = await _user(db)
    opening_id, apply_token = await _open_vacancy(db, user)
    await _apply(db, apply_token)
    bank_id = await _published_bank(db, user, opening_id, stage="oral")

    application_id = (await db.execute(
        text("SELECT id FROM job_applications"))).scalar()
    paper = await hiring.interviewer_paper(
        db, application_id=application_id, bank_id=bank_id)

    questions = paper["questions"]
    assert questions
    # The whole point of the oral stage: the model answer and the marking
    # guide are there for the person doing the marking. A guard that only
    # ever proves absence would pass just as well against an empty table.
    assert any(q.get("model_answer") for q in questions)
    assert any(q.get("marking_guide") for q in questions)


@pytest.mark.asyncio
async def test_submitting_a_test_tells_the_candidate_nothing_about_the_score(
        db):
    user = await _user(db)
    opening_id, apply_token = await _open_vacancy(db, user)
    candidate = await _apply(db, apply_token)
    bank_id = await _published_bank(db, user, opening_id)

    started = await hiring.start_attempt(db, token=candidate, bank_id=bank_id)
    result = await hiring.submit_attempt(
        db, token=candidate, attempt_id=started["attempt_id"])

    flat = repr(result).lower()
    for leak in ("percent", "score", "marks", "passed", "correct"):
        assert leak not in flat, f"{leak!r} came back to the candidate"
    assert result["submitted"] is True


@pytest.mark.asyncio
async def test_a_test_cannot_be_taken_twice(db):
    user = await _user(db)
    opening_id, apply_token = await _open_vacancy(db, user)
    candidate = await _apply(db, apply_token)
    bank_id = await _published_bank(db, user, opening_id)

    started = await hiring.start_attempt(db, token=candidate, bank_id=bank_id)
    await hiring.submit_attempt(db, token=candidate,
                                attempt_id=started["attempt_id"])
    with pytest.raises(PermissionError):
        await hiring.start_attempt(db, token=candidate, bank_id=bank_id)


@pytest.mark.asyncio
async def test_a_candidate_cannot_answer_a_question_not_on_their_paper(db):
    user = await _user(db)
    opening_id, apply_token = await _open_vacancy(db, user)
    candidate = await _apply(db, apply_token)
    bank_id = await _published_bank(db, user, opening_id)

    started = await hiring.start_attempt(db, token=candidate, bank_id=bank_id)
    served = {q["id"] for q in started["questions"]}
    off_paper = (await db.execute(text(
        "SELECT id FROM interview_questions WHERE bank_id = :b"
        " AND NOT (id = ANY(string_to_array(:served, ',')::uuid[]))"
        " LIMIT 1"),
        {"b": bank_id, "served": ",".join(str(x) for x in served)})).scalar()
    if off_paper is None:
        pytest.skip("this bank serves its whole pool, nothing is off-paper")

    with pytest.raises((PermissionError, LookupError)):
        await hiring.save_answer(
            db, token=candidate, attempt_id=started["attempt_id"],
            question_id=off_paper, chosen_option="a")


@pytest.mark.asyncio
async def test_a_paper_answered_correctly_marks_one_hundred(db):
    user = await _user(db)
    opening_id, apply_token = await _open_vacancy(db, user)
    candidate = await _apply(db, apply_token)
    bank_id = await _published_bank(db, user, opening_id)

    started = await hiring.start_attempt(db, token=candidate, bank_id=bank_id)
    for question in started["questions"]:
        correct = (await db.execute(text(
            "SELECT correct_option FROM interview_questions WHERE id = :i"),
            {"i": str(question["id"])})).scalar()
        await hiring.save_answer(
            db, token=candidate, attempt_id=started["attempt_id"],
            question_id=question["id"], chosen_option=correct)
    await hiring.submit_attempt(db, token=candidate,
                                attempt_id=started["attempt_id"])

    marked = await hiring.attempt_result(db, attempt_id=started["attempt_id"])
    assert marked["percent"] == pytest.approx(100.0)
    assert marked["passed"] is True


@pytest.mark.asyncio
async def test_a_paper_answered_wrongly_marks_zero_and_zero_is_a_real_score(
        db):
    user = await _user(db)
    opening_id, apply_token = await _open_vacancy(db, user)
    candidate = await _apply(db, apply_token)
    bank_id = await _published_bank(db, user, opening_id)

    started = await hiring.start_attempt(db, token=candidate, bank_id=bank_id)
    for question in started["questions"]:
        correct = (await db.execute(text(
            "SELECT correct_option FROM interview_questions WHERE id = :i"),
            {"i": str(question["id"])})).scalar()
        wrong = next((o["key"] for o in question["options"]
                      if o["key"] != correct), None)
        await hiring.save_answer(
            db, token=candidate, attempt_id=started["attempt_id"],
            question_id=question["id"], chosen_option=wrong)
    await hiring.submit_attempt(db, token=candidate,
                                attempt_id=started["attempt_id"])

    marked = await hiring.attempt_result(db, attempt_id=started["attempt_id"])
    assert marked["percent"] == pytest.approx(0.0)
    assert marked["passed"] is False
    # Not None, not absent: a candidate who scored nothing was still
    # assessed, and that is different from never having sat the paper.
    assert marked["percent"] is not None


@pytest.mark.asyncio
async def test_a_question_cannot_be_edited_once_somebody_has_sat_the_bank(db):
    user = await _user(db)
    opening_id, apply_token = await _open_vacancy(db, user)
    candidate = await _apply(db, apply_token)
    bank_id = await _published_bank(db, user, opening_id)
    started = await hiring.start_attempt(db, token=candidate, bank_id=bank_id)

    with pytest.raises((PermissionError, ValueError)):
        await hiring.update_question(
            db, question_id=started["questions"][0]["id"],
            data={"prompt": "Something else entirely"}, user=user)


# ---------------------------------------------------------------------------
# Invitations and the panel
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_an_in_person_invitation_must_say_where(db):
    user = await _user(db)
    _, apply_token = await _open_vacancy(db, user)
    await _apply(db, apply_token)
    application_id = (await db.execute(
        text("SELECT id FROM job_applications"))).scalar()

    with pytest.raises(ValueError):
        await hiring.create_invitation(
            db, application_id=application_id,
            data={"stage": "oral", "mode": "in_person"}, user=user)

    invitation = await hiring.create_invitation(
        db, application_id=application_id,
        data={"stage": "oral", "mode": "in_person",
              "venue": "Bonnesante Medicals, Enugu",
              "scheduled_for": date.today() + timedelta(days=3)},
        user=user)
    assert invitation["venue"]


@pytest.mark.asyncio
async def test_a_split_panel_is_reported_not_averaged_away(db):
    first = await _user(db, "Ada Admin")
    second = await _user(db, "Obi Panel")
    opening_id, apply_token = await _open_vacancy(db, first)
    await _apply(db, apply_token)
    application_id = (await db.execute(
        text("SELECT id FROM job_applications"))).scalar()

    for panellist, recommendation in ((first, "yes"), (second, "no")):
        assessment = await hiring.open_assessment(
            db, application_id=application_id, user=panellist)
        await hiring.submit_assessment(
            db, assessment_id=assessment["assessment_id"], user=panellist,
            data={"recommendation": recommendation,
                  "comments": "Recorded for the panel record."})

    summary = await hiring.panel_summary(db, application_id=application_id)
    assert summary["submitted"] == 2
    # Two panellists who disagree is a fact the person deciding needs. A
    # mean of "yes" and "no" is not that fact.
    assert summary["split"], summary


# ---------------------------------------------------------------------------
# Deciding, and the letter
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_rejection_with_no_recorded_reason_is_refused(db):
    user = await _user(db)
    _, apply_token = await _open_vacancy(db, user)
    await _apply(db, apply_token)
    application_id = (await db.execute(
        text("SELECT id FROM job_applications"))).scalar()

    with pytest.raises(ValueError):
        await hiring.decide(db, application_id=application_id,
                            data={"decision": "reject"}, user=user)
    assert await hiring.decide(
        db, application_id=application_id,
        data={"decision": "reject",
              "decision_note": "No experience of GMP documentation."},
        user=user)


@pytest.mark.asyncio
async def test_an_offer_with_no_salary_or_no_start_date_is_refused(db):
    user = await _user(db)
    _, apply_token = await _open_vacancy(db, user)
    await _apply(db, apply_token)
    application_id = (await db.execute(
        text("SELECT id FROM job_applications"))).scalar()

    with pytest.raises(ValueError):
        await hiring.decide(
            db, application_id=application_id,
            data={"decision": "offer",
                  "resumption_date": date.today() + timedelta(days=30)},
            user=user)
    with pytest.raises(ValueError):
        await hiring.decide(
            db, application_id=application_id,
            data={"decision": "offer", "offer_salary": 250000}, user=user)


@pytest.mark.asyncio
async def test_a_published_letter_cannot_be_regenerated(db):
    user = await _user(db)
    application_id, _ = await _offered_candidate(db, user)

    await hiring.generate_letter(db, application_id=application_id, user=user)
    await hiring.publish_outcome(db, application_id=application_id, user=user)

    # Once it has left the building it is a document somebody is holding.
    with pytest.raises(PermissionError):
        await hiring.generate_letter(
            db, application_id=application_id, user=user)


@pytest.mark.asyncio
async def test_an_unread_letter_cannot_be_published(db):
    user = await _user(db)
    application_id, _ = await _offered_candidate(db, user)
    with pytest.raises(ValueError):
        await hiring.publish_outcome(
            db, application_id=application_id, user=user)


@pytest.mark.asyncio
async def test_the_candidate_sees_the_letter_only_after_it_is_published(db):
    user = await _user(db)
    application_id, candidate = await _offered_candidate(db, user)
    await hiring.generate_letter(db, application_id=application_id, user=user)

    # The letter exists in the database at this point. What matters is that
    # the candidate's own page does not show it, so the exact letter body is
    # fetched and looked for rather than guessing at a word.
    body = (await db.execute(text(
        "SELECT letter_body FROM hiring_outcomes WHERE application_id = :a"),
        {"a": str(application_id)})).scalar()
    assert body and "offer" in body.lower()

    before = await hiring.candidate_home(db, candidate)
    assert before["outcome"] is None, before["outcome"]
    assert body not in repr(before)
    with pytest.raises((PermissionError, LookupError)):
        await hiring.record_candidate_response(
            db, token=candidate, response="accepted")

    await hiring.publish_outcome(db, application_id=application_id, user=user)
    after = await hiring.candidate_home(db, candidate)
    assert after["outcome"], after
    assert after["outcome"]["letter"] == body
    assert await hiring.record_candidate_response(
        db, token=candidate, response="accepted")


@pytest.mark.asyncio
async def test_an_offer_can_only_be_answered_once(db):
    user = await _user(db)
    application_id, candidate = await _offered_candidate(db, user)
    await hiring.generate_letter(db, application_id=application_id, user=user)
    await hiring.publish_outcome(db, application_id=application_id, user=user)
    await hiring.record_candidate_response(
        db, token=candidate, response="accepted")

    with pytest.raises(PermissionError):
        await hiring.record_candidate_response(
            db, token=candidate, response="declined")


async def _offered_candidate(db, user, *, phone="08031234567"):
    """A candidate with a recorded (unpublished) offer. Returns ids."""
    opening_id, apply_token = await _open_vacancy(db, user)
    candidate = await _apply(db, apply_token, phone=phone)
    application_id = (await db.execute(text(
        "SELECT id FROM job_applications WHERE opening_id = :o"
        " ORDER BY created_at DESC LIMIT 1"),
        {"o": str(opening_id)})).scalar()
    await hiring.decide(
        db, application_id=application_id,
        data={"decision": "offer", "offer_salary": 250000,
              "resumption_date": date.today() + timedelta(days=30)},
        user=user)
    return application_id, candidate


# ---------------------------------------------------------------------------
# The handbook, the exam and the signature
# ---------------------------------------------------------------------------

async def _active_handbook(db, user):
    await hb.seed(db, user=user)
    await hb.activate(db, user=user)
    exam = await hb.generate_exam(db, user=user)
    await hiring.publish_bank(db, bank_id=exam["bank_id"], user=user)
    return exam["bank_id"]


@pytest.mark.asyncio
async def test_a_pack_cannot_be_issued_while_the_handbook_is_a_draft(db):
    user = await _user(db)
    application_id, _ = await _offered_candidate(db, user)
    await hb.seed(db, user=user)                   # seeded, NOT activated

    with pytest.raises(ValueError) as exc:
        await hb.issue_pack(db, user=user, application_id=application_id)
    assert "activate" in str(exc.value).lower()


@pytest.mark.asyncio
async def test_a_pack_cannot_be_issued_before_the_offer_is_accepted(db):
    user = await _user(db)
    await _active_handbook(db, user)
    application_id, candidate = await _offered_candidate(db, user)

    # Offered, but they have not said yes. Asking somebody to sign the
    # handbook for a job they have not taken is the wrong order.
    with pytest.raises(ValueError):
        await hb.issue_pack(db, user=user, application_id=application_id)

    await hiring.generate_letter(db, application_id=application_id, user=user)
    await hiring.publish_outcome(db, application_id=application_id, user=user)
    await hiring.record_candidate_response(
        db, token=candidate, response="accepted")
    assert await hb.issue_pack(
        db, user=user, application_id=application_id)


@pytest.mark.asyncio
async def test_signing_is_refused_until_the_exam_is_passed(db):
    user = await _user(db)
    await _active_handbook(db, user)
    pack_token = await _accepted_pack(db, user)

    with pytest.raises(PermissionError) as exc:
        await hb.sign(db, token=pack_token, typed_name="Chinedu Okafor",
                      agreed=True)
    assert "assessment" in str(exc.value).lower()


@pytest.mark.asyncio
async def test_the_typed_name_must_be_the_name_on_the_offer(db):
    user = await _user(db)
    await _active_handbook(db, user)
    pack_token = await _accepted_pack(db, user)
    await _pass_the_exam(db, pack_token)

    with pytest.raises(ValueError):
        await hb.sign(db, token=pack_token, typed_name="C.O.", agreed=True)
    # Initials are not a signature; the real name is.
    assert await hb.sign(db, token=pack_token,
                         typed_name="chinedu  okafor", agreed=True)


@pytest.mark.asyncio
async def test_the_declaration_must_be_agreed_to(db):
    user = await _user(db)
    await _active_handbook(db, user)
    pack_token = await _accepted_pack(db, user)
    await _pass_the_exam(db, pack_token)

    with pytest.raises(ValueError):
        await hb.sign(db, token=pack_token, typed_name="Chinedu Okafor",
                      agreed=False)


@pytest.mark.asyncio
async def test_an_acknowledgement_cannot_be_edited_or_deleted(db):
    user = await _user(db)
    await _active_handbook(db, user)
    pack_token = await _accepted_pack(db, user)
    await _pass_the_exam(db, pack_token)
    signed = await hb.sign(db, token=pack_token,
                           typed_name="Chinedu Okafor", agreed=True)
    ack_id = signed["acknowledgement_id"]

    # A signature that can be edited afterwards is worth nothing in a
    # dispute. The database refuses, not the application.
    for statement in (
            "UPDATE policy_acknowledgements SET typed_name = 'Someone Else'"
            " WHERE id = :i",
            "DELETE FROM policy_acknowledgements WHERE id = :i"):
        with pytest.raises(Exception) as exc:
            await db.execute(text(statement), {"i": str(ack_id)})
        # The trigger's own words, not just "something went wrong": a typo
        # in the SQL above would satisfy a bare `raises(Exception)` and the
        # test would pass while the row stayed editable.
        assert "append-only" in str(exc.value), str(exc.value)
        await db.rollback()


@pytest.mark.asyncio
async def test_an_acknowledgement_verifies_against_what_was_signed(db):
    user = await _user(db)
    await _active_handbook(db, user)
    pack_token = await _accepted_pack(db, user)
    await _pass_the_exam(db, pack_token)
    signed = await hb.sign(db, token=pack_token,
                           typed_name="Chinedu Okafor", agreed=True)

    check = await hb.verify_acknowledgement(
        db, acknowledgement_id=signed["acknowledgement_id"])
    assert check["matches"] is True


@pytest.mark.asyncio
async def test_signing_twice_is_refused(db):
    user = await _user(db)
    await _active_handbook(db, user)
    pack_token = await _accepted_pack(db, user)
    await _pass_the_exam(db, pack_token)
    await hb.sign(db, token=pack_token, typed_name="Chinedu Okafor",
                  agreed=True)

    with pytest.raises(PermissionError):
        await hb.sign(db, token=pack_token, typed_name="Chinedu Okafor",
                      agreed=True)


@pytest.mark.asyncio
async def test_reissuing_a_pack_link_kills_the_old_one(db):
    user = await _user(db)
    await _active_handbook(db, user)
    first = await _accepted_pack(db, user)
    pack_id = (await db.execute(text("SELECT id FROM onboarding_packs"))
               ).scalar()

    second = _token((await hb.reissue_pack_link(
        db, pack_id=pack_id, user=user))["link"])
    assert second != first
    assert await hb.resolve_pack_token(db, second)
    with pytest.raises(LookupError):
        await hb.resolve_pack_token(db, first)


@pytest.mark.asyncio
async def test_a_voided_pack_link_stops_working(db):
    user = await _user(db)
    await _active_handbook(db, user)
    pack_token = await _accepted_pack(db, user)
    pack_id = (await db.execute(text("SELECT id FROM onboarding_packs"))
               ).scalar()

    await hb.void_pack(db, pack_id=pack_id, user=user,
                       reason="Issued to the wrong person")
    with pytest.raises(LookupError):
        await hb.resolve_pack_token(db, pack_token)


@pytest.mark.asyncio
async def test_a_pack_token_cannot_be_replayed_as_a_candidate_token(db):
    user = await _user(db)
    await _active_handbook(db, user)
    pack_token = await _accepted_pack(db, user)
    with pytest.raises(LookupError):
        await hiring.resolve_candidate_token(db, pack_token)


@pytest.mark.asyncio
async def test_the_pack_records_the_versions_actually_issued(db):
    user = await _user(db)
    await _active_handbook(db, user)
    pack_token = await _accepted_pack(db, user)
    pack = await hb.resolve_pack_token(db, pack_token)

    versions = pack["policy_versions"]
    assert versions
    assert all(v.get("code") and v.get("version") for v in versions)
    # Revising the handbook tomorrow must not change what this person was
    # given today, which is the whole reason the versions are copied onto
    # the pack rather than looked up live.
    section = versions[0]
    await hb.revise(
        db,
        policy_id=(await db.execute(text(
            "SELECT id FROM policy_documents WHERE code = :c"
            " AND version = :v"),
            {"c": section["code"], "v": section["version"]})).scalar(),
        body="Rewritten text for the next version of this section.",
        version="1.1", user=user, summary="Figures completed")

    again = await hb.resolve_pack_token(db, pack_token)
    assert again["policy_versions"] == versions


async def _accepted_pack(db, user, *, name="Chinedu Okafor"):
    """A candidate who accepted an offer, with an issued pack. Returns token."""
    opening_id, apply_token = await _open_vacancy(db, user)
    candidate = await _apply(db, apply_token, name=name)
    application_id = (await db.execute(text(
        "SELECT id FROM job_applications WHERE opening_id = :o"),
        {"o": str(opening_id)})).scalar()
    await hiring.decide(
        db, application_id=application_id,
        data={"decision": "offer", "offer_salary": 250000,
              "resumption_date": date.today() + timedelta(days=30)},
        user=user)
    await hiring.generate_letter(db, application_id=application_id, user=user)
    await hiring.publish_outcome(db, application_id=application_id, user=user)
    await hiring.record_candidate_response(
        db, token=candidate, response="accepted")
    pack = await hb.issue_pack(db, user=user, application_id=application_id)
    return _token(pack["link"])


async def _pass_the_exam(db, pack_token):
    started = await hb.start_exam(db, token=pack_token)
    for question in started["questions"]:
        correct = (await db.execute(text(
            "SELECT correct_option FROM interview_questions WHERE id = :i"),
            {"i": str(question["id"])})).scalar()
        await hb.save_exam_answer(
            db, token=pack_token, attempt_id=started["attempt_id"],
            question_id=question["id"], chosen_option=correct)
    result = await hb.submit_exam(db, token=pack_token,
                                  attempt_id=started["attempt_id"])
    assert result["passed"] is True, result
    return result


@pytest.mark.asyncio
async def test_the_handbook_exam_paper_carries_no_answer_key(db):
    user = await _user(db)
    await _active_handbook(db, user)
    pack_token = await _accepted_pack(db, user)

    served = await hb.start_exam(db, token=pack_token)
    assert served["questions"]
    flat = repr(served)
    for column in hiring.CONFIDENTIAL_COLUMNS:
        assert column not in flat


@pytest.mark.asyncio
async def test_a_failed_exam_may_be_retaken(db):
    user = await _user(db)
    await _active_handbook(db, user)
    pack_token = await _accepted_pack(db, user)

    started = await hb.start_exam(db, token=pack_token)
    for question in started["questions"]:
        correct = (await db.execute(text(
            "SELECT correct_option FROM interview_questions WHERE id = :i"),
            {"i": str(question["id"])})).scalar()
        wrong = next((o["key"] for o in question["options"]
                      if o["key"] != correct), None)
        await hb.save_exam_answer(
            db, token=pack_token, attempt_id=started["attempt_id"],
            question_id=question["id"], chosen_option=wrong)
    failed = await hb.submit_exam(db, token=pack_token,
                                  attempt_id=started["attempt_id"])
    assert failed["passed"] is False
    # Failing is not a dead end: the point is that they learn the handbook,
    # so they sit it again. An interview test is once; this is not.
    assert await _pass_the_exam(db, pack_token)


# ---------------------------------------------------------------------------
# The audit trail
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_event_log_cannot_be_edited_or_deleted(db):
    user = await _user(db)
    await _open_vacancy(db, user)

    row_id = (await db.execute(text(
        "SELECT id FROM recruitment_events ORDER BY created_at LIMIT 1"
    ))).scalar()
    assert row_id, "publishing a vacancy should have been logged"

    for statement in (
            "UPDATE recruitment_events SET event_type = 'something_else'"
            " WHERE id = :i",
            "DELETE FROM recruitment_events WHERE id = :i"):
        with pytest.raises(Exception) as exc:
            await db.execute(text(statement), {"i": str(row_id)})
        assert "append-only" in str(exc.value), str(exc.value)
        await db.rollback()


@pytest.mark.asyncio
async def test_the_whole_journey_is_on_the_record(db):
    user = await _user(db)
    opening_id, apply_token = await _open_vacancy(db, user)
    await _apply(db, apply_token)

    kinds = {r[0] for r in (await db.execute(text(
        "SELECT event_type FROM recruitment_events"))).all()}
    assert "opening_published" in kinds
    assert "application_received" in kinds


# ---------------------------------------------------------------------------
# Listing and filtering -- the queries themselves
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_every_optional_filter_actually_runs(db):
    """asyncpg cannot type a bare `:p IS NULL`, and these all have one.

    Each of these list queries takes an optional filter written as
    `(:p IS NULL OR col = :p)`. Postgres refuses that over asyncpg with
    "could not determine data type of parameter $1" -- so the query has to
    cast, and every one of these endpoints 500s if it does not. They are
    exercised here both ways round because passing a value and passing None
    are two different prepared statements.
    """
    user = await _user(db)
    opening_id, apply_token = await _open_vacancy(db, user)
    await _apply(db, apply_token)
    application_id = (await db.execute(
        text("SELECT id FROM job_applications"))).scalar()
    await _published_bank(db, user, opening_id)

    assert await svc.list_openings(db)
    assert await svc.list_openings(db, status="open")
    assert await svc.list_openings(db, staff_category="production_operator")
    assert await svc.list_applications(db)
    assert await svc.list_applications(db, opening_id=opening_id)
    assert await svc.list_applications(db, status="received")
    assert await svc.pipeline(db) is not None
    assert await svc.pipeline(db, opening_id=opening_id) is not None
    assert await hiring.list_banks(db)
    assert await hiring.list_banks(db, opening_id=opening_id)
    assert await hiring.list_banks(db, stage="written_mcq")
    assert await hiring.list_invitations(db) is not None
    assert await hiring.list_invitations(
        db, application_id=application_id) is not None
    assert await hiring.list_invitations(db, opening_id=opening_id) is not None
    assert await hiring.list_memos(db) is not None
    assert await hiring.list_memos(db, application_id=application_id) is not None
    assert await hiring.list_memos(db, opening_id=opening_id) is not None
    assert await hb.list_policies(db) is not None
    assert await hb.list_policies(db, status="draft") is not None
    assert await hb.list_packs(db) is not None
    assert await hb.list_packs(db, status_filter="issued") is not None
    assert await hb.acknowledgements(db) is not None
    assert await hb.acknowledgements(db, application_id=application_id) is not None


# ---------------------------------------------------------------------------
# The job title, when nobody typed one
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_blank_job_title_becomes_the_category_name(db):
    """What the form promises, proved against a stored row.

    The request model used to require a title, so this path was unreachable
    from the screen: the person left the field blank, as the hint invited,
    and got a validation error naming a field they had been told to skip.
    """
    user = await _user(db)
    for sent in ({}, {"title": ""}, {"title": "   "}):
        data = {"staff_category": "production_operator"}
        data.update(sent)
        opening = await svc.create_opening(db, data=data, user=user)
        stored = (await db.execute(text(
            "SELECT title FROM job_openings WHERE id = :i"),
            {"i": str(opening["id"])})).scalar()
        assert stored == svc.STAFF_CATEGORIES["production_operator"], sent


@pytest.mark.asyncio
async def test_a_typed_job_title_is_kept_as_typed(db):
    user = await _user(db)
    opening = await svc.create_opening(
        db, data={"staff_category": "production_operator",
                  "title": "  Night Line Supervisor  "}, user=user)
    stored = (await db.execute(text(
        "SELECT title FROM job_openings WHERE id = :i"),
        {"i": str(opening["id"])})).scalar()
    assert stored == "Night Line Supervisor"


@pytest.mark.asyncio
async def test_a_title_too_short_to_mean_anything_is_refused(db):
    """The minimum moved out of the request model and into the service.

    It has to be applied to the title that is actually stored, not to what
    was sent, or the rule would be skipped exactly when the fallback runs.
    """
    user = await _user(db)
    with pytest.raises(ValueError) as refused:
        await svc.create_opening(
            db, data={"staff_category": "production_operator", "title": "QC"},
            user=user)
    assert "three characters" in str(refused.value)


# ---------------------------------------------------------------------------
# Screening thresholds, stored
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_an_advert_saved_from_a_blank_form_can_still_be_screened(db):
    """End to end for the 500 that an untouched number box used to cause.

    The form sends "" for a number field nobody typed in. Before the values
    were cleaned, that "" was stored and `screen_application` raised on
    `float("")` -- so screening an opening failed on an opening that looked
    perfectly ordinary.
    """
    user = await _user(db)
    opening = await svc.create_opening(db, data={
        "staff_category": "marketing_officer",
        "screen_criteria": {"min_years": "", "salary_ceiling": "",
                            "min_qualification": "", "keywords": ""},
    }, user=user)

    stored = (await db.execute(text(
        "SELECT screen_criteria FROM job_openings WHERE id = :i"),
        {"i": str(opening["id"])})).scalar()
    if isinstance(stored, str):
        import json as _json
        stored = _json.loads(stored)
    assert stored == {}

    published = await svc.publish_opening(
        db, opening_id=opening["id"], user=user)
    await _apply(db, _token(published["link"]), phone="08039998888")
    # The point: this completes instead of raising.
    done = await svc.screen_opening(db, opening_id=opening["id"], user=user)
    assert done["screened"] == 1


@pytest.mark.asyncio
async def test_thresholds_from_a_standard_profile_survive_the_round_trip(db):
    """What the form loads from a profile is what screening later compares."""
    from app.services import job_profiles as jp

    profile = jp.profile_for("marketing_officer")
    user = await _user(db)
    opening = await svc.create_opening(db, data={
        "staff_category": "marketing_officer",
        "title": profile["title"],
        "department": profile["department"],
        "reports_to": profile["reports_to"],
        "summary": profile["summary"],
        "responsibilities": profile["responsibilities"],
        "requirements": profile["requirements"],
        "screen_criteria": profile["screen_criteria"],
    }, user=user)

    row = (await db.execute(text(
        "SELECT title, department, reports_to, summary, screen_criteria"
        " FROM job_openings WHERE id = :i"),
        {"i": str(opening["id"])})).mappings().first()
    assert row["title"] == "Marketing Officer"
    assert row["department"] == "Sales & Marketing"
    assert row["reports_to"] == "Sales Manager"
    assert "wound-care" in row["summary"]

    crit = row["screen_criteria"]
    if isinstance(crit, str):
        import json as _json
        crit = _json.loads(crit)
    assert crit["min_qualification"] == "hnd"
    assert crit["min_years"] == 2
    assert "marketing" in crit["keywords"]
    # No pay ceiling came from the profile, so salary is "not compared"
    # rather than scored against a figure nobody approved.
    assert "salary_ceiling" not in crit
