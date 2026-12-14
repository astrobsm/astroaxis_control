"""Leaving is a recorded event, and the record of what happened survives it.

THE TEST THAT MATTERS
=====================
`test_a_dismissal_keeps_every_record_of_what_they_did` -- the instinct on a
theft is to erase the person. Their attendance and transactions are the
evidence of what was taken and the ledger is built from them; deleting them
erases the proof, not the loss.

`test_the_login_is_locked_in_the_same_breath` -- staff list and login are two
tables, and doing one while believing you did both is the whole risk on a
dismissal.
"""
from __future__ import annotations

import os
import uuid
from datetime import date, timedelta

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import staff_offboarding as svc

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "OFFB-"

SHARED = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL, full_name VARCHAR(255),
    role VARCHAR(64), is_active BOOLEAN NOT NULL DEFAULT TRUE,
    is_locked BOOLEAN NOT NULL DEFAULT FALSE
);
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_locked BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE staff ADD COLUMN IF NOT EXISTS position VARCHAR(120);
ALTER TABLE staff ADD COLUMN IF NOT EXISTS hire_date DATE;
ALTER TABLE staff ADD COLUMN IF NOT EXISTS clock_pin VARCHAR(4);
ALTER TABLE staff ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE payslips ADD COLUMN IF NOT EXISTS paid_at TIMESTAMPTZ;
CREATE TABLE IF NOT EXISTS attendance (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    staff_id UUID, clock_in TIMESTAMPTZ, status VARCHAR(32)
);
"""


def _apply(conn, name):
    import importlib.util
    from pathlib import Path
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / name
    spec = importlib.util.spec_from_file_location(
        f"mig_{uuid.uuid4().hex[:6]}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ctx = MigrationContext.configure(conn)
    with Operations.context(ctx):
        mod.upgrade()


@pytest_asyncio.fixture
async def db():
    seng = create_engine(TEST_DB.replace("+asyncpg", ""), future=True)
    with seng.connect() as c:
        c.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
        for stmt in SHARED.split(";"):
            if stmt.strip():
                c.execute(text(stmt))
        c.commit()
        _apply(c, "l2023456789k_payroll_automation.py")
        _apply(c, "m2023456789l_staff_offboarding.py")
        c.commit()
    seng.dispose()

    eng = create_async_engine(TEST_DB, future=True)
    maker = sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        await _clear(session)
        yield session
        await _clear(session)
    await eng.dispose()


async def _clear(session):
    await session.execute(text(
        f"""DELETE FROM attendance WHERE staff_id IN
                (SELECT id FROM staff WHERE employee_id LIKE '{MARK}%')"""))
    await session.execute(text(
        f"DELETE FROM staff WHERE employee_id LIKE '{MARK}%'"))
    await session.execute(text(
        f"DELETE FROM users WHERE email LIKE '{MARK}%'"))
    await session.commit()


class Actor:
    def __init__(self, name="Managing Director"):
        self.id = uuid.uuid4()
        self.full_name = name
        self.email = "md@t.test"
        self.role = "admin"


async def _person(db, first="EMMANUEL", last="ORDIA", *, with_login=True):
    sid = uuid.uuid4()
    await db.execute(text(
        """INSERT INTO staff (id, employee_id, first_name, last_name,
                              position, is_active, clock_pin, hire_date)
           VALUES (:i, :e, :f, :l, 'MARKETER', TRUE, :pin, CURRENT_DATE - 400)"""),
        {"i": str(sid), "e": f"{MARK}{uuid.uuid4().hex[:6].upper()}",
         "f": first, "l": last,
         "pin": f"{uuid.uuid4().int % 10000:04d}"})
    if with_login:
        await db.execute(text(
            """INSERT INTO users (email, full_name, role, is_active, is_locked)
               VALUES (:e, :n, 'marketer', TRUE, FALSE)"""),
            {"e": f"{MARK}{uuid.uuid4().hex[:6]}@t.test",
             "n": f"{first} {last}"})
    await db.commit()
    return sid


async def _attendance(db, staff_id, days=5):
    # The timestamp is worked out here rather than as `(:d || ' days')`:
    # asyncpg cannot deduce a type for a parameter used inside a cast like
    # that and refuses the statement outright.
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    for i in range(days):
        await db.execute(text(
            """INSERT INTO attendance (staff_id, clock_in, status)
               VALUES (:s, :t, 'completed')"""),
            {"s": str(staff_id), "t": now - timedelta(days=i + 1)})
    await db.commit()


# ---------------------------------------------------------------------------
# The record survives
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_dismissal_keeps_every_record_of_what_they_did(db):
    """The instinct on a theft is to erase the person. Their attendance and
    transactions are the evidence of what was taken."""
    sid = await _person(db)
    await _attendance(db, sid, days=7)

    await svc.terminate(
        db, staff_id=sid, category="DISMISSED",
        reason="Dismissed following investigation into theft of product.",
        actor=Actor())
    await db.commit()

    kept = (await db.execute(text(
        "SELECT COUNT(*) FROM attendance WHERE staff_id = :s"),
        {"s": str(sid)})).scalar()
    assert kept == 7, "the evidence was deleted along with the person"

    still_there = (await db.execute(text(
        "SELECT COUNT(*) FROM staff WHERE id = :s"), {"s": str(sid)})).scalar()
    assert still_there == 1, "the staff record itself was removed"


@pytest.mark.asyncio
async def test_the_login_is_locked_in_the_same_breath(db):
    """Two tables. Doing one and believing you did both is the whole risk."""
    sid = await _person(db, "YVONNE", "IJEOMAKA")

    result = await svc.terminate(
        db, staff_id=sid, category="DISMISSED",
        reason="Dismissed following investigation into theft of product.",
        actor=Actor())
    await db.commit()

    assert result["login"]["found"] is True
    row = (await db.execute(text(
        """SELECT is_active, is_locked FROM users
            WHERE lower(full_name) = 'yvonne ijeomaka'"""))).mappings().first()
    assert row["is_locked"] is True
    assert row["is_active"] is False


@pytest.mark.asyncio
async def test_no_login_found_does_not_look_like_a_locked_one(db):
    """Otherwise an account under a different name stays open unnoticed."""
    sid = await _person(db, "NO", "ACCOUNT", with_login=False)

    result = await svc.terminate(
        db, staff_id=sid, category="RESIGNED",
        reason="Resigned to take another position elsewhere.",
        actor=Actor())
    await db.commit()
    assert result["login"]["found"] is False
    assert "still open" in result["login"]["detail"]


# ---------------------------------------------------------------------------
# The record is complete, or it is not made
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_reason_is_required(db):
    sid = await _person(db)
    with pytest.raises(Exception) as err:
        await svc.terminate(db, staff_id=sid, category="DISMISSED",
                            reason="bad", actor=Actor())
    assert "in a sentence" in str(err.value)


@pytest.mark.asyncio
async def test_an_invented_category_is_refused(db):
    sid = await _person(db)
    with pytest.raises(Exception) as err:
        await svc.terminate(db, staff_id=sid, category="VANISHED",
                            reason="They simply stopped coming to work.",
                            actor=Actor())
    assert "Category must be one of" in str(err.value)


@pytest.mark.asyncio
async def test_somebody_cannot_leave_twice(db):
    sid = await _person(db)
    await svc.terminate(db, staff_id=sid, category="RESIGNED",
                        reason="Resigned to take another position.",
                        actor=Actor())
    await db.commit()
    with pytest.raises(Exception) as err:
        await svc.terminate(db, staff_id=sid, category="DISMISSED",
                            reason="Dismissed for theft of product.",
                            actor=Actor())
    assert "already left" in str(err.value)


@pytest.mark.asyncio
async def test_a_leaving_date_in_the_future_is_refused(db):
    sid = await _person(db)
    with pytest.raises(Exception) as err:
        await svc.terminate(
            db, staff_id=sid, category="RESIGNED",
            reason="Handed in notice, leaving at the end of next month.",
            actor=Actor(), on=date.today() + timedelta(days=30))
    assert "notice period" in str(err.value)


@pytest.mark.asyncio
async def test_the_database_refuses_a_half_made_termination(db):
    """A dismissal with no reason reads like a clerical error a year later."""
    sid = await _person(db)
    with pytest.raises(Exception) as err:
        await db.execute(text(
            "UPDATE staff SET terminated_on = CURRENT_DATE, is_active = FALSE "
            "WHERE id = :s"), {"s": str(sid)})
    await db.rollback()
    assert "CheckViolation" in str(err.value)


@pytest.mark.asyncio
async def test_somebody_who_has_left_cannot_be_active(db):
    sid = await _person(db)
    await svc.terminate(db, staff_id=sid, category="RESIGNED",
                        reason="Resigned to take another position.",
                        actor=Actor())
    await db.commit()
    with pytest.raises(Exception) as err:
        await db.execute(text(
            "UPDATE staff SET is_active = TRUE WHERE id = :s"),
            {"s": str(sid)})
    await db.rollback()
    assert "CheckViolation" in str(err.value)


# ---------------------------------------------------------------------------
# The archive
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_archive_shows_why_and_who_decided(db):
    sid = await _person(db)
    await _attendance(db, sid, days=3)
    await svc.terminate(
        db, staff_id=sid, category="DISMISSED",
        reason="Dismissed following investigation into theft of product.",
        actor=Actor("Managing Director"), rehire_eligible=False)
    await db.commit()

    rows = await svc.archive(db)
    mine = next(r for r in rows if r["staff_id"] == str(sid))
    assert mine["category"] == "DISMISSED"
    assert "theft" in mine["reason"]
    assert mine["recorded_by"] == "Managing Director"
    assert mine["rehire_eligible"] is False
    # Shown so nobody assumes the record was cleaned out.
    assert mine["attendance_records"] == 3
    assert mine["login_locked"] is True


@pytest.mark.asyncio
async def test_current_staff_are_not_in_the_archive(db):
    staying = await _person(db, "STILL", "HERE")
    leaving = await _person(db, "GONE", "ALREADY")
    await svc.terminate(db, staff_id=leaving, category="RESIGNED",
                        reason="Resigned to take another position.",
                        actor=Actor())
    await db.commit()

    ids = {r["staff_id"] for r in await svc.archive(db)}
    assert str(leaving) in ids
    assert str(staying) not in ids


@pytest.mark.asyncio
async def test_the_archive_can_be_narrowed_to_dismissals(db):
    a = await _person(db, "ONE", "RESIGNED")
    b = await _person(db, "TWO", "DISMISSED")
    await svc.terminate(db, staff_id=a, category="RESIGNED",
                        reason="Resigned to take another position.",
                        actor=Actor())
    await svc.terminate(db, staff_id=b, category="DISMISSED",
                        reason="Dismissed following theft investigation.",
                        actor=Actor())
    await db.commit()

    ids = {r["staff_id"] for r in await svc.archive(db, category="DISMISSED")}
    assert str(b) in ids and str(a) not in ids

async def _login(db, full_name, email=None):
    await db.execute(text(
        """INSERT INTO users (email, full_name, role, is_active, is_locked)
           VALUES (:e, :n, 'sales_staff', TRUE, FALSE)"""),
        {"e": email or f"{MARK}{uuid.uuid4().hex[:6]}@t.test", "n": full_name})
    await db.commit()


# ---------------------------------------------------------------------------
# Matching a person to their login
# ---------------------------------------------------------------------------
# Both of the first two people this was used on were missed by an exact name
# comparison, and a dismissal that leaves the account open is the failure that
# matters. These are the two spellings that actually occurred.

@pytest.mark.asyncio
async def test_a_reversed_name_still_finds_the_account(db):
    """Staff record "EMMANUEL ORDIA", login "Ordia Emmanuel"."""
    sid = await _person(db, "EMMANUEL", "ORDIA", with_login=False)
    await _login(db, "Ordia Emmanuel")

    result = await svc.terminate(
        db, staff_id=sid, category="DISMISSED",
        reason="Dismissed following investigation into theft.", actor=Actor())
    await db.commit()
    assert result["login"]["locked"] is True


@pytest.mark.asyncio
async def test_an_extra_surname_still_finds_the_account(db):
    """Staff record "YVONNE IJEOMAKA", login "Yvonne ijeomaka Nnaji"."""
    sid = await _person(db, "YVONNE", "IJEOMAKA", with_login=False)
    await _login(db, "Yvonne ijeomaka Nnaji")

    result = await svc.terminate(
        db, staff_id=sid, category="DISMISSED",
        reason="Dismissed following investigation into theft.", actor=Actor())
    await db.commit()
    assert result["login"]["locked"] is True
    row = (await db.execute(text(
        "SELECT is_locked, is_active FROM users WHERE full_name = :n"),
        {"n": "Yvonne ijeomaka Nnaji"})).mappings().first()
    assert row["is_locked"] is True and row["is_active"] is False


@pytest.mark.asyncio
async def test_a_shared_first_name_alone_is_not_a_match(db):
    """Otherwise dismissing one Yvonne locks out every Yvonne."""
    sid = await _person(db, "YVONNE", "IJEOMAKA", with_login=False)
    await _login(db, "Yvonne Someone Else")

    result = await svc.terminate(
        db, staff_id=sid, category="RESIGNED",
        reason="Resigned to take another position.", actor=Actor())
    await db.commit()
    assert result["login"]["found"] is False


@pytest.mark.asyncio
async def test_two_matching_accounts_lock_neither(db):
    """Guessing either shuts out a colleague or leaves the dismissed one in."""
    sid = await _person(db, "AMAKA", "OBI", with_login=False)
    await _login(db, "Amaka Obi")
    await _login(db, "Amaka Obi Nwosu")

    result = await svc.terminate(
        db, staff_id=sid, category="DISMISSED",
        reason="Dismissed following investigation into theft.", actor=Actor())
    await db.commit()
    assert result["login"].get("ambiguous") is True
    assert result["login"]["locked"] is False
    still_open = (await db.execute(text(
        "SELECT COUNT(*) FROM users WHERE full_name LIKE 'Amaka Obi%' "
        "AND is_locked = FALSE"))).scalar()
    assert still_open == 2, "it guessed instead of asking"
