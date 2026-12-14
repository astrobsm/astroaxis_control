"""Stage 5c: saving a generated year, reviewing it, publishing it.

WHAT THESE TESTS ARE FOR
========================
The generator and the conflict rules are tested without a database, because
they need none. This file is only about the parts that touch one, and three of
them are the ones that could lose work:

  * a re-draft must not leave last run's events behind, looking published,
  * publishing must re-check the rows as they ARE, not trust a verdict
    computed before a person edited them,
  * a published year must be impossible to overwrite by accident, because
    output records reference its events by id.

THE TEST THAT MATTERS MOST
==========================
`test_an_edit_between_drafting_and_publishing_is_caught`. The whole point of
the review step is that somebody moves events; if publish trusted the draft's
verdict, the one thing the review step exists for would be the one thing that
breaks it.
"""

from __future__ import annotations

import datetime as dt
import os

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from _migrations import apply_migration                        # noqa: E402
from app.services import calendar as cal                       # noqa: E402
from app.services import calendar_generate as G                # noqa: E402
from app.services import calendar_templates as T               # noqa: E402

TEST_DB = os.getenv("TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set"),
    pytest.mark.asyncio(loop_scope="module"),
]

MIGRATIONS = ("c1023456789b_company_calendar.py",
              "c2023456789c_calendar_logging.py",
              "c3023456789d_calendar_template_rules.py")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255), full_name VARCHAR(255), role VARCHAR(64),
    is_active BOOLEAN DEFAULT TRUE
);
"""

TABLES = (
    "calendar_template_placements", "calendar_action_items",
    "calendar_events_audit", "calendar_event_logs",
    "calendar_event_log_drafts", "calendar_events",
    "calendar_event_templates", "calendar_role_members", "calendar_roles",
    "calendar_blackouts", "calendar_holidays", "calendar_years",
)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def db():
    eng = create_async_engine(TEST_DB, future=True)
    async with eng.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                await conn.execute(text(stmt))
        for name in MIGRATIONS:
            await conn.run_sync(lambda c, n=name: apply_migration(c, n))
            await conn.run_sync(lambda c, n=name: apply_migration(c, n))

    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        await session.execute(
            text("TRUNCATE " + ", ".join(TABLES) + " CASCADE"))
        await session.commit()
        yield session
        await session.execute(
            text("TRUNCATE " + ", ".join(TABLES) + " CASCADE"))
        await session.commit()
    await eng.dispose()


class _User:
    """Just enough of a user for the audit trail and `published_by_name`."""
    def __init__(self, uid, name="Ada Okafor", email="calendar-publish@example.test"):
        self.id = uid
        self.full_name = name
        self.email = email
        self.role = "admin"


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def actor(db):
    # `users` is shared with every other test file and is NOT in TABLES, so
    # it is not truncated between runs. Upserting rather than inserting is
    # what stops the second run of this file failing on the email it left
    # behind in the first.
    uid = (await db.execute(text("""
        INSERT INTO users (email, full_name, role, is_active)
        VALUES ('calendar-publish@example.test', 'Ada Okafor', 'admin', TRUE)
        ON CONFLICT (email) DO UPDATE SET full_name = 'Ada Okafor',
                                          role = 'admin'
        RETURNING id
    """))).scalar()
    await db.commit()
    return _User(uid)


@pytest.fixture(scope="module")
def seed():
    return T.load_seed()


@pytest.fixture(scope="module")
def templates(seed):
    built, report = T.derive(seed)
    assert report["mismatches"] == []
    return built


@pytest.fixture(scope="module")
def built_2033(templates, seed):
    """2033 on purpose: it is the first year that generates cleanly.

    Of 2028 to 2040 only 2033, 2035 and 2039 come out with no errors. Every
    other year trips a conflict rule -- the stock-count pair inverting, the
    month-end count pushed into Holy Week, a planning meeting drifting
    outside its band -- and each of those is a real defect in the
    2027-derived rules that a person has to settle, not a fault in the
    generator. So 2033 is the year to test the happy path with, and
    `test_a_year_with_an_error_cannot_be_published` uses 2028, the year the
    owner actually needs, for the unhappy one.
    """
    return G.generate(2033, templates=templates,
                      routines=seed["daily_routines"],
                      derived_from_year=2027)


async def _count(db, sql, **params):
    return (await db.execute(text(sql), params)).scalar()


# ---------------------------------------------------------------------------
# Saving a draft
# ---------------------------------------------------------------------------

async def test_a_generated_year_is_saved_whole(db, built_2033, actor):
    assert built_2033["publishable"] is True, (
        "2033 should be clean; "
        f"{built_2033['conflicts']['errors']}")

    counts = await G.save_draft(db, built_2033, user=actor)
    await db.commit()

    assert counts["year_created"] is True
    assert counts["events"] == built_2033["report"]["events"]
    assert counts["routines"] == 9
    assert counts["holidays"] == len(built_2033["plan"]["holidays"])
    assert counts["removed"] == 0

    year_id = await _count(
        db, "SELECT id FROM calendar_years WHERE year = 2033")
    assert year_id is not None
    assert await _count(
        db, "SELECT status FROM calendar_years WHERE year = 2033") == "draft"
    assert await _count(
        db, "SELECT source FROM calendar_years WHERE year = 2033"
    ) == "generated"
    assert await _count(
        db, "SELECT count(*) FROM calendar_events "
            "WHERE calendar_year_id = :y", y=year_id) == counts["events"]
    assert await _count(
        db, "SELECT count(*) FROM calendar_event_templates "
            "WHERE code LIKE 'BSM33-DAILY-%'") == 9


async def test_the_draft_is_not_published_and_has_no_publisher(db):
    row = (await db.execute(text("""
        SELECT status, published_at, published_by, published_by_name
        FROM calendar_years WHERE year = 2033
    """))).mappings().first()
    assert row["status"] == "draft"
    assert row["published_at"] is None
    assert row["published_by"] is None
    assert row["published_by_name"] is None


async def test_the_roles_an_event_names_exist_as_roles(db, built_2033):
    """A lead is a role label; if the role is missing it points at nothing."""
    named = {e["lead_role"] for e in built_2033["events"] if e["lead_role"]}
    stored = {r for (r,) in (await db.execute(
        text("SELECT name FROM calendar_roles"))).all()}
    assert named - stored == set()


async def test_the_prep_events_are_linked_to_their_parents(db):
    """The link is resolved on save, not left to whoever reads the year."""
    linked = await _count(db, """
        SELECT count(*) FROM calendar_events e
        JOIN calendar_years y ON y.id = e.calendar_year_id
        WHERE y.year = 2033 AND e.prepares_for_id IS NOT NULL
    """)
    assert linked == 13


async def test_saving_the_same_year_again_changes_nothing(db, built_2033,
                                                          actor):
    before = await _count(db, """
        SELECT count(*) FROM calendar_events e
        JOIN calendar_years y ON y.id = e.calendar_year_id WHERE y.year = 2033
    """)
    counts = await G.save_draft(db, built_2033, user=actor)
    await db.commit()
    assert counts["year_created"] is False
    assert counts["removed"] == 0
    after = await _count(db, """
        SELECT count(*) FROM calendar_events e
        JOIN calendar_years y ON y.id = e.calendar_year_id WHERE y.year = 2033
    """)
    assert after == before


async def test_a_redraft_removes_events_the_rules_no_longer_produce(
        db, built_2033, actor):
    """The failure this guards is the quiet one.

    Drop a rule, re-draft, and without this the old series stays in the year
    looking exactly like everything else. Nobody counts 567 rows.
    """
    dropped = [e for e in built_2033["events"]
               if e["title"].startswith("SOP refresher")]
    assert dropped, "expected a weekly series to drop"
    thinner = {**built_2033,
               "events": [e for e in built_2033["events"]
                          if not e["title"].startswith("SOP refresher")]}
    thinner["report"] = {**built_2033["report"],
                         "events": len(thinner["events"])}

    counts = await G.save_draft(db, thinner, user=actor)
    await db.commit()
    assert counts["removed"] == len(dropped)
    assert await _count(db, """
        SELECT count(*) FROM calendar_events e
        JOIN calendar_years y ON y.id = e.calendar_year_id
        WHERE y.year = 2033 AND e.title LIKE 'SOP refresher%'
    """) == 0

    # Put it back for the tests below.
    restored = await G.save_draft(db, built_2033, user=actor)
    await db.commit()
    assert restored["removed"] == 0


async def test_a_daily_routine_is_not_removed_as_a_stale_event(db):
    """The sweep is scoped to dated events; routines are templates.

    They live in `calendar_event_templates`, so they are not in the sweep's
    way -- but the sweep's WHERE clause excludes cadence 'daily' as well, and
    this is what says so.
    """
    assert await _count(
        db, "SELECT count(*) FROM calendar_event_templates "
            "WHERE code LIKE 'BSM33-DAILY-%'") == 9


# ---------------------------------------------------------------------------
# Reviewing
# ---------------------------------------------------------------------------

async def test_the_review_reads_the_stored_year(db, built_2033):
    checked = await G.review(db, year=2033)
    assert checked["year"] == 2033
    assert checked["status"] == "draft"
    assert checked["source"] == "generated"
    assert checked["events"] == built_2033["report"]["events"]
    assert checked["conflicts"]["errors"] == []
    assert checked["publishable"] is True
    # The dates still awaiting the Government's declaration come through.
    assert len(checked["unconfirmed"]) == len(
        built_2033["plan"]["report"]["unconfirmed"])


async def test_a_year_that_was_never_drafted_reviews_as_nothing(db):
    assert await G.review(db, year=2035) is None


# ---------------------------------------------------------------------------
# Publishing
# ---------------------------------------------------------------------------

async def test_an_edit_between_drafting_and_publishing_is_caught(db,
                                                                 actor):
    """The reason publish re-checks instead of trusting the draft.

    A person reviewing the draft moves the Q2 board meeting onto Easter
    Monday. The draft said the year was publishable and it no longer is, and
    the only thing that can know that is a check against the rows as they are
    now.
    """
    from app.services import calendar_holidays as H
    easter_monday = H.easter(2033) + dt.timedelta(days=1)
    assert easter_monday.strftime("%a") == "Mon"

    moved = (await db.execute(text("""
        UPDATE calendar_events e
        SET on_date = :d
        WHERE e.id = (
            SELECT e2.id FROM calendar_events e2
            JOIN calendar_years y ON y.id = e2.calendar_year_id
            WHERE y.year = 2033 AND e2.title LIKE 'Q2 Board of Directors%'
            LIMIT 1)
        RETURNING event_id
    """), {"d": easter_monday})).scalar()
    assert moved, "expected a Q2 board meeting to move"
    await db.commit()

    checked = await G.review(db, year=2033)
    assert checked["publishable"] is False
    rules = {f["rule"] for f in checked["conflicts"]["errors"]}
    assert "unavailable_day" in rules

    with pytest.raises(G.GenerateError) as refused:
        await G.publish(db, year=2033, user=actor)
    assert "must be fixed first" in str(refused.value)
    assert await _count(
        db, "SELECT status FROM calendar_years WHERE year = 2033") == "draft"


async def test_putting_the_event_back_makes_the_year_publishable_again(
        db, built_2033):
    original = next(e for e in built_2033["events"]
                    if e["title"].startswith("Q2 Board of Directors"))
    await db.execute(text("""
        UPDATE calendar_events SET on_date = :d WHERE event_id = :eid
    """), {"d": original["on_date"], "eid": original["event_id"]})
    await db.commit()
    checked = await G.review(db, year=2033)
    assert checked["conflicts"]["errors"] == []
    assert checked["publishable"] is True


async def test_publishing_locks_the_year_and_records_who(db, actor):
    out = await G.publish(db, year=2033, user=actor)
    await db.commit()
    assert out["status"] == "published"

    row = (await db.execute(text("""
        SELECT status, published_at, published_by, published_by_name
        FROM calendar_years WHERE year = 2033
    """))).mappings().first()
    assert row["status"] == "published"
    assert row["published_at"] is not None
    assert str(row["published_by"]) == str(actor.id)
    assert row["published_by_name"] == "Ada Okafor"


async def test_a_published_year_cannot_be_published_twice(db, actor):
    with pytest.raises(G.GenerateError) as refused:
        await G.publish(db, year=2033, user=actor)
    assert "already published" in str(refused.value)


async def test_a_published_year_is_not_overwritten_by_a_redraft(
        db, built_2033, actor):
    """Why this is a refusal and not a merge.

    Output records reference events by id -- "see BSM29-0123" -- and
    re-generating renumbers anything in a tied time slot. Overwriting
    silently would leave those references pointing at a different event.
    """
    with pytest.raises(G.GenerateError) as refused:
        await G.save_draft(db, built_2033, user=actor)
    message = str(refused.value)
    assert "already published" in message
    assert "reference events by id" in message
    assert await _count(
        db, "SELECT status FROM calendar_years WHERE year = 2033"
    ) == "published"


async def test_a_published_year_can_be_replaced_deliberately(db, built_2033,
                                                             actor):
    counts = await G.save_draft(db, built_2033, user=actor, supersede=True)
    await db.commit()
    assert counts["events"] == built_2033["report"]["events"]
    # Back to a draft, and the publisher is cleared with it: whoever signed
    # off the old year did not sign off this one.
    row = (await db.execute(text("""
        SELECT status, published_at, published_by_name
        FROM calendar_years WHERE year = 2033
    """))).mappings().first()
    assert row["status"] == "draft"
    assert row["published_at"] is None
    assert row["published_by_name"] is None


async def test_a_published_year_cannot_be_discarded(db, actor):
    await G.publish(db, year=2033, user=actor)
    await db.commit()
    with pytest.raises(G.GenerateError) as refused:
        await G.discard_draft(db, year=2033, user=actor)
    assert "cannot be discarded" in str(refused.value)
    assert await _count(
        db, "SELECT count(*) FROM calendar_years WHERE year = 2033") == 1


async def test_a_year_with_an_error_cannot_be_published(db, templates, seed,
                                                        actor):
    """FY2028, which is the year the owner actually needs.

    It generates and it saves, and it will not publish: the year-end stock
    count would finish six days before it started. The refusal names the
    problem rather than saying "invalid".
    """
    built = G.generate(2028, templates=templates,
                       routines=seed["daily_routines"],
                       derived_from_year=2027)
    assert built["publishable"] is False
    await G.save_draft(db, built, user=actor)
    await db.commit()

    checked = await G.review(db, year=2028)
    assert checked["publishable"] is False
    assert [f["rule"] for f in checked["conflicts"]["errors"]] == [
        "out_of_order"]

    with pytest.raises(G.GenerateError) as refused:
        await G.publish(db, year=2028, user=actor)
    message = str(refused.value)
    assert "1 problem" in message
    assert "Year-end stock count" in message
    assert await _count(
        db, "SELECT status FROM calendar_years WHERE year = 2028") == "draft"


async def test_a_draft_can_be_thrown_away(db, actor):
    out = await G.discard_draft(db, year=2028, user=actor)
    await db.commit()
    assert out["discarded"] is True
    assert await _count(
        db, "SELECT count(*) FROM calendar_years WHERE year = 2028") == 0
    # And its events went with it, by the cascade.
    assert await _count(
        db, "SELECT count(*) FROM calendar_events "
            "WHERE event_id LIKE 'BSM28-0%'") == 0


async def test_discarding_a_year_that_is_not_there_says_so(db, actor):
    with pytest.raises(G.GenerateError) as refused:
        await G.discard_draft(db, year=2044, user=actor)
    assert "no 2044 calendar" in str(refused.value)


async def test_publishing_a_year_that_is_not_there_says_so(db, actor):
    with pytest.raises(G.GenerateError) as refused:
        await G.publish(db, year=2044, user=actor)
    assert "no 2044 calendar to publish" in str(refused.value)


# ---------------------------------------------------------------------------
# Reading the rules back out of the database
# ---------------------------------------------------------------------------

async def test_the_generator_can_run_from_the_stored_rules(db, templates,
                                                            seed, actor):
    """The API generates from the TABLE, never from the seed file.

    An admin can edit a rule, and a generator that re-derived from the seed
    would ignore every edit they made. This loads the 48 rules, reads them
    back, and requires the same year out of them.
    """
    await T.load(db, templates=templates, actor=actor)
    await db.commit()

    stored = await G.templates_for_generation(db)
    assert len(stored) == 48

    from_file = G.generate(2030, templates=templates,
                           routines=seed["daily_routines"],
                           derived_from_year=2027)
    from_table = G.generate(2030, templates=stored,
                            routines=seed["daily_routines"],
                            derived_from_year=2027)
    assert ([(e["on_date"], e["title"]) for e in from_table["events"]]
            == [(e["on_date"], e["title"]) for e in from_file["events"]])


async def test_an_edited_rule_changes_the_generated_year(db, seed):
    """The reason it reads the table at all.

    Moving the Q4 board meeting to the fourth Thursday -- the decision the
    admin guide is waiting on -- has to show up in next year's calendar.
    """
    before = await G.templates_for_generation(db)
    target = next(t for t in before
                  if t["title"].startswith("Q4 Board of Directors"))
    was = G.generate(2030, templates=[target], derived_from_year=2027)
    assert [e["on_date"] for e in was["events"]] == [dt.date(2030, 10, 17)]

    await db.execute(text("""
        UPDATE calendar_template_placements SET nth = 4
        WHERE template_id = CAST(:t AS uuid)
    """), {"t": target["id"]})
    await db.commit()

    after = await G.templates_for_generation(db)
    edited = next(t for t in after if t["id"] == target["id"])
    now = G.generate(2030, templates=[edited], derived_from_year=2027)
    assert [e["on_date"] for e in now["events"]] == [dt.date(2030, 10, 24)]


async def test_only_the_latest_years_routines_are_carried_forward(db):
    """Their codes are year-scoped, so two drafts leave two sets.

    A naive read would carry eighteen routines into the year after next, and
    the calendar would show every daily routine twice.
    """
    assert await _count(
        db, "SELECT count(*) FROM calendar_event_templates "
            "WHERE cadence = 'daily'") == 9

    # A second year's worth, as a second draft would leave.
    await db.execute(text("""
        INSERT INTO calendar_event_templates
            (code, title, category, cadence, start_time, move_policy)
        SELECT replace(code, 'BSM33', 'BSM34'), title || ' (2034)',
               category, cadence, start_time, move_policy
        FROM calendar_event_templates WHERE cadence = 'daily'
    """))
    await db.commit()
    assert await _count(
        db, "SELECT count(*) FROM calendar_event_templates "
            "WHERE cadence = 'daily'") == 18

    carried = await G.routines_for_generation(db)
    assert len(carried) == 9
    assert all(r["title"].endswith("(2034)") for r in carried)
