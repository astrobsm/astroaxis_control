"""The 2027 calendar imports, and imports the same way twice.

These are the acceptance criteria from the module brief, as tests:

  * importing the seed creates exactly 565 dated events, 9 daily routine
    templates and the holiday list
  * re-importing creates nothing and changes nothing
  * no 2027 event falls on a public holiday, an election day or a day in
    the Christmas closure
  * the community outreaches are the ONLY Saturday events
  * Easter 2027 is Sunday 28 March, so Good Friday is 26 March and Easter
    Monday is 29 March

And one that is not in the brief but matters more than any of them:

  * the import REPORTS which roles have nobody in them

The 2027 seed assigns 120 events to "Managing Director", 119 to "Production
Supervisor" and 76 to "Store Keeper". None of those is a user account in
this application. A calendar that silently notified nobody for 565 events
would look identical to one that worked, so the fact is asserted.
"""
from __future__ import annotations

import csv
import io
import os
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from _migrations import apply_migration                     # noqa: E402
from app.services import calendar as cal                     # noqa: E402

TEST_DB = os.getenv("TEST_DATABASE_URL")

# loop_scope="module" matters here. The fixtures below are module-scoped so
# that 565 rows are imported once rather than once per test, and a
# module-scoped fixture handing out a live AsyncSession to function-scoped
# loops fails with asyncpg's "cannot perform operation: another operation is
# in progress" -- the session is bound to the loop that made it.
pytestmark = [
    pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set"),
    pytest.mark.asyncio(loop_scope="module"),
]

MIGRATION = "c1023456789b_company_calendar.py"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255), full_name VARCHAR(255), role VARCHAR(64)
);
"""

TABLES = (
    "calendar_action_items", "calendar_events_audit", "calendar_event_logs",
    "calendar_event_log_drafts", "calendar_events",
    "calendar_event_templates", "calendar_role_members", "calendar_roles",
    "calendar_blackouts", "calendar_holidays", "calendar_years",
)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def db():
    """Module-scoped: the import reads 565 events off disk and writes them,
    and doing that once per test would make this file slow for no gain. Each
    test that writes cleans up after itself."""
    eng = create_async_engine(TEST_DB, future=True)
    async with eng.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                await conn.execute(text(stmt))
        # Twice: a migration that is not safe to re-run is a migration that
        # fails the next time somebody deploys.
        await conn.run_sync(lambda c: apply_migration(c, MIGRATION))
        await conn.run_sync(lambda c: apply_migration(c, MIGRATION))

    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        await session.execute(text(
            "TRUNCATE " + ", ".join(TABLES) + " CASCADE"))
        await session.commit()
        yield session
        await session.execute(text(
            "TRUNCATE " + ", ".join(TABLES) + " CASCADE"))
        await session.commit()
    await eng.dispose()


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def imported(db):
    """The seed, imported once for the whole module."""
    return await cal.import_seed(db)


# ---------------------------------------------------------------------------
# What came in
# ---------------------------------------------------------------------------

async def test_the_seed_file_is_in_the_repository():
    # It travels in deploy.ps1's manifest. If it is missing, the calendar
    # cannot be imported on the droplet and nothing else here is meaningful.
    assert cal.SEED_JSON.exists(), f"{cal.SEED_JSON} is not on disk"
    assert cal.ics_path() is not None, "the .ics download is missing"


async def test_importing_creates_exactly_565_events_and_9_routines(imported):
    assert imported["events"]["seen"] == 565
    assert imported["events"]["created"] == 565
    assert imported["templates"]["seen"] == 9
    assert imported["templates"]["created"] == 9
    assert imported["holidays"]["seen"] == 21


async def test_the_event_ids_are_the_seeds_own(db, imported):
    stored = {r[0] for r in (await db.execute(text(
        "SELECT event_id FROM calendar_events"))).all()}
    assert len(stored) == 565

    seed_ids = {e["event_id"] for e in cal.load_seed()["events"]}
    # Not merely the same count: the SAME ids. Minutes and output records
    # refer to events as "BSM27-0123", so an import that allocated its own
    # ids would break references in documents this app cannot see.
    assert stored == seed_ids
    assert all(i.startswith("BSM27-") for i in stored)


async def test_re_importing_changes_nothing(db, imported):
    before = (await db.execute(text(
        "SELECT count(*), max(updated_at) FROM calendar_events"))).first()

    again = await cal.import_seed(db)

    assert again["events"]["seen"] == 565
    assert again["events"]["created"] == 0, (
        "re-importing created rows -- the match on event_id is not working, "
        "and the calendar now holds duplicates")
    assert again["templates"]["created"] == 0
    assert again["holidays"]["created"] == 0
    assert again["roles"]["created"] == 0

    after = (await db.execute(text(
        "SELECT count(*), max(updated_at) FROM calendar_events"))).first()
    assert after[0] == before[0] == 565


async def test_the_daily_routines_are_templates_not_thousands_of_rows(db,
                                                                      imported):
    routines = await cal.daily_routines(db)
    assert len(routines) == 9
    assert all(r["code"].startswith("BSM27-DAILY-") for r in routines)

    # Nine things happening every working day would be ~2,340 dated rows and
    # would bury the 565 real events. None of them is dated.
    dated_dailies = (await db.execute(text(
        "SELECT count(*) FROM calendar_events WHERE cadence = 'daily'"
    ))).scalar()
    assert dated_dailies == 0


# ---------------------------------------------------------------------------
# The acceptance criteria about placement
# ---------------------------------------------------------------------------

async def test_no_event_falls_on_a_holiday_election_or_closure_day(db,
                                                                   imported):
    clashes = (await db.execute(text("""
        SELECT e.event_id, e.on_date, e.title, h.name
        FROM calendar_events e
        JOIN calendar_holidays h ON h.on_date = e.on_date
        WHERE h.kind IN ('public_holiday', 'election')
        ORDER BY e.on_date
    """))).mappings().all()
    assert not clashes, (
        "events are scheduled on days the company is closed or movement is "
        f"restricted: {[dict(c) for c in clashes][:5]}")

    in_closure = (await db.execute(text("""
        SELECT e.event_id, e.on_date, e.title
        FROM calendar_events e
        JOIN calendar_blackouts b ON b.kind = 'closure'
                                 AND e.on_date BETWEEN b.starts_on
                                                   AND b.ends_on
        ORDER BY e.on_date
    """))).mappings().all()
    assert not in_closure, (
        f"events fall inside the Christmas closure: "
        f"{[dict(c) for c in in_closure][:5]}")


async def test_outreaches_are_the_only_saturday_events(db, imported):
    saturdays = (await db.execute(text("""
        SELECT event_id, on_date, title, category, allow_weekend
        FROM calendar_events
        WHERE EXTRACT(ISODOW FROM on_date) IN (6, 7)
        ORDER BY on_date
    """))).mappings().all()

    assert len(saturdays) == 4, (
        f"expected the 4 community outreaches, got {len(saturdays)}: "
        f"{[dict(s) for s in saturdays]}")
    for row in saturdays:
        assert row["category"] == "Outreach", dict(row)
        assert row["on_date"].weekday() == 5, "a Sunday event is never right"
        # The flag is what the generator will check next year. If it is not
        # set, next year's outreaches get moved off Saturday.
        assert row["allow_weekend"] is True, dict(row)


async def test_every_other_event_is_on_a_working_day(db, imported):
    weekend = (await db.execute(text("""
        SELECT count(*) FROM calendar_events
        WHERE EXTRACT(ISODOW FROM on_date) IN (6, 7)
          AND NOT allow_weekend
    """))).scalar()
    assert weekend == 0


async def test_easter_2027_is_where_the_seed_says_it_is(db, imported):
    """Good Friday 26 March, Easter Monday 29 March 2027.

    Checked against the imported holidays rather than recomputed, because
    this test is about the DATA. The generator's own Easter arithmetic is
    tested separately for 2027-2035.
    """
    holidays = {h["name"]: h["on_date"]
                for h in await cal.holidays_between(
                    db, start=date(2027, 1, 1), end=date(2027, 12, 31))}

    good_friday = next(d for n, d in holidays.items() if "Good Friday" in n)
    easter_monday = next(d for n, d in holidays.items()
                         if "Easter Monday" in n)
    assert good_friday == date(2027, 3, 26)
    assert easter_monday == date(2027, 3, 29)
    # Easter Sunday itself is an observance, not a public holiday: the
    # office is not open on a Sunday, so calling it a holiday would shade a
    # day that needs no shading.
    easter = good_friday + timedelta(days=2)
    assert easter == date(2027, 3, 28)
    assert easter.weekday() == 6


async def test_the_unconfirmed_dates_are_flagged_as_unconfirmed(db, imported):
    """Nigeria's Eid dates are declared by the Federal Government days ahead.

    A computed Hijri date printed like Christmas is a date somebody will
    plan a board meeting around.
    """
    rows = await cal.holidays_between(db, start=date(2027, 1, 1),
                                      end=date(2027, 12, 31))
    unconfirmed = [r["name"] for r in rows if not r["confirmed"]]

    assert any("Eid-el-Fitr" in n for n in unconfirmed)
    assert any("Eid-el-Kabir" in n for n in unconfirmed)
    assert any("Maulud" in n for n in unconfirmed)
    # And every weekend substitute, which is only a holiday if declared.
    assert any("observed" in n.lower() for n in unconfirmed)

    confirmed = [r["name"] for r in rows if r["confirmed"]]
    assert any("Independence" in n for n in confirmed)
    assert any("Christmas Day" == n for n in confirmed)


async def test_the_financial_year_runs_21_december_to_20_december(db,
                                                                  imported):
    summary = await cal.year_summary(db, year=2027)
    assert summary["fy_start"] == date(2026, 12, 21)
    assert summary["fy_end"] == date(2027, 12, 20)
    # The year opens on the first working day of January: Monday 4 Jan 2027,
    # because 1 January is a Friday public holiday and the 2nd is a Saturday.
    assert summary["year_opens_on"] == date(2027, 1, 4)
    assert summary["timezone"] == "Africa/Lagos"


async def test_the_christmas_closure_is_recorded_as_a_blackout(db, imported):
    blackouts = await cal.blackouts_between(
        db, start=date(2027, 12, 1), end=date(2028, 1, 31))
    closure = next((b for b in blackouts if b["kind"] == "closure"), None)
    assert closure, f"no closure found in {blackouts}"
    assert closure["starts_on"] == date(2027, 12, 24)
    # It blocks everything, not just major events: the office is shut.
    assert closure["blocks_all"] is True


async def test_only_holy_week_refuses_a_major_event(db, imported):
    """Ramadan is advice about evenings, not a five-week freeze.

    The import used to mark every observance `blocks_major`, so the calendar
    told anyone reading it that no major event could be scheduled for the
    whole of Ramadan -- which the seed's own note never said. Both the
    importer and the generator now ask `blocks_major_for`, so a seeded year
    and a generated one answer the same way.
    """
    blackouts = await cal.blackouts_between(
        db, start=date(2027, 1, 1), end=date(2027, 12, 31))
    by_kind = {}
    for row in blackouts:
        by_kind.setdefault(row["kind"], []).append(row)

    observances = {r["name"].split(":")[0].split(" (")[0]: r
                   for r in by_kind["observance"]}
    assert set(observances) == {"Ramadan", "Ash Wednesday", "Holy Week"}

    assert observances["Ramadan"]["blocks_major"] is False
    assert observances["Ash Wednesday"]["blocks_major"] is False
    # This one says "no major events" in its own name, and means it.
    assert observances["Holy Week"]["blocks_major"] is True
    # None of the three shuts the office.
    for row in by_kind["observance"]:
        assert row["blocks_all"] is False, row


# ---------------------------------------------------------------------------
# The finding that decides whether any of this reaches a person
# ---------------------------------------------------------------------------

async def test_the_import_reports_which_roles_have_nobody_in_them(db,
                                                                  imported):
    unassigned = imported["unassigned_roles"]
    names = {r["name"]: r["leads_events"] for r in unassigned}

    # Nobody has been mapped yet, so every role the seed names is unassigned
    # and the import says so. This is the whole point: 120 events led by a
    # Managing Director who has no account would otherwise be invisible.
    assert "Managing Director" in names
    assert names["Managing Director"] == 120
    assert names["Production Supervisor"] == 119
    assert names["Store Keeper"] == 76
    assert names["QC Officer"] == 38

    # Reported worst-first, so the screen leads with the role that leaves
    # the most work unowned.
    counts = [r["leads_events"] for r in unassigned]
    assert counts == sorted(counts, reverse=True)


async def test_assigning_somebody_takes_a_role_off_the_unassigned_list(db,
                                                                       imported):
    uid = (await db.execute(text(
        "INSERT INTO users (email, full_name, role)"
        " VALUES ('md@cal.test', 'Chief Executive', 'admin') RETURNING id"
    ))).scalar()
    role_id = (await db.execute(text(
        "SELECT id FROM calendar_roles WHERE name = 'Managing Director'"
    ))).scalar()
    await db.execute(text(
        "INSERT INTO calendar_role_members (role_id, user_id, is_primary)"
        " VALUES (:r, :u, TRUE)"), {"r": str(role_id), "u": str(uid)})
    await db.commit()

    names = {r["name"] for r in await cal.unassigned_roles(db)}
    assert "Managing Director" not in names
    assert "Store Keeper" in names, "only the assigned role should drop off"

    # Closing the assignment puts it back: a role whose holder has left is
    # unassigned again, and the events do not quietly keep pointing at them.
    await db.execute(text(
        "UPDATE calendar_role_members SET ended_at = now(),"
        " ended_reason = 'left the company' WHERE role_id = :r"),
        {"r": str(role_id)})
    await db.commit()
    assert "Managing Director" in {
        r["name"] for r in await cal.unassigned_roles(db)}

    await db.execute(text("DELETE FROM calendar_role_members"))
    await db.execute(text("DELETE FROM users WHERE email = 'md@cal.test'"))
    await db.commit()


async def test_an_external_party_is_not_an_unfilled_vacancy(db, imported):
    """"Pest-control contractor" can never have an account here.

    Left looking like a vacancy, it sits on the unassigned list forever and
    teaches people to ignore the list.
    """
    rows = (await db.execute(text(
        "SELECT name, is_external FROM calendar_roles WHERE is_external"
    ))).mappings().all()
    # The seed's leads happen to be all internal; the flag exists and is
    # applied to the names the module knows are external, which is what the
    # participant list is full of.
    assert all(r["name"] in cal.EXTERNAL_ROLES for r in rows)


# ---------------------------------------------------------------------------
# Reading it back
# ---------------------------------------------------------------------------

async def test_a_window_returns_what_is_in_it_and_the_filters_run(db,
                                                                  imported):
    january = await cal.events_between(
        db, start=date(2027, 1, 1), end=date(2027, 1, 31))
    assert january
    assert all(date(2027, 1, 1) <= e["on_date"] <= date(2027, 1, 31)
               for e in january)
    assert january == sorted(january, key=lambda e: (
        e["on_date"], e["start_time"] or __import__("datetime").time.max,
        e["event_id"]))

    # Each filter both ways round: a bare `:p IS NULL` cannot be typed by
    # asyncpg, so an uncast filter 500s rather than returning nothing.
    assert await cal.events_between(
        db, start=date(2027, 1, 1), end=date(2027, 12, 31),
        category="Outreach")
    assert await cal.events_between(
        db, start=date(2027, 1, 1), end=date(2027, 12, 31),
        status="scheduled")
    depts = [e["department"] for e in january if e["department"]]
    if depts:
        assert await cal.events_between(
            db, start=date(2027, 1, 1), end=date(2027, 12, 31),
            department=depts[0])


async def test_the_categories_are_the_fifteen_the_brief_names(db, imported):
    found = {r[0] for r in (await db.execute(text(
        "SELECT DISTINCT category FROM calendar_events"))).all()}
    assert found <= set(cal.CATEGORIES), (
        f"the seed uses categories the module does not know: "
        f"{found - set(cal.CATEGORIES)}")
    # Academic and Outreach are the two that get their own accent colour,
    # and both are present and small enough to be easy to lose.
    assert "Academic" in found
    assert "Outreach" in found


async def test_the_major_events_are_the_ones_the_conflict_rules_protect(
        db, imported):
    """Pins every count, because the first version of this got it backwards.

    `is_major` was matching "board meeting" as a substring. That caught
    "Board pack circulated (Q1 Board meeting)" -- a document going out --
    and MISSED "Q1 Board of Directors meeting", which is the event the
    stage-5 conflict rules exist to protect. Nothing failed; the four board
    meetings were simply unprotected, and four emails were treated as
    immovable.

    So the expected set is written down. A phrase that stops matching is a
    test failure, not a silently unguarded board meeting.
    """
    rows = (await db.execute(text("""
        SELECT title, category, on_date FROM calendar_events
        WHERE is_major ORDER BY on_date
    """))).mappings().all()

    def count(phrase):
        return sum(1 for r in rows if phrase in r["title"].lower())

    assert count("board of directors meeting") == 4
    assert count("year-end board meeting") == 1
    assert count("annual general meeting") == 1
    assert count("academic seminar") == 4
    assert count("outreach") == 4
    assert count("gmp audit") == 4
    assert count("gmp self-inspection") == 1
    assert count("mock recall") == 4
    assert count("stock count") == 13
    assert count("financial year end") == 1
    assert len(rows) == 37, [r["title"] for r in rows]


async def test_a_prep_event_is_never_major(db, imported):
    """Circulating a board pack does not stop a company."""
    prep = (await db.execute(text("""
        SELECT title, is_major FROM calendar_events
        WHERE title LIKE 'Board pack circulated%%'
           OR title LIKE 'Planning meeting:%%'
    """))).mappings().all()
    assert len(prep) == 13, f"expected 13 prep events, got {len(prep)}"
    offenders = [r["title"] for r in prep if r["is_major"]]
    assert not offenders, (
        f"prep events marked major: {offenders}. The same-day conflict rule "
        "would then refuse to put a board pack and its board meeting in the "
        "same week, and somebody would switch the rule off.")


async def test_every_board_meeting_has_its_pack_seven_days_earlier(db,
                                                                   imported):
    """The brief's rule, checked against the data rather than assumed."""
    # `AND is_major` is not decoration. Without it this also matches "Board
    # pack circulated (year-end Board meeting)" -- the pack, not the
    # meeting -- which is the same substring trap the module itself fell
    # into, and the prep exclusion is what keeps it out.
    meetings = (await db.execute(text("""
        SELECT on_date, title FROM calendar_events
        WHERE is_major
          AND (lower(title) LIKE '%%board of directors meeting%%'
               OR lower(title) LIKE '%%year-end board meeting%%')
        ORDER BY on_date
    """))).mappings().all()
    packs = {r["on_date"] for r in (await db.execute(text("""
        SELECT on_date FROM calendar_events
        WHERE title LIKE 'Board pack circulated%%'
    """))).mappings().all()}

    assert len(meetings) == 5
    for meeting in meetings:
        assert meeting["on_date"] - timedelta(days=7) in packs, (
            f"{meeting['title']} on {meeting['on_date']} has no board pack "
            "7 days before it")


async def test_the_csvs_agree_with_the_json(db, imported):
    """The brief ships both. If they disagree, one of them is a lie."""
    csv_path = cal.DATA_DIR / "bonnesante_2027_events.csv"
    rows = list(csv.DictReader(
        io.open(csv_path, encoding="utf-8-sig")))
    assert len(rows) == 565
    assert {r["event_id"] for r in rows} == {
        e["event_id"] for e in cal.load_seed()["events"]}


async def test_a_submitted_log_cannot_be_rewritten(db, imported):
    """The outcome of a board meeting is not a draft once it is submitted."""
    event_pk = (await db.execute(text(
        "SELECT id FROM calendar_events ORDER BY on_date LIMIT 1"))).scalar()
    log_id = (await db.execute(text("""
        INSERT INTO calendar_event_logs
            (event_id, held_on, outcome, summary, logged_by_name)
        VALUES (:e, '2027-01-04', 'held_as_planned', 'Went ahead.', 'Tester')
        RETURNING id
    """), {"e": str(event_pk)})).scalar()
    await db.commit()

    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "UPDATE calendar_event_logs SET summary = 'Something else'"
            " WHERE id = :i"), {"i": str(log_id)})
    assert "append-only" in str(exc.value), str(exc.value)
    await db.rollback()

    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "DELETE FROM calendar_event_logs WHERE id = :i"),
            {"i": str(log_id)})
    assert "append-only" in str(exc.value), str(exc.value)
    await db.rollback()

    # But it CAN be approved -- the one writable thing, and only once.
    await db.execute(text(
        "UPDATE calendar_event_logs SET approved_at = now(),"
        " approved_by_name = 'MD' WHERE id = :i"), {"i": str(log_id)})
    await db.commit()

    with pytest.raises(Exception) as exc:
        await db.execute(text(
            "UPDATE calendar_event_logs SET approved_at = now()"
            " WHERE id = :i"), {"i": str(log_id)})
    assert "already been approved" in str(exc.value), str(exc.value)
    await db.rollback()

    await db.execute(text("ALTER TABLE calendar_event_logs"
                          " DISABLE TRIGGER USER"))
    await db.execute(text("DELETE FROM calendar_event_logs"))
    await db.execute(text("ALTER TABLE calendar_event_logs"
                          " ENABLE TRIGGER USER"))
    await db.commit()
async def test_every_preparation_task_is_joined_to_what_it_prepares_for(
        db, imported):
    """All 13 of them, with none guessed and none left dangling.

    The seed states the relationship only in the title, so the import
    resolves it into a foreign key once. This is the test that fails if a
    later seed writes a prep task in a shape the resolver does not know --
    which would otherwise show up as an empty "Preparation" section in the
    drawer and nothing else.
    """
    links = imported["prep_links"]
    assert links["unlinked"] == [], (
        f"these preparation tasks are attached to nothing: {links['unlinked']}")
    assert links["linked"] == 13
    assert links["seen"] == 13

    # And in the database, not merely in the report.
    dangling = (await db.execute(text("""
        SELECT event_id, title FROM calendar_events
        WHERE (title LIKE 'Board pack circulated%'
               OR title LIKE 'Planning meeting:%')
          AND prepares_for_id IS NULL
    """))).mappings().all()
    assert dangling == [], f"unlinked in the database: {dangling}"


async def test_a_board_pack_is_linked_to_its_own_meeting_not_the_next_one(
        db, imported):
    # The trap: every pack contains the words "Board meeting", and the
    # quarters run in order, so a resolver that matched loosely would attach
    # Q2's pack to the Q3 meeting and nobody would notice until somebody
    # prepared the wrong agenda.
    rows = (await db.execute(text("""
        SELECT c.title AS pack, c.on_date AS pack_date,
               p.title AS meeting, p.on_date AS meeting_date
        FROM calendar_events c
        JOIN calendar_events p ON p.id = c.prepares_for_id
        WHERE c.title LIKE 'Board pack circulated%'
        ORDER BY c.on_date
    """))).mappings().all()
    assert len(rows) == 5

    for row in rows:
        assert (row["meeting_date"] - row["pack_date"]).days == 7
        if row["pack"].startswith("Board pack circulated (Q"):
            quarter = row["pack"][row["pack"].index("(Q") + 1:][:2]
            assert row["meeting"].startswith(quarter), (
                f"{row['pack']} is attached to {row['meeting']}")
        else:
            assert "Year-end" in row["meeting"]


async def test_a_planning_meeting_is_linked_to_its_own_seminar_or_outreach(
        db, imported):
    rows = (await db.execute(text("""
        SELECT c.title AS planning, p.title AS parent, p.on_date AS parent_date,
               c.on_date AS planning_date
        FROM calendar_events c
        JOIN calendar_events p ON p.id = c.prepares_for_id
        WHERE c.title LIKE 'Planning meeting:%'
        ORDER BY c.on_date
    """))).mappings().all()
    assert len(rows) == 8, "4 seminars and 4 outreaches each get a planning meeting"

    for row in rows:
        # The parent's title is written out in full after the colon, so this
        # is an equality check and not a family resemblance.
        assert row["planning"] == f"Planning meeting: {row['parent']}"
        assert row["parent_date"] > row["planning_date"]
        # The rules say three weeks ahead. The seed gives 21 to 23 days,
        # except the Q1 seminar at 16: three weeks before 21 January is 31
        # December, inside the Christmas closure, so it was moved forward.
        # The range is asserted rather than the number, because the number
        # is a consequence of where the holidays fell in 2027 and will
        # differ in 2028.
        gap = (row["parent_date"] - row["planning_date"]).days
        assert 14 <= gap <= 24, f"{row['planning']} is {gap} days ahead"


async def test_a_prep_link_survives_a_second_import(db, imported):
    before = {r[0]: r[1] for r in (await db.execute(text(
        "SELECT event_id, prepares_for_id FROM calendar_events"
        " WHERE prepares_for_id IS NOT NULL"))).all()}
    again = await cal.import_seed(db)
    after = {r[0]: r[1] for r in (await db.execute(text(
        "SELECT event_id, prepares_for_id FROM calendar_events"
        " WHERE prepares_for_id IS NOT NULL"))).all()}
    assert after == before
    assert again["prep_links"]["unlinked"] == []
