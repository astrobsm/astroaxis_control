"""Duties given out, requests sent up, and what people said about both.

THE TESTS THAT MATTER
=====================
`test_a_request_lands_unassigned_on_the_queue` -- the whole point of the
admin's queue is that unassigned work is visible as unassigned.

`test_the_person_who_raised_it_sees_who_was_assigned` -- the thing the
requester actually wants to know.

`test_an_update_cannot_be_rewritten` -- an excuse filed on Monday must not be
editable on Friday when the work turns out late.

`test_done_needs_saying_what_was_done` -- "done" on its own tells the next
person nothing.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.services import work as svc

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "WORK-"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255), full_name VARCHAR(255), role VARCHAR(64)
);
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS department VARCHAR(120);
ALTER TABLE users ADD COLUMN IF NOT EXISTS staff_id UUID;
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
        for stmt in SCHEMA.split(";"):
            if stmt.strip():
                c.execute(text(stmt))
        c.commit()
        _apply(c, "w2023456789v_tasks_and_requests.py")
        c.commit()
        _apply(c, "x2023456789w_work_geo_and_performance.py")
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
    # work_updates is append-only by trigger. The guard comes off only to
    # clear this file's rows, and straight back on.
    await session.execute(text(
        "ALTER TABLE work_updates DISABLE TRIGGER USER"))
    await session.execute(text(
        "DELETE FROM work_updates WHERE work_item_id IN "
        "(SELECT id FROM work_items WHERE title LIKE :m)"), {"m": MARK + "%"})
    await session.execute(text(
        "ALTER TABLE work_updates ENABLE TRIGGER USER"))
    await session.execute(text(
        "DELETE FROM work_items WHERE title LIKE :m"), {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM users WHERE email LIKE '%@work.test'"))
    await session.commit()


class Actor:
    def __init__(self, uid, name, role="staff"):
        self.id = uid
        self.full_name = name
        self.email = name.replace(" ", ".").lower() + "@work.test"
        self.role = role


async def _user(session, name, role="staff"):
    uid = uuid.uuid4()
    await session.execute(text(
        "INSERT INTO users (id, email, full_name, role, is_active) "
        "VALUES (:i, :e, :n, :r, TRUE)"),
        {"i": str(uid), "e": name.replace(" ", ".").lower() + "@work.test",
         "n": name, "r": role})
    await session.commit()
    return Actor(uid, name, role)


# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_task_assigned_shows_up_for_that_person(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    await svc.create(db, actor=boss, title=MARK + "Clean Tank A",
                     assigned_to=hand.id, priority="high")
    await db.commit()

    out = await svc.mine(db, user_id=hand.id)
    assert out["count"] == 1
    assert out["items"][0]["title"] == MARK + "Clean Tank A"
    assert out["items"][0]["assigned_to_name"] == "Arinze"

    # And not for anybody else.
    assert (await svc.mine(db, user_id=boss.id))["count"] == 0


@pytest.mark.asyncio
async def test_a_request_lands_unassigned_on_the_queue(db):
    staff = await _user(db, "Ijeoma")
    r = await svc.create(db, actor=staff, origin="request",
                         title=MARK + "Need a new label printer")
    await db.commit()
    assert r["assigned_to"] is None

    waiting = await svc.board(db, unassigned=True)
    assert MARK + "Need a new label printer" in [
        i["title"] for i in waiting["items"]], (
        "a request nobody can see is a request nobody will do")


@pytest.mark.asyncio
async def test_the_person_who_raised_it_sees_who_was_assigned(db):
    boss = await _user(db, "Boss", "admin")
    staff = await _user(db, "Ijeoma")
    tech = await _user(db, "Arinze")

    made = await svc.create(db, actor=staff, origin="request",
                            title=MARK + "Printer is jammed")
    await db.commit()
    await svc.assign(db, work_item_id=made["id"], actor=boss,
                     assigned_to=tech.id)
    await db.commit()

    out = await svc.raised_by_me(db, user_id=staff.id)
    assert out["items"][0]["assigned_to_name"] == "Arinze", (
        "the requester's question is 'who is dealing with it'")


@pytest.mark.asyncio
async def test_priority_and_due_date_order_the_list(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    soon = datetime.now(timezone.utc) + timedelta(days=1)
    for title, prio in ((MARK + "Low thing", "low"),
                        (MARK + "Urgent thing", "urgent"),
                        (MARK + "Normal thing", "normal")):
        await svc.create(db, actor=boss, title=title, assigned_to=hand.id,
                         priority=prio, due_at=soon)
    await db.commit()
    titles = [i["title"] for i in (await svc.mine(db, user_id=hand.id))["items"]]
    assert titles[0] == MARK + "Urgent thing", (
        "urgent work at the bottom of the list is urgent work nobody does")


@pytest.mark.asyncio
async def test_reporting_progress_starts_the_task(db):
    """Asking somebody to press 'start' then 'update' is a step that exists
    only to satisfy the software."""
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Fix sealer",
                            assigned_to=hand.id)
    await db.commit()

    await svc.add_update(db, work_item_id=made["id"], actor=hand,
                         body="Opened it up, the element is burnt", percent=40)
    await db.commit()
    d = await svc.detail(db, work_item_id=made["id"])
    assert d["item"]["status"] == "in_progress"
    assert d["updates"][-1]["percent"] == 40


@pytest.mark.asyncio
async def test_done_needs_saying_what_was_done(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Count the gauze",
                            assigned_to=hand.id)
    await db.commit()
    with pytest.raises(HTTPException) as e:
        await svc.set_status(db, work_item_id=made["id"], actor=hand,
                             status="done", note="")
    assert "what was done" in str(e.value.detail)

    r = await svc.set_status(db, work_item_id=made["id"], actor=hand,
                             status="done",
                             note="Counted 42 rolls, matches the app")
    await db.commit()
    assert r["status"] == "done"
    d = await svc.detail(db, work_item_id=made["id"])
    assert d["item"]["completed_at"], "finished work must say when"
    assert d["item"]["closed_by_name"] == "Arinze"


@pytest.mark.asyncio
async def test_blocked_needs_a_reason(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Seal the pouches",
                            assigned_to=hand.id)
    await db.commit()
    with pytest.raises(HTTPException):
        await svc.set_status(db, work_item_id=made["id"], actor=hand,
                             status="blocked", note="no")
    await svc.set_status(db, work_item_id=made["id"], actor=hand,
                         status="blocked",
                         note="Waiting on pouches from the store")
    await db.commit()
    d = await svc.detail(db, work_item_id=made["id"])
    assert d["item"]["status"] == "blocked"


@pytest.mark.asyncio
async def test_an_update_cannot_be_rewritten(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Weigh the wax",
                            assigned_to=hand.id)
    await db.commit()
    await svc.add_update(db, work_item_id=made["id"], actor=hand,
                         body="Started this morning")
    await db.commit()

    with pytest.raises(Exception) as e:
        await db.execute(text(
            "UPDATE work_updates SET body = 'something else' "
            " WHERE work_item_id = :i"), {"i": made["id"]})
        await db.commit()
    assert "append-only" in str(e.value).lower()
    await db.rollback()


@pytest.mark.asyncio
async def test_an_update_cannot_be_deleted_either(db):
    """Rewriting the record by removing a line from it is still rewriting
    the record."""
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Count the drums",
                            assigned_to=hand.id)
    await svc.add_update(db, work_item_id=made["id"], actor=hand,
                         body="Two drums short")
    await db.commit()

    with pytest.raises(Exception) as e:
        await db.execute(text(
            "DELETE FROM work_updates WHERE work_item_id = :i"),
            {"i": made["id"]})
        await db.commit()
    assert "append-only" in str(e.value).lower()
    await db.rollback()


@pytest.mark.asyncio
async def test_the_log_reads_in_the_order_it_happened(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Service the mixer",
                            assigned_to=hand.id)
    await svc.add_update(db, work_item_id=made["id"], actor=hand, body="One")
    await svc.add_update(db, work_item_id=made["id"], actor=hand, body="Two")
    await svc.set_status(db, work_item_id=made["id"], actor=hand,
                         status="done", note="Serviced and tested")
    await db.commit()
    d = await svc.detail(db, work_item_id=made["id"])
    bodies = [u["body"] for u in d["updates"]]
    assert bodies[1] == "One" and bodies[2] == "Two"
    assert d["updates"][-1]["kind"] == "completed"


@pytest.mark.asyncio
async def test_reassigning_names_both_people(db):
    boss = await _user(db, "Boss", "admin")
    a = await _user(db, "Arinze")
    b = await _user(db, "Ijeoma")
    made = await svc.create(db, actor=boss, title=MARK + "Deliver to UNTH",
                            assigned_to=a.id)
    await db.commit()
    r = await svc.assign(db, work_item_id=made["id"], actor=boss,
                         assigned_to=b.id)
    await db.commit()
    assert r["previously"] == "Arinze" and r["assigned_to"] == "Ijeoma"
    assert (await svc.mine(db, user_id=a.id))["count"] == 0
    assert (await svc.mine(db, user_id=b.id))["count"] == 1


@pytest.mark.asyncio
async def test_done_work_leaves_the_open_list(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Sweep the store",
                            assigned_to=hand.id)
    await svc.set_status(db, work_item_id=made["id"], actor=hand,
                         status="done", note="Swept and mopped")
    await db.commit()
    assert (await svc.mine(db, user_id=hand.id))["count"] == 0
    assert (await svc.mine(db, user_id=hand.id,
                           include_done=True))["count"] == 1


@pytest.mark.asyncio
async def test_work_can_be_reopened(db):
    """Work is sometimes reported done and is not."""
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Label the racks",
                            assigned_to=hand.id)
    await svc.set_status(db, work_item_id=made["id"], actor=hand,
                         status="done", note="Labelled")
    await db.commit()
    await svc.set_status(db, work_item_id=made["id"], actor=boss,
                         status="open", note="Three racks still bare")
    await db.commit()
    d = await svc.detail(db, work_item_id=made["id"])
    assert d["item"]["status"] == "open"
    assert d["updates"][-1]["kind"] == "reopened"


@pytest.mark.asyncio
async def test_an_overdue_task_is_flagged(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    await svc.create(db, actor=boss, title=MARK + "Late job",
                     assigned_to=hand.id,
                     due_at=datetime.now(timezone.utc) - timedelta(days=2))
    await db.commit()
    out = await svc.mine(db, user_id=hand.id)
    assert out["overdue"] == 1
    assert out["items"][0]["overdue"] is True


@pytest.mark.asyncio
async def test_the_summary_counts_what_a_dashboard_needs(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    await svc.create(db, actor=boss, title=MARK + "A", assigned_to=hand.id)
    await svc.create(db, actor=boss, title=MARK + "B", assigned_to=hand.id,
                     due_at=datetime.now(timezone.utc) - timedelta(days=1))
    await svc.create(db, actor=hand, origin="request", title=MARK + "C")
    await db.commit()

    s = await svc.summary(db, user_id=hand.id)
    assert s["mine_open"] == 2
    assert s["mine_overdue"] == 1
    assert s["my_requests"] == 1
    assert s["unassigned"] >= 1


@pytest.mark.asyncio
async def test_two_items_created_at_once_get_different_references(db):
    """The reference used to come from COUNT(*) of today's rows: two people
    creating a task in the same second both read the same number."""
    boss = await _user(db, "Boss", "admin")
    refs = set()
    for i in range(6):
        made = await svc.create(db, actor=boss, title=f"{MARK}Batch {i}")
        refs.add(made["ref"])
    await db.commit()
    assert len(refs) == 6, refs

    # And deleting one must not make the next reference collide with a
    # reference already issued.
    doomed = await svc.create(db, actor=boss, title=MARK + "Doomed")
    await db.commit()
    await db.execute(text("DELETE FROM work_items WHERE id = :i"),
                     {"i": doomed["id"]})
    await db.commit()
    after = await svc.create(db, actor=boss, title=MARK + "After")
    await db.commit()
    assert after["ref"] not in refs and after["ref"] != doomed["ref"]


@pytest.mark.asyncio
async def test_a_title_must_be_recognisable(db):
    boss = await _user(db, "Boss", "admin")
    with pytest.raises(HTTPException):
        await svc.create(db, actor=boss, title="x")


@pytest.mark.asyncio
async def test_work_cannot_be_assigned_to_an_inactive_user(db):
    boss = await _user(db, "Boss", "admin")
    gone = await _user(db, "Departed")
    await db.execute(text("UPDATE users SET is_active = FALSE WHERE id = :i"),
                     {"i": str(gone.id)})
    await db.commit()
    with pytest.raises(HTTPException) as e:
        await svc.create(db, actor=boss, title=MARK + "Ghost job",
                         assigned_to=gone.id)
    assert "not an active user" in str(e.value.detail)
