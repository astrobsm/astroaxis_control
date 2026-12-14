"""What the calendar screens read, and the one thing they can write.

Stage 2 adds no way to change an event. It adds four readings of the same
565 rows, a detail drawer, a dashboard widget, a CSV export, and the role
assignment screen -- which is the only write, because until somebody holds
"Managing Director" the calendar reminds nobody about 120 events.

The tests that matter most here are the ones about resolution:

  * an unassigned role resolves to NOBODY, and says so rather than falling
    back to the admin or to whoever is logged in
  * a prep event is linked to its parent by a FOREIGN KEY, not by its title
  * an outside party ("Pest-control contractor") cannot be given to a user
    account at all
  * an assignment is CLOSED, never deleted, so a log written in June can
    still show who held the role in June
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

# Module-scoped fixtures again, for the same reason as test_calendar_seed:
# importing 565 events once per test would make the file slow for no gain,
# and a module-scoped fixture handing a live AsyncSession to function-scoped
# loops fails with asyncpg's "another operation is in progress".
pytestmark = [
    pytest.mark.skipif(not TEST_DB, reason="TEST_DATABASE_URL not set"),
    pytest.mark.asyncio(loop_scope="module"),
]

MIGRATION = "c1023456789b_company_calendar.py"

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

MARK = "calview-"


class Actor:
    """A signed-in user, as the service functions want one."""

    def __init__(self, uid, name, email):
        self.id = uid
        self.full_name = name
        self.email = email
        self.role = "admin"


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def db():
    eng = create_async_engine(TEST_DB, future=True)
    async with eng.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                await conn.execute(text(stmt))
        await conn.run_sync(lambda c: apply_migration(c, MIGRATION))

    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        await session.execute(text(
            "TRUNCATE " + ", ".join(TABLES) + " CASCADE"))
        await session.execute(text(
            "DELETE FROM users WHERE email LIKE :m"), {"m": MARK + "%"})
        await session.commit()
        yield session
        await session.execute(text(
            "TRUNCATE " + ", ".join(TABLES) + " CASCADE"))
        await session.execute(text(
            "DELETE FROM users WHERE email LIKE :m"), {"m": MARK + "%"})
        await session.commit()
    await eng.dispose()


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def imported(db):
    report = await cal.import_seed(db)
    await db.commit()
    return report


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def people(db):
    """Two made-up accounts. Never a real member of staff.

    The columns are read from the database rather than written out, because
    the test database is SHARED by the whole suite and its `users` table is
    whichever version the first test file to touch it created. Naming
    hashed_password unconditionally failed against a run where another file
    had already made a three-column stand-in.
    """
    present = {r[0] for r in (await db.execute(text(
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_name = 'users'"))).all()}
    extras = {c: v for c, v in (("hashed_password", "not-a-real-login"),
                                ("is_active", True))
              if c in present}

    columns = ["email", "full_name", "role", *extras]
    placeholders = ", ".join(":" + c for c in columns)
    out = []
    for name, email in (("Ada Nwosu", MARK + "ada@example.test"),
                        ("Chika Obi", MARK + "chika@example.test")):
        row = (await db.execute(text(
            f"INSERT INTO users ({', '.join(columns)})"
            f" VALUES ({placeholders}) RETURNING id"),
            {"email": email, "full_name": name, "role": "customer_care",
             **extras})).mappings().first()
        out.append(Actor(str(row["id"]), name, email))
    await db.commit()
    return out


async def _role_id(db, name):
    return str((await db.execute(text(
        "SELECT id FROM calendar_roles WHERE name = :n"),
        {"n": name})).scalar())


async def _event(db, where, params=None):
    return (await db.execute(text(
        "SELECT * FROM calendar_events WHERE " + where
        + " ORDER BY on_date LIMIT 1"), params or {})).mappings().first()


# ---------------------------------------------------------------------------
# One fetch, four views
# ---------------------------------------------------------------------------

async def test_the_year_arrives_in_one_piece(db, imported):
    bundle = await cal.year_bundle(db, year=2027)
    assert len(bundle["events"]) == 565
    assert len(bundle["routines"]) == 9
    assert len(bundle["holidays"]) == 21
    assert bundle["blackouts"], "the Christmas closure must be in the bundle"
    assert bundle["timezone"] == "Africa/Lagos"
    assert len(bundle["categories"]) == 15
    assert bundle["departments"], "the list view's filter needs departments"


async def test_the_window_reaches_back_to_the_start_of_the_financial_year(
        db, imported):
    # FY2027 runs 21 Dec 2026 - 20 Dec 2027. A window of 1 Jan - 31 Dec
    # would leave the first eleven days of the financial year off the very
    # screen that marks the boundary.
    bundle = await cal.year_bundle(db, year=2027)
    assert bundle["year"]["fy_start"] == date(2026, 12, 21)
    assert bundle["window"]["start"] == date(2026, 12, 21)
    assert bundle["window"]["end"] == date(2027, 12, 31)


async def test_a_year_nobody_has_loaded_is_absent_not_empty(db, imported):
    # None, so the screen can say "no calendar for 2029" instead of drawing
    # twelve empty months that look like a year with nothing scheduled.
    assert await cal.year_bundle(db, year=2029) is None
    assert await cal.year_summary(db, year=2029) is None


async def test_the_years_on_offer_are_listed_with_their_status(db, imported):
    years = await cal.available_years(db)
    assert [y["year"] for y in years] == [2027]
    assert years[0]["status"] == "draft"


async def test_departments_are_real_names_not_blanks(db, imported):
    departments = await cal.departments(db)
    assert departments == sorted(departments)
    assert all(d and d.strip() for d in departments)


# ---------------------------------------------------------------------------
# The detail drawer
# ---------------------------------------------------------------------------

async def test_a_board_meeting_lists_its_pack_as_preparation(db, imported):
    meeting = await _event(db, "title ILIKE 'Q1 Board of Directors%'")
    detail = await cal.event_detail(db, str(meeting["id"]))

    assert detail["prep_events"], "the board pack is not linked to the meeting"
    pack = detail["prep_events"][0]
    assert "pack" in pack["title"].lower()
    # Seven days earlier, on a working day, as the rules require.
    assert pack["on_date"] == meeting["on_date"] - timedelta(days=7)


async def test_the_pack_knows_which_meeting_it_is_for(db, imported):
    # Linked by prepares_for_id, not by parsing "(Q1 Board meeting)" out of
    # the title -- so renaming either one keeps the link.
    pack = await _event(db, "title ILIKE 'Board pack circulated (Q1%'")
    detail = await cal.event_detail(db, str(pack["id"]))
    assert detail["prepares_for_ref"], "the pack points at nothing"
    assert "Q1 Board of Directors" in detail["prepares_for_title"]
    assert detail["prepares_for_date"] == pack["on_date"] + timedelta(days=7)


async def test_an_unassigned_lead_resolves_to_nobody(db, imported):
    meeting = await _event(db, "lead_role = 'Managing Director'")
    detail = await cal.event_detail(db, str(meeting["id"]))
    assert detail["lead_role"] == "Managing Director"
    # Empty, not the admin and not whoever asked. "The MD will be reminded"
    # is false until somebody is the MD, and the drawer has to show that.
    assert detail["lead_role_holders"] == []
    assert detail["lead_user_id"] is None


async def test_an_event_with_no_log_says_so(db, imported):
    event = await _event(db, "true")
    detail = await cal.event_detail(db, str(event["id"]))
    assert detail["log"] is None
    assert detail["history"] == []


async def test_a_nonsense_event_id_is_refused_not_guessed(db, imported):
    with pytest.raises(Exception):
        await cal.event_detail(db, "not-a-uuid")
    await db.rollback()


async def test_an_event_id_that_does_not_exist_returns_nothing(db, imported):
    assert await cal.event_detail(
        db, "00000000-0000-0000-0000-000000000000") is None


# ---------------------------------------------------------------------------
# The dashboard widget
# ---------------------------------------------------------------------------

async def test_the_widget_shows_what_is_coming_and_how_soon(db, imported):
    # A fixed "today" rather than the real one, so this test still means
    # something in 2028.
    today = date(2027, 1, 4)
    widget = await cal.upcoming_events(db, days=14, limit=8, today=today)

    assert widget["items"], "nothing upcoming on the first working day"
    assert len(widget["items"]) <= 8
    assert widget["total_in_window"] >= len(widget["items"])
    assert all(0 <= i["days_away"] <= 14 for i in widget["items"])
    # In date order, soonest first.
    dates = [i["on_date"] for i in widget["items"]]
    assert dates == sorted(dates)


async def test_the_widget_counts_past_events_nobody_logged(db, imported):
    # Computed from the rows, not stored: nothing in this application runs
    # on a schedule, so a stored count would be whatever it was when it was
    # last written.
    early = await cal.upcoming_events(db, today=date(2027, 1, 4))
    later = await cal.upcoming_events(db, today=date(2027, 7, 1))
    assert early["unlogged_past_events"] == 0
    assert later["unlogged_past_events"] > 100, (
        "half a year of unlogged events should be visible")


async def test_a_cancelled_event_is_not_shown_as_upcoming(db, imported):
    event = await _event(db, "on_date >= :d", {"d": date(2027, 6, 1)})
    before = await cal.upcoming_events(db, days=90, limit=50,
                                       today=event["on_date"])
    assert any(i["id"] == str(event["id"]) for i in before["items"])

    await db.execute(text(
        "UPDATE calendar_events SET status = 'cancelled' WHERE id = :i"),
        {"i": event["id"]})
    after = await cal.upcoming_events(db, days=90, limit=50,
                                      today=event["on_date"])
    assert not any(i["id"] == str(event["id"]) for i in after["items"])
    assert after["total_in_window"] == before["total_in_window"] - 1

    await db.execute(text(
        "UPDATE calendar_events SET status = 'scheduled' WHERE id = :i"),
        {"i": event["id"]})
    await db.commit()


async def test_the_widget_can_be_narrowed_to_one_department(db, imported):
    today = date(2027, 3, 1)
    whole = await cal.upcoming_events(db, days=30, limit=50, today=today)
    departments = await cal.departments(db)
    one = await cal.upcoming_events(db, days=30, limit=50, today=today,
                                    department=departments[0])
    assert one["total_in_window"] < whole["total_in_window"]
    assert all(i["department"] == departments[0] for i in one["items"])


# ---------------------------------------------------------------------------
# Roles: who the calendar actually reaches
# ---------------------------------------------------------------------------

async def test_every_role_reports_how_much_depends_on_it(db, imported):
    roles = await cal.roles_with_members(db)
    assert len(roles) >= 13
    by_name = {r["name"]: r for r in roles}
    assert by_name["Managing Director"]["leads_events"] == 120
    assert by_name["Production Supervisor"]["leads_events"] == 119
    assert by_name["Store Keeper"]["leads_events"] == 76
    assert all(r["members"] == [] for r in roles), (
        "nobody has been assigned yet, so every role must be empty")


async def test_assigning_somebody_fills_the_role_everywhere(db, imported,
                                                            people):
    ada = people[0]
    role_id = await _role_id(db, "QC Officer")

    before = {r["name"] for r in await cal.unassigned_roles(db)}
    assert "QC Officer" in before

    result = await cal.assign_role(db, role_id=role_id, user_id=ada.id,
                                   is_primary=True, actor=ada)
    await db.commit()
    assert result["user"] == "Ada Nwosu"

    after = {r["name"] for r in await cal.unassigned_roles(db)}
    assert "QC Officer" not in after

    # And the drawer now resolves the lead to a person.
    event = await _event(db, "lead_role = 'QC Officer'")
    detail = await cal.event_detail(db, str(event["id"]))
    assert [h["full_name"] for h in detail["lead_role_holders"]] == ["Ada Nwosu"]


async def test_the_same_person_cannot_hold_a_role_twice(db, imported, people):
    ada = people[0]
    role_id = await _role_id(db, "QC Officer")
    with pytest.raises(ValueError) as exc:
        await cal.assign_role(db, role_id=role_id, user_id=ada.id, actor=ada)
    assert "already holds" in str(exc.value)
    await db.rollback()


async def test_a_second_primary_demotes_the_first(db, imported, people):
    ada, chika = people
    role_id = await _role_id(db, "QC Officer")
    await cal.assign_role(db, role_id=role_id, user_id=chika.id,
                          is_primary=True, actor=ada)
    await db.commit()

    roles = {r["name"]: r for r in await cal.roles_with_members(db)}
    members = roles["QC Officer"]["members"]
    assert len(members) == 2
    primaries = [m["full_name"] for m in members if m["is_primary"]]
    assert primaries == ["Chika Obi"], (
        "two primaries means two people each think the other was reminded")


async def test_an_outside_party_is_not_a_vacancy_to_fill(db, imported,
                                                         people):
    # The 2027 seed happens to name no external LEAD -- the pest-control
    # contractor and the external auditor appear as participants, which this
    # module deliberately does not resolve into roles. So the case is made
    # here rather than skipped: one will exist as soon as somebody adds a
    # calibration visit, and "assign the contractor a login" must fail then,
    # not be discovered then.
    external = (await db.execute(text(
        "INSERT INTO calendar_roles (name, is_external)"
        " VALUES ('Accredited calibration provider', TRUE)"
        " ON CONFLICT (name) DO UPDATE SET is_external = TRUE"
        " RETURNING id, name"))).mappings().first()
    await db.commit()

    with pytest.raises(ValueError) as exc:
        await cal.assign_role(db, role_id=str(external["id"]),
                              user_id=people[0].id, actor=people[0])
    assert "outside party" in str(exc.value)
    await db.rollback()

    # And it is not reported as an unfilled vacancy either, which is the
    # point of the flag: an outside party has nobody to assign, so listing
    # it alongside the real gaps would make the warning meaningless.
    assert "Accredited calibration provider" not in {
        r["name"] for r in await cal.unassigned_roles(db)}


async def test_a_role_cannot_be_given_to_an_account_that_does_not_exist(
        db, imported, people):
    role_id = await _role_id(db, "Accountant")
    with pytest.raises(ValueError) as exc:
        await cal.assign_role(
            db, role_id=role_id,
            user_id="00000000-0000-0000-0000-000000000000",
            actor=people[0])
    assert "No such user" in str(exc.value)
    await db.rollback()


async def test_ending_an_assignment_keeps_the_record(db, imported, people):
    chika = people[1]
    roles = {r["name"]: r for r in await cal.roles_with_members(db)}
    member = next(m for m in roles["QC Officer"]["members"]
                  if m["full_name"] == "Ada Nwosu")

    await cal.end_role_assignment(db, member_id=member["id"],
                                  reason="left the company", actor=chika)
    await db.commit()

    # The row is still there, closed -- so a log from before today can still
    # say who the QC Officer was when it was written.
    row = (await db.execute(text(
        "SELECT ended_at, ended_reason FROM calendar_role_members"
        " WHERE id = CAST(:m AS uuid)"), {"m": member["id"]})).mappings().first()
    assert row is not None, "the assignment was deleted instead of closed"
    assert row["ended_at"] is not None
    assert row["ended_reason"] == "left the company"

    live = {r["name"]: r for r in await cal.roles_with_members(db)}
    assert [m["full_name"] for m in live["QC Officer"]["members"]] == ["Chika Obi"]


async def test_an_assignment_cannot_be_ended_twice(db, imported, people):
    roles = {r["name"]: r for r in await cal.roles_with_members(db)}
    member = roles["QC Officer"]["members"][0]
    await cal.end_role_assignment(db, member_id=member["id"], actor=people[0])
    await db.commit()

    with pytest.raises(ValueError) as exc:
        await cal.end_role_assignment(db, member_id=member["id"],
                                      actor=people[0])
    assert "already ended" in str(exc.value)
    await db.rollback()


async def test_emptying_a_role_puts_it_back_on_the_unassigned_list(
        db, imported):
    # Both holders have now been closed out, so the role is a vacancy again
    # and the warning at the top of the module must come back.
    unassigned = {r["name"]: r for r in await cal.unassigned_roles(db)}
    assert "QC Officer" in unassigned
    assert unassigned["QC Officer"]["leads_events"] == 38


async def test_assigning_and_ending_are_both_on_the_audit_trail(db, imported):
    actions = [r[0] for r in (await db.execute(text(
        "SELECT action FROM calendar_events_audit ORDER BY created_at"
    ))).all()]
    assert "role_assigned" in actions
    assert "role_assignment_ended" in actions


# ---------------------------------------------------------------------------
# The export
# ---------------------------------------------------------------------------

async def test_the_export_has_the_same_columns_as_the_seed_csv(db, imported):
    seed_csv = cal.DATA_DIR / "bonnesante_2027_events.csv"
    seed_header = next(csv.reader(io.StringIO(
        seed_csv.read_text(encoding="utf-8-sig"))))

    events = await cal.events_between(db, start=date(2027, 1, 1),
                                      end=date(2027, 1, 31))
    rows = list(csv.reader(io.StringIO(cal.events_csv(events))))

    # An export nobody can read back as a seed is a dead end. Not merely
    # "the same names somewhere": the seed's fourteen columns FIRST and in
    # the seed's order, with anything this application has added after them.
    assert rows[0][:len(seed_header)] == seed_header
    assert rows[0] == list(cal.SEED_CSV_COLUMNS) + list(cal.EXTRA_CSV_COLUMNS)
    assert len(rows) == len(events) + 1

    # And the renamed columns carry the values, rather than being present
    # and empty -- which is what a header-only check would have let through.
    first = dict(zip(rows[0], rows[1]))
    assert first["event_id"].startswith("BSM27-")
    assert first["date"] == str(events[0]["on_date"])
    assert first["lead"] == (events[0]["lead_role"] or "")
    assert first["participants"] == (events[0]["participant_roles"] or "")


async def test_the_export_spells_out_the_weekday(db, imported):
    events = await cal.events_between(db, start=date(2027, 1, 4),
                                      end=date(2027, 1, 4))
    rows = list(csv.DictReader(io.StringIO(cal.events_csv(events))))
    assert rows, "4 January 2027 is the first working day; it has events"
    # 4 January 2027 is a Monday. A weekday column that disagreed with its
    # own date would be how a Saturday event got signed off as a Tuesday.
    assert {r["weekday"] for r in rows} == {"Monday"}
    assert {r["date"] for r in rows} == {"2027-01-04"}


async def test_the_export_is_filtered_the_same_way_the_screen_is(db, imported):
    whole = await cal.events_between(db, start=date(2027, 1, 1),
                                     end=date(2027, 12, 31))
    outreach = await cal.events_between(db, start=date(2027, 1, 1),
                                        end=date(2027, 12, 31),
                                        category="Outreach")
    assert len(outreach) == 4
    assert len(whole) == 565
    rows = list(csv.DictReader(io.StringIO(cal.events_csv(outreach))))
    assert {r["category"] for r in rows} == {"Outreach"}
    assert {r["weekday"] for r in rows} == {"Saturday"}


async def test_an_empty_export_is_still_a_readable_file(db, imported):
    # A header and nothing else, rather than zero bytes: a spreadsheet opens
    # the first and reports the second as corrupt.
    body = cal.events_csv([])
    rows = list(csv.reader(io.StringIO(body)))
    assert len(rows) == 1
    assert rows[0] == list(cal.CSV_COLUMNS)


# ---------------------------------------------------------------------------
# The routines
# ---------------------------------------------------------------------------

async def test_the_daily_routines_are_rules_not_rows(db, imported):
    routines = await cal.daily_routines(db)
    assert len(routines) == 9
    # Nine things on every working day would be about 2,340 rows a year and
    # would bury the 565 events that are actually scheduled.
    dated = (await db.execute(text(
        "SELECT count(*) FROM calendar_events WHERE cadence = 'daily'"
    ))).scalar()
    assert dated == 0
    assert all(r["title"] for r in routines)
