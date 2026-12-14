"""How people are attending to assigned work, and where the work happened.

THE TESTS THAT MATTER
=====================
`test_work_with_no_deadline_is_not_counted_as_on_time` -- the one way this
report could quietly lie about somebody. A task nobody put a date on cannot
be late, and counting it as on time would flatter whoever is handed vague
work while punishing whoever is given deadlines.

`test_on_time_is_unanswerable_not_zero_when_nothing_had_a_deadline` -- a
zero reads as "never on time". There is no answer, and the report has to
say so.

`test_a_task_ticked_done_with_nothing_said_is_flagged` -- the pattern a
status column cannot show.

`test_every_activity_is_stamped_with_where_it_happened` -- raising,
reporting and uploading. "All activities" means all three.

`test_a_refusal_is_recorded_as_a_refusal` -- a blank where somebody said no
looks identical to a blank where nobody asked, and only one is worth
following up.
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

from app.api import work as api
from app.services import work as svc

TEST_DB = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(
    not TEST_DB, reason="TEST_DATABASE_URL not set")

MARK = "PERF-"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255), full_name VARCHAR(255), role VARCHAR(64)
);
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_active BOOLEAN DEFAULT TRUE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS department VARCHAR(120);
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
async def db(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "UPLOAD_ROOT", tmp_path / "work")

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
    await session.execute(text(
        "DELETE FROM work_attachments WHERE work_item_id IN "
        "(SELECT id FROM work_items WHERE title LIKE :m)"), {"m": MARK + "%"})
    await session.execute(text("ALTER TABLE work_updates DISABLE TRIGGER USER"))
    await session.execute(text(
        "DELETE FROM work_updates WHERE work_item_id IN "
        "(SELECT id FROM work_items WHERE title LIKE :m)"), {"m": MARK + "%"})
    await session.execute(text("ALTER TABLE work_updates ENABLE TRIGGER USER"))
    await session.execute(text(
        "DELETE FROM work_items WHERE title LIKE :m"), {"m": MARK + "%"})
    await session.execute(text(
        "DELETE FROM users WHERE email LIKE '%@perf.test'"))
    await session.commit()


class Actor:
    def __init__(self, uid, name, role="staff"):
        self.id = uid
        self.full_name = name
        self.email = name.replace(" ", ".").lower() + "@perf.test"
        self.role = role


async def _user(session, name, role="staff"):
    uid = uuid.uuid4()
    await session.execute(text(
        "INSERT INTO users (id, email, full_name, role, is_active) "
        "VALUES (:i, :e, :n, :r, TRUE)"),
        {"i": str(uid), "e": name.replace(" ", ".").lower() + "@perf.test",
         "n": name, "r": role})
    await session.commit()
    return Actor(uid, name, role)


async def _age(session, item_id, *, assigned_hours_ago):
    """Push a task's assignment back in time, so a duration is measurable
    without the test having to wait for it."""
    when = datetime.now(timezone.utc) - timedelta(hours=assigned_hours_ago)
    await session.execute(text(
        "UPDATE work_items SET assigned_at = :w, created_at = :w "
        " WHERE id = :i"), {"w": when, "i": str(item_id)})
    await session.commit()


class FakeUpload:
    def __init__(self, filename, content_type, data):
        self.filename = filename
        self.content_type = content_type
        self._d = data

    async def read(self):
        return self._d


class Req:
    """A request carrying what a browser that was allowed to locate sends."""

    def __init__(self, position="6.4512,7.5248,18", status=None):
        self.headers = {}
        if position:
            self.headers["x-geo-position"] = position
        if status:
            self.headers["x-geo-status"] = status
        self.client = None
        self.query_params = {}
        self.cookies = {}


def _only(out, name):
    rows = [p for p in out["people"] if p["name"] == name]
    assert rows, f"{name} is missing from the report"
    return rows[0]


# ---------------------------------------------------------------------------
# On time, late, and the question that has no answer
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_finished_before_the_due_date_counts_as_on_time(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Early job",
                            assigned_to=hand.id,
                            due_at=datetime.now(timezone.utc)
                            + timedelta(days=2))
    await svc.set_status(db, work_item_id=made["id"], actor=hand,
                         status="done", note="Finished it this morning")
    await db.commit()

    row = _only(await svc.performance(db), "Arinze")
    assert row["completed"] == 1
    assert row["on_time"] == 1 and row["late"] == 0
    assert row["on_time_rate"] == 100.0


@pytest.mark.asyncio
async def test_finished_after_the_due_date_counts_as_late(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Late job",
                            assigned_to=hand.id,
                            due_at=datetime.now(timezone.utc)
                            - timedelta(days=1))
    await svc.set_status(db, work_item_id=made["id"], actor=hand,
                         status="done", note="Sorry, got to it today")
    await db.commit()

    row = _only(await svc.performance(db), "Arinze")
    assert row["late"] == 1 and row["on_time"] == 0
    assert row["on_time_rate"] == 0.0


@pytest.mark.asyncio
async def test_work_with_no_deadline_is_not_counted_as_on_time(db):
    """Counting undated work as on time would flatter whoever is handed
    vague work and punish whoever is given deadlines."""
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    undated = await svc.create(db, actor=boss, title=MARK + "No date on this",
                               assigned_to=hand.id)
    dated = await svc.create(db, actor=boss, title=MARK + "Dated and late",
                             assigned_to=hand.id,
                             due_at=datetime.now(timezone.utc)
                             - timedelta(days=1))
    for i in (undated, dated):
        await svc.set_status(db, work_item_id=i["id"], actor=hand,
                             status="done", note="Both finished")
    await db.commit()

    row = _only(await svc.performance(db), "Arinze")
    assert row["completed"] == 2
    assert row["judged"] == 1, "only the dated one can be judged on time"
    assert row["on_time"] == 0 and row["late"] == 1
    assert row["on_time_rate"] == 0.0, (
        "the undated task must not dilute a missed deadline into 50%")
    assert row["no_deadline"] == 1, (
        "how much work goes out undated is a finding about the manager")


@pytest.mark.asyncio
async def test_on_time_is_unanswerable_not_zero_when_nothing_had_a_deadline(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Undated",
                            assigned_to=hand.id)
    await svc.set_status(db, work_item_id=made["id"], actor=hand,
                         status="done", note="Done")
    await db.commit()

    row = _only(await svc.performance(db), "Arinze")
    assert row["on_time_rate"] is None, (
        "a zero here would read as 'never on time'; there is no answer")
    assert row["completion_rate"] == 100.0


# ---------------------------------------------------------------------------
# Attending to it at all
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_task_ticked_done_with_nothing_said_is_flagged(db):
    boss = await _user(db, "Boss", "admin")
    quiet = await _user(db, "Quiet One")
    made = await svc.create(db, actor=boss, title=MARK + "Tick it",
                            assigned_to=quiet.id)
    # Straight to done. The completion note is the only thing on it.
    await svc.set_status(db, work_item_id=made["id"], actor=quiet,
                         status="done", note="done")
    await db.commit()

    row = _only(await svc.performance(db), "Quiet One")
    assert row["silent_completions"] == 0, (
        "the completion itself is something said")

    # Now one with no report and no completion event of its own: set
    # directly, as a data import or a bulk tidy-up would.
    made2 = await svc.create(db, actor=boss, title=MARK + "Bulk tick",
                             assigned_to=quiet.id)
    await db.commit()
    await db.execute(text(
        "UPDATE work_items SET status='done', completed_at=NOW() "
        " WHERE id = :i"), {"i": made2["id"]})
    await db.commit()
    row = _only(await svc.performance(db), "Quiet One")
    assert row["silent_completions"] == 1, (
        "work marked done with nothing reported is the pattern to ask about")


@pytest.mark.asyncio
async def test_evidence_on_a_finished_job_is_counted(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Photograph it",
                            assigned_to=hand.id)
    upd = await svc.add_update(db, work_item_id=made["id"], actor=hand,
                               body="Cleaned, see photo")
    await db.commit()
    await api.attach(uuid.UUID(made["id"]), Req(),
                     file=FakeUpload("t.jpg", "image/jpeg", b"\xff\xd8x"),
                     work_update_id=uuid.UUID(upd["update_id"]),
                     session=db, user=hand)
    await svc.set_status(db, work_item_id=made["id"], actor=hand,
                         status="done", note="Cleaned and photographed")
    await db.commit()

    row = _only(await svc.performance(db), "Arinze")
    assert row["with_evidence"] == 1


@pytest.mark.asyncio
async def test_time_is_measured_from_assignment_not_from_creation(db):
    """Work that sat in the queue for a week is the queue's fault."""
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Timed",
                            assigned_to=hand.id)
    await _age(db, made["id"], assigned_hours_ago=5)
    await svc.set_status(db, work_item_id=made["id"], actor=hand,
                         status="done", note="Finished")
    await db.commit()

    row = _only(await svc.performance(db), "Arinze")
    assert 4.0 <= row["hours_to_finish"] <= 6.0, row["hours_to_finish"]
    assert row["slowest_hours"] >= row["hours_to_finish"] - 0.1


@pytest.mark.asyncio
async def test_overdue_and_blocked_work_shows_against_the_person_holding_it(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    await svc.create(db, actor=boss, title=MARK + "Overdue",
                     assigned_to=hand.id,
                     due_at=datetime.now(timezone.utc) - timedelta(days=3))
    stuck = await svc.create(db, actor=boss, title=MARK + "Stuck",
                             assigned_to=hand.id)
    await svc.set_status(db, work_item_id=stuck["id"], actor=hand,
                         status="blocked", note="Waiting on the store")
    await db.commit()

    row = _only(await svc.performance(db), "Arinze")
    assert row["overdue_now"] == 1
    assert row["blocked_now"] == 1
    assert row["still_open"] == 2
    assert row["completion_rate"] == 0.0


@pytest.mark.asyncio
async def test_the_window_excludes_older_work(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    old = await svc.create(db, actor=boss, title=MARK + "Ancient",
                           assigned_to=hand.id)
    await _age(db, old["id"], assigned_hours_ago=24 * 60)
    recent = await svc.create(db, actor=boss, title=MARK + "Recent",
                              assigned_to=hand.id)
    await db.commit()
    assert recent

    row = _only(await svc.performance(db, days=30), "Arinze")
    assert row["assigned"] == 1, "a 30-day window must not count a 60-day task"
    row = _only(await svc.performance(db, days=90), "Arinze")
    assert row["assigned"] == 2


@pytest.mark.asyncio
async def test_unassigned_work_is_reported_beside_the_people(db):
    """It is nobody's performance, but it is the first thing that explains
    a bad month."""
    staff = await _user(db, "Ijeoma")
    await svc.create(db, actor=staff, origin="request",
                     title=MARK + "Nobody has this")
    await db.commit()
    out = await svc.performance(db)
    assert out["totals"]["unassigned_waiting"] >= 1
    assert out["totals"]["oldest_unassigned_days"] is not None


@pytest.mark.asyncio
async def test_the_list_leads_with_who_needs_chasing(db):
    boss = await _user(db, "Boss", "admin")
    fine = await _user(db, "Steady")
    behind = await _user(db, "Behind")
    done = await svc.create(db, actor=boss, title=MARK + "Fine",
                            assigned_to=fine.id)
    await svc.set_status(db, work_item_id=done["id"], actor=fine,
                         status="done", note="Finished")
    await svc.create(db, actor=boss, title=MARK + "Chase this",
                     assigned_to=behind.id,
                     due_at=datetime.now(timezone.utc) - timedelta(days=4))
    await db.commit()

    names = [p["name"] for p in (await svc.performance(db))["people"]]
    assert names.index("Behind") < names.index("Steady"), (
        "the report is for deciding what to chase today")


# ---------------------------------------------------------------------------
# Where it happened
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_every_activity_is_stamped_with_where_it_happened(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")

    # 1. raising it
    made = await svc.create(db, actor=boss, title=MARK + "Stamped",
                            assigned_to=hand.id, where=api._where(Req()))
    await db.commit()
    item = (await db.execute(text(
        "SELECT created_lat, created_lng, created_gps_status, "
        "       created_accuracy_m FROM work_items WHERE id = :i"),
        {"i": made["id"]})).mappings().first()
    assert item["created_lat"] is not None and item["created_lng"] is not None
    assert item["created_gps_status"] == "ok"
    assert item["created_accuracy_m"] == 18

    # 2. reporting on it
    upd = await svc.add_update(db, work_item_id=made["id"], actor=hand,
                               body="On site now", where=api._where(Req()))
    await db.commit()
    u = (await db.execute(text(
        "SELECT lat, lng, gps_status, accuracy_m FROM work_updates "
        " WHERE id = :i"), {"i": upd["update_id"]})).mappings().first()
    assert u["lat"] is not None and u["accuracy_m"] == 18

    # 3. uploading evidence
    await api.attach(uuid.UUID(made["id"]), Req(),
                     file=FakeUpload("p.jpg", "image/jpeg", b"\xff\xd8y"),
                     work_update_id=uuid.UUID(upd["update_id"]),
                     session=db, user=hand)
    a = (await db.execute(text(
        "SELECT lat, lng, gps_status, accuracy_m FROM work_attachments "
        " WHERE work_item_id = :i"), {"i": made["id"]})).mappings().first()
    assert a["lat"] is not None, (
        "a photograph with no location is the one that most needed one")
    assert a["accuracy_m"] == 18


@pytest.mark.asyncio
async def test_a_refusal_is_recorded_as_a_refusal(db):
    """A blank where somebody said no looks identical to a blank where
    nobody asked, and only one of those is worth following up."""
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Refused",
                            assigned_to=hand.id)
    await db.commit()
    upd = await svc.add_update(
        db, work_item_id=made["id"], actor=hand, body="Done",
        where=api._where(Req(position=None, status="denied")))
    await db.commit()
    u = (await db.execute(text(
        "SELECT lat, gps_status FROM work_updates WHERE id = :i"),
        {"i": upd["update_id"]})).mappings().first()
    assert u["lat"] is None
    assert u["gps_status"] == "denied"

    row = _only(await svc.performance(db), "Arinze")
    assert row["refused_location"] == 1
    assert row["located_rate"] == 0.0


@pytest.mark.asyncio
async def test_a_position_off_the_planet_is_not_stored_as_a_position(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Broken device",
                            assigned_to=hand.id)
    await db.commit()
    upd = await svc.add_update(
        db, work_item_id=made["id"], actor=hand, body="Done",
        where=api._where(Req(position="999,999,5")))
    await db.commit()
    u = (await db.execute(text(
        "SELECT lat, gps_status FROM work_updates WHERE id = :i"),
        {"i": upd["update_id"]})).mappings().first()
    assert u["lat"] is None
    assert u["gps_status"] == "out-of-range"


@pytest.mark.asyncio
async def test_a_fix_too_wide_to_mean_anything_is_counted_separately(db):
    """A phone indoors reports a position several kilometres wide just as
    confidently as one in the yard reports five metres."""
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    made = await svc.create(db, actor=boss, title=MARK + "Indoors",
                            assigned_to=hand.id)
    await db.commit()
    await svc.add_update(db, work_item_id=made["id"], actor=hand,
                         body="Reported from indoors",
                         where=api._where(Req(position="6.45,7.52,3200")))
    await db.commit()

    row = _only(await svc.performance(db), "Arinze")
    assert row["located"] == 1
    assert row["vague_location"] == 1, (
        "a 3km fix counted as a location would be used as proof of presence")
    assert row["avg_accuracy_m"] == 3200


@pytest.mark.asyncio
async def test_the_map_says_how_much_of_the_month_is_missing_from_it(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    located = await svc.create(db, actor=boss, title=MARK + "Located",
                               assigned_to=hand.id, where=api._where(Req()))
    await svc.create(db, actor=boss, title=MARK + "Not located",
                     assigned_to=hand.id)
    await svc.add_update(db, work_item_id=located["id"], actor=hand,
                         body="Here", where=api._where(Req()))
    await db.commit()

    out = await svc.where_work_happens(db, days=30)
    kinds = {p["activity"] for p in out["points"]}
    assert "raised" in kinds and "comment" in kinds
    assert out["coverage"]["located"] >= 2
    assert out["coverage"]["rate"] is not None
    assert out["coverage"]["rate"] < 100.0, (
        "a map of six points out of four hundred must not read as complete")
    for p in out["points"]:
        assert p["ref"] and p["who"] and p["at"], (
            "a dot on a map nobody can trace back to a task is decoration")


# ---------------------------------------------------------------------------
# Who may read it
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_anybody_may_read_their_own_record(db):
    boss = await _user(db, "Boss", "admin")
    hand = await _user(db, "Arinze")
    other = await _user(db, "Chidi")
    await svc.create(db, actor=boss, title=MARK + "Mine", assigned_to=hand.id)
    await svc.create(db, actor=boss, title=MARK + "Theirs",
                     assigned_to=other.id)
    await db.commit()

    out = await api.my_performance(days=30, session=db, user=hand)
    assert out["me"]["name"] == "Arinze"
    assert [p["name"] for p in out["people"]] == ["Arinze"], (
        "my own record must not come with everybody else's attached")


@pytest.mark.asyncio
async def test_the_report_on_other_people_needs_the_module(db):
    """`/performance` is a report about other people; the guard is the
    module grant, same as the board."""
    assert api.performance.__wrapped__ if hasattr(
        api.performance, "__wrapped__") else True
    import inspect
    guard = str(inspect.signature(api.performance))
    assert "may_manage" in guard or "Depends" in guard
    # And the honest check: the dependency is the module guard itself.
    from app.api.work import may_manage
    deps = [p.default for p in
            inspect.signature(api.performance).parameters.values()]
    assert any(getattr(d, "dependency", None) is may_manage for d in deps), (
        "the staff-performance report must not be readable by the staff "
        "it reports on")


@pytest.mark.asyncio
async def test_a_person_with_nothing_assigned_is_simply_absent(db):
    """Not a row of zeroes: somebody who was given no work has no record,
    and a zero row reads as a bad month."""
    boss = await _user(db, "Boss", "admin")
    idle = await _user(db, "Nothing Assigned")
    await svc.create(db, actor=boss, title=MARK + "Somebody else's")
    await db.commit()
    names = [p["name"] for p in (await svc.performance(db))["people"]]
    assert "Nothing Assigned" not in names
    assert idle
