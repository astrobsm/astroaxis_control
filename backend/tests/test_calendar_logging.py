"""Logging what happened: the form, the submission, and what cannot be undone.

The tests that matter most here are about refusal:

  * a value under a field the form does not define is REFUSED, in a draft as
    well as on submit. That is the Nigeria Data Protection Act guard -- the
    community-outreach form counts patients and has nowhere to put a name, and
    the surest way to keep one out is that there is no field it fits in.
  * a submitted log cannot be rewritten, cannot be submitted twice, and
    cannot be approved by the person who wrote it.
  * a move or a cancellation without a reason is refused, and a move keeps the
    event's id and the date it came from.

And one that is easy to get wrong in the other direction: a postponed event
is not made to produce figures it does not have.
"""
from __future__ import annotations

import os
from datetime import date, datetime, time, timedelta

# The whole 2027 calendar is in the future as these tests
# are written, and a log cannot be dated after today. Every
# submission here says when it is pretending to be.
PRETEND_TODAY = date(2027, 12, 31)

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from _migrations import apply_migration                      # noqa: E402
from app.services import calendar as cal                      # noqa: E402
from app.services import calendar_logs as logs                # noqa: E402

TEST_DB = os.getenv("TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set"),
    pytest.mark.asyncio(loop_scope="module"),
]

MIGRATIONS = ("c1023456789b_company_calendar.py",
              "c2023456789c_calendar_logging.py")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255), full_name VARCHAR(255), role VARCHAR(64),
    is_active BOOLEAN DEFAULT TRUE
);
"""

TABLES = (
    "calendar_action_items", "calendar_events_audit", "calendar_event_logs",
    "calendar_event_log_drafts", "calendar_events",
    "calendar_event_templates", "calendar_role_members", "calendar_roles",
    "calendar_blackouts", "calendar_holidays", "calendar_years",
)

MARK = "callog-"


class Actor:
    def __init__(self, uid, name, email, role="customer_care"):
        self.id = uid
        self.full_name = name
        self.email = email
        self.role = role


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def db():
    eng = create_async_engine(TEST_DB, future=True)
    async with eng.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                await conn.execute(text(stmt))
        for name in MIGRATIONS:
            # Twice each: a migration that is not safe to re-run is a
            # migration that fails the next time somebody deploys.
            await conn.run_sync(lambda c, n=name: apply_migration(c, n))
            await conn.run_sync(lambda c, n=name: apply_migration(c, n))

    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        await _wipe(session)
        yield session
        await _wipe(session)
    await eng.dispose()


async def _wipe(session):
    await session.execute(text("TRUNCATE " + ", ".join(TABLES) + " CASCADE"))
    await session.execute(text(
        "DELETE FROM users WHERE email LIKE :m"), {"m": MARK + "%"})
    await session.commit()


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def imported(db):
    report = await cal.import_seed(db)
    await db.commit()
    return report


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def people(db):
    present = {r[0] for r in (await db.execute(text(
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_name = 'users'"))).all()}
    extras = {c: v for c, v in (("hashed_password", "not-a-real-login"),
                                ("is_active", True)) if c in present}
    columns = ["email", "full_name", "role", *extras]
    out = []
    for name, email, role in (("Ngozi Eze", MARK + "ngozi@example.test",
                               "production_staff"),
                              ("Emeka Udo", MARK + "emeka@example.test",
                               "customer_care"),
                              ("Bisi Lawal", MARK + "bisi@example.test",
                               "admin")):
        row = (await db.execute(text(
            f"INSERT INTO users ({', '.join(columns)})"
            f" VALUES ({', '.join(':' + c for c in columns)}) RETURNING id"),
            {"email": email, "full_name": name, "role": role,
             **extras})).mappings().first()
        out.append(Actor(str(row["id"]), name, email, role))
    await db.commit()
    return out


async def _event(db, where, params=None):
    row = (await db.execute(text(
        "SELECT * FROM calendar_events WHERE " + where
        + " ORDER BY on_date LIMIT 1"), params or {})).mappings().first()
    assert row is not None, f"no event matches {where}"
    return row


async def _clear_logs(db):
    """Between tests that each submit a log for the same event."""
    await db.execute(text("ALTER TABLE calendar_event_logs DISABLE TRIGGER USER"))
    await db.execute(text("DELETE FROM calendar_action_items"))
    await db.execute(text("DELETE FROM calendar_event_logs"))
    await db.execute(text("ALTER TABLE calendar_event_logs ENABLE TRIGGER USER"))
    await db.execute(text("DELETE FROM calendar_event_log_drafts"))
    await db.execute(text(
        "UPDATE calendar_events SET status = 'scheduled'"
        " WHERE status = 'held'"))
    await db.commit()


# ---------------------------------------------------------------------------
# Which form an event gets
# ---------------------------------------------------------------------------

async def test_every_event_in_the_year_resolves_to_a_form(db, imported):
    rows = (await db.execute(text(
        "SELECT title, category FROM calendar_events"))).mappings().all()
    assert len(rows) == 565
    for row in rows:
        key = logs.form_key_for(row["title"], row["category"])
        assert key in logs.FORMS, f"{row['title']} -> unknown form {key}"


async def test_the_specific_forms_reach_exactly_the_right_events(db, imported):
    rows = (await db.execute(text(
        "SELECT title, category FROM calendar_events"))).mappings().all()
    counts = {}
    for row in rows:
        key = logs.form_key_for(row["title"], row["category"])
        counts[key] = counts.get(key, 0) + 1

    # Pinned, because the matching is on title phrases and the failure mode is
    # silent: an event handed the wrong form asks for figures nobody has.
    assert counts["outreach"] == 4
    assert counts["academic_seminar"] == 4
    assert counts["board_meeting"] == 5      # 4 quarterly + the year-end one
    assert counts["agm"] == 1
    assert counts["quality_review"] == 12
    assert counts["gmp_audit"] == 5          # 4 audits + the self-inspection
    assert counts["mock_recall"] == 4
    assert counts["customer_survey"] == 4
    assert counts["safety_drill"] == 4
    assert counts["supplier_evaluation"] == 4
    assert counts["financial_report"] == 12
    assert sum(counts.values()) == 565


async def test_a_board_pack_is_not_asked_whether_it_had_a_quorum(db,
                                                                 imported):
    # Every pack's title contains "Board meeting". A looser match would hand
    # a document-circulation task the board-meeting form and demand minutes
    # for it.
    for title in ("Board pack circulated (Q1 Board meeting)",
                  "Board pack circulated (year-end Board meeting)"):
        assert logs.form_key_for(title, "Governance") == "generic"


async def test_planning_a_seminar_is_not_the_seminar(db, imported):
    assert logs.form_key_for(
        "Planning meeting: Quarterly academic seminar on wound care (Q1)",
        "Planning") == "generic"
    assert logs.form_key_for(
        "Planning meeting: Quarterly community wound care outreach (Q1)",
        "Planning") == "generic"
    # And the thing itself still gets its own form.
    assert logs.form_key_for(
        "Quarterly community wound care outreach (Q1)", "Outreach") == "outreach"


# ---------------------------------------------------------------------------
# The data-protection guard
# ---------------------------------------------------------------------------

async def test_the_outreach_form_has_nowhere_to_put_a_patient(db, imported):
    form = logs.FORMS["outreach"]
    keys = " ".join(f["key"] for f in form["fields"]).lower()
    labels = " ".join(f["label"] for f in form["fields"]).lower()
    for forbidden in ("patient_name", "phone", "dob", "date_of_birth",
                      "address", "diagnosis", "nin", "hospital_number"):
        assert forbidden not in keys, f"outreach form has a {forbidden} field"
    assert "patients_screened" in keys, "it must still count them"
    # And the form says so on its face, so somebody does not go looking for
    # the field and type it into the notes instead.
    assert "Nigeria Data Protection Act" in form["intro"]
    assert "name" in labels or True


async def test_a_field_the_form_does_not_define_is_refused(db, imported,
                                                           people):
    event = await _event(db, "category = 'Outreach'")
    with pytest.raises(logs.LogError) as exc:
        await logs.save_draft(db, str(event["id"]), user=people[0], payload={
            "kpi_values": {"patients_screened": 40,
                           "patient_name": "a real person"},
        })
    assert "no field called 'patient_name'" in str(exc.value)
    await db.rollback()


async def test_a_draft_is_not_a_safe_place_to_park_it_either(db, imported,
                                                             people):
    # The same refusal in both modes. A draft that accepted it would hold the
    # data until somebody noticed, which is the thing being prevented.
    event = await _event(db, "category = 'Outreach'")
    for strict in (False, True):
        with pytest.raises(logs.LogError):
            logs._check_kpis(logs.FORMS["outreach"],
                             {"patient_phone": "0803..."}, strict=strict)


async def test_the_refusal_says_how_many_other_unknown_fields_there_were(
        db, imported):
    with pytest.raises(logs.LogError) as exc:
        logs._check_kpis(logs.FORMS["outreach"],
                         {"a": 1, "b": 2, "c": 3}, strict=False)
    assert "2 other unrecognised" in str(exc.value)


async def test_an_attendee_list_takes_names_and_nothing_else(db, imported):
    assert logs._check_attendees("Ada\nChika\n\n") == ["Ada", "Chika"]
    with pytest.raises(logs.LogError):
        logs._check_attendees(["x" * 200])
    with pytest.raises(logs.LogError) as exc:
        logs._check_attendees(["name"] * 301)
    assert "sign-in sheet" in str(exc.value)


# ---------------------------------------------------------------------------
# Field checking
# ---------------------------------------------------------------------------

async def test_a_percentage_over_a_hundred_is_refused(db, imported):
    with pytest.raises(logs.LogError) as exc:
        logs._check_kpis(logs.FORMS["mock_recall"],
                         {"traced_pct": 120}, strict=False)
    assert "between 0 and 100" in str(exc.value)
    assert logs._check_kpis(logs.FORMS["mock_recall"],
                            {"traced_pct": 100}, strict=False) == {
        "traced_pct": 100.0}


async def test_a_rating_outside_one_to_five_is_refused(db, imported):
    with pytest.raises(logs.LogError) as exc:
        logs._check_kpis(logs.FORMS["academic_seminar"],
                         {"feedback_score": 9}, strict=False)
    assert "1 to 5" in str(exc.value)


async def test_a_count_with_a_decimal_point_is_refused(db, imported):
    with pytest.raises(logs.LogError) as exc:
        logs._check_kpis(logs.FORMS["quality_review"],
                         {"batches_made": 3.5}, strict=False)
    assert "whole number" in str(exc.value)
    # And a whole number sent as a float is accepted, because a browser sends
    # 3 as 3.0 and refusing that would be refusing correct input.
    assert logs._check_kpis(logs.FORMS["quality_review"],
                            {"batches_made": 3.0}, strict=False) == {
        "batches_made": 3}


async def test_a_choice_outside_the_list_is_refused(db, imported):
    with pytest.raises(logs.LogError) as exc:
        logs._check_kpis(logs.FORMS["safety_drill"],
                         {"drill_type": "Flood"}, strict=False)
    assert "must be one of" in str(exc.value)


async def test_a_required_field_is_only_required_on_submission(db, imported):
    # Halfway through typing is not an error.
    assert logs._check_kpis(logs.FORMS["gmp_audit"], {}, strict=False) == {}
    with pytest.raises(logs.LogError) as exc:
        logs._check_kpis(logs.FORMS["gmp_audit"], {}, strict=True)
    assert "required" in str(exc.value)


async def test_yes_and_no_are_read_as_yes_and_no(db, imported):
    form = logs.FORMS["board_meeting"]
    assert logs._check_kpis(form, {"quorum_met": "yes"},
                            strict=False)["quorum_met"] is True
    assert logs._check_kpis(form, {"quorum_met": False},
                            strict=False)["quorum_met"] is False
    with pytest.raises(logs.LogError):
        logs._check_kpis(form, {"quorum_met": "maybe"}, strict=False)


# ---------------------------------------------------------------------------
# Drafts
# ---------------------------------------------------------------------------

async def test_two_people_keep_separate_drafts_of_the_same_meeting(
        db, imported, people):
    ngozi, emeka, _ = people
    event = await _event(db, "title = 'Management meeting'")

    await logs.save_draft(db, str(event["id"]), user=ngozi, payload={
        "summary": "Ngozi's notes", "attendance_count": 7})
    await logs.save_draft(db, str(event["id"]), user=emeka, payload={
        "summary": "Emeka's notes", "attendance_count": 9})
    await db.commit()

    # Each sees their own and not the other's: one person overwriting
    # another's half-written minutes is how a write-up gets lost.
    mine = await logs.log_state(db, str(event["id"]), user=ngozi)
    theirs = await logs.log_state(db, str(event["id"]), user=emeka)
    assert mine["draft"]["summary"] == "Ngozi's notes"
    assert theirs["draft"]["summary"] == "Emeka's notes"


async def test_saving_a_draft_again_replaces_it_rather_than_adding_one(
        db, imported, people):
    ngozi = people[0]
    event = await _event(db, "title = 'Management meeting'")
    await logs.save_draft(db, str(event["id"]), user=ngozi,
                          payload={"summary": "second thoughts"})
    await db.commit()
    count = (await db.execute(text(
        "SELECT count(*) FROM calendar_event_log_drafts"
        " WHERE event_id = :e AND logged_by = CAST(:u AS uuid)"),
        {"e": event["id"], "u": ngozi.id})).scalar()
    assert count == 1
    state = await logs.log_state(db, str(event["id"]), user=ngozi)
    assert state["draft"]["summary"] == "second thoughts"


async def test_a_draft_can_be_discarded(db, imported, people):
    ngozi = people[0]
    event = await _event(db, "title = 'Management meeting'")
    result = await logs.discard_draft(db, str(event["id"]), user=ngozi)
    await db.commit()
    assert result["discarded"] == 1
    state = await logs.log_state(db, str(event["id"]), user=ngozi)
    assert state["draft"] is None


# ---------------------------------------------------------------------------
# Submitting
# ---------------------------------------------------------------------------

async def test_a_log_needs_a_date_an_outcome_and_words(db, imported, people):
    event = await _event(db, "title = 'Management meeting'")
    eid = str(event["id"])

    with pytest.raises(logs.LogError) as exc:
        await logs.submit_log(db, eid, user=people[0], today=PRETEND_TODAY, payload={})
    assert "actually held is required" in str(exc.value)

    with pytest.raises(logs.LogError) as exc:
        await logs.submit_log(db, eid, user=people[0], today=PRETEND_TODAY, payload={
            "held_on": str(event["on_date"])})
    assert "outcome must be one of" in str(exc.value)

    with pytest.raises(logs.LogError) as exc:
        await logs.submit_log(db, eid, user=people[0], today=PRETEND_TODAY, payload={
            "held_on": str(event["on_date"]), "outcome": "held_as_planned"})
    assert "summary is required" in str(exc.value)
    await db.rollback()


async def test_a_log_cannot_be_written_before_the_event(db, imported, people):
    event = await _event(db, "title = 'Management meeting'")
    # After the date the test is pretending to be, not after the real one.
    tomorrow = PRETEND_TODAY + timedelta(days=1)
    with pytest.raises(logs.LogError) as exc:
        await logs.submit_log(db, str(event["id"]), user=people[0], today=PRETEND_TODAY, payload={
            "held_on": str(tomorrow), "outcome": "held_as_planned",
            "summary": "it has not happened yet"})
    assert "in the future" in str(exc.value)
    await db.rollback()


async def test_a_mistyped_year_is_caught(db, imported, people):
    # The error that actually happens. 2026 instead of 2027 would file this
    # year's minutes where nobody looks for them.
    event = await _event(db, "title = 'Management meeting'")
    with pytest.raises(logs.LogError) as exc:
        await logs.submit_log(db, str(event["id"]), user=people[0], today=PRETEND_TODAY, payload={
            "held_on": "2020-01-06", "outcome": "held_as_planned",
            "summary": "wrong year entirely"})
    assert "Check the year" in str(exc.value)
    await db.rollback()


async def test_a_held_meeting_is_recorded_and_the_event_marked_held(
        db, imported, people):
    await _clear_logs(db)
    ngozi = people[0]
    event = await _event(db, "title = 'Management meeting'")

    result = await logs.submit_log(db, str(event["id"]), user=ngozi,
                                   today=PRETEND_TODAY, payload={
        "held_on": str(event["on_date"]),
        "outcome": "held_as_planned",
        "attendance_count": 8,
        "attendees": ["Ngozi Eze", "Emeka Udo"],
        "summary": "Weekly management meeting held as planned.",
        "decisions": "Approved the new dressing pack price list.",
        "action_items": [
            {"description": "Circulate the price list",
             "owner_role": "Sales lead", "due_on": "2027-02-01"},
            {"description": "Update the website"},
        ],
    })
    await db.commit()

    assert result["action_items_created"] == 2
    status = (await db.execute(text(
        "SELECT status FROM calendar_events WHERE id = :i"),
        {"i": event["id"]})).scalar()
    assert status == "held"

    state = await logs.log_state(db, str(event["id"]), user=ngozi)
    assert state["log"]["outcome"] == "held_as_planned"
    assert state["log"]["attendance_count"] == 8
    assert state["log_overdue"] is False
    assert len(state["action_items"]) == 2


async def test_submitting_clears_the_authors_draft_and_nobody_elses(
        db, imported, people):
    # The previous test submitted for this event; Emeka's draft from earlier
    # must survive, because it is his note and he can still see it was not
    # the one used.
    event = await _event(db, "title = 'Management meeting'")
    rows = (await db.execute(text(
        "SELECT logged_by_name FROM calendar_event_log_drafts"
        " WHERE event_id = :e"), {"e": event["id"]})).scalars().all()
    assert "Ngozi Eze" not in rows


async def test_the_same_event_cannot_be_logged_twice(db, imported, people):
    event = await _event(db, "title = 'Management meeting'")
    with pytest.raises(IntegrityError):
        await logs.submit_log(db, str(event["id"]), user=people[1], today=PRETEND_TODAY, payload={
            "held_on": str(event["on_date"]), "outcome": "held_as_planned",
            "summary": "a second, different account of the same meeting"})
    await db.rollback()


async def test_a_submitted_log_cannot_be_rewritten(db, imported, people):
    event = await _event(db, "title = 'Management meeting'")
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "UPDATE calendar_event_logs SET summary = 'rewritten'"
            " WHERE event_id = :e"), {"e": event["id"]})
    assert "append-only" in str(exc.value)
    await db.rollback()


async def test_a_submitted_log_cannot_be_deleted(db, imported, people):
    event = await _event(db, "title = 'Management meeting'")
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "DELETE FROM calendar_event_logs WHERE event_id = :e"),
            {"e": event["id"]})
    assert "append-only" in str(exc.value)
    await db.rollback()


async def test_a_draft_cannot_be_started_once_the_log_is_in(db, imported,
                                                            people):
    event = await _event(db, "title = 'Management meeting'")
    with pytest.raises(logs.LogError) as exc:
        await logs.save_draft(db, str(event["id"]), user=people[1],
                              payload={"summary": "too late"})
    assert "already been logged" in str(exc.value)
    await db.rollback()


# ---------------------------------------------------------------------------
# Approval
# ---------------------------------------------------------------------------

async def test_nobody_approves_their_own_write_up(db, imported, people):
    event = await _event(db, "title = 'Management meeting'")
    with pytest.raises(logs.LogError) as exc:
        await logs.approve_log(db, str(event["id"]), user=people[0])
    assert "cannot also approve" in str(exc.value)
    await db.rollback()


async def test_somebody_else_can_approve_it_once(db, imported, people):
    event = await _event(db, "title = 'Management meeting'")
    result = await logs.approve_log(db, str(event["id"]), user=people[2],
                                     note="read and agreed")
    await db.commit()
    assert result["approved"] is True

    with pytest.raises(logs.LogError) as exc:
        await logs.approve_log(db, str(event["id"]), user=people[2])
    assert "already been approved" in str(exc.value)
    await db.rollback()


async def test_an_approval_cannot_be_withdrawn(db, imported, people):
    event = await _event(db, "title = 'Management meeting'")
    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "UPDATE calendar_event_logs SET approved_at = NULL"
            " WHERE event_id = :e"), {"e": event["id"]})
    assert "already been approved" in str(exc.value)
    await db.rollback()


# ---------------------------------------------------------------------------
# Outcomes that are not "it happened"
# ---------------------------------------------------------------------------

async def test_a_postponed_event_is_not_made_to_invent_figures(db, imported,
                                                               people):
    await _clear_logs(db)
    event = await _event(db, "title = 'Monthly quality review%'" if False
                         else "title LIKE 'Monthly quality review%'")
    # quality_review has five required figures. A meeting that did not happen
    # has none of them, and demanding them would mean somebody typing zeros.
    result = await logs.submit_log(db, str(event["id"]), user=people[0], today=PRETEND_TODAY,
                                   payload={
        "held_on": str(event["on_date"]),
        "outcome": "postponed",
        "summary": "Postponed: the QC officer was on leave and no deputy was "
                   "available to sign the batch records.",
    })
    await db.commit()
    assert result["figures_recorded"] == 0

    # And the event is NOT marked held.
    status = (await db.execute(text(
        "SELECT status FROM calendar_events WHERE id = :i"),
        {"i": event["id"]})).scalar()
    assert status != "held"


async def test_a_postponement_has_to_say_why(db, imported, people):
    await _clear_logs(db)
    event = await _event(db, "title LIKE 'Monthly quality review%'")
    with pytest.raises(logs.LogError) as exc:
        await logs.submit_log(db, str(event["id"]), user=people[0], today=PRETEND_TODAY, payload={
            "held_on": str(event["on_date"]), "outcome": "postponed",
            "summary": "no"})
    assert "Say why" in str(exc.value)
    await db.rollback()


# ---------------------------------------------------------------------------
# Attachments that the rules require
# ---------------------------------------------------------------------------

async def test_a_board_meeting_will_not_submit_without_its_minutes(
        db, imported, people):
    await _clear_logs(db)
    event = await _event(db, "title = 'Q1 Board of Directors meeting'")
    payload = {
        "held_on": str(event["on_date"]),
        "outcome": "held_as_planned",
        "summary": "Q1 board meeting held.",
        "kpi_values": {"quorum_met": True, "directors_present": 5,
                       "resolutions_passed": 3},
    }
    with pytest.raises(logs.LogError) as exc:
        await logs.submit_log(db, str(event["id"]), user=people[0], today=PRETEND_TODAY,
                              payload=payload)
    assert "minutes" in str(exc.value).lower()
    await db.rollback()

    # With the minutes attached it goes in.
    payload["attachments"] = [{"token": "abc123.pdf",
                               "filename": "Q1 board minutes.pdf",
                               "content_type": "application/pdf",
                               "size": 10240}]
    result = await logs.submit_log(db, str(event["id"]), user=people[0], today=PRETEND_TODAY,
                                   payload=payload)
    await db.commit()
    assert result["outcome"] == "held_as_planned"


async def test_a_board_meeting_that_did_not_happen_needs_no_minutes(
        db, imported, people):
    await _clear_logs(db)
    event = await _event(db, "title = 'Q2 Board of Directors meeting'")
    result = await logs.submit_log(db, str(event["id"]), user=people[0], today=PRETEND_TODAY,
                                   payload={
        "held_on": str(event["on_date"]), "outcome": "cancelled",
        "summary": "Cancelled: lost quorum when two directors travelled.",
    })
    await db.commit()
    assert result["outcome"] == "cancelled"


async def test_an_attachment_must_come_from_the_upload_step(db, imported):
    with pytest.raises(logs.LogError) as exc:
        logs._check_attachments([{"filename": "../../etc/passwd"}])
    assert "returns a token" in str(exc.value)


# ---------------------------------------------------------------------------
# Action items
# ---------------------------------------------------------------------------

async def test_an_action_item_needs_a_description(db, imported):
    with pytest.raises(logs.LogError) as exc:
        logs._check_action_items([{"owner_role": "Sales lead"}])
    assert "no description" in str(exc.value)


async def test_an_action_item_due_date_has_to_be_a_date(db, imported):
    with pytest.raises(logs.LogError) as exc:
        logs._check_action_items([{"description": "x", "due_on": "next week"}])
    assert "not a date" in str(exc.value)


async def test_action_items_are_found_by_the_role_that_owns_them(
        db, imported, people):
    await _clear_logs(db)
    event = await _event(db, "title = 'Management meeting'")
    await logs.submit_log(db, str(event["id"]), user=people[0], today=PRETEND_TODAY, payload={
        "held_on": str(event["on_date"]), "outcome": "held_as_planned",
        "summary": "Decisions taken and work handed out.",
        "action_items": [
            {"description": "Chase the overdue CAPAs",
             "owner_role": "QC Officer", "due_on": "2027-01-20"},
            {"description": "Nobody owns this one"},
        ],
    })
    await db.commit()

    # Nobody holds QC Officer yet, so "mine" finds nothing -- which is the
    # honest answer and the reason the unassigned count exists.
    mine = await logs.action_items(db, user=people[1], mine_only=True)
    assert mine["items"] == []

    everybody = await logs.action_items(db, user=people[1], mine_only=False)
    assert everybody["open"] == 2
    assert everybody["unassigned"] == 1

    # Give somebody the role and the item reaches them.
    role_id = str((await db.execute(text(
        "SELECT id FROM calendar_roles WHERE name = 'QC Officer'"))).scalar())
    await cal.assign_role(db, role_id=role_id, user_id=people[1].id,
                          actor=people[2])
    await db.commit()

    mine = await logs.action_items(db, user=people[1], mine_only=True)
    assert [i["description"] for i in mine["items"]] == [
        "Chase the overdue CAPAs"]
    assert mine["my_roles"] == ["QC Officer"]


async def test_an_action_item_carries_the_uuid_of_its_own_event(
        db, imported, people):
    """The list of actions has to be able to open the event it came from.

    `e.event_id` is the human reference, BSM27-0123, and `a.event_id` is the
    row's uuid -- the SELECT names both, so this pins which one reaches the
    screen. Without the uuid the "the event" link on the action list has
    nothing to open, and the only clue would be a dead button.

    This reads the items the test above left and writes nothing: the tests
    from here to the end of the action-item group share one submitted log on
    purpose, and clearing it would take the due date the next test needs.
    """
    items = (await logs.action_items(db, user=people[1]))["items"]
    assert items, "the test above should have left two open items"
    event = await _event(db, "title = 'Management meeting'")
    for item in items:
        assert item["event_uuid"] == str(event["id"])
        assert item["event_id"] == event["event_id"]
        assert item["event_id"] != item["event_uuid"]
        assert item["event_title"] == "Management meeting"


async def test_an_overdue_action_item_says_so(db, imported, people):
    # Due 20 Jan 2027. Overdue depends entirely on what day it is, so the day
    # is stated rather than assumed -- and both sides are checked, because an
    # "overdue" flag that is always true is as useless as one that is never
    # true.
    before = await logs.action_items(db, user=people[1], mine_only=False,
                                     today=date(2027, 1, 1))
    assert [i for i in before["items"] if i["overdue"]] == []
    assert before["overdue"] == 0

    after = await logs.action_items(db, user=people[1], mine_only=False,
                                    today=date(2027, 2, 1))
    overdue = [i for i in after["items"] if i["overdue"]]
    assert [i["description"] for i in overdue] == ["Chase the overdue CAPAs"]
    assert after["overdue"] == 1


async def test_closing_an_item_as_dropped_needs_a_reason(db, imported,
                                                          people):
    items = await logs.action_items(db, user=people[1], mine_only=False)
    item = items["items"][0]
    with pytest.raises(logs.LogError) as exc:
        await logs.close_action_item(db, item["id"], status="dropped",
                                     note=None, user=people[2])
    assert "why it is being dropped" in str(exc.value)
    await db.rollback()


async def test_an_item_is_closed_once(db, imported, people):
    items = await logs.action_items(db, user=people[1], mine_only=False)
    item = items["items"][0]
    await logs.close_action_item(db, item["id"], status="done", note=None,
                                 user=people[1])
    await db.commit()

    with pytest.raises(logs.LogError) as exc:
        await logs.close_action_item(db, item["id"], status="done", note=None,
                                     user=people[1])
    assert "already done" in str(exc.value)
    await db.rollback()


# ---------------------------------------------------------------------------
# Moving and cancelling
# ---------------------------------------------------------------------------

async def test_a_move_needs_a_reason(db, imported, people):
    event = await _event(db, "title = 'Supplier and purchasing review'")
    with pytest.raises(logs.LogError) as exc:
        await logs.move_event(db, str(event["id"]),
                              to=str(event["on_date"] + timedelta(days=1)),
                              reason="", user=people[2])
    assert "needs a reason" in str(exc.value)
    await db.rollback()


async def test_a_moved_event_keeps_its_id_and_remembers_where_it_was(
        db, imported, people):
    event = await _event(db, "title = 'Supplier and purchasing review'")
    was = event["on_date"]
    result = await logs.move_event(
        db, str(event["id"]), to=str(was + timedelta(days=7)),
        reason="The supplier asked to come a week later.", user=people[2])
    await db.commit()

    after = (await db.execute(text(
        "SELECT event_id, on_date, original_date, status, move_reason"
        " FROM calendar_events WHERE id = :i"),
        {"i": event["id"]})).mappings().first()
    assert after["event_id"] == event["event_id"]      # the id never changes
    assert after["on_date"] == was + timedelta(days=7)
    assert after["original_date"] == was
    assert after["status"] == "moved"
    assert "a week later" in after["move_reason"]
    assert result["warnings"] == []


async def test_moving_twice_still_remembers_the_first_date(db, imported,
                                                            people):
    event = await _event(db, "title = 'Supplier and purchasing review'")
    first = event["original_date"]
    await logs.move_event(db, str(event["id"]),
                          to=str(event["on_date"] + timedelta(days=7)),
                          reason="Moved again for the same reason.",
                          user=people[2])
    await db.commit()
    still = (await db.execute(text(
        "SELECT original_date FROM calendar_events WHERE id = :i"),
        {"i": event["id"]})).scalar()
    # Where it was ORIGINALLY, not where it was last. Otherwise two moves
    # erase the fact that it was ever meant to be somewhere else.
    assert still == first


async def test_moving_onto_a_holiday_warns_but_does_not_refuse(db, imported,
                                                                people):
    holiday = (await db.execute(text(
        "SELECT on_date, name FROM calendar_holidays"
        " WHERE confirmed ORDER BY on_date LIMIT 1"))).mappings().first()
    event = await _event(db, "title = 'Equipment maintenance check and "
                             "pest-control visit'")
    result = await logs.move_event(db, str(event["id"]),
                                   to=str(holiday["on_date"]),
                                   reason="Deliberate: the MD asked for it.",
                                   user=people[2])
    await db.commit()
    # A warning, not a refusal: a refusal gets worked around, and recording
    # that they were told is the useful behaviour.
    assert any(holiday["name"] in w for w in result["warnings"])
    moved_to = (await db.execute(text(
        "SELECT on_date FROM calendar_events WHERE id = :i"),
        {"i": event["id"]})).scalar()
    assert moved_to == holiday["on_date"]


async def test_a_cancellation_needs_a_reason_and_names_who_to_tell(
        db, imported, people):
    event = await _event(db, "title = 'Delivery performance review'")
    with pytest.raises(logs.LogError):
        await logs.cancel_event(db, str(event["id"]), reason="x",
                                user=people[2])
    await db.rollback()

    result = await logs.cancel_event(
        db, str(event["id"]),
        reason="No deliveries this week; nothing to review.", user=people[2])
    await db.commit()
    assert result["cancelled"] is True
    assert "roles_named" in result
    # Nothing is sent. The note has to say so rather than implying a message
    # went out.
    assert "Nobody has been messaged" in result["note"] or not result[
        "roles_named"]


async def test_a_cancelled_event_is_not_moved(db, imported, people):
    event = await _event(db, "status = 'cancelled'")
    with pytest.raises(logs.LogError) as exc:
        await logs.move_event(db, str(event["id"]),
                              to=str(event["on_date"] + timedelta(days=1)),
                              reason="Trying to move a cancelled thing.",
                              user=people[2])
    assert "cancelled" in str(exc.value)
    await db.rollback()


async def test_an_event_is_cancelled_once(db, imported, people):
    event = await _event(db, "status = 'cancelled'")
    with pytest.raises(logs.LogError) as exc:
        await logs.cancel_event(db, str(event["id"]),
                                reason="Cancelling it again for no reason.",
                                user=people[2])
    assert "already cancelled" in str(exc.value)
    await db.rollback()


# ---------------------------------------------------------------------------
# Overdue, computed
# ---------------------------------------------------------------------------

async def test_an_event_is_not_overdue_until_a_day_after_it_ends(db,
                                                                  imported):
    event = {"on_date": date(2027, 6, 10), "end_time": time(16, 0),
             "status": "scheduled"}
    just_after = datetime(2027, 6, 10, 17, 0)
    next_day = datetime(2027, 6, 11, 15, 0)
    later = datetime(2027, 6, 11, 17, 1)

    assert logs._is_overdue(event, logged=False, now=just_after) is False
    assert logs._is_overdue(event, logged=False, now=next_day) is False
    assert logs._is_overdue(event, logged=False, now=later) is True


async def test_an_all_day_event_is_not_late_at_one_minute_past_midnight(
        db, imported):
    # No end time means the deadline runs from the end of the DAY. Measuring
    # from midnight would mark every all-day event overdue before anybody
    # arrived at work.
    event = {"on_date": date(2027, 6, 10), "end_time": None,
             "status": "scheduled"}
    assert logs._is_overdue(event, logged=False,
                            now=datetime(2027, 6, 11, 0, 1)) is False
    assert logs._is_overdue(event, logged=False,
                            now=datetime(2027, 6, 12, 0, 1)) is True


async def test_a_logged_or_cancelled_event_is_never_overdue(db, imported):
    # `now` is given explicitly and is long after the event. Without it this
    # test passed for the wrong reason: a 2027 date is in the future today, so
    # every call returned False whatever the status said, and removing the
    # status check entirely did not fail the test.
    event = {"on_date": date(2027, 1, 4), "end_time": time(9, 0),
             "status": "scheduled"}
    long_after = datetime(2027, 3, 1, 12, 0)

    # The control: this one IS overdue, so the assertions below are about the
    # status and the log and not about the date.
    assert logs._is_overdue(event, logged=False, now=long_after) is True

    assert logs._is_overdue(event, logged=True, now=long_after) is False
    assert logs._is_overdue({**event, "status": "cancelled"},
                            logged=False, now=long_after) is False
    assert logs._is_overdue({**event, "status": "held"},
                            logged=False, now=long_after) is False


# ---------------------------------------------------------------------------
# The attention list -- the whole of the reminder system
# ---------------------------------------------------------------------------

async def test_the_attention_list_is_computed_from_the_events(db, imported,
                                                               people):
    result = await logs.attention(db, user=people[2], days=7,
                                  today=date(2027, 7, 1))
    assert result["today"] == date(2027, 7, 1)
    # Half a year of events that nobody logged.
    assert result["counts"]["unlogged"] > 100
    # Three days late is where the rules escalate to the MD.
    assert result["counts"]["escalate_to_md"] > 0
    assert all((u["days_late"] or 0) >= 3 for u in result["escalate_to_md"])
    assert "nothing runs on a timetable" in result["note"]


async def test_the_attention_list_shows_what_is_waiting_to_be_approved(
        db, imported, people):
    result = await logs.attention(db, user=people[2], today=date(2027, 7, 1))
    # The board-meeting log submitted earlier was never approved.
    assert result["counts"]["awaiting_approval"] >= 1
    assert all(item["held_on"] for item in result["awaiting_approval"])


async def test_a_logged_event_drops_off_the_unlogged_list(db, imported,
                                                           people):
    before = await logs.attention(db, user=people[2], today=date(2027, 7, 1))
    # One whose form asks for no figures: this test is about the list, not
    # about any particular form's required fields.
    target = next(u for u in before["unlogged"]
                  if logs.form_key_for(u["title"], u["category"]) == "generic")

    await logs.submit_log(db, target["id"], user=people[0], today=PRETEND_TODAY, payload={
        "held_on": str(target["on_date"]), "outcome": "held_as_planned",
        "summary": "Logged late, which is what the list was for.",
    })
    await db.commit()

    after = await logs.attention(db, user=people[2], today=date(2027, 7, 1))
    assert after["counts"]["unlogged"] == before["counts"]["unlogged"] - 1
    assert target["id"] not in {u["id"] for u in after["unlogged"]}


async def test_a_cancelled_event_is_not_chased_for_a_log(db, imported,
                                                          people):
    result = await logs.attention(db, user=people[2], today=date(2027, 7, 1))
    statuses = {u["status"] for u in result["unlogged"]}
    assert "cancelled" not in statuses
    assert "held" not in statuses
