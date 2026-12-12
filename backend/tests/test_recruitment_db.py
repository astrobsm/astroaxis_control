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
from app.services import offers                              # noqa: E402
from app.services import recruitment as svc                  # noqa: E402

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MIGRATION = "a7023456789z_recruitment.py"
# One advert, several positions. Applied after the recruitment
# migration because it adds columns to the tables that one creates.
CATEGORIES_MIGRATION = "c5023456789f_opening_categories.py"
# Essay answers and the marks a person still has to award.
ESSAY_MIGRATION = "c6023456789g_essay_answers.py"
# Offer letters: reading the policy, signing, and the scan.
OFFER_MIGRATION = "c7023456789h_offer_acceptance.py"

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
    "job_opening_categories",
    "offer_policy_reads", "offer_acceptances",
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
        await conn.run_sync(
            lambda c: apply_migration(c, CATEGORIES_MIGRATION))
        await conn.run_sync(
            lambda c: apply_migration(c, CATEGORIES_MIGRATION))
        await conn.run_sync(lambda c: apply_migration(c, ESSAY_MIGRATION))
        await conn.run_sync(lambda c: apply_migration(c, ESSAY_MIGRATION))
        await conn.run_sync(lambda c: apply_migration(c, OFFER_MIGRATION))
        await conn.run_sync(lambda c: apply_migration(c, OFFER_MIGRATION))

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
async def test_a_blank_job_title_becomes_the_standard_title(db):
    """What the form promises, proved against a stored row.

    The request model used to require a title, so this path was unreachable
    from the screen: the person left the field blank, as the hint invited,
    and got a validation error naming a field they had been told to skip.

    The default is the JOB PROFILE's title, not the dropdown label. The
    labels are written to be unambiguous in a list -- "House keeper
    (factory housekeeping)", "Support services (cleaning, security)" --
    and a public advert headed with one reads as though the company could
    not decide what the post is called. The title goes in the message that
    is pasted into WhatsApp groups, so it has to be the name of a job.
    """
    user = await _user(db)
    for sent in ({}, {"title": ""}, {"title": "   "}):
        data = {"staff_category": "production_operator"}
        data.update(sent)
        opening = await svc.create_opening(db, data=data, user=user)
        stored = (await db.execute(text(
            "SELECT title FROM job_openings WHERE id = :i"),
            {"i": str(opening["id"])})).scalar()
        assert stored == svc.default_job_title("production_operator"), sent
        assert stored == "Production Operator", sent


@pytest.mark.asyncio
async def test_the_standard_title_is_a_job_name_not_a_dropdown_label(db):
    """The case that prompted the change, pinned so it cannot come back."""
    assert svc.default_job_title("house_keeper") == "House Keeper"
    assert svc.default_job_title("support_services").startswith(
        "Support Services")
    # Every category must produce something a person would put on an
    # advert: never empty, never the parenthetical form.
    for key in svc.STAFF_CATEGORIES:
        title = svc.default_job_title(key)
        assert len(title) >= 3, key
        assert title == title.strip(), key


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


# ---------------------------------------------------------------------------
# One advert, several positions, the SAME link
#
# The property that matters most in this section is the first one. Every
# link in this module is shown exactly once when it is made, and reissuing
# one destroys the copy the candidate is holding in WhatsApp. So a design
# where adding a position needed a new link would silently cost the company
# every applicant who had not yet opened the old one.
# ---------------------------------------------------------------------------

async def _add_category(session, user, opening_id, category, **extra):
    data = {"staff_category": category}
    data.update(extra)
    return await svc.add_opening_category(
        session, opening_id=opening_id, data=data, user=user)


@pytest.mark.asyncio
async def test_a_new_advert_has_exactly_one_position_and_it_is_primary(db):
    user = await _user(db)
    opening = await svc.create_opening(db, data={
        "staff_category": "store_keeper", "positions": 3}, user=user)

    rows = await svc.list_opening_categories(
        db, opening_id=opening["id"])
    assert len(rows) == 1
    assert rows[0]["staff_category"] == "store_keeper"
    assert rows[0]["is_primary"] is True
    assert rows[0]["positions"] == 3
    assert rows[0]["category_label"] == "Store keeper"


@pytest.mark.asyncio
async def test_adding_a_position_does_not_change_the_published_link(db):
    """The whole feature rests on this.

    The fingerprint in `apply_token_lookup` IS the credential. If adding a
    position rewrote it, the link already in people's phones would start
    returning "not found", and nobody would find out until applications
    stopped arriving.
    """
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="sales_representative")

    before = (await db.execute(text(
        "SELECT apply_token_lookup, published_at FROM job_openings"
        " WHERE id = :i"), {"i": str(opening_id)})).mappings().first()

    await _add_category(db, user, opening_id, "marketing_officer")

    after = (await db.execute(text(
        "SELECT apply_token_lookup, published_at FROM job_openings"
        " WHERE id = :i"), {"i": str(opening_id)})).mappings().first()

    assert after["apply_token_lookup"] == before["apply_token_lookup"]
    assert after["published_at"] == before["published_at"]

    # And the original token still resolves, which is the observable form
    # of the same claim.
    resolved = await svc.resolve_apply_token(db, token)
    assert resolved["id"] == opening_id


@pytest.mark.asyncio
async def test_the_same_link_now_offers_both_positions(db):
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="sales_representative")
    await _add_category(db, user, opening_id, "logistics_driver",
                        title="Delivery Driver (Enugu)", positions=2)

    resolved = await svc.resolve_apply_token(db, token)
    offered = {p["staff_category"]: p for p in resolved["positions_offered"]}
    assert set(offered) == {"sales_representative", "logistics_driver"}
    assert offered["logistics_driver"]["title"] == "Delivery Driver (Enugu)"
    assert offered["logistics_driver"]["positions"] == 2


@pytest.mark.asyncio
async def test_the_public_link_never_exposes_the_screening_thresholds(db):
    """What the company screens on is not the applicant's business.

    An applicant who could read `min_years` and `keywords` would write their
    application to the test rather than to the truth, and the screening
    number would stop measuring anything.
    """
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "logistics_driver",
                        screen_criteria={"min_years": 3,
                                         "keywords": "tanker, articulated"})

    resolved = await svc.resolve_apply_token(db, token)
    blob = repr(resolved)
    assert "tanker" not in blob
    assert "screen_criteria" not in blob
    for position in resolved["positions_offered"]:
        assert set(position) == {
            "staff_category", "label", "title", "positions"}


@pytest.mark.asyncio
async def test_an_applicant_choosing_the_added_position_is_recorded_as_such(db):
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "logistics_driver")

    await _apply(db, token, name="Ifeanyi Nwosu", phone="08055550001",
                 staff_category="logistics_driver")

    row = (await db.execute(text(
        "SELECT full_name, staff_category FROM job_applications"
        " WHERE opening_id = :o"), {"o": str(opening_id)})).mappings().first()
    assert row["full_name"] == "Ifeanyi Nwosu"
    assert row["staff_category"] == "logistics_driver"

    # And the hiring desk sees the position applied for, not the advert's.
    listed = await svc.list_applications(db, opening_id=opening_id)
    assert [a["staff_category"] for a in listed] == ["logistics_driver"]


@pytest.mark.asyncio
async def test_a_single_position_advert_still_needs_no_choice(db):
    """Nothing an existing link does may start failing.

    A candidate half-way through the old form, or an integration posting the
    old payload, sends no position at all. On a one-position advert that is
    not ambiguous, so it is accepted and the one position recorded.
    """
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="nurse_clinical")
    await _apply(db, token, phone="08055550002")

    stored = (await db.execute(text(
        "SELECT staff_category FROM job_applications WHERE opening_id = :o"),
        {"o": str(opening_id)})).scalar()
    assert stored == "nurse_clinical"


@pytest.mark.asyncio
async def test_a_multi_position_advert_refuses_to_guess_the_position(db):
    """Guessing is the one thing that must not happen here.

    The position selects the screening thresholds AND the written paper.
    Picking one on the applicant's behalf would assess them against a job
    they never applied for and produce a mark that looks valid.
    """
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "logistics_driver")

    with pytest.raises(ValueError) as refused:
        await _apply(db, token, phone="08055550003")
    message = str(refused.value)
    assert "choose the position" in message.lower()
    # The message has to name the options, or it is not actionable.
    assert "Accountant" in message and "Driver" in message

    assert (await db.execute(text(
        "SELECT count(*) FROM job_applications WHERE opening_id = :o"),
        {"o": str(opening_id)})).scalar() == 0


@pytest.mark.asyncio
async def test_a_position_not_on_the_advert_is_refused(db):
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "logistics_driver")

    with pytest.raises(ValueError) as refused:
        await _apply(db, token, phone="08055550004",
                     staff_category="production_operator")
    assert "not on this advert" in str(refused.value)


@pytest.mark.asyncio
async def test_each_position_is_screened_against_its_own_thresholds(db):
    """Two applicants, one advert, different bars.

    The driver asks for three years; the accountant for none. Screened
    against a single set of thresholds, one of the two numbers would be
    meaningless -- and there would be no way to tell which.
    """
    user = await _user(db)
    opening = await svc.create_opening(db, data={
        "staff_category": "accountant",
        "screen_criteria": {"min_qualification": "hnd", "min_years": 1},
    }, user=user)
    opening_id = opening["id"]
    published = await svc.publish_opening(
        db, opening_id=opening_id, user=user)
    token = _token(published["link"])
    await _add_category(db, user, opening_id, "logistics_driver",
                        screen_criteria={"min_qualification": "ssce",
                                         "min_years": 8})

    await _apply(db, token, name="Ngozi Eze", phone="08055550005",
                 staff_category="accountant",
                 highest_qualification="hnd", years_experience=4)
    await _apply(db, token, name="Emeka Obi", phone="08055550006",
                 staff_category="logistics_driver",
                 highest_qualification="ssce", years_experience=4)

    await svc.screen_opening(db, opening_id=opening_id, user=user)
    scored = {a["full_name"]: a for a in
              await svc.list_applications(db, opening_id=opening_id)}

    # Four years clears the accountant's one-year bar and misses the
    # driver's eight, so the two scores must differ.
    assert scored["Ngozi Eze"]["screen_score"] is not None
    assert scored["Emeka Obi"]["screen_score"] is not None
    assert (scored["Ngozi Eze"]["screen_score"]
            > scored["Emeka Obi"]["screen_score"])

    driver = (await db.execute(text(
        "SELECT screen_flags FROM job_applications WHERE full_name = 'Emeka Obi'"
    ))).scalar()
    if isinstance(driver, str):
        import json as _json
        driver = _json.loads(driver)
    years = [c for c in driver if c.get("check") == "experience"]
    # The number the driver was measured against is the DRIVER's eight,
    # not the accountant's one. That is the whole claim of this test; the
    # exact verdict band ("partial" four years short of eight) is
    # analyse()'s business and is pinned by its own tests.
    assert years and years[0]["required"] == 8
    assert years[0]["verdict"] != "pass"


@pytest.mark.asyncio
async def test_a_position_with_no_thresholds_falls_back_to_the_adverts(db):
    """Adding a position must not silently switch screening off.

    A blank threshold box on the new position means "no answer given", not
    "compare against nothing" -- so the advert's own thresholds, which is
    what every advert used before today, still apply.
    """
    user = await _user(db)
    opening = await svc.create_opening(db, data={
        "staff_category": "accountant",
        "screen_criteria": {"min_years": 5},
    }, user=user)
    opening_id = opening["id"]
    published = await svc.publish_opening(
        db, opening_id=opening_id, user=user)
    await _add_category(db, user, opening_id, "store_keeper")

    await _apply(db, _token(published["link"]), name="Blessing Udo",
                 phone="08055550007", staff_category="store_keeper",
                 years_experience=1)
    await svc.screen_opening(db, opening_id=opening_id, user=user)

    flags = (await db.execute(text(
        "SELECT screen_flags FROM job_applications"
        " WHERE full_name = 'Blessing Udo'"))).scalar()
    if isinstance(flags, str):
        import json as _json
        flags = _json.loads(flags)
    years = [c for c in flags if c.get("check") == "experience"]
    assert years and years[0]["required"] == 5


@pytest.mark.asyncio
async def test_one_person_still_applies_only_once_per_advert(db):
    """Deliberate, and worth stating.

    Duplicate detection is per ADVERT, not per position. An advert covering
    thirteen categories would otherwise let one person lodge thirteen
    applications, and the hiring desk would be reading the same CV all day.
    """
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "store_keeper")

    await _apply(db, token, name="Chidi Alu", phone="08055550008",
                 staff_category="accountant")
    with pytest.raises(ValueError) as refused:
        await _apply(db, token, name="Chidi Alu", phone="08055550008",
                     staff_category="store_keeper")
    assert "no need to apply twice" in str(refused.value)


@pytest.mark.asyncio
async def test_the_same_position_cannot_be_added_twice(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "store_keeper")
    with pytest.raises(ValueError) as refused:
        await _add_category(db, user, opening_id, "store_keeper")
    assert "already on this advert" in str(refused.value)


@pytest.mark.asyncio
async def test_the_adverts_own_position_cannot_be_added_again_either(db):
    """It is already there as the primary row, by construction."""
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="accountant")
    with pytest.raises(ValueError) as refused:
        await _add_category(db, user, opening_id, "accountant")
    assert "already on this advert" in str(refused.value)


@pytest.mark.asyncio
async def test_an_invented_position_is_refused(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="accountant")
    with pytest.raises(ValueError) as refused:
        await _add_category(db, user, opening_id, "chief_vibes_officer")
    assert "from the list" in str(refused.value)


@pytest.mark.asyncio
async def test_a_position_cannot_be_added_to_a_closed_advert(db):
    """Otherwise the advert attracts applicants its own link then refuses."""
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="accountant")
    await svc.close_opening(db, opening_id=opening_id, user=user,
                            status="closed")
    with pytest.raises(ValueError) as refused:
        await _add_category(db, user, opening_id, "store_keeper")
    assert "closed" in str(refused.value)


@pytest.mark.asyncio
async def test_the_primary_position_cannot_be_removed(db):
    """The share message named it and job_openings still carries it."""
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="accountant")
    with pytest.raises(ValueError) as refused:
        await svc.remove_opening_category(
            db, opening_id=opening_id, staff_category="accountant", user=user)
    assert "Close the advert instead" in str(refused.value)


@pytest.mark.asyncio
async def test_a_position_somebody_applied_for_cannot_be_removed(db):
    """Removing it would leave their application attached to nothing."""
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "store_keeper")
    await _apply(db, token, phone="08055550009",
                 staff_category="store_keeper")

    with pytest.raises(ValueError) as refused:
        await svc.remove_opening_category(
            db, opening_id=opening_id, staff_category="store_keeper",
            user=user)
    assert "attached to nothing" in str(refused.value)

    # Still on the advert, and the application still reachable.
    rows = await svc.list_opening_categories(db, opening_id=opening_id)
    assert len(rows) == 2


@pytest.mark.asyncio
async def test_a_position_nobody_applied_for_can_be_removed(db):
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "store_keeper")
    await svc.remove_opening_category(
        db, opening_id=opening_id, staff_category="store_keeper", user=user)

    rows = await svc.list_opening_categories(db, opening_id=opening_id)
    assert [r["staff_category"] for r in rows] == ["accountant"]
    # And the link now offers one position again, so the form stops asking.
    resolved = await svc.resolve_apply_token(db, token)
    assert len(resolved["positions_offered"]) == 1


@pytest.mark.asyncio
async def test_adding_and_removing_a_position_is_on_the_record(db):
    """Who widened the advert, and while it was published, is auditable."""
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "store_keeper")
    await svc.remove_opening_category(
        db, opening_id=opening_id, staff_category="store_keeper", user=user)

    events = (await db.execute(text(
        "SELECT event_type, detail FROM recruitment_events"
        " WHERE opening_id = :o AND event_type LIKE 'opening_category%'"
        " ORDER BY created_at"), {"o": str(opening_id)})).mappings().all()
    kinds = [e["event_type"] for e in events]
    assert kinds == ["opening_category_added", "opening_category_removed"]
    added = events[0]["detail"]
    if isinstance(added, str):
        import json as _json
        added = _json.loads(added)
    assert added["category"] == "store_keeper"
    assert added["while_status"] == "open"


@pytest.mark.asyncio
async def test_the_advert_detail_lists_every_position(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "store_keeper")

    detail = await svc.opening_detail(db, opening_id=opening_id)
    assert [c["staff_category"] for c in detail["categories"]] == [
        "accountant", "store_keeper"]
    assert detail["categories"][0]["is_primary"] is True


# ---------------------------------------------------------------------------
# A paper per position
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_candidate_is_served_only_the_paper_for_their_position(db):
    """A marketing applicant sitting the driver's written test would get a
    mark out of 100 that measures nothing at all, and the composite would
    carry it into the ranking as though it meant something."""
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "logistics_driver")

    cand = await _apply(db, token, name="Uche Nnaji", phone="08055550010",
                        staff_category="logistics_driver")

    acct_bank = await hiring.generate_bank(
        db, opening_id=opening_id, stage="written_mcq", user=user,
        staff_category="accountant")
    await hiring.publish_bank(db, bank_id=acct_bank["id"], user=user)
    driver_bank = await hiring.generate_bank(
        db, opening_id=opening_id, stage="written_mcq", user=user,
        staff_category="logistics_driver")
    await hiring.publish_bank(db, bank_id=driver_bank["id"], user=user)

    home = await hiring.candidate_home(db, cand)
    served = [t["bank_id"] for t in home["tests"]]
    assert str(driver_bank["id"]) in served
    assert str(acct_bank["id"]) not in served


@pytest.mark.asyncio
async def test_a_bank_for_a_position_not_on_the_advert_is_refused(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="accountant")
    with pytest.raises(ValueError) as refused:
        await hiring.generate_bank(
            db, opening_id=opening_id, stage="written_mcq", user=user,
            staff_category="logistics_driver")
    assert "not a position on" in str(refused.value)


@pytest.mark.asyncio
async def test_an_old_bank_with_no_position_still_reaches_everybody(db):
    """Every bank made before today has no category.

    Those belong to the whole advert. If the new filter hid them, a live
    vacancy would lose its written test the moment this deploys.
    """
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "store_keeper")
    cand = await _apply(db, token, phone="08055550011",
                        staff_category="store_keeper")

    bank_id = await _published_bank(db, user, opening_id)
    # Make it look like a bank from before the migration.
    await db.execute(text(
        "UPDATE question_banks SET staff_category = NULL WHERE id = :i"),
        {"i": str(bank_id)})
    await db.commit()

    home = await hiring.candidate_home(db, cand)
    served = [t["bank_id"] for t in home["tests"]]
    assert str(bank_id) in served


# ---------------------------------------------------------------------------
# Editing a position
#
# The danger here is not the edit, it is the pair. The advert row and its
# primary position row hold the same three facts -- title, openings,
# thresholds -- and screening reads the position row while the share message
# and a dozen screens read the advert row. Write one and not the other and
# the advert displays one bar while scoring people against another, with
# nothing on screen to say so.
# ---------------------------------------------------------------------------

async def _edit(session, user, opening_id, category, **data):
    return await svc.update_opening_category(
        session, opening_id=opening_id, staff_category=category,
        data=data, user=user)


async def _primary_and_opening(session, opening_id):
    """The pair that must never disagree."""
    cat = (await session.execute(text(
        "SELECT title, positions, screen_criteria"
        "  FROM job_opening_categories"
        " WHERE opening_id = :o AND is_primary"),
        {"o": str(opening_id)})).mappings().first()
    op = (await session.execute(text(
        "SELECT title, positions, screen_criteria FROM job_openings"
        " WHERE id = :o"), {"o": str(opening_id)})).mappings().first()

    def norm(row):
        d = dict(row)
        if isinstance(d["screen_criteria"], str):
            import json as _json
            d["screen_criteria"] = _json.loads(d["screen_criteria"] or "{}")
        return d
    return norm(cat), norm(op)


@pytest.mark.asyncio
async def test_a_positions_title_and_openings_can_be_corrected(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "logistics_driver",
                        title="Driver / Logistics Assistant")

    out = await _edit(db, user, opening_id, "logistics_driver",
                      title="Delivery Driver (Enugu)", positions=4)
    assert out["title"] == "Delivery Driver (Enugu)"
    assert out["positions"] == 4
    assert out["changed"] == ["positions", "title"]

    rows = {r["staff_category"]: r for r in
            await svc.list_opening_categories(db, opening_id=opening_id)}
    assert rows["logistics_driver"]["title"] == "Delivery Driver (Enugu)"
    assert rows["logistics_driver"]["positions"] == 4
    # And the other position is untouched.
    assert rows["accountant"]["title"] == "Accountant"


@pytest.mark.asyncio
async def test_an_edit_touches_only_the_fields_sent(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "store_keeper",
                        title="Store Keeper", positions=2,
                        screen_criteria={"min_years": 2})

    await _edit(db, user, opening_id, "store_keeper", positions=5)

    rows = {r["staff_category"]: r for r in
            await svc.list_opening_categories(db, opening_id=opening_id)}
    row = rows["store_keeper"]
    assert row["positions"] == 5
    assert row["title"] == "Store Keeper"
    assert row["screen_criteria"]["min_years"] == 2


@pytest.mark.asyncio
async def test_editing_the_leading_position_writes_the_advert_too(db):
    """Otherwise the share message names a job the advert no longer offers."""
    user = await _user(db)
    opening = await svc.create_opening(db, data={
        "staff_category": "accountant", "positions": 1,
        "screen_criteria": {"min_years": 1},
    }, user=user)
    opening_id = opening["id"]

    await _edit(db, user, opening_id, "accountant",
                title="Senior Accountant", positions=2,
                screen_criteria={"min_years": 6, "min_qualification": "bsc"})

    cat, op = await _primary_and_opening(db, opening_id)
    assert cat == op
    assert op["title"] == "Senior Accountant"
    assert op["positions"] == 2
    assert op["screen_criteria"]["min_years"] == 6


@pytest.mark.asyncio
async def test_editing_the_advert_writes_its_leading_position_too(db):
    """The bug this guards is silent and one-sided.

    Screening prefers the position row's thresholds. Before this, editing
    the advert's own thresholds changed what the advert DISPLAYED and left
    screening scoring people against the old bar.
    """
    user = await _user(db)
    opening = await svc.create_opening(db, data={
        "staff_category": "accountant", "positions": 1,
        "screen_criteria": {"min_years": 1},
    }, user=user)
    opening_id = opening["id"]

    await svc.update_opening(db, opening_id=opening_id, user=user, data={
        "title": "Group Accountant", "positions": 3,
        "screen_criteria": {"min_years": 7},
    })

    cat, op = await _primary_and_opening(db, opening_id)
    assert cat == op
    assert cat["title"] == "Group Accountant"
    assert cat["positions"] == 3
    assert cat["screen_criteria"]["min_years"] == 7


@pytest.mark.asyncio
async def test_an_edited_threshold_is_what_the_next_applicant_meets(db):
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "logistics_driver",
                        screen_criteria={"min_years": 2})
    await _edit(db, user, opening_id, "logistics_driver",
                screen_criteria={"min_years": 9})

    await _apply(db, token, name="Tobe Uba", phone="08055551001",
                 staff_category="logistics_driver", years_experience=3)
    await svc.screen_opening(db, opening_id=opening_id, user=user)

    flags = (await db.execute(text(
        "SELECT screen_flags FROM job_applications"
        " WHERE full_name = 'Tobe Uba'"))).scalar()
    if isinstance(flags, str):
        import json as _json
        flags = _json.loads(flags)
    years = [c for c in flags if c.get("check") == "experience"]
    assert years and years[0]["required"] == 9


@pytest.mark.asyncio
async def test_an_edit_does_not_rescore_anybody_but_says_how_many(db):
    """A score is a record of a judgement made at a time, not a formula.

    Silently rewriting it would change a decision somebody may already have
    acted on. So the old score stands, and the answer says how many stand,
    for the screen to report rather than imply a recalculation.
    """
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "store_keeper",
                        screen_criteria={"min_years": 1})
    await _apply(db, token, name="Amaka Ude", phone="08055551002",
                 staff_category="store_keeper", years_experience=4)
    await svc.screen_opening(db, opening_id=opening_id, user=user)

    before = (await db.execute(text(
        "SELECT screen_score FROM job_applications"
        " WHERE full_name = 'Amaka Ude'"))).scalar()
    assert before is not None

    out = await _edit(db, user, opening_id, "store_keeper",
                      screen_criteria={"min_years": 20})
    assert out["already_screened"] == 1

    after = (await db.execute(text(
        "SELECT screen_score FROM job_applications"
        " WHERE full_name = 'Amaka Ude'"))).scalar()
    assert after == before


@pytest.mark.asyncio
async def test_clearing_a_positions_thresholds_falls_back_to_the_adverts(db):
    """An empty set is a real answer: use the advert's own."""
    user = await _user(db)
    opening = await svc.create_opening(db, data={
        "staff_category": "accountant",
        "screen_criteria": {"min_years": 4},
    }, user=user)
    opening_id = opening["id"]
    published = await svc.publish_opening(
        db, opening_id=opening_id, user=user)
    await _add_category(db, user, opening_id, "store_keeper",
                        screen_criteria={"min_years": 11})
    await _edit(db, user, opening_id, "store_keeper", screen_criteria={})

    await _apply(db, _token(published["link"]), name="Ozioma Nkem",
                 phone="08055551003", staff_category="store_keeper",
                 years_experience=2)
    await svc.screen_opening(db, opening_id=opening_id, user=user)

    flags = (await db.execute(text(
        "SELECT screen_flags FROM job_applications"
        " WHERE full_name = 'Ozioma Nkem'"))).scalar()
    if isinstance(flags, str):
        import json as _json
        flags = _json.loads(flags)
    years = [c for c in flags if c.get("check") == "experience"]
    assert years and years[0]["required"] == 4


@pytest.mark.asyncio
async def test_a_positions_category_cannot_be_edited_into_another(db):
    """That is a different position, not a corrected one."""
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "store_keeper")

    with pytest.raises(ValueError) as refused:
        await _edit(db, user, opening_id, "store_keeper",
                    staff_category="logistics_driver")
    assert "cannot be changed" in str(refused.value)

    rows = await svc.list_opening_categories(db, opening_id=opening_id)
    assert sorted(r["staff_category"] for r in rows) == [
        "accountant", "store_keeper"]


@pytest.mark.asyncio
async def test_an_edit_cannot_blank_a_job_title(db):
    """Blank means "use the standard title", the promise the form makes."""
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "store_keeper",
                        title="Stores Officer")

    await _edit(db, user, opening_id, "store_keeper", title="   ")
    rows = {r["staff_category"]: r for r in
            await svc.list_opening_categories(db, opening_id=opening_id)}
    assert rows["store_keeper"]["title"] == "Store Keeper"

    with pytest.raises(ValueError) as refused:
        await _edit(db, user, opening_id, "store_keeper", title="QC")
    assert "three characters" in str(refused.value)


@pytest.mark.asyncio
async def test_a_position_not_on_the_advert_cannot_be_edited(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="accountant")
    with pytest.raises(LookupError):
        await _edit(db, user, opening_id, "logistics_driver", positions=2)


@pytest.mark.asyncio
async def test_an_edit_with_nothing_in_it_changes_nothing(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="accountant")
    out = await _edit(db, user, opening_id, "accountant")
    assert out == {"ok": True, "changed": 0}


@pytest.mark.asyncio
async def test_editing_a_position_is_on_the_record(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "store_keeper")
    await _edit(db, user, opening_id, "store_keeper", positions=3)

    row = (await db.execute(text(
        "SELECT actor_label, detail FROM recruitment_events"
        " WHERE opening_id = :o AND event_type = 'opening_category_updated'"),
        {"o": str(opening_id)})).mappings().first()
    assert row is not None
    assert row["actor_label"] == "Ada Admin"
    detail = row["detail"]
    if isinstance(detail, str):
        import json as _json
        detail = _json.loads(detail)
    assert detail["category"] == "store_keeper"
    assert detail["fields"] == ["positions"]


@pytest.mark.asyncio
async def test_an_edit_does_not_change_the_published_link(db):
    """The same promise as adding a position, and for the same reason."""
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="accountant")
    before = (await db.execute(text(
        "SELECT apply_token_lookup FROM job_openings WHERE id = :i"),
        {"i": str(opening_id)})).scalar()

    await _edit(db, user, opening_id, "accountant", title="Chief Accountant",
                positions=2)

    after = (await db.execute(text(
        "SELECT apply_token_lookup FROM job_openings WHERE id = :i"),
        {"i": str(opening_id)})).scalar()
    assert after == before
    resolved = await svc.resolve_apply_token(db, token)
    assert resolved["title"] == "Chief Accountant"


@pytest.mark.asyncio
async def test_an_edited_openings_count_reaches_the_public_page(db):
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="accountant")
    await _add_category(db, user, opening_id, "store_keeper", positions=1)
    await _edit(db, user, opening_id, "store_keeper", positions=6,
                title="Stores Officer")

    resolved = await svc.resolve_apply_token(db, token)
    offered = {p["staff_category"]: p for p in resolved["positions_offered"]}
    assert offered["store_keeper"]["positions"] == 6
    assert offered["store_keeper"]["title"] == "Stores Officer"


# ---------------------------------------------------------------------------
# Essays in a written paper
#
# The property everything else here protects: A PAPER WITH AN UNMARKED
# ESSAY HAS NO PERCENTAGE. Not a provisional one, not the multiple-choice
# half. `percent` feeds stage_scores, which feeds the composite, which
# feeds the ranking, and none of those carry a "this is partial" flag. A
# number that looks like a mark out of a hundred and is really a mark out
# of the machine-readable part would decide who gets interviewed, and
# nobody would go looking for it.
# ---------------------------------------------------------------------------

MCQ = {
    "kind": "mcq",
    "prompt": "In stores, FIFO means:",
    "options": [{"key": "A", "text": "Fastest in, first out"},
                {"key": "B", "text": "First in, first out"}],
    "correct_option": "B",
}

ESSAY = {
    "kind": "essay",
    "prompt": "A carton arrives with a torn seal. What do you do, and why?",
    "marking_guide": "0-3 accepts it; 4-7 quarantines; 8-10 records the batch",
    "max_marks": 10,
}


async def _bank_with(session, user, opening_id, questions, *, publish=True,
                     stage="written_mcq"):
    """A bank holding exactly the questions given, nothing generated."""
    bank = await hiring.generate_bank(
        session, opening_id=opening_id, stage=stage, user=user)
    await hiring.import_questions(
        session, bank_id=bank["id"], questions=questions, mode="replace",
        user=user)
    # A generated bank is set to serve 15; these papers are shorter, and
    # publish_bank rightly refuses to serve more questions than it holds.
    await session.execute(text(
        "UPDATE question_banks SET serve_count = :n WHERE id = :i"),
        {"n": len(questions), "i": str(bank["id"])})
    await session.commit()
    if publish:
        await hiring.publish_bank(session, bank_id=bank["id"], user=user)
    return bank["id"]


async def _served(session, attempt):
    return {q["id"]: q for q in attempt["questions"]}


# ---------------------------------------------------------------------------
# What a question may be
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_an_essay_can_be_added_to_a_written_paper(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="store_keeper")
    bank_id = await _bank_with(db, user, opening_id, [MCQ, ESSAY],
                               publish=False)

    rows = (await db.execute(text(
        "SELECT kind, max_marks FROM interview_questions"
        " WHERE bank_id = :b ORDER BY seq"),
        {"b": str(bank_id)})).mappings().all()
    assert [r["kind"] for r in rows] == ["mcq", "essay"]
    # A multiple-choice question defaults to one mark; an essay must say.
    assert float(rows[0]["max_marks"]) == 1.0
    assert float(rows[1]["max_marks"]) == 10.0


@pytest.mark.asyncio
async def test_an_essay_without_a_marking_scheme_is_refused(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="store_keeper")
    bank = await hiring.generate_bank(
        db, opening_id=opening_id, stage="written_mcq", user=user)
    with pytest.raises(ValueError) as refused:
        await hiring.add_question(db, bank_id=bank["id"], user=user, data={
            "kind": "essay", "prompt": "Describe how you receive stock.",
            "max_marks": 10})
    assert "needs a marking scheme" in str(refused.value)


@pytest.mark.asyncio
async def test_an_essay_without_marks_is_refused(db):
    """An essay worth one mark makes a paper almost all multiple choice."""
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="store_keeper")
    bank = await hiring.generate_bank(
        db, opening_id=opening_id, stage="written_mcq", user=user)
    with pytest.raises(ValueError) as refused:
        await hiring.add_question(db, bank_id=bank["id"], user=user, data={
            "kind": "essay", "prompt": "Describe how you receive stock.",
            "marking_guide": "up to ten for a full answer"})
    assert "what an essay is worth" in str(refused.value)


@pytest.mark.asyncio
async def test_an_essay_with_options_is_refused(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="store_keeper")
    bank = await hiring.generate_bank(
        db, opening_id=opening_id, stage="written_mcq", user=user)
    with pytest.raises(ValueError) as refused:
        await hiring.add_question(db, bank_id=bank["id"], user=user, data={
            "kind": "essay", "prompt": "Pick one and explain.",
            "marking_guide": "marks for the explanation", "max_marks": 5,
            "options": [{"key": "A", "text": "one"},
                        {"key": "B", "text": "two"}]})
    assert "no options" in str(refused.value)


@pytest.mark.asyncio
async def test_an_essay_cannot_go_in_an_oral_bank(db):
    """An oral question is asked aloud; an essay is typed. Different thing."""
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="store_keeper")
    bank = await hiring.generate_bank(
        db, opening_id=opening_id, stage="oral", user=user)
    with pytest.raises(ValueError) as refused:
        await hiring.add_question(db, bank_id=bank["id"], user=user, data={
            "kind": "essay", "prompt": "Describe how you receive stock.",
            "marking_guide": "up to ten", "max_marks": 10})
    assert "typed by" in str(refused.value)


# ---------------------------------------------------------------------------
# Pasting a whole paper
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_whole_paper_can_be_imported_at_once(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="store_keeper")
    bank = await hiring.generate_bank(
        db, opening_id=opening_id, stage="written_mcq", user=user)

    out = await hiring.import_questions(
        db, bank_id=bank["id"], questions=[MCQ, ESSAY, MCQ], mode="replace",
        user=user)
    assert out["added"] == 3
    assert out["kinds"] == {"mcq": 2, "essay": 1}
    assert out["total_marks"] == 12.0
    assert "essays" in out["note"]
    # Replace cleared the generated questions rather than adding to them.
    assert (await db.execute(text(
        "SELECT count(*) FROM interview_questions WHERE bank_id = :b"),
        {"b": str(bank["id"])})).scalar() == 3


@pytest.mark.asyncio
async def test_one_bad_question_refuses_the_whole_paste(db):
    """Half a paper looks like a paper, and somebody would publish it."""
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="store_keeper")
    bank = await hiring.generate_bank(
        db, opening_id=opening_id, stage="written_mcq", user=user)
    before = (await db.execute(text(
        "SELECT count(*) FROM interview_questions WHERE bank_id = :b"),
        {"b": str(bank["id"])})).scalar()

    broken = dict(MCQ, correct_option="Z")
    with pytest.raises(ValueError) as refused:
        await hiring.import_questions(
            db, bank_id=bank["id"], questions=[MCQ, broken, ESSAY],
            mode="append", user=user)
    message = str(refused.value)
    assert "1 of 3" in message
    # The message names WHICH one, or the author has to hunt.
    assert "Q2" in message

    after = (await db.execute(text(
        "SELECT count(*) FROM interview_questions WHERE bank_id = :b"),
        {"b": str(bank["id"])})).scalar()
    assert after == before


@pytest.mark.asyncio
async def test_append_keeps_what_is_there_and_numbers_after_it(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="store_keeper")
    bank = await hiring.generate_bank(
        db, opening_id=opening_id, stage="written_mcq", user=user)
    generated = (await db.execute(text(
        "SELECT count(*) FROM interview_questions WHERE bank_id = :b"),
        {"b": str(bank["id"])})).scalar()

    out = await hiring.import_questions(
        db, bank_id=bank["id"], questions=[MCQ, ESSAY], mode="append",
        user=user)
    assert out["removed"] == 0
    seqs = [r[0] for r in (await db.execute(text(
        "SELECT seq FROM interview_questions WHERE bank_id = :b"
        " ORDER BY seq"), {"b": str(bank["id"])})).all()]
    assert len(seqs) == generated + 2
    # No two questions share a position, or the paper reads as though one
    # is missing.
    assert len(set(seqs)) == len(seqs)


@pytest.mark.asyncio
async def test_a_paper_somebody_has_sat_cannot_be_replaced(db):
    """The next candidate would sit a different paper under the same title
    and pass mark, and the two marks would look comparable."""
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="store_keeper")
    bank_id = await _bank_with(db, user, opening_id, [MCQ])
    cand = await _apply(db, token, phone="08066660001")
    await hiring.start_attempt(db, token=cand, bank_id=bank_id)

    with pytest.raises(ValueError) as refused:
        await hiring.import_questions(
            db, bank_id=bank_id, questions=[MCQ, ESSAY], mode="replace",
            user=user)
    assert "already sat this paper" in str(refused.value)

    # Adding to it is still allowed, and says so by working.
    out = await hiring.import_questions(
        db, bank_id=bank_id, questions=[ESSAY], mode="append", user=user)
    assert out["added"] == 1


@pytest.mark.asyncio
async def test_an_empty_paste_is_refused(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user, category="store_keeper")
    bank = await hiring.generate_bank(
        db, opening_id=opening_id, stage="written_mcq", user=user)
    with pytest.raises(ValueError):
        await hiring.import_questions(
            db, bank_id=bank["id"], questions=[], mode="append", user=user)


# ---------------------------------------------------------------------------
# Sitting a paper that has an essay in it
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_candidate_can_type_an_answer_and_come_back_to_it(db):
    """An essay somebody spent ten minutes on must survive a dropped
    connection, which is the whole reason answers save as they go."""
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="store_keeper")
    bank_id = await _bank_with(db, user, opening_id, [MCQ, ESSAY])
    cand = await _apply(db, token, phone="08066660002")

    attempt = await hiring.start_attempt(db, token=cand, bank_id=bank_id)
    essay = next(q for q in attempt["questions"] if q["kind"] == "essay")
    await hiring.save_answer(
        db, token=cand, attempt_id=attempt["attempt_id"],
        question_id=essay["id"], chosen_option=None,
        answer_text="I would quarantine the carton and tell the supervisor.")

    again = await hiring.start_attempt(db, token=cand, bank_id=bank_id)
    resumed = next(q for q in again["questions"] if q["kind"] == "essay")
    assert resumed["answer_text"] == (
        "I would quarantine the carton and tell the supervisor.")
    # And it counts as answered, or somebody who wrote three essays would
    # be told they had answered nothing.
    assert again["answered"] == 1


@pytest.mark.asyncio
async def test_the_served_paper_still_carries_no_scheme_and_no_key(db):
    """The one property a candidate-reachable path may never lose."""
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="store_keeper")
    bank_id = await _bank_with(db, user, opening_id, [MCQ, ESSAY])
    cand = await _apply(db, token, phone="08066660003")

    attempt = await hiring.start_attempt(db, token=cand, bank_id=bank_id)
    blob = repr(attempt)
    for secret in ("correct_option", "marking_guide", "model_answer",
                   "quarantines", "First in, first out"):
        if secret in ("First in, first out",):
            continue  # that one is an option, and options are the question
        assert secret not in blob, secret
    for q in attempt["questions"]:
        assert "marking_guide" not in q
        assert "correct_option" not in q


@pytest.mark.asyncio
async def test_a_submitted_paper_with_an_unmarked_essay_has_no_percentage(db):
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="store_keeper")
    bank_id = await _bank_with(db, user, opening_id, [MCQ, ESSAY])
    cand = await _apply(db, token, phone="08066660004")

    attempt = await hiring.start_attempt(db, token=cand, bank_id=bank_id)
    served = await _served(db, attempt)
    mcq = next(q for q in served.values() if q["kind"] == "mcq")
    essay = next(q for q in served.values() if q["kind"] == "essay")
    await hiring.save_answer(db, token=cand, attempt_id=attempt["attempt_id"],
                             question_id=mcq["id"], chosen_option="B")
    await hiring.save_answer(db, token=cand, attempt_id=attempt["attempt_id"],
                             question_id=essay["id"], chosen_option=None,
                             answer_text="Quarantine it and record the batch.")
    await hiring.submit_attempt(db, token=cand,
                                attempt_id=attempt["attempt_id"])

    row = (await db.execute(text(
        "SELECT score, max_score, percent, passed, pending_marks"
        "  FROM test_attempts WHERE id = :i"),
        {"i": attempt["attempt_id"]})).mappings().first()
    # The multiple-choice mark is banked.
    assert float(row["score"]) == 1.0
    assert float(row["max_score"]) == 11.0
    # And there is NO percentage, rather than 9% out of a paper the
    # candidate has not been marked on.
    assert row["percent"] is None
    assert row["passed"] is None
    assert float(row["pending_marks"]) == 10.0


@pytest.mark.asyncio
async def test_an_unmarked_paper_is_absent_from_the_composite_not_zero(db):
    """This is why percent is left NULL rather than filled in part-way."""
    user = await _user(db)
    # With no thresholds there is nothing to screen against, and screening
    # produces no score -- so the composite would have no stage at all and
    # this test would be about the wrong thing.
    opening_id, token = await _open_vacancy(
        db, user, category="store_keeper",
        screen_criteria={"min_qualification": "ssce", "min_years": 1})
    bank_id = await _bank_with(db, user, opening_id, [MCQ, ESSAY])
    cand = await _apply(db, token, phone="08066660005",
                        highest_qualification="hnd", years_experience=4)
    app_id = (await db.execute(text(
        "SELECT id FROM job_applications WHERE opening_id = :o"),
        {"o": str(opening_id)})).scalar()

    # Screened FIRST, so the composite has a stage it can use. Screening
    # only touches applications still at 'received', and submitting a test
    # moves them to 'tested' -- so the order here is the order the desk
    # actually works in, and reversing it silently screens nobody.
    await svc.screen_opening(db, opening_id=opening_id, user=user)

    attempt = await hiring.start_attempt(db, token=cand, bank_id=bank_id)
    essay = next(q for q in attempt["questions"] if q["kind"] == "essay")
    await hiring.save_answer(db, token=cand, attempt_id=attempt["attempt_id"],
                             question_id=essay["id"], chosen_option=None,
                             answer_text="Quarantine it.")
    await hiring.submit_attempt(db, token=cand,
                                attempt_id=attempt["attempt_id"])

    scores = await hiring.stage_scores(db, application_id=app_id)
    assert scores["screen"] is not None
    assert scores["written"] is None

    out = hiring.composite(scores=scores,
                           weights={"screen": 20, "written": 30, "oral": 50})
    assert out["basis"] == ["screen"]
    assert out["complete"] is False
    # The weights were rescaled around the missing stage rather than the
    # paper being scored zero, and the note says so to whoever reads the
    # number.
    assert "rescaled" in (out["note"] or "")
    assert out["composite"] == scores["screen"]


@pytest.mark.asyncio
async def test_an_essay_nobody_answered_scores_zero_and_waits_for_no_one(db):
    """There is nothing to read, so nobody is queued to read it."""
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="store_keeper")
    bank_id = await _bank_with(db, user, opening_id, [MCQ, ESSAY])
    cand = await _apply(db, token, phone="08066660006")

    attempt = await hiring.start_attempt(db, token=cand, bank_id=bank_id)
    mcq = next(q for q in attempt["questions"] if q["kind"] == "mcq")
    await hiring.save_answer(db, token=cand, attempt_id=attempt["attempt_id"],
                             question_id=mcq["id"], chosen_option="B")
    await hiring.submit_attempt(db, token=cand,
                                attempt_id=attempt["attempt_id"])

    row = (await db.execute(text(
        "SELECT percent, passed, pending_marks FROM test_attempts"
        " WHERE id = :i"), {"i": attempt["attempt_id"]})).mappings().first()
    assert float(row["pending_marks"]) == 0.0
    # 1 of 11 marks. A real score, and a low one, which is the truth.
    assert float(row["percent"]) == pytest.approx(9.09, abs=0.01)
    assert row["passed"] is False


# ---------------------------------------------------------------------------
# Marking
# ---------------------------------------------------------------------------

async def _submitted_with_essay(db, user, *, phone):
    opening_id, token = await _open_vacancy(db, user, category="store_keeper")
    bank_id = await _bank_with(db, user, opening_id, [MCQ, ESSAY])
    cand = await _apply(db, token, phone=phone)
    attempt = await hiring.start_attempt(db, token=cand, bank_id=bank_id)
    mcq = next(q for q in attempt["questions"] if q["kind"] == "mcq")
    essay = next(q for q in attempt["questions"] if q["kind"] == "essay")
    await hiring.save_answer(db, token=cand, attempt_id=attempt["attempt_id"],
                             question_id=mcq["id"], chosen_option="B")
    await hiring.save_answer(db, token=cand, attempt_id=attempt["attempt_id"],
                             question_id=essay["id"], chosen_option=None,
                             answer_text="Quarantine it and record the batch.")
    await hiring.submit_attempt(db, token=cand,
                                attempt_id=attempt["attempt_id"])
    return opening_id, attempt["attempt_id"], essay["id"], mcq["id"]


@pytest.mark.asyncio
async def test_a_paper_waiting_on_a_person_appears_on_the_marking_list(db):
    user = await _user(db)
    opening_id, attempt_id, _, _ = await _submitted_with_essay(
        db, user, phone="08066660007")

    waiting = await hiring.attempts_awaiting_marking(db)
    assert [w["id"] for w in waiting] == [str(attempt_id)]
    assert waiting[0]["essays_to_mark"] == 1
    assert waiting[0]["pending_marks"] == 10.0
    assert waiting[0]["category_label"] == "Store keeper"

    # And it can be narrowed to one advert.
    assert len(await hiring.attempts_awaiting_marking(
        db, opening_id=opening_id)) == 1


@pytest.mark.asyncio
async def test_the_marker_sees_the_scheme_and_what_was_written(db):
    user = await _user(db)
    _, attempt_id, essay_id, _ = await _submitted_with_essay(
        db, user, phone="08066660008")

    paper = await hiring.attempt_for_marking(db, attempt_id=attempt_id)
    essay = next(q for q in paper["questions"] if q["id"] == essay_id)
    assert essay["answer_text"] == "Quarantine it and record the batch."
    assert "quarantines" in essay["marking_guide"]
    assert essay["awaiting_mark"] is True
    assert paper["essays_to_mark"] == 1
    assert "no percentage yet" in paper["note"]


@pytest.mark.asyncio
async def test_marking_the_essay_gives_the_paper_its_percentage(db):
    user = await _user(db)
    _, attempt_id, essay_id, _ = await _submitted_with_essay(
        db, user, phone="08066660009")

    out = await hiring.mark_essay_answer(
        db, attempt_id=attempt_id, question_id=essay_id, marks=7,
        note="Quarantine and batch named; no mention of who signs.",
        user=user)
    assert out["pending_marks"] == 0.0
    # 1 for the tick-box, 7 of 10 for the essay, out of 11.
    assert out["score"] == 8.0
    assert out["percent"] == pytest.approx(72.73, abs=0.01)
    assert out["passed"] is True
    assert "feeds the composite" in out["note"]

    row = (await db.execute(text(
        "SELECT marks, marked_by, marked_at, marker_note FROM test_answers"
        " WHERE attempt_id = :t AND question_id = :q"),
        {"t": str(attempt_id), "q": str(essay_id)})).mappings().first()
    assert float(row["marks"]) == 7.0
    # A mark nobody owns cannot be explained when the candidate asks why.
    assert str(row["marked_by"]) == str(user.id)
    assert row["marked_at"] is not None
    assert "who signs" in row["marker_note"]

    assert await hiring.attempts_awaiting_marking(db) == []


@pytest.mark.asyncio
async def test_marking_is_on_the_record(db):
    user = await _user(db)
    _, attempt_id, essay_id, _ = await _submitted_with_essay(
        db, user, phone="08066660010")
    await hiring.mark_essay_answer(
        db, attempt_id=attempt_id, question_id=essay_id, marks=5, user=user)

    row = (await db.execute(text(
        "SELECT actor_label, detail FROM recruitment_events"
        " WHERE event_type = 'essay_marked'"))).mappings().first()
    assert row is not None
    assert row["actor_label"] == "Ada Admin"
    detail = row["detail"]
    if isinstance(detail, str):
        import json as _json
        detail = _json.loads(detail)
    assert detail["marks"] == 5
    assert detail["out_of"] == 10


@pytest.mark.asyncio
async def test_a_mark_above_what_the_question_is_worth_is_refused(db):
    user = await _user(db)
    _, attempt_id, essay_id, _ = await _submitted_with_essay(
        db, user, phone="08066660011")

    with pytest.raises(ValueError) as refused:
        await hiring.mark_essay_answer(
            db, attempt_id=attempt_id, question_id=essay_id, marks=30,
            user=user)
    assert "worth 10 marks" in str(refused.value)

    with pytest.raises(ValueError):
        await hiring.mark_essay_answer(
            db, attempt_id=attempt_id, question_id=essay_id, marks=-1,
            user=user)


@pytest.mark.asyncio
async def test_a_multiple_choice_answer_cannot_be_marked_by_hand(db):
    """Otherwise a hand-entered mark quietly overrides the answer key."""
    user = await _user(db)
    _, attempt_id, _, mcq_id = await _submitted_with_essay(
        db, user, phone="08066660012")

    with pytest.raises(ValueError) as refused:
        await hiring.mark_essay_answer(
            db, attempt_id=attempt_id, question_id=mcq_id, marks=1,
            user=user)
    assert "scored against its correct option" in str(refused.value)


@pytest.mark.asyncio
async def test_an_answer_cannot_be_changed_after_it_has_been_marked(db):
    """The mark would stand over an answer nobody awarded it for."""
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="store_keeper")
    bank_id = await _bank_with(db, user, opening_id, [ESSAY])
    cand = await _apply(db, token, phone="08066660013")
    attempt = await hiring.start_attempt(db, token=cand, bank_id=bank_id)
    essay = attempt["questions"][0]
    await hiring.save_answer(db, token=cand, attempt_id=attempt["attempt_id"],
                             question_id=essay["id"], chosen_option=None,
                             answer_text="First answer.")
    await hiring.submit_attempt(db, token=cand,
                                attempt_id=attempt["attempt_id"])
    await hiring.mark_essay_answer(
        db, attempt_id=attempt["attempt_id"], question_id=essay["id"],
        marks=4, user=user)

    # A submitted paper is already closed to saves, which is the first
    # guard. The marked guard is the one that matters if that ever changes.
    with pytest.raises((PermissionError, LookupError)):
        await hiring.save_answer(
            db, token=cand, attempt_id=attempt["attempt_id"],
            question_id=essay["id"], chosen_option=None,
            answer_text="Second, better answer.")


@pytest.mark.asyncio
async def test_a_mark_can_be_corrected_and_the_total_follows(db):
    user = await _user(db)
    _, attempt_id, essay_id, _ = await _submitted_with_essay(
        db, user, phone="08066660014")
    await hiring.mark_essay_answer(
        db, attempt_id=attempt_id, question_id=essay_id, marks=3, user=user)
    first = (await db.execute(text(
        "SELECT percent FROM test_attempts WHERE id = :i"),
        {"i": str(attempt_id)})).scalar()

    out = await hiring.mark_essay_answer(
        db, attempt_id=attempt_id, question_id=essay_id, marks=9,
        note="Reread; it does name the batch record.", user=user)
    assert out["score"] == 10.0
    assert float(first) < out["percent"]


@pytest.mark.asyncio
async def test_an_unsubmitted_paper_cannot_be_marked(db):
    """Marking a draft marks something that is not the final answer."""
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="store_keeper")
    bank_id = await _bank_with(db, user, opening_id, [ESSAY])
    cand = await _apply(db, token, phone="08066660015")
    attempt = await hiring.start_attempt(db, token=cand, bank_id=bank_id)
    essay = attempt["questions"][0]
    await hiring.save_answer(db, token=cand, attempt_id=attempt["attempt_id"],
                             question_id=essay["id"], chosen_option=None,
                             answer_text="Half an answer so f")

    with pytest.raises(ValueError) as refused:
        await hiring.mark_essay_answer(
            db, attempt_id=attempt["attempt_id"], question_id=essay["id"],
            marks=2, user=user)
    assert "not been submitted" in str(refused.value)

    with pytest.raises(ValueError):
        await hiring.attempt_for_marking(
            db, attempt_id=attempt["attempt_id"])


@pytest.mark.asyncio
async def test_a_pure_multiple_choice_paper_still_marks_itself(db):
    """Nothing about the old behaviour may change for a paper with no
    essay in it -- every paper sat before today was one of those."""
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user, category="store_keeper")
    bank_id = await _bank_with(db, user, opening_id, [MCQ, MCQ])
    cand = await _apply(db, token, phone="08066660016")

    attempt = await hiring.start_attempt(db, token=cand, bank_id=bank_id)
    for q in attempt["questions"]:
        await hiring.save_answer(
            db, token=cand, attempt_id=attempt["attempt_id"],
            question_id=q["id"], chosen_option="B")
    await hiring.submit_attempt(db, token=cand,
                                attempt_id=attempt["attempt_id"])

    row = (await db.execute(text(
        "SELECT percent, passed, pending_marks FROM test_attempts"
        " WHERE id = :i"), {"i": attempt["attempt_id"]})).mappings().first()
    assert float(row["percent"]) == 100.0
    assert row["passed"] is True
    assert float(row["pending_marks"]) == 0.0
    assert await hiring.attempts_awaiting_marking(db) == []


# ---------------------------------------------------------------------------
# The offer letter: reading it, reading the policy, signing, and the scan
#
# What these tests are about, since it is not obvious from the names: an
# acceptance is the only record that a person agreed to terms. So the
# questions worth asking are evidential ones. Can the terms change after
# the signature? Can one decision be recorded twice? Can a scan appear
# with nothing behind it? Can the office quietly edit what was signed?
# ---------------------------------------------------------------------------

async def _letter_issued(db, user, *, phone="08031239999",
                         name="Chinedu Okafor"):
    """An offered candidate whose letter has been generated and published."""
    opening_id, apply_token = await _open_vacancy(db, user)
    candidate = await _apply(db, apply_token, name=name, phone=phone)
    application_id = (await db.execute(text(
        "SELECT id FROM job_applications WHERE opening_id = :o"
        " ORDER BY created_at DESC LIMIT 1"),
        {"o": str(opening_id)})).scalar()
    await hiring.decide(
        db, application_id=application_id,
        data={"decision": "offer", "offer_salary": 250000,
              "resumption_date": date.today() + timedelta(days=30)},
        user=user)
    await hiring.generate_letter(db, application_id=application_id, user=user)
    await hiring.publish_outcome(db, application_id=application_id, user=user)
    return application_id, candidate


async def _one_required_policy(db, user):
    """Exactly one ACTIVE required-reading policy, and its code."""
    await hb.seed(db, user=user)
    await hb.activate(db, user=user)
    # Narrow it to one so the tests can name the code they expect in a
    # message. Which one does not matter; that there is exactly one does.
    codes = [r[0] for r in (await db.execute(text(
        "SELECT code FROM policy_documents WHERE status = 'active'"
        "   AND required_reading = TRUE ORDER BY seq, code"))).all()]
    assert len(codes) > 1, "the seed should produce more than one policy"
    await db.execute(text(
        "UPDATE policy_documents SET required_reading = FALSE"
        " WHERE code <> :keep"), {"keep": codes[0]})
    await db.commit()
    assert codes[0] == "HB-01", codes[0]
    return codes[0]


@pytest.mark.asyncio
async def test_a_letter_that_was_never_issued_cannot_be_read(db):
    user = await _user(db)
    opening_id, apply_token = await _open_vacancy(db, user)
    candidate = await _apply(db, apply_token)
    application_id = (await db.execute(text(
        "SELECT id FROM job_applications WHERE opening_id = :o"),
        {"o": str(opening_id)})).scalar()
    await hiring.decide(
        db, application_id=application_id,
        data={"decision": "offer", "offer_salary": 200000,
              "resumption_date": date.today() + timedelta(days=30)},
        user=user)
    await hiring.generate_letter(db, application_id=application_id, user=user)
    # Generated, deliberately NOT published. A draft letter is the office
    # thinking aloud; the candidate must not be reading over its shoulder.
    with pytest.raises(LookupError) as exc:
        await offers.offer_for_candidate(db, candidate)
    assert "not been issued" in str(exc.value)


@pytest.mark.asyncio
async def test_the_first_time_the_letter_was_opened_never_moves(db):
    user = await _user(db)
    application_id, candidate = await _letter_issued(db, user)

    first = await offers.offer_for_candidate(db, candidate)
    assert first["letter_first_opened_at"] is not None
    assert first["letter_opened_count"] == 1

    again = await offers.offer_for_candidate(db, candidate)
    # The count climbs; the first open does not. The first open is the one
    # that starts whatever period they had to decide, so it is the one that
    # must not quietly become "just now" on every visit.
    assert again["letter_opened_count"] == 2
    assert again["letter_first_opened_at"] == first["letter_first_opened_at"]


@pytest.mark.asyncio
async def test_with_no_policy_issued_the_offer_says_so_and_can_be_signed(db):
    user = await _user(db)
    application_id, candidate = await _letter_issued(db, user)

    offer = await offers.offer_for_candidate(db, candidate)
    assert offer["no_policy_issued"] is True
    assert offer["policies"] == []
    assert offer["policies_outstanding"] == []
    assert offer["can_sign"] is True
    assert "no company policy" in offer["policy_note"].lower()

    signed = await offers.sign_offer(
        db, token=candidate, response="accepted",
        typed_name="Chinedu Okafor")
    assert signed["policies_shown"] == 0

    # And the record says plainly that nothing was shown, rather than
    # leaving a reader to assume the policy was read.
    row = (await db.execute(text(
        "SELECT policies_shown, policies_read, policy_digest, declaration"
        "  FROM offer_acceptances WHERE id = :i"),
        {"i": signed["acceptance_id"]})).mappings().first()
    assert row["policies_shown"] == 0
    assert row["policies_read"] == 0
    assert row["policy_digest"] is None
    assert row["declaration"]


@pytest.mark.asyncio
async def test_accepting_is_refused_while_a_policy_is_unconfirmed(db):
    user = await _user(db)
    code = await _one_required_policy(db, user)
    application_id, candidate = await _letter_issued(db, user)

    offer = await offers.offer_for_candidate(db, candidate)
    assert offer["no_policy_issued"] is False
    assert offer["policies_outstanding"] == [code]
    assert offer["can_sign"] is False

    with pytest.raises(ValueError) as exc:
        await offers.sign_offer(db, token=candidate, response="accepted",
                                typed_name="Chinedu Okafor")
    assert code in str(exc.value)

    # Opening it is not confirming it.
    await offers.record_policy_open(db, token=candidate, policy_code=code,
                                    seconds=30)
    with pytest.raises(ValueError):
        await offers.sign_offer(db, token=candidate, response="accepted",
                                typed_name="Chinedu Okafor")

    await offers.record_policy_open(db, token=candidate, policy_code=code,
                                    seconds=20, confirm=True)
    signed = await offers.sign_offer(
        db, token=candidate, response="accepted",
        typed_name="Chinedu Okafor")
    assert signed["policies_shown"] == 1
    row = (await db.execute(text(
        "SELECT policies_read, policy_seconds_on_screen, policy_digest"
        "  FROM offer_acceptances WHERE id = :i"),
        {"i": signed["acceptance_id"]})).mappings().first()
    assert row["policies_read"] == 1
    # 30 + 20, accumulated across both opens rather than overwritten.
    assert row["policy_seconds_on_screen"] == 50
    assert row["policy_digest"]


@pytest.mark.asyncio
async def test_declining_does_not_require_reading_the_policy(db):
    user = await _user(db)
    code = await _one_required_policy(db, user)
    application_id, candidate = await _letter_issued(db, user)

    # Making somebody read the policy in order to say no would be a way of
    # not letting them say no.
    declined = await offers.sign_offer(
        db, token=candidate, response="declined",
        typed_name="Chinedu Okafor", note="Taken another job.")
    assert declined["response"] == "declined"

    row = (await db.execute(text(
        "SELECT response, response_note, policies_shown, policies_read,"
        "       declaration FROM offer_acceptances WHERE id = :i"),
        {"i": declined["acceptance_id"]})).mappings().first()
    assert row["response"] == "declined"
    assert row["response_note"] == "Taken another job."
    # Shown one, read none -- recorded honestly, not papered over.
    assert row["policies_shown"] == 1
    assert row["policies_read"] == 0
    assert row["declaration"] == offers.DECLINE_DECLARATION

    status = (await db.execute(text(
        "SELECT status FROM job_applications WHERE id = :i"),
        {"i": str(application_id)})).scalar()
    assert status == "declined"


@pytest.mark.asyncio
async def test_a_signature_has_to_be_the_name_on_the_application(db):
    user = await _user(db)
    application_id, candidate = await _letter_issued(db, user)

    for attempt in ("C.O.", "Chinedu", "Somebody Else"):
        with pytest.raises(ValueError) as exc:
            await offers.sign_offer(db, token=candidate, response="accepted",
                                    typed_name=attempt)
        assert "Chinedu Okafor" in str(exc.value)

    assert await offers.sign_offer(
        db, token=candidate, response="accepted",
        typed_name="  chinedu   okafor  ")


@pytest.mark.asyncio
async def test_one_decision_cannot_be_recorded_twice(db):
    user = await _user(db)
    application_id, candidate = await _letter_issued(db, user)
    await offers.sign_offer(db, token=candidate, response="accepted",
                            typed_name="Chinedu Okafor")

    # Two records of one decision, and nobody can tell which the company
    # acted on. Refused, and the message says where to go instead.
    with pytest.raises(PermissionError) as exc:
        await offers.sign_offer(db, token=candidate, response="declined",
                                typed_name="Chinedu Okafor")
    assert "already accepted" in str(exc.value)

    count = (await db.execute(text(
        "SELECT count(*) FROM offer_acceptances WHERE application_id = :a"),
        {"a": str(application_id)})).scalar()
    assert count == 1


@pytest.mark.asyncio
async def test_a_rejection_letter_is_not_something_to_accept(db):
    user = await _user(db)
    opening_id, apply_token = await _open_vacancy(db, user)
    candidate = await _apply(db, apply_token)
    application_id = (await db.execute(text(
        "SELECT id FROM job_applications WHERE opening_id = :o"),
        {"o": str(opening_id)})).scalar()
    await hiring.decide(
        db, application_id=application_id,
        data={"decision": "reject",
              "decision_note": "Stronger candidates at interview."},
        user=user)
    await hiring.generate_letter(db, application_id=application_id, user=user)
    await hiring.publish_outcome(db, application_id=application_id, user=user)

    offer = await offers.offer_for_candidate(db, candidate)
    assert offer["decision"] == "reject"
    assert offer["can_sign"] is False
    with pytest.raises(ValueError) as exc:
        await offers.sign_offer(db, token=candidate, response="accepted",
                                typed_name="Chinedu Okafor")
    assert "no offer" in str(exc.value).lower()


@pytest.mark.asyncio
async def test_an_acceptance_cannot_be_edited_or_deleted(db):
    user = await _user(db)
    application_id, candidate = await _letter_issued(db, user)
    signed = await offers.sign_offer(
        db, token=candidate, response="accepted",
        typed_name="Chinedu Okafor")

    # The whole value of this row is that it cannot be rewritten later.
    # The database refuses, not the application -- so a direct SQL session
    # is refused too.
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "UPDATE offer_acceptances SET typed_name = 'Someone Else'"
            " WHERE id = :i"), {"i": signed["acceptance_id"]})
    assert "append-only" in str(exc.value)
    await db.rollback()

    with pytest.raises(Exception) as exc:
        await db.execute(text("DELETE FROM offer_acceptances WHERE id = :i"),
                         {"i": signed["acceptance_id"]})
    assert "append-only" in str(exc.value)
    await db.rollback()

    row = (await db.execute(text(
        "SELECT typed_name FROM offer_acceptances WHERE id = :i"),
        {"i": signed["acceptance_id"]})).mappings().first()
    assert row["typed_name"] == "Chinedu Okafor"


@pytest.mark.asyncio
async def test_a_scan_goes_on_a_new_row_that_supersedes_the_signature(db):
    user = await _user(db)
    application_id, candidate = await _letter_issued(db, user)
    signed = await offers.sign_offer(
        db, token=candidate, response="accepted",
        typed_name="Chinedu Okafor")

    out = await offers.attach_signed_copy(
        db, token=candidate, filename="letter.jpg",
        content_type="image/jpeg", data=b"\xff\xd8\xff" + b"x" * 500)
    assert out["acceptance_id"] != signed["acceptance_id"]

    detail = await offers.acceptance_detail(db, application_id=application_id)
    assert len(detail["history"]) == 2
    first, second = detail["history"]
    assert first["supersedes"] is None
    assert second["supersedes"] == signed["acceptance_id"]
    # The signature is carried forward, not lost behind the scan.
    assert second["typed_name"] == first["typed_name"] == "Chinedu Okafor"
    assert second["letter_digest"] == first["letter_digest"]
    assert first["has_scan"] is False
    assert second["has_scan"] is True
    assert detail["acceptance"]["id"] == out["acceptance_id"]

    # And the desk never sees where it sits on the server's disk.
    assert "scan_path" not in detail["acceptance"]
    assert detail["acceptance"]["scan_sha256"]


@pytest.mark.asyncio
async def test_a_scan_with_no_signature_behind_it_is_refused(db):
    user = await _user(db)
    application_id, candidate = await _letter_issued(db, user)

    with pytest.raises(ValueError) as exc:
        await offers.attach_signed_copy(
            db, token=candidate, filename="letter.pdf",
            content_type="application/pdf", data=b"%PDF-1.4 x")
    assert "Sign the acceptance" in str(exc.value)

    await offers.sign_offer(db, token=candidate, response="declined",
                            typed_name="Chinedu Okafor")
    with pytest.raises(ValueError) as exc:
        await offers.attach_signed_copy(
            db, token=candidate, filename="letter.pdf",
            content_type="application/pdf", data=b"%PDF-1.4 x")
    assert "declined" in str(exc.value)


@pytest.mark.asyncio
async def test_an_empty_or_unreadable_upload_is_refused_by_kind(db):
    user = await _user(db)
    application_id, candidate = await _letter_issued(db, user)
    await offers.sign_offer(db, token=candidate, response="accepted",
                            typed_name="Chinedu Okafor")

    with pytest.raises(ValueError) as exc:
        await offers.attach_signed_copy(
            db, token=candidate, filename="nothing.jpg",
            content_type="image/jpeg", data=b"")
    assert "empty" in str(exc.value)

    with pytest.raises(ValueError) as exc:
        await offers.attach_signed_copy(
            db, token=candidate, filename="letter.docx", data=b"PK\x03\x04",
            content_type="application/vnd.openxmlformats-officedocument"
                         ".wordprocessingml.document")
    assert "photograph or a PDF" in str(exc.value)

    with pytest.raises(ValueError) as exc:
        await offers.attach_signed_copy(
            db, token=candidate, filename="huge.jpg",
            content_type="image/jpeg",
            data=b"x" * (offers.MAX_SCAN_BYTES + 1))
    assert "MB" in str(exc.value)


@pytest.mark.asyncio
async def test_editing_the_letter_after_it_was_signed_is_visible(db):
    user = await _user(db)
    application_id, candidate = await _letter_issued(db, user)
    await offers.sign_offer(db, token=candidate, response="accepted",
                            typed_name="Chinedu Okafor")

    detail = await offers.acceptance_detail(db, application_id=application_id)
    assert detail["letter_matches_signed"] is True
    assert "is the letter that was signed" in detail["integrity_note"]

    # Somebody changes the salary in the letter after the signature. The
    # signed text is gone -- only its fingerprint remains, which is
    # precisely how the office finds out.
    await db.execute(text(
        "UPDATE hiring_outcomes SET letter_body = letter_body ||"
        " ' Salary revised.' WHERE application_id = :a"),
        {"a": str(application_id)})
    await db.commit()

    after = await offers.acceptance_detail(db, application_id=application_id)
    assert after["letter_matches_signed"] is False
    assert "WARNING" in after["integrity_note"]


@pytest.mark.asyncio
async def test_rewrapping_the_letter_is_not_treated_as_a_change(db):
    user = await _user(db)
    application_id, candidate = await _letter_issued(db, user)
    await offers.sign_offer(db, token=candidate, response="accepted",
                            typed_name="Chinedu Okafor")

    # A digest that cried wolf on every reflow would be ignored within a
    # week, and then it would not catch the real thing.
    await db.execute(text(
        "UPDATE hiring_outcomes"
        "   SET letter_body = replace(letter_body, ' ', '  ')"
        " WHERE application_id = :a"), {"a": str(application_id)})
    await db.commit()

    detail = await offers.acceptance_detail(db, application_id=application_id)
    assert detail["letter_matches_signed"] is True


@pytest.mark.asyncio
async def test_time_on_a_policy_accumulates_and_is_clamped(db):
    user = await _user(db)
    code = await _one_required_policy(db, user)
    application_id, candidate = await _letter_issued(db, user)

    await offers.record_policy_open(db, token=candidate, policy_code=code,
                                    seconds=40)
    await offers.record_policy_open(db, token=candidate, policy_code=code,
                                    seconds=90_000)        # a tab left open
    row = (await db.execute(text(
        "SELECT opens, seconds_on_screen, confirmed_at, first_opened_at,"
        "       last_opened_at FROM offer_policy_reads"
        " WHERE application_id = :a AND policy_code = :c"),
        {"a": str(application_id), "c": code})).mappings().first()
    assert row["opens"] == 2
    # One row per policy, accumulating. The second report is clamped to an
    # hour: a device that reports a day has not been read for a day.
    assert row["seconds_on_screen"] == 40 + 3600
    assert row["confirmed_at"] is None
    assert row["last_opened_at"] >= row["first_opened_at"]

    offer = await offers.offer_for_candidate(db, candidate)
    seen = offer["policies"][0]
    assert seen["opens"] == 2
    assert seen["confirmed"] is False
    assert "not a measure of reading" in offer["timing_note"]


@pytest.mark.asyncio
async def test_a_policy_that_is_not_required_reading_is_not_recordable(db):
    user = await _user(db)
    await _one_required_policy(db, user)
    application_id, candidate = await _letter_issued(db, user)

    # A code nobody was asked to read, and the code of a policy that was
    # switched off: neither is confirmable, so neither can be used to get
    # past the gate by confirming something that is not on the list.
    for code in ("NOT-A-POLICY", "HB-05"):
        with pytest.raises(LookupError) as exc:
            await offers.record_policy_open(db, token=candidate,
                                            policy_code=code,
                                            seconds=10, confirm=True)
        assert "not a policy you have been asked to read" in str(exc.value)

    rows = (await db.execute(text(
        "SELECT count(*) FROM offer_policy_reads WHERE application_id = :a"),
        {"a": str(application_id)})).scalar()
    assert rows == 0


@pytest.mark.asyncio
async def test_accepting_moves_the_application_and_leaves_a_trail(db):
    user = await _user(db)
    application_id, candidate = await _letter_issued(db, user)
    signed = await offers.sign_offer(
        db, token=candidate, response="accepted",
        typed_name="Chinedu Okafor",
        where={"ip": "10.0.0.9", "user_agent": "a phone"})

    status = (await db.execute(text(
        "SELECT status FROM job_applications WHERE id = :i"),
        {"i": str(application_id)})).scalar()
    assert status == "accepted"

    outcome = (await db.execute(text(
        "SELECT candidate_response, responded_at, acceptance_id"
        "  FROM hiring_outcomes WHERE application_id = :a"),
        {"a": str(application_id)})).mappings().first()
    assert outcome["candidate_response"] == "accepted"
    assert outcome["responded_at"] is not None
    assert str(outcome["acceptance_id"]) == signed["acceptance_id"]

    event = (await db.execute(text(
        "SELECT event_type, actor_label, detail FROM recruitment_events"
        " WHERE application_id = :a AND event_type = 'offer_accepted'"),
        {"a": str(application_id)})).mappings().first()
    assert event["actor_label"] == "Chinedu Okafor"
    assert event["detail"]["acceptance_id"] == signed["acceptance_id"]

    # Where it was signed from is on the row, for the record.
    row = (await db.execute(text(
        "SELECT signed_ip, user_agent FROM offer_acceptances WHERE id = :i"),
        {"i": signed["acceptance_id"]})).mappings().first()
    assert row["signed_ip"] == "10.0.0.9"
    assert row["user_agent"] == "a phone"


@pytest.mark.asyncio
async def test_a_drawn_signature_is_kept_but_the_typed_name_is_what_binds(db):
    user = await _user(db)
    application_id, candidate = await _letter_issued(db, user)
    png = (b"\x89PNG\r\n\x1a\n" + b"fake-but-well-formed-enough" * 4)

    signed = await offers.sign_offer(
        db, token=candidate, response="accepted",
        typed_name="Chinedu Okafor", drawn_signature=png)

    row = (await db.execute(text(
        "SELECT typed_name, drawn_path, drawn_sha256, declaration"
        "  FROM offer_acceptances WHERE id = :i"),
        {"i": signed["acceptance_id"]})).mappings().first()
    assert row["typed_name"] == "Chinedu Okafor"
    assert row["drawn_path"] and row["drawn_sha256"]
    assert row["declaration"] == offers.DECLARATION

    detail = await offers.acceptance_detail(db, application_id=application_id)
    # The desk is told there is one; it is not handed the server path.
    assert detail["acceptance"]["has_drawn_signature"] is True
    assert "drawn_path" not in detail["acceptance"]


@pytest.mark.asyncio
async def test_the_declaration_signed_is_stored_not_merely_referenced(db):
    user = await _user(db)
    application_id, candidate = await _letter_issued(db, user)
    signed = await offers.sign_offer(
        db, token=candidate, response="accepted",
        typed_name="Chinedu Okafor")

    stored = (await db.execute(text(
        "SELECT declaration FROM offer_acceptances WHERE id = :i"),
        {"i": signed["acceptance_id"]})).scalar()
    # The words agreed to are on the row. If the wording in the code is
    # changed next year, this acceptance still says what was agreed --
    # which a reference to a constant would not.
    assert stored == offers.DECLARATION
    assert len(stored) > 40


@pytest.mark.asyncio
async def test_an_offer_answered_the_old_way_cannot_then_be_signed(db):
    user = await _user(db)
    application_id, candidate = await _letter_issued(db, user)

    # The simple accept/decline route predates this one and is still
    # mounted. Whichever answers first wins; the other is refused, so one
    # decision cannot arrive twice by two different doors.
    await hiring.record_candidate_response(
        db, token=candidate, response="accepted")

    offer = await offers.offer_for_candidate(db, candidate)
    assert offer["already_responded"] == "accepted"
    assert offer["can_sign"] is False

    with pytest.raises(PermissionError):
        await offers.sign_offer(db, token=candidate, response="accepted",
                                typed_name="Chinedu Okafor")


# ---------------------------------------------------------------------------
# Rebuilding the message after the positions change
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_message_is_rebuilt_from_the_advert_as_it_stands_now(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user,
                                        category="sales_representative")
    sent = (await db.execute(text(
        "SELECT share_message FROM job_openings WHERE id = :i"),
        {"i": str(opening_id)})).scalar()
    assert "*VACANCY:" in sent

    await _add_category(db, user, opening_id, "house_keeper", positions=2)

    out = await svc.current_share_message(db, opening_id=opening_id)
    assert "House Keeper" in out["message"]
    assert "(2 openings)" in out["message"]
    assert out["differs_from_sent"] is True
    assert len(out["positions"]) == 2
    # The stored copy is untouched: it is the record of what was sent, and
    # rewriting it would destroy the only evidence of what people were told.
    still = (await db.execute(text(
        "SELECT share_message FROM job_openings WHERE id = :i"),
        {"i": str(opening_id)})).scalar()
    assert still == sent


@pytest.mark.asyncio
async def test_rebuilding_the_message_does_not_touch_the_link(db):
    """The whole point. Reissuing to fix a wording breaks live links."""
    user = await _user(db)
    opening_id, token = await _open_vacancy(db, user)
    before = (await db.execute(text(
        "SELECT apply_token_lookup FROM job_openings WHERE id = :i"),
        {"i": str(opening_id)})).scalar()

    await _add_category(db, user, opening_id, "house_keeper")
    out = await svc.current_share_message(db, opening_id=opening_id)

    after = (await db.execute(text(
        "SELECT apply_token_lookup FROM job_openings WHERE id = :i"),
        {"i": str(opening_id)})).scalar()
    assert after == before, "rebuilding a message must never mint a token"

    # The real link still opens the advert.
    assert await svc.resolve_apply_token(db, token)

    # And no reissue was logged, because none happened.
    reissues = (await db.execute(text(
        "SELECT count(*) FROM recruitment_events"
        " WHERE opening_id = :o AND event_type = 'opening_link_reissued'"),
        {"o": str(opening_id)})).scalar()
    assert reissues == 0

    assert out["has_link"] is False
    assert svc.LINK_PLACEHOLDER in out["message"]
    assert "cannot be recovered" in out["note"]


@pytest.mark.asyncio
async def test_an_advert_published_with_several_positions_names_them_all(db):
    """The message frozen at publish time must be right from the start."""
    user = await _user(db)
    data = {"staff_category": "sales_representative", "positions": 3,
            "closes_on": date.today() + timedelta(days=30)}
    opening = await svc.create_opening(db, data=data, user=user)
    await _add_category(db, user, opening["id"], "house_keeper", positions=2)

    published = await svc.publish_opening(
        db, opening_id=opening["id"], user=user)
    assert "House Keeper" in published["share_message"]
    assert published["share_message"].startswith("*VACANCIES: 2 POSITIONS*")
    assert published["link"] in published["share_message"]


@pytest.mark.asyncio
async def test_an_unchanged_advert_does_not_report_itself_as_changed(db):
    user = await _user(db)
    opening_id, _ = await _open_vacancy(db, user)
    out = await svc.current_share_message(db, opening_id=opening_id)
    # Only the link differs between the two copies, and that must not read
    # as "somebody edited this advert".
    assert out["differs_from_sent"] is False
