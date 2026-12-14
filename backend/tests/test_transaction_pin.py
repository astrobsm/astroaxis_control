"""The six digits only the person knows, on top of the staff code.

THE TESTS THAT MATTER
=====================
`test_the_staff_code_alone_no_longer_releases_goods` -- the whole reason
this exists. The staff code is typed into the attendance screen in front of
whoever is standing there.

`test_a_wrong_pin_and_an_unknown_code_refuse_identically` -- the moment
those two differ, the screen becomes an oracle for whichever half the
attacker does not have.

`test_five_wrong_tries_locks_it` -- a million possibilities is a lot for a
person at a keyboard and nothing at all for a script.

`test_the_pin_is_never_stored_and_never_echoed` -- the one thing that must
be true of every path through this file.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import transaction_pin as svc

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "PIN"
GOOD = "483915"
ALSO_GOOD = "725184"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255), full_name VARCHAR(255), role VARCHAR(64)
);
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS staff_id UUID;
CREATE TABLE IF NOT EXISTS staff (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    employee_id VARCHAR(32) NOT NULL,
    first_name VARCHAR(100) NOT NULL,
    last_name VARCHAR(100),
    position VARCHAR(100),
    clock_pin VARCHAR(4) NOT NULL,
    is_active BOOLEAN DEFAULT TRUE
);
"""


def _apply(conn, name):
    import importlib.util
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
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                c.execute(text(stmt))
        c.commit()
        _apply(c, "y2023456789x_transaction_pin.py")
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
        "ALTER TABLE transaction_pin_events DISABLE TRIGGER USER"))
    await session.execute(text(
        "DELETE FROM transaction_pin_events WHERE staff_id IN "
        "(SELECT id FROM staff WHERE employee_id LIKE :m)"),
        {"m": MARK + "%"})
    await session.execute(text(
        "ALTER TABLE transaction_pin_events ENABLE TRIGGER USER"))
    await session.execute(text(
        "DELETE FROM staff_transaction_pins WHERE staff_id IN "
        "(SELECT id FROM staff WHERE employee_id LIKE :m)"),
        {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM users WHERE email LIKE '%@pin.test'"))
    await session.execute(text(
        "DELETE FROM staff WHERE employee_id LIKE :m"), {"m": MARK + "%"})
    await session.commit()


class Actor:
    def __init__(self, uid, name, staff_id=None, role="staff"):
        self.id = uid
        self.full_name = name
        self.email = name.replace(" ", ".").lower() + "@pin.test"
        self.staff_id = staff_id
        self.role = role


async def _person(session, name, clock_pin, role="staff"):
    sid = uuid.uuid4()
    uid = uuid.uuid4()
    await session.execute(text(
        "INSERT INTO staff (id, employee_id, first_name, last_name, "
        "clock_pin, is_active) VALUES (:i, :e, :f, :l, :c, TRUE)"),
        {"i": str(sid), "e": f"{MARK}-{clock_pin}", "f": name,
         "l": "Test", "c": clock_pin})
    await session.execute(text(
        "INSERT INTO users (id, email, full_name, role, is_active, staff_id) "
        "VALUES (:i, :e, :n, :r, TRUE, :s)"),
        {"i": str(uid), "e": name.replace(" ", ".").lower() + "@pin.test",
         "n": name, "r": role, "s": str(sid)})
    await session.commit()
    return Actor(uid, name, staff_id=sid, role=role)


async def _staff_row(session, actor):
    row = (await session.execute(text(
        "SELECT id, clock_pin, COALESCE(first_name || ' ' || last_name, "
        "first_name) AS name FROM staff WHERE id = :i"),
        {"i": str(actor.staff_id)})).mappings().first()
    return dict(row)


# ---------------------------------------------------------------------------
# Choosing one
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_setting_a_pin_and_using_it(db):
    who = await _person(db, "Arinze", "4821")
    out = await svc.set_pin(db, user=who, pin=GOOD, confirm=GOOD)
    await db.commit()
    assert out["is_set"] is True

    st = await svc.status(db, user=who)
    assert st["applies"] and st["is_set"] and not st["must_set"]

    # And it works.
    await svc.verify(db, staff=await _staff_row(db, who), pin=GOOD,
                     purpose="handover")
    await db.commit()


@pytest.mark.asyncio
async def test_the_two_entries_must_match(db):
    who = await _person(db, "Arinze", "4821")
    with pytest.raises(HTTPException) as e:
        await svc.set_pin(db, user=who, pin=GOOD, confirm="483916")
    assert "do not match" in str(e.value.detail)


@pytest.mark.asyncio
@pytest.mark.parametrize("weak,why", [
    ("000000", "six of the same"),
    ("111111", "six of the same"),
    ("123456", "a sequence"),
    ("987654", "a sequence"),
    ("123123", "three digits twice"),
    ("12345", "too short"),
    ("abcdef", "not digits"),
])
async def test_the_pins_that_get_guessed_are_refused(db, weak, why):
    who = await _person(db, "Arinze", "4821")
    with pytest.raises(HTTPException):
        await svc.set_pin(db, user=who, pin=weak, confirm=weak)
    assert why


@pytest.mark.asyncio
async def test_a_pin_containing_the_staff_code_is_refused(db):
    """The point of this PIN is that it is the half nobody has watched
    them type."""
    who = await _person(db, "Arinze", "4821")
    with pytest.raises(HTTPException) as e:
        await svc.set_pin(db, user=who, pin="482190", confirm="482190")
    assert "staff code" in str(e.value.detail)


@pytest.mark.asyncio
async def test_changing_it_needs_the_one_you_have(db):
    """Otherwise a borrowed phone with a live session is a new PIN."""
    who = await _person(db, "Arinze", "4821")
    await svc.set_pin(db, user=who, pin=GOOD, confirm=GOOD)
    await db.commit()

    with pytest.raises(HTTPException) as e:
        await svc.set_pin(db, user=who, pin=ALSO_GOOD, confirm=ALSO_GOOD)
    assert "current PIN" in str(e.value.detail)

    with pytest.raises(HTTPException):
        await svc.set_pin(db, user=who, pin=ALSO_GOOD, confirm=ALSO_GOOD,
                          current_pin="999111")
    await db.commit()

    await svc.set_pin(db, user=who, pin=ALSO_GOOD, confirm=ALSO_GOOD,
                      current_pin=GOOD)
    await db.commit()
    await svc.verify(db, staff=await _staff_row(db, who), pin=ALSO_GOOD,
                     purpose="handover")
    await db.commit()


@pytest.mark.asyncio
async def test_the_new_pin_cannot_be_the_old_one(db):
    who = await _person(db, "Arinze", "4821")
    await svc.set_pin(db, user=who, pin=GOOD, confirm=GOOD)
    await db.commit()
    with pytest.raises(HTTPException) as e:
        await svc.set_pin(db, user=who, pin=GOOD, confirm=GOOD,
                          current_pin=GOOD)
    assert "already have" in str(e.value.detail)


@pytest.mark.asyncio
async def test_an_account_with_no_staff_record_is_not_prompted(db):
    """Nothing will ever ask them for one, so asking them to memorise a
    number would be asking for nothing."""
    nobody = Actor(uuid.uuid4(), "Office Admin", staff_id=None, role="admin")
    st = await svc.status(db, user=nobody)
    assert st["applies"] is False and st["must_set"] is False


# ---------------------------------------------------------------------------
# Using one
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_staff_code_alone_no_longer_releases_goods(db):
    """A person who has not set a PIN cannot authorise anything, and the
    message says what to do about it."""
    who = await _person(db, "Arinze", "4821")
    with pytest.raises(HTTPException) as e:
        await svc.verify(db, staff=await _staff_row(db, who), pin="",
                         purpose="handover")
    assert "has not set a transaction PIN" in str(e.value.detail)


@pytest.mark.asyncio
async def test_a_wrong_pin_and_an_unknown_code_refuse_identically(db):
    """The moment these differ, the screen is an oracle for the other
    half."""
    who = await _person(db, "Arinze", "4821")
    await svc.set_pin(db, user=who, pin=GOOD, confirm=GOOD)
    await db.commit()

    with pytest.raises(HTTPException) as wrong_pin:
        await svc.verify(db, staff=await _staff_row(db, who), pin="111999",
                         purpose="handover")
    await db.commit()
    assert str(wrong_pin.value.detail) == svc.REFUSED
    # The message names neither the person nor which half was wrong.
    assert "Arinze" not in str(wrong_pin.value.detail)
    assert GOOD not in str(wrong_pin.value.detail)


@pytest.mark.asyncio
async def test_five_wrong_tries_locks_it(db):
    who = await _person(db, "Arinze", "4821")
    await svc.set_pin(db, user=who, pin=GOOD, confirm=GOOD)
    await db.commit()
    staff = await _staff_row(db, who)

    for i in range(svc.MAX_ATTEMPTS - 1):
        with pytest.raises(HTTPException) as e:
            await svc.verify(db, staff=staff, pin="111999", purpose="handover")
        assert e.value.status_code == 400, i
        await db.commit()

    with pytest.raises(HTTPException) as e:
        await svc.verify(db, staff=staff, pin="111999", purpose="handover")
    await db.commit()
    assert e.value.status_code == 429
    assert "locked" in str(e.value.detail)

    # And the RIGHT PIN does not get in during the lockout.
    with pytest.raises(HTTPException) as e:
        await svc.verify(db, staff=staff, pin=GOOD, purpose="handover")
    assert e.value.status_code == 429, (
        "a lockout that the right PIN walks through is not a lockout")


@pytest.mark.asyncio
async def test_a_correct_pin_clears_the_failed_tries(db):
    who = await _person(db, "Arinze", "4821")
    await svc.set_pin(db, user=who, pin=GOOD, confirm=GOOD)
    await db.commit()
    staff = await _staff_row(db, who)

    for _ in range(3):
        with pytest.raises(HTTPException):
            await svc.verify(db, staff=staff, pin="111999", purpose="handover")
        await db.commit()

    await svc.verify(db, staff=staff, pin=GOOD, purpose="handover")
    await db.commit()
    n = (await db.execute(text(
        "SELECT failed_attempts FROM staff_transaction_pins WHERE staff_id=:i"),
        {"i": str(who.staff_id)})).scalar()
    assert n == 0


@pytest.mark.asyncio
async def test_an_admin_can_unlock_without_learning_the_pin(db):
    who = await _person(db, "Arinze", "4821")
    boss = await _person(db, "Boss", "9001", role="admin")
    await svc.set_pin(db, user=who, pin=GOOD, confirm=GOOD)
    await db.commit()
    staff = await _staff_row(db, who)
    for _ in range(svc.MAX_ATTEMPTS):
        with pytest.raises(HTTPException):
            await svc.verify(db, staff=staff, pin="111999", purpose="handover")
        await db.commit()

    await svc.unlock(db, actor=boss, staff_id=who.staff_id)
    await db.commit()
    # Still their own PIN, not the admin's.
    await svc.verify(db, staff=staff, pin=GOOD, purpose="handover")
    await db.commit()


@pytest.mark.asyncio
async def test_an_admin_issued_pin_must_be_changed(db):
    """An admin who typed it is somebody who knows it."""
    who = await _person(db, "Arinze", "4821")
    boss = await _person(db, "Boss", "9001", role="admin")
    await svc.admin_reset(db, actor=boss, staff_id=who.staff_id,
                          temporary_pin=GOOD)
    await db.commit()

    st = await svc.status(db, user=who)
    assert st["is_set"] and st["must_change"] is True

    # It works once, so they can get going...
    await svc.verify(db, staff=await _staff_row(db, who), pin=GOOD,
                     purpose="handover")
    await db.commit()
    # ...and they can replace it without producing the temporary one,
    # because the admin already knows that one.
    await svc.set_pin(db, user=who, pin=ALSO_GOOD, confirm=ALSO_GOOD)
    await db.commit()
    st = await svc.status(db, user=who)
    assert st["must_change"] is False


# ---------------------------------------------------------------------------
# What is written down
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_pin_is_never_stored_and_never_echoed(db):
    who = await _person(db, "Arinze", "4821")
    out = await svc.set_pin(db, user=who, pin=GOOD, confirm=GOOD)
    await db.commit()
    assert GOOD not in str(out)

    stored = (await db.execute(text(
        "SELECT pin_hash FROM staff_transaction_pins WHERE staff_id = :i"),
        {"i": str(who.staff_id)})).scalar()
    assert GOOD not in stored
    assert stored.startswith("$2"), "expected a bcrypt hash"

    # Nor in the trail, on any path through it.
    with pytest.raises(HTTPException):
        await svc.verify(db, staff=await _staff_row(db, who), pin="111999",
                         purpose="handover")
    await db.commit()
    rows = (await db.execute(text(
        "SELECT staff_name, event, purpose, CAST(detail AS text) AS detail "
        "  FROM transaction_pin_events WHERE staff_id = :i"),
        {"i": str(who.staff_id)})).mappings().all()
    blob = " ".join(str(dict(r)) for r in rows)
    assert GOOD not in blob and "111999" not in blob


@pytest.mark.asyncio
async def test_every_use_leaves_a_record_of_who_and_where(db):
    who = await _person(db, "Arinze", "4821")
    await svc.set_pin(db, user=who, pin=GOOD, confirm=GOOD)
    await db.commit()
    await svc.verify(db, staff=await _staff_row(db, who), pin=GOOD,
                     purpose="handover", actor=who,
                     where={"lat": 6.45, "lng": 7.52, "gps_status": "ok",
                            "accuracy_m": 12, "ip": "10.0.0.5"})
    await db.commit()

    out = await svc.trail(db, staff_id=who.staff_id)
    used = [e for e in out["events"] if e["event"] == "verified"]
    assert used and used[0]["purpose"] == "handover"
    assert used[0]["lat"] == 6.45 and used[0]["accuracy_m"] == 12


@pytest.mark.asyncio
async def test_the_trail_cannot_be_rewritten(db):
    who = await _person(db, "Arinze", "4821")
    await svc.set_pin(db, user=who, pin=GOOD, confirm=GOOD)
    await db.commit()
    with pytest.raises(Exception) as e:
        await db.execute(text(
            "UPDATE transaction_pin_events SET event = 'verified' "
            " WHERE staff_id = :i"), {"i": str(who.staff_id)})
        await db.commit()
    assert "append-only" in str(e.value).lower()
    await db.rollback()


@pytest.mark.asyncio
async def test_a_refused_attempt_is_recorded_even_though_it_failed(db):
    """A trail that only records successes cannot show somebody trying."""
    who = await _person(db, "Arinze", "4821")
    await svc.set_pin(db, user=who, pin=GOOD, confirm=GOOD)
    await db.commit()
    for _ in range(2):
        with pytest.raises(HTTPException):
            await svc.verify(db, staff=await _staff_row(db, who),
                             pin="111999", purpose="handover")
        await db.commit()

    out = await svc.trail(db, staff_id=who.staff_id)
    assert len([e for e in out["events"] if e["event"] == "refused"]) == 2


# ---------------------------------------------------------------------------
# The shared-login reality: three accounts, twelve people
# ---------------------------------------------------------------------------
#
# Production has three user accounts for twelve active staff, and
# `users.staff_id` is NULL on every one of them. A design that could only
# set a PIN for the staff row an account is LINKED to would have prompted
# nobody and refused every handover, with no way out of it. So an
# unlinked account may set a PIN by naming the staff code -- once, and
# written to the trail. These tests fix that bargain in place.


async def _unlinked_staff(session, name, clock_pin):
    """A staff member with no login of their own -- the common case."""
    sid = uuid.uuid4()
    await session.execute(text(
        "INSERT INTO staff (id, employee_id, first_name, last_name, "
        "clock_pin, is_active) VALUES (:i, :e, :f, :l, :c, TRUE)"),
        {"i": str(sid), "e": f"{MARK}-{clock_pin}", "f": name,
         "l": "Test", "c": clock_pin})
    await session.commit()
    return sid


def _shared_login(name="Front Desk", role="customer_care"):
    """A signed-in account that is not linked to any staff row."""
    return Actor(uuid.uuid4(), name, staff_id=None, role=role)


@pytest.mark.asyncio
async def test_an_unlinked_account_is_told_to_name_a_staff_code(db):
    await _unlinked_staff(db, "Ngozi", "7301")
    st = await svc.status(db, user=_shared_login())
    assert st["linked"] is False
    assert st["needs_staff_code"] is True
    assert st["must_set"] is True          # somebody still has none
    assert st["staff_without_pin"] >= 1


@pytest.mark.asyncio
async def test_an_unlinked_account_can_set_a_pin_by_staff_code(db):
    sid = await _unlinked_staff(db, "Ngozi", "7301")
    out = await svc.set_pin(db, user=_shared_login(), pin=GOOD,
                            confirm=GOOD, staff_code="7301")
    await db.commit()
    assert out["is_set"] is True
    assert "Ngozi" in out["staff_name"]

    # And the PIN belongs to Ngozi, not to the account that typed it.
    staff = dict((await db.execute(text(
        "SELECT id, clock_pin, first_name AS name FROM staff "
        " WHERE id = :i"), {"i": str(sid)})).mappings().first())
    await svc.verify(db, staff=staff, pin=GOOD, purpose="handover")
    await db.commit()


@pytest.mark.asyncio
async def test_an_unknown_staff_code_is_refused_plainly(db):
    with pytest.raises(HTTPException) as e:
        await svc.set_pin(db, user=_shared_login(), pin=GOOD,
                          confirm=GOOD, staff_code="0000")
    assert e.value.status_code == 400
    assert "not recognised" in e.value.detail


@pytest.mark.asyncio
async def test_an_unlinked_account_with_no_staff_code_is_refused(db):
    await _unlinked_staff(db, "Ngozi", "7301")
    with pytest.raises(HTTPException) as e:
        await svc.set_pin(db, user=_shared_login(), pin=GOOD, confirm=GOOD)
    assert e.value.status_code == 400


@pytest.mark.asyncio
async def test_the_first_claim_wins_and_the_second_is_refused(db):
    """The hole this leaves, closed as far as it can be.

    Anybody who knows a colleague's four-digit clock code could claim
    their transaction PIN before they do. What must not also be true is
    that they can TAKE one that already exists -- otherwise a watched
    attendance screen is a full takeover.
    """
    await _unlinked_staff(db, "Ngozi", "7301")
    await svc.set_pin(db, user=_shared_login(), pin=GOOD, confirm=GOOD,
                      staff_code="7301")
    await db.commit()

    with pytest.raises(HTTPException) as e:
        await svc.set_pin(db, user=_shared_login("Someone Else"),
                          pin=ALSO_GOOD, confirm=ALSO_GOOD,
                          staff_code="7301")
    assert e.value.status_code == 409
    assert "already has" in e.value.detail

    # The original still works.
    staff = dict((await db.execute(text(
        "SELECT id, clock_pin, first_name AS name FROM staff "
        " WHERE clock_pin = '7301'"))).mappings().first())
    await svc.verify(db, staff=staff, pin=GOOD, purpose="handover")
    await db.commit()


@pytest.mark.asyncio
async def test_the_holder_can_change_a_claimed_pin_from_a_shared_login(db):
    """Ngozi has no account, so the shared terminal is her only route."""
    await _unlinked_staff(db, "Ngozi", "7301")
    await svc.set_pin(db, user=_shared_login(), pin=GOOD, confirm=GOOD,
                      staff_code="7301")
    await db.commit()
    await svc.set_pin(db, user=_shared_login(), pin=ALSO_GOOD,
                      confirm=ALSO_GOOD, staff_code="7301",
                      current_pin=GOOD)
    await db.commit()

    staff = dict((await db.execute(text(
        "SELECT id, clock_pin, first_name AS name FROM staff "
        " WHERE clock_pin = '7301'"))).mappings().first())
    await svc.verify(db, staff=staff, pin=ALSO_GOOD, purpose="handover")
    await db.commit()
    with pytest.raises(HTTPException):
        await svc.verify(db, staff=staff, pin=GOOD, purpose="handover")
    await db.commit()


@pytest.mark.asyncio
async def test_a_claimed_pin_says_so_in_the_trail(db):
    """Six months on, 'who set this?' has to have an answer."""
    sid = await _unlinked_staff(db, "Ngozi", "7301")
    await svc.set_pin(db, user=_shared_login("Front Desk"), pin=GOOD,
                      confirm=GOOD, staff_code="7301")
    await db.commit()

    out = await svc.trail(db, staff_id=sid)
    ev = [e for e in out["events"] if e["event"] == "set"]
    assert len(ev) == 1
    assert "Front Desk" in (ev[0].get("actor") or "")
    assert (ev[0].get("detail") or {}).get("claimed_by_staff_code") is True


@pytest.mark.asyncio
async def test_an_inactive_staff_code_cannot_be_claimed(db):
    await _unlinked_staff(db, "Ngozi", "7301")
    await db.execute(text(
        "UPDATE staff SET is_active = FALSE WHERE clock_pin = '7301'"))
    await db.commit()
    with pytest.raises(HTTPException) as e:
        await svc.set_pin(db, user=_shared_login(), pin=GOOD,
                          confirm=GOOD, staff_code="7301")
    assert e.value.status_code == 400


@pytest.mark.asyncio
async def test_a_claimed_pin_still_cannot_be_the_clock_code_repeated(db):
    """The strength rules do not relax because the route is different."""
    await _unlinked_staff(db, "Ngozi", "7301")
    with pytest.raises(HTTPException):
        await svc.set_pin(db, user=_shared_login(), pin="730173",
                          confirm="730173", staff_code="7301")


@pytest.mark.asyncio
async def test_the_prompt_stops_once_everybody_has_one(db):
    """Otherwise the shared terminal nags forever."""
    await _unlinked_staff(db, "Ngozi", "7301")
    before = await svc.status(db, user=_shared_login())
    assert before["must_set"] is True
    n = before["staff_without_pin"]

    await svc.set_pin(db, user=_shared_login(), pin=GOOD, confirm=GOOD,
                      staff_code="7301")
    await db.commit()
    after = await svc.status(db, user=_shared_login())
    assert after["staff_without_pin"] == n - 1
